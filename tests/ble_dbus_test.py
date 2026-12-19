"""Exercises pi/dmxpi/ble.py over a real D-Bus, against a stand-in for bluetoothd.

Linux only (needs python3-dbus, python3-gi, dbus-daemon); run it with tests/run_ble_test.sh,
which uses Docker. It starts the real controller process pointed at a private bus, plays
the part of BlueZ (adapter + GATT/advertising managers), then acts as a phone: writes
framed commands to RX and reassembles TX notifications. It cannot cover the radio itself.
"""
import hashlib
import hmac
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pi"))
sys.path.insert(0, str(ROOT / "tools"))
from dmxpi import ble, ed25519, framing  # noqa: E402
from dmxpi.updater import MAGIC  # noqa: E402
import build  # noqa: E402

ADAPTER = "/org/bluez/hci0"
DEVICE = ADAPTER + "/dev_AA_BB_CC_DD_EE_FF"
seen = {"props": {}, "app": None, "adv": None}


class FakeBluez(dbus.service.Object):
    """Just enough of org.bluez for registration."""

    def __init__(self, bus):
        self.bus = bus
        self.name = dbus.service.BusName("org.bluez", bus)
        super().__init__(bus, "/")
        self.adapter = FakeAdapter(bus)
        self.device = FakeDevice(bus)

    @dbus.service.method(ble.OM_IFACE, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        return {dbus.ObjectPath(ADAPTER): {ble.ADAPTER_IFACE: {}, ble.GATT_MANAGER_IFACE: {}, ble.ADV_MANAGER_IFACE: {}},
                dbus.ObjectPath(DEVICE): {ble.DEVICE_IFACE: {"Connected": dbus.Boolean(True)}}}


class FakeDevice(dbus.service.Object):
    """A phone left connected from before the controller (re)started."""

    def __init__(self, bus):
        super().__init__(bus, DEVICE)

    @dbus.service.method(ble.DEVICE_IFACE)
    def Disconnect(self):
        seen["dropped"] = True


class FakeAdapter(dbus.service.Object):
    def __init__(self, bus):
        self.bus = bus
        super().__init__(bus, ADAPTER)

    @dbus.service.method(ble.PROP_IFACE, in_signature="ssv")
    def Set(self, iface, name, value):
        seen["props"][str(name)] = value

    @dbus.service.method(ble.GATT_MANAGER_IFACE, in_signature="oa{sv}", sender_keyword="sender",
                         async_callbacks=("ok", "fail"))
    def RegisterApplication(self, path, options, ok, fail, sender=None):
        om = dbus.Interface(self.bus.get_object(sender, path), ble.OM_IFACE)

        def got(objs):
            seen["app"] = (sender, objs)
            ok()
        om.GetManagedObjects(reply_handler=got, error_handler=fail)

    @dbus.service.method(ble.GATT_MANAGER_IFACE, in_signature="o")
    def UnregisterApplication(self, path):
        raise dbus.exceptions.DBusException("nope", name="org.bluez.Error.DoesNotExist")

    @dbus.service.method(ble.ADV_MANAGER_IFACE, in_signature="oa{sv}", sender_keyword="sender",
                         async_callbacks=("ok", "fail"))
    def RegisterAdvertisement(self, path, options, ok, fail, sender=None):
        props = dbus.Interface(self.bus.get_object(sender, path), ble.PROP_IFACE)

        def got(p):
            seen["adv"] = p
            ok()
        props.GetAll(ble.ADV_IFACE, reply_handler=got, error_handler=fail)

    @dbus.service.method(ble.ADV_MANAGER_IFACE, in_signature="o")
    def UnregisterAdvertisement(self, path):
        raise dbus.exceptions.DBusException("nope", name="org.bluez.Error.DoesNotExist")


class Phone:
    def __init__(self, bus, sender, mtu=185):
        self.mtu = mtu
        self.rx = dbus.Interface(bus.get_object(sender, ble.RX_PATH), ble.CHRC_IFACE)
        self.tx = dbus.Interface(bus.get_object(sender, ble.TX_PATH), ble.CHRC_IFACE)
        self.dec = framing.Decoder()
        self.frames = queue.Queue()
        self.biggest = 0
        bus.add_signal_receiver(self._notified, signal_name="PropertiesChanged", dbus_interface=ble.PROP_IFACE,
                                path=ble.TX_PATH)

    def _notified(self, iface, changed, invalidated):
        if "Value" in changed:
            data = bytes(bytearray(changed["Value"]))
            self.biggest = max(self.biggest, len(data))
            for f in self.dec.feed(data):
                self.frames.put(f)

    def write(self, kind, body, device=DEVICE):
        data = framing.encode(kind, body)
        size = self.mtu - 3
        for i in range(0, len(data), size):
            self.rx.WriteValue(dbus.Array([dbus.Byte(b) for b in data[i:i + size]], signature="y"),
                               {"mtu": dbus.UInt16(self.mtu), "device": dbus.ObjectPath(device), "type": "command"})

    def cmd(self, _dev=DEVICE, **m):
        self.write(framing.JSON, json.dumps(m).encode(), _dev)

    def expect(self, pred, timeout=10):
        end = time.monotonic() + timeout
        while True:
            kind, body = self.frames.get(timeout=max(0.01, end - time.monotonic()))
            msg = json.loads(body)
            if pred(msg):
                return msg


def scenario(bus, base, result):
    try:
        end = time.monotonic() + 20
        while not (seen["app"] and seen["adv"]):
            assert time.monotonic() < end, "controller never registered with BlueZ"
            time.sleep(0.1)
        sender, objs = seen["app"]
        assert set(map(str, objs)) == {ble.SERVICE_PATH, ble.RX_PATH, ble.TX_PATH}, objs
        assert str(objs[ble.SERVICE_PATH][ble.SERVICE_IFACE]["UUID"]) == ble.SERVICE_UUID
        assert list(map(str, objs[ble.RX_PATH][ble.CHRC_IFACE]["Flags"])) == ["write", "write-without-response"]
        assert list(map(str, objs[ble.TX_PATH][ble.CHRC_IFACE]["Flags"])) == ["notify"]
        adv = seen["adv"]
        assert str(adv["Type"]) == "peripheral" and list(map(str, adv["ServiceUUIDs"])) == [ble.SERVICE_UUID]
        name = str(adv["LocalName"])
        assert name.startswith("DMXPi-") and str(seen["props"]["Alias"]) == name and bool(seen["props"]["Powered"])
        assert seen.get("dropped"), "a connection left over from before the restart was not dropped"
        print("registered and advertising as", name, "(stale connection dropped)")

        phone = Phone(bus, sender)
        phone.tx.StartNotify()
        phone.cmd(op="hello", id="h1")
        hello = phone.expect(lambda m: m.get("id") == "h1")
        assert hello["ok"] and len(hello["scenes"]) > 20 and hello["state"]["fixtures"] == [1, 21, 41, 61]
        assert phone.biggest <= 182, phone.biggest  # multi-kB reply was split to fit the MTU
        print("hello ok (%d scenes), largest notification %d bytes" % (len(hello["scenes"]), phone.biggest))

        phone.cmd(op="set", id="s1", scene="ocean", master=0.42)
        assert phone.expect(lambda m: m.get("id") == "s1")["ok"]
        st = phone.expect(lambda m: m.get("ev") == "state" and m["state"]["scene"] == "ocean")["state"]
        assert st["mode"] == "scene" and st["master"] == 0.42
        phone.cmd(op="nope", id="x")
        assert phone.expect(lambda m: m.get("id") == "x")["ok"] is False
        phone.cmd(op="wifi.scan", id="w")  # a slow command: answered from a worker thread
        assert phone.expect(lambda m: m.get("id") == "w")["networks"]
        print("commands, slow commands and state pushes ok")

        phone.cmd(op="name.set", id="n", name="Stage Left")
        assert phone.expect(lambda m: m.get("id") == "n")["ok"]
        end = time.monotonic() + 5
        while str(seen["adv"]["LocalName"]) != "Stage Left":
            assert time.monotonic() < end, "advertisement was not re-registered with the new name"
            time.sleep(0.1)
        print("rename re-advertises ok")

        # PIN: the phone that sets it stays in; a second phone is locked out until it proves the PIN
        other = DEVICE + "_2"
        salt = os.urandom(16)
        key = hashlib.pbkdf2_hmac("sha256", b"2468", salt, hello["iters"])
        phone.cmd(op="pin.set", id="p1", salt=salt.hex(), key=key.hex())
        assert phone.expect(lambda m: m.get("id") == "p1")["ok"]
        phone.cmd(other, op="set", id="p2", on=False)
        assert phone.expect(lambda m: m.get("id") == "p2") == {"ok": False, "err": "locked", "locked": True, "id": "p2"}
        phone.cmd(other, op="hello", id="p3")
        h2 = phone.expect(lambda m: m.get("id") == "p3")
        assert h2["locked"] and "state" not in h2
        their = hashlib.pbkdf2_hmac("sha256", b"2468", bytes.fromhex(h2["salt"]), h2["iters"])
        phone.cmd(other, op="auth", id="p4", nonce=h2["nonce"], proof=hmac.new(their, bytes.fromhex(h2["nonce"]), "sha256").hexdigest())
        assert phone.expect(lambda m: m.get("id") == "p4")["ok"]
        phone.cmd(other, op="set", id="p5", on=False)
        assert phone.expect(lambda m: m.get("id") == "p5")["ok"]
        phone.cmd(op="get", id="p6")   # the phone that set the PIN was never locked out
        assert phone.expect(lambda m: m.get("id") == "p6")["state"]["pin"] is True
        print("PIN lock over Bluetooth ok")

        blob = build.make_bundle("9.9.9")
        secret = bytes(range(32))
        (base / "update.pub").write_text(ed25519.public_key(secret).hex())
        sha = hashlib.sha256(blob).digest()
        phone.cmd(op="update.begin", id="u1", size=len(blob), sha256=sha.hex(), sig=ed25519.sign(secret, MAGIC + sha).hex())
        assert phone.expect(lambda m: m.get("id") == "u1")["ok"]
        t0 = time.monotonic()
        for i in range(0, len(blob), 2048):
            phone.write(framing.BIN, blob[i:i + 2048])
        phone.cmd(op="update.commit", id="u2")
        progress = []

        def done(m):
            if m.get("ev") == "update.progress":
                progress.append(m["received"])
            return m.get("id") == "u2"
        res = phone.expect(done, 60)
        assert res["ok"] and res["version"] == "9.9.9" and res["restart"], res
        assert progress and progress == sorted(progress)
        cur = base / os.readlink(base / "current")
        assert (cur / "dmxpi" / "ble.py").read_bytes() == (ROOT / "pi" / "dmxpi" / "ble.py").read_bytes()
        print("update of %d bytes transferred and installed in %.1fs (%d progress events)"
              % (len(blob), time.monotonic() - t0, len(progress)))

        phone.tx.StopNotify()
        result.append(None)
    except BaseException as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        result.append(e)


def main():
    tmp = Path(tempfile.mkdtemp())
    sock = tmp / "bus"
    subprocess.check_call(["dbus-daemon", "--session", "--address=unix:path=%s" % sock, "--fork", "--nopidfile"])
    addr = "unix:path=%s" % sock
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    dbus.mainloop.glib.threads_init()
    bus = dbus.bus.BusConnection(addr)
    FakeBluez(bus)

    base = tmp / "base"
    env = dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=addr, PYTHONPATH=str(ROOT / "pi"))
    proc = subprocess.Popen([sys.executable, "-u", "-m", "dmxpi", "--dev", "--base", str(base), "--port", "8099"], env=env)
    loop = GLib.MainLoop()
    result = []
    threading.Thread(target=lambda: (scenario(bus, base, result), loop.quit()), daemon=True).start()
    GLib.timeout_add_seconds(90, loop.quit)
    loop.run()
    proc.terminate()
    code = proc.wait(10)
    ok = result == [None]
    print("controller exit code", code)
    print("PASS" if ok and code == 0 else "FAIL")
    sys.exit(0 if ok and code == 0 else 1)


if __name__ == "__main__":
    main()
