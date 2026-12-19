"""Bluetooth LE service (BlueZ GATT server over D-Bus).

One service with two characteristics, used as a serial pipe carrying framed messages
(see framing.py):
  RX  write / write-without-response   phone -> controller
  TX  notify                           controller -> phone

Needs python3-dbus and python3-gi (system packages on Raspberry Pi OS).
"""
import json
import threading
from collections import deque

from . import framing
from .controller import SLOW, Session

SERVICE_UUID = "7a1c0001-5d0e-4b6f-9c3a-d1e2f3a4b5c6"
RX_UUID = "7a1c0002-5d0e-4b6f-9c3a-d1e2f3a4b5c6"
TX_UUID = "7a1c0003-5d0e-4b6f-9c3a-d1e2f3a4b5c6"

BLUEZ = "org.bluez"
OM_IFACE = "org.freedesktop.DBus.ObjectManager"
PROP_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_MANAGER_IFACE = "org.bluez.GattManager1"
ADV_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
SERVICE_IFACE = "org.bluez.GattService1"
CHRC_IFACE = "org.bluez.GattCharacteristic1"
ADV_IFACE = "org.bluez.LEAdvertisement1"

ROOT = "/com/dmxpi"
SERVICE_PATH = ROOT + "/service0"
RX_PATH = SERVICE_PATH + "/rx"
TX_PATH = SERVICE_PATH + "/tx"
ADV_PATH = ROOT + "/adv0"

try:
    import dbus
    import dbus.exceptions
    import dbus.mainloop.glib
    import dbus.service
    from gi.repository import GLib
    AVAILABLE = True
except ImportError:  # e.g. developing on a Mac
    AVAILABLE = False


class BLE:
    """state: 'off' (not started / unavailable), 'starting', 'ok' or 'error'."""

    def __init__(self, controller, bus=None):
        self.ctl = controller
        self.state = "off"
        self.error = None
        self._bus = bus  # tests pass a private bus

    def start(self):
        if not AVAILABLE:
            print("bluetooth: python3-dbus / python3-gi not available, Bluetooth disabled", flush=True)
            return False
        self.state = "starting"
        threading.Thread(target=self._run, name="ble", daemon=True).start()
        return True

    def _run(self):
        import time
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()
        while True:  # the system bus may not be up yet this early in boot
            try:
                bus = self._bus or dbus.SystemBus()
                self.impl = _Impl(self, bus)
                break
            except Exception as e:
                self.state, self.error = "error", repr(e)
                print("bluetooth: no system bus yet: %s (retrying in 10s)" % e, flush=True)
                time.sleep(10)
        try:
            self.ctl.subscribe(self.impl.mark_dirty)
            self.ctl.on_rename = self.impl.rename
            GLib.idle_add(self.impl.setup)
            GLib.timeout_add(250, self.impl.push_state)
            self.loop = GLib.MainLoop()
            self.loop.run()
        except Exception as e:
            self.state, self.error = "error", repr(e)
            print("bluetooth: failed:", repr(e), flush=True)


if AVAILABLE:
    class _InvalidArgs(dbus.exceptions.DBusException):
        _dbus_error_name = "org.freedesktop.DBus.Error.InvalidArgs"

    class _NotSupported(dbus.exceptions.DBusException):
        _dbus_error_name = "org.bluez.Error.NotSupported"

    def _bytes(data):
        return dbus.Array([dbus.Byte(b) for b in data], signature="y")

    class _Props(dbus.service.Object):
        """A D-Bus object with one read-only interface."""
        IFACE = ""

        def props(self):
            return {}

        @dbus.service.method(PROP_IFACE, in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            if interface != self.IFACE:
                raise _InvalidArgs()
            return self.props()

        @dbus.service.method(PROP_IFACE, in_signature="ss", out_signature="v")
        def Get(self, interface, name):
            if interface != self.IFACE or name not in self.props():
                raise _InvalidArgs()
            return self.props()[name]

    class _Service(_Props):
        IFACE = SERVICE_IFACE

        def props(self):
            return {"UUID": SERVICE_UUID, "Primary": dbus.Boolean(True),
                    "Characteristics": dbus.Array([dbus.ObjectPath(RX_PATH), dbus.ObjectPath(TX_PATH)], signature="o")}

    class _Rx(_Props):
        IFACE = CHRC_IFACE

        def __init__(self, bus, impl):
            self.impl = impl
            super().__init__(bus, RX_PATH)

        def props(self):
            return {"Service": dbus.ObjectPath(SERVICE_PATH), "UUID": RX_UUID,
                    "Flags": dbus.Array(["write", "write-without-response"], signature="s")}

        @dbus.service.method(CHRC_IFACE, in_signature="aya{sv}")
        def WriteValue(self, value, options):
            self.impl.received(bytes(bytearray(value)), options)

        @dbus.service.method(CHRC_IFACE, in_signature="a{sv}", out_signature="ay")
        def ReadValue(self, options):
            raise _NotSupported()

    class _Tx(_Props):
        IFACE = CHRC_IFACE

        def __init__(self, bus, impl):
            self.impl = impl
            super().__init__(bus, TX_PATH)

        def props(self):
            return {"Service": dbus.ObjectPath(SERVICE_PATH), "UUID": TX_UUID,
                    "Flags": dbus.Array(["notify"], signature="s")}

        @dbus.service.method(CHRC_IFACE)
        def StartNotify(self):
            self.impl.subscribed(True)

        @dbus.service.method(CHRC_IFACE)
        def StopNotify(self):
            self.impl.subscribed(False)

        @dbus.service.method(CHRC_IFACE, in_signature="a{sv}", out_signature="ay")
        def ReadValue(self, options):
            raise _NotSupported()

        @dbus.service.signal(PROP_IFACE, signature="sa{sv}as")
        def PropertiesChanged(self, interface, changed, invalidated):
            pass

    class _App(dbus.service.Object):
        def __init__(self, bus, objects):
            self.objects = objects
            super().__init__(bus, ROOT)

        @dbus.service.method(OM_IFACE, out_signature="a{oa{sa{sv}}}")
        def GetManagedObjects(self):
            return {dbus.ObjectPath(o.__dbus_object_path__): {o.IFACE: o.props()} for o in self.objects}

    class _Advert(_Props):
        IFACE = ADV_IFACE

        def __init__(self, bus, name):
            self.name = name
            super().__init__(bus, ADV_PATH)

        def props(self):
            return {"Type": "peripheral", "ServiceUUIDs": dbus.Array([SERVICE_UUID], signature="s"),
                    "LocalName": dbus.String(self.name), "Discoverable": dbus.Boolean(True)}

        @dbus.service.method(ADV_IFACE)
        def Release(self):
            pass

    class _Impl:
        """Everything here runs on the GLib main loop thread, except mark_dirty/rename/post."""

        def __init__(self, owner, bus):
            self.owner, self.ctl, self.bus = owner, owner.ctl, bus
            self.service = _Service(bus, SERVICE_PATH)
            self.rx = _Rx(bus, self)
            self.tx = _Tx(bus, self)
            self.app = _App(bus, [self.service, self.rx, self.tx])
            self.adv = _Advert(bus, self.ctl.cfg["name"])
            self.adapter = None
            self.registered = [False, False]  # gatt app, advertisement
            self.notifying = False
            self.greeted = False     # a client has said hello: state pushes are welcome
            self.dirty = False
            self.mtu = 23
            self.decoders = {}       # device path -> Decoder
            self.sessions = {}       # device path -> Session (who has entered the PIN)
            self.ctl.on_pin_change = self._pin_changed
            self.queue = deque()     # notification payloads waiting to go out
            self.pumping = False
            self.progress_at = 0
            self.fresh = True        # first setup of this process
            bus.add_signal_receiver(self._bluez_owner, signal_name="NameOwnerChanged",
                                    dbus_interface="org.freedesktop.DBus", arg0=BLUEZ)

        # -- registration with BlueZ
        def setup(self):
            try:
                om = dbus.Interface(self.bus.get_object(BLUEZ, "/"), OM_IFACE)
                path = None
                for p, ifaces in om.GetManagedObjects().items():
                    if GATT_MANAGER_IFACE in ifaces and ADV_MANAGER_IFACE in ifaces:
                        path = p
                        break
                if not path:
                    raise RuntimeError("no Bluetooth LE adapter")
                self.adapter = self.bus.get_object(BLUEZ, path)
                props = dbus.Interface(self.adapter, PROP_IFACE)
                props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
                if self.fresh:
                    self.fresh = False
                    self._drop_stale_links(om)
                props.Set(ADAPTER_IFACE, "Alias", dbus.String(self.adv.name))
                self.registered = [False, False]
                gatt = dbus.Interface(self.adapter, GATT_MANAGER_IFACE)
                try:
                    gatt.UnregisterApplication(ROOT)
                except dbus.exceptions.DBusException:
                    pass
                gatt.RegisterApplication(ROOT, {}, reply_handler=lambda: self._done(0),
                                         error_handler=lambda e: self._failed("GATT registration", e))
                self._advertise()
            except Exception as e:
                self._failed("setup", e)
            return False

        def _drop_stale_links(self, om):
            """bluetoothd keeps a phone connected across a restart of this service (after an
            update, say), but the phone is then talking to a GATT service that no longer
            exists. Disconnect it so it reconnects and discovers the new one."""
            try:
                for path, ifaces in om.GetManagedObjects().items():
                    dev = ifaces.get(DEVICE_IFACE)
                    if dev and bool(dev.get("Connected", False)):
                        print("bluetooth: dropping stale connection %s" % path, flush=True)
                        dbus.Interface(self.bus.get_object(BLUEZ, path), DEVICE_IFACE).Disconnect(
                            reply_handler=lambda: None, error_handler=lambda e: None)
            except Exception as e:
                print("bluetooth: could not drop stale connections:", e, flush=True)

        def _advertise(self):
            mgr = dbus.Interface(self.adapter, ADV_MANAGER_IFACE)
            try:
                mgr.UnregisterAdvertisement(ADV_PATH)
            except dbus.exceptions.DBusException:
                pass
            mgr.RegisterAdvertisement(ADV_PATH, {}, reply_handler=lambda: self._done(1),
                                      error_handler=lambda e: self._failed("advertising", e))

        def _done(self, which):
            self.registered[which] = True
            if all(self.registered):
                self.owner.state, self.owner.error = "ok", None
                print("bluetooth: advertising as %r" % self.adv.name, flush=True)

        def _failed(self, what, e):
            self.owner.state, self.owner.error = "error", "%s: %s" % (what, e)
            print("bluetooth: %s failed: %s (retrying in 10s)" % (what, e), flush=True)
            GLib.timeout_add_seconds(10, self.setup)

        def _bluez_owner(self, name, old, new):
            if new:  # bluetoothd (re)started: our registrations are gone
                self.subscribed(False)
                GLib.timeout_add_seconds(2, self.setup)

        def rename(self, name):
            def apply():
                self.adv.name = name
                try:
                    dbus.Interface(self.adapter, PROP_IFACE).Set(ADAPTER_IFACE, "Alias", dbus.String(name))
                    self._advertise()
                except Exception as e:
                    print("bluetooth: rename failed:", e, flush=True)
                return False
            GLib.idle_add(apply)

        # -- link state
        def subscribed(self, on):
            self.notifying = on
            self.greeted = False
            self.queue.clear()
            self.decoders.clear()
            self.sessions.clear()
            if not on:
                self.ctl.updater.abort()

        def _pin_changed(self):
            # the session that set the PIN was re-granted by the controller; the rest start over
            for s in list(self.sessions.values()):
                s.authed = False

        def mark_dirty(self):
            self.dirty = True

        def push_state(self):
            unlocked = self.ctl.cfg["pin"] is None or any(s.authed for s in self.sessions.values())
            if self.dirty and self.notifying and self.greeted and unlocked and len(self.queue) < 8:
                self.dirty = False
                self.send_json({"ev": "state", "state": self.ctl.state()})
            return True

        # -- receive
        def received(self, data, options):
            mtu = options.get("mtu")
            if mtu:
                self.mtu = int(mtu)
            dev = str(options.get("device", ""))
            dec = self.decoders.get(dev)
            if dec is None:
                dec = self.decoders[dev] = framing.Decoder()
            sess = self.sessions.get(dev)
            if sess is None:
                sess = self.sessions[dev] = Session()
            for kind, body in dec.feed(data):
                if kind == framing.JSON:
                    try:
                        msg = json.loads(body.decode("utf-8"))
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("op") == "hello":
                        self.greeted = True
                    if msg.get("op") in SLOW:
                        threading.Thread(target=lambda m=msg: self.post(self.ctl.handle(m, sess)), daemon=True).start()
                    else:
                        self.send_json(self.ctl.handle(msg, sess))
                elif kind == framing.BIN:
                    if self.ctl.cfg["pin"] and not sess.authed:
                        continue
                    try:
                        got = self.ctl.updater.write(body)
                    except Exception as e:
                        self.send_json({"ev": "update.error", "err": str(e)})
                        continue
                    if got - self.progress_at >= 8192 or got < self.progress_at:
                        self.progress_at = got
                        self.send_json({"ev": "update.progress", "received": got})

        # -- send
        def post(self, obj):
            """Thread-safe send_json."""
            GLib.idle_add(lambda: self.send_json(obj) and False)

        def send_json(self, obj):
            if not self.notifying:
                return
            data = framing.encode(framing.JSON, json.dumps(obj, separators=(",", ":")).encode("utf-8"))
            size = max(20, min(self.mtu - 3, 244))
            for i in range(0, len(data), size):
                self.queue.append(data[i:i + size])
            if not self.pumping:
                self.pumping = True
                GLib.timeout_add(6, self._pump)

        def _pump(self):
            for _ in range(2):
                if not self.queue or not self.notifying:
                    break
                self.tx.PropertiesChanged(CHRC_IFACE, {"Value": _bytes(self.queue.popleft())}, [])
            if self.queue and self.notifying:
                return True
            self.pumping = False
            return False
