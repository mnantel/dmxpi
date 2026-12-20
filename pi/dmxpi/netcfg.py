"""Network status and Wi-Fi setup through NetworkManager (nmcli)."""
import os
import shutil
import socket
import subprocess
import time


class NetError(Exception):
    pass


def split_terse(line):
    """Split one line of `nmcli -t` output; ':' and '\\' inside values are backslash-escaped."""
    out, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def _run(args, timeout=20):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise NetError("timed out")
    except OSError as e:
        raise NetError(str(e))
    return r.returncode, r.stdout, r.stderr


def _host():
    return socket.gethostname().split(".")[0] + ".local"


WIRED = "dmxpi-wired"       # our own profile for the Ethernet port, when it has a fixed address


class Net:
    """Real implementation for Raspberry Pi OS (Bookworm or later)."""

    available = True

    def wired(self):
        """The Ethernet port: {"state", "fixed": the fixed address set here or "", "ip": what it has now}."""
        state, ip, cable = "none", "", False
        _, out, _ = _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"], 8)
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 3 and f[1] == "ethernet":
                state = f[2]
                _, addr, _ = _run(["ip", "-4", "-o", "addr", "show", "dev", f[0]], 5)
                ip = next((x.split()[3] for x in addr.splitlines() if len(x.split()) >= 4), "")
                try:                    # NetworkManager's own state does not reliably say whether a cable is in
                    cable = open("/sys/class/net/%s/carrier" % f[0]).read().strip() == "1"
                except OSError:
                    cable = False
                break
        rc, out, _ = _run(["nmcli", "-g", "ipv4.addresses", "connection", "show", WIRED], 8)
        return {"state": state, "cable": cable, "fixed": out.strip() if rc == 0 else "", "ip": ip}

    def set_wired(self, addr):
        """Give the Ethernet port a fixed address ("a.b.c.d/prefix"), or "" to go back to automatic.
        The fixed profile never becomes the way out to the internet, so Wi-Fi keeps working."""
        _run(["nmcli", "connection", "delete", "id", WIRED], 10)
        if not addr:
            return
        dev = next((split_terse(x)[0] for x in _run(["nmcli", "-t", "-f", "DEVICE,TYPE", "device"], 8)[1].splitlines()
                    if split_terse(x)[1:2] == ["ethernet"]), None)
        if not dev:
            raise NetError("this Pi has no Ethernet port")
        rc, _, err = _run(["nmcli", "connection", "add", "type", "ethernet", "ifname", dev, "con-name", WIRED,
                           "ipv4.method", "manual", "ipv4.addresses", addr, "ipv4.never-default", "yes",
                           "ipv6.method", "link-local", "connection.autoconnect", "yes", "connection.autoconnect-priority", "10"], 15)
        if rc != 0:
            raise NetError(_clean(err) or "could not set the address")
        _run(["nmcli", "connection", "up", "id", WIRED], 15)     # fails with no cable in: it comes up when one is

    def status(self):
        ips = []
        try:
            _, out, _ = _run(["ip", "-4", "-o", "addr", "show", "scope", "global"], 5)
            for line in out.splitlines():
                f = line.split()
                if len(f) >= 4 and f[2] == "inet":
                    ips.append({"dev": f[1], "ip": f[3].split("/")[0]})
        except NetError:
            pass
        wifi = None
        try:
            _, out, _ = _run(["nmcli", "-t", "-f", "ACTIVE,SIGNAL,SSID", "device", "wifi", "list", "--rescan", "no"], 8)
            for line in out.splitlines():
                f = split_terse(line)
                if len(f) >= 3 and f[0] == "yes":
                    wifi = {"ssid": f[2], "signal": int(f[1] or 0)}
                    break
        except (NetError, ValueError):
            pass
        return {"wifi": wifi, "ips": ips, "host": _host()}

    def _radio_on(self):
        try:  # on a Pi that has never been on Wi-Fi the radio can still be switched off
            _run(["rfkill", "unblock", "wlan"], 5)
            _run(["nmcli", "radio", "wifi", "on"], 5)
        except NetError:
            pass

    def scan(self):
        self._radio_on()
        rc, out, err = _run(["nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list",
                             "--rescan", "yes"], 30)
        if rc != 0:
            raise NetError(_clean(err) or "scan failed")
        best = {}
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) < 4 or not f[3]:
                continue
            try:
                sig = int(f[1] or 0)
            except ValueError:
                sig = 0
            n = {"ssid": f[3], "signal": sig, "secure": f[2] not in ("", "--"), "active": f[0].strip() == "*"}
            old = best.get(n["ssid"])
            if not old or n["active"] or (sig > old["signal"] and not old["active"]):
                best[n["ssid"]] = n
        return sorted(best.values(), key=lambda n: (not n["active"], -n["signal"]))

    def saved(self):
        _, out, _ = _run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], 10)
        return [f[0] for f in map(split_terse, out.splitlines()) if len(f) >= 2 and f[1] == "802-11-wireless"]

    def connect(self, ssid, psk="", hidden=False):
        self._radio_on()
        before = set(self.saved())
        args = ["nmcli", "--wait", "35", "device", "wifi", "connect", ssid]
        if psk:
            args += ["password", psk]
        if hidden:
            args += ["hidden", "yes"]
        rc, out, err = _run(args, 50)
        if rc != 0:
            for name in set(self.saved()) - before:  # don't keep a profile that never worked
                _run(["nmcli", "connection", "delete", "id", name], 10)
            msg = _clean(err) or _clean(out) or "could not connect"
            if "Secrets were required" in msg or "802-11-wireless-security" in msg:
                msg = "wrong password"
            elif "No network with SSID" in msg:
                msg = "network not found"
            raise NetError(msg)

    def set_country(self, cc):
        rc, _, err = _run(["iw", "reg", "set", cc], 5)
        if rc != 0:
            raise NetError(_clean(err) or "could not set the Wi-Fi country")

    def forget(self, name):
        rc, _, err = _run(["nmcli", "connection", "delete", "id", name], 10)
        if rc != 0:
            raise NetError(_clean(err) or "could not forget network")


def _clean(text):
    text = (text or "").strip().splitlines()
    line = text[-1] if text else ""
    return line[7:] if line.startswith("Error: ") else line


def advertise(name, port, path="/etc/avahi/services/dmxpi.service"):
    """Announce this controller on the network (Bonjour, by way of Avahi), so the app can list it
    without Bluetooth. Avahi reads the file again whenever it changes. Returns True if it wrote it."""
    import socket
    from xml.sax.saxutils import escape
    host = socket.gethostname().split(".")[0] + ".local"
    text = ('<?xml version="1.0" standalone="no"?>\n<!DOCTYPE service-group SYSTEM "avahi-service.dtd">\n'
            '<service-group>\n  <name>%s</name>\n  <service>\n    <type>_dmxpi._tcp</type>\n    <port>%d</port>\n'
            '    <txt-record>host=%s</txt-record>\n  </service>\n</service-group>\n' % (escape(name), port, escape(host)))
    try:
        if not os.path.isdir(os.path.dirname(path)):
            return False
        try:
            if open(path).read() == text:
                return False
        except OSError:
            pass
        with open(path + ".tmp", "w") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
        return True
    except OSError as e:
        print("could not announce on the network:", e, flush=True)
        return False


class FakeNet:
    """Stand-in for development on a machine without NetworkManager."""

    available = False
    fixed = ""

    def wired(self):
        return {"state": "unavailable", "cable": False, "fixed": self.fixed, "ip": self.fixed.split("/")[0]}

    def set_wired(self, addr):
        self.fixed = addr

    def __init__(self):
        self.ssid = "Home WiFi"
        self.known = ["Home WiFi"]

    def status(self):
        ip = "127.0.0.1"
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))  # no packet is sent; just picks the outgoing interface
            ip = s.getsockname()[0]
            s.close()
        except OSError:
            pass
        return {"wifi": {"ssid": self.ssid, "signal": 72} if self.ssid else None,
                "ips": [{"dev": "wlan0", "ip": ip}], "host": _host()}

    def scan(self):
        time.sleep(1.2)
        nets = [("Home WiFi", 72, True), ("Venue Guest", 55, False), ("Stage:Left \\ 5G", 40, True)]
        return [{"ssid": s, "signal": g, "secure": sec, "active": s == self.ssid} for s, g, sec in nets]

    def saved(self):
        return list(self.known)

    def connect(self, ssid, psk="", hidden=False):
        time.sleep(1.5)
        if psk == "wrong":
            raise NetError("wrong password")
        self.ssid = ssid
        if ssid not in self.known:
            self.known.append(ssid)

    def set_country(self, cc):
        self.country = cc

    def forget(self, name):
        if name in self.known:
            self.known.remove(name)
        if self.ssid == name:
            self.ssid = None


def make():
    return Net() if shutil.which("nmcli") else FakeNet()
