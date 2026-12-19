"""The controller: settings, persistence and the command protocol.

Every client (web UI over HTTP, iOS app over Bluetooth) sends the same JSON commands
to Controller.handle() and gets a JSON reply: {"ok": true, ...} or {"ok": false, "err": "..."}.
"""
import json
import os
import random
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import netcfg, scenes as SC
from .dmx import OpenDMX
from .engine import CHANNELS, FPS, Engine
from .updater import UpdateError, Updater
from .version import __version__

PROTO = 1
MAX_FIXTURES = 16
DEFAULTS = {
    "name": "",
    "on": True,
    "master": 0.8,
    "mode": "color",          # color | scene
    "colors": [],             # one 6-tuple per fixture
    "strobe": 0.0,
    "scene": "warmglow",
    "speed": 0.5,             # the Energy slider
    "shuffle": False,
    "fixtures": [1, 21, 41, 61],
}
# Commands that can take seconds: transports run these off their event loop.
SLOW = {"wifi.scan", "wifi.connect", "wifi.saved", "wifi.forget", "update.commit", "sys.logs"}
SSH_USER = "dmx"  # created by tools/build_image.sh when the image is built with an SSH key


class Err(Exception):
    """A problem to report to the client."""


def device_id():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("Serial"):
                return line.split(":")[1].strip()[-4:].upper()
    except OSError:
        pass
    return ("%012X" % uuid.getnode())[-4:]


def _unit(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        raise Err("bad " + what)
    return min(max(float(v), 0.0), 1.0)


def _color(v):
    if not isinstance(v, list) or len(v) != 6:
        raise Err("a colour is 6 numbers: red, green, blue, lime, amber, uv")
    return [_unit(x, "colour") for x in v]


class Controller:
    def __init__(self, base, dev=False):
        self.base = Path(base)
        self.dev = dev
        self.data = self.base / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.id = device_id()
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.rev = random.randrange(1, 1 << 20)  # random start: a restart never looks like "no change"
        self.listeners = []
        self.cfg = self._load()
        self.net = netcfg.make()
        self.net_state = {"wifi": None, "ips": [], "host": ""}
        self.updater = Updater(self.base)
        self.dmx = OpenDMX(fps=FPS)
        self.engine = Engine(self.cfg, self.dmx, self.lock, on_shuffle=self._bump)
        self.on_rename = None       # set by the Bluetooth service
        self._save_timer = None
        self._stopping = threading.Event()

    # ---- lifecycle
    def start(self):
        self.dmx.start()
        self.engine.start()
        threading.Thread(target=self._watch, name="watch", daemon=True).start()

    def shutdown(self):
        self._stopping.set()
        self._save_now()
        self.engine.stop()
        self.dmx.stop()

    def _watch(self):
        """Notice adapter and network changes so clients hear about them."""
        last_dmx, next_net = None, 0.0
        while not self._stopping.is_set():
            st = self.dmx.status()
            if st != last_dmx:
                last_dmx = st
                self._bump()
            if time.monotonic() >= next_net:
                self.refresh_net()
                next_net = time.monotonic() + 8
            self._stopping.wait(1.0)

    def refresh_net(self):
        try:
            st = self.net.status()
        except Exception as e:
            print("net status error:", e, flush=True)
            return
        if st != self.net_state:
            self.net_state = st
            self._bump()

    # ---- settings
    def _load(self):
        cfg = json.loads(json.dumps(DEFAULTS))
        try:
            saved = json.loads((self.data / "config.json").read_text())
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])
                            or k in ("master", "strobe", "speed") and isinstance(v, (int, float))})
        except (OSError, ValueError):
            pass
        try:  # a hand-edited or damaged file must never stop the controller from starting
            cfg["fixtures"] = self._check_addrs(cfg["fixtures"])
            cfg["colors"] = [_color(c) for c in cfg["colors"]]
            for k in ("master", "strobe", "speed"):
                cfg[k] = _unit(cfg[k], k)
            if cfg["mode"] not in ("color", "scene") or cfg["scene"] not in SC.SCENE_BY_KEY:
                raise Err("bad mode")
        except Err:
            cfg = json.loads(json.dumps(DEFAULTS))
        cfg["name"] = str(cfg["name"]).strip()[:20] or "DMXPi-" + self.id
        self._fit_colors(cfg)
        return cfg

    @staticmethod
    def _fit_colors(cfg):
        n = len(cfg["fixtures"])
        cols = cfg["colors"][:n]
        while len(cols) < n:
            cols.append(list(cols[-1]) if cols else list(SC.WARM))
        cfg["colors"] = cols

    @staticmethod
    def _check_addrs(addrs):
        if not isinstance(addrs, list) or not 1 <= len(addrs) <= MAX_FIXTURES:
            raise Err("between 1 and %d fixtures" % MAX_FIXTURES)
        for a in addrs:
            if isinstance(a, bool) or not isinstance(a, int) or not 1 <= a <= 512 - CHANNELS + 1:
                raise Err("addresses must be between 1 and %d" % (512 - CHANNELS + 1))
        s = sorted(addrs)
        for a, b in zip(s, s[1:]):
            if b - a < CHANNELS:
                raise Err("addresses %d and %d overlap (each fixture uses %d channels)" % (a, b, CHANNELS))
        return list(addrs)

    def _bump(self, save=False):
        with self.cond:
            self.rev += 1
            self.cond.notify_all()
            if save:
                if self._save_timer:
                    self._save_timer.cancel()
                self._save_timer = threading.Timer(1.5, self._save_now)
                self._save_timer.daemon = True
                self._save_timer.start()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception as e:
                print("listener error:", e, flush=True)

    def _save_now(self):
        with self.lock:
            if self._save_timer:
                self._save_timer.cancel()
                self._save_timer = None
            text = json.dumps(self.cfg, indent=1)
        tmp = self.data / "config.json.tmp"
        try:
            with open(tmp, "w") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.data / "config.json")
        except OSError as e:
            print("could not save settings:", e, flush=True)

    def subscribe(self, fn):
        self.listeners.append(fn)

    def state(self):
        with self.lock:
            c = self.cfg
            return {
                "rev": self.rev, "name": c["name"], "version": __version__,
                "on": c["on"], "master": round(c["master"], 3), "mode": c["mode"],
                "colors": [[round(x, 3) for x in col] for col in c["colors"]],
                "strobe": round(c["strobe"], 3), "scene": c["scene"], "speed": round(c["speed"], 3),
                "shuffle": c["shuffle"], "fixtures": list(c["fixtures"]),
                "dmx": self.dmx.status(), "net": self.net_state,
            }

    def wait_state(self, rev, timeout):
        """Long-poll: returns the state once it differs from `rev`, or after the timeout."""
        with self.cond:
            self.cond.wait_for(lambda: self.rev != rev, timeout)
            return self.state()

    # ---- commands
    def handle(self, msg):
        mid = msg.get("id") if isinstance(msg, dict) else None
        try:
            op = msg.get("op") if isinstance(msg, dict) else None
            fn = getattr(self, "op_" + op.replace(".", "_"), None) if isinstance(op, str) else None
            if not fn:
                raise Err("unknown command")
            out = fn(msg) or {}
            out["ok"] = True
        except (Err, UpdateError, netcfg.NetError) as e:
            out = {"ok": False, "err": str(e)}
        except Exception as e:
            print("command error:", repr(e), flush=True)
            out = {"ok": False, "err": "internal error: %s" % e}
        if mid is not None:
            out["id"] = mid
        return out

    def op_hello(self, m):
        return {
            "name": self.cfg["name"], "id": self.id, "version": __version__, "proto": PROTO,
            "channels": CHANNELS, "max_fixtures": MAX_FIXTURES,
            "ssh": SSH_USER if os.path.exists("/home/%s/.ssh/authorized_keys" % SSH_USER) else None,
            "groups": [{"key": k, "name": n} for k, n in SC.GROUPS],
            "scenes": [{"key": s.key, "name": s.name, "group": s.group, "desc": s.desc} for s in SC.SCENES],
            "state": self.state(),
        }

    def op_get(self, m):
        return {"state": self.state()}

    def op_set(self, m):
        with self.lock:
            c = self.cfg
            new = {}
            if "on" in m:
                if not isinstance(m["on"], bool):
                    raise Err("bad on")
                new["on"] = m["on"]
            for k in ("master", "strobe", "speed"):
                if k in m:
                    new[k] = _unit(m[k], k)
            if "shuffle" in m:
                if not isinstance(m["shuffle"], bool):
                    raise Err("bad shuffle")
                new["shuffle"] = m["shuffle"]
            if "scene" in m:
                if m["scene"] not in SC.SCENE_BY_KEY:
                    raise Err("unknown scene")
                new["scene"], new["mode"] = m["scene"], "scene"
            n = len(c["fixtures"])
            if "color" in m:
                col = _color(m["color"])
                targets = m.get("targets")
                if targets is None:
                    targets = list(range(n))
                if not isinstance(targets, list) or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n
                                                        for i in targets):
                    raise Err("bad targets")
                cols = [list(x) for x in c["colors"]]
                for i in targets:
                    cols[i] = list(col)
                new["colors"], new["mode"] = cols, "color"
            if "colors" in m:
                if not isinstance(m["colors"], list) or len(m["colors"]) != n:
                    raise Err("colors needs one entry per fixture")
                new["colors"], new["mode"] = [_color(x) for x in m["colors"]], "color"
            if "strobe" in new and "mode" not in new:
                new["mode"] = "color"
            if "mode" in m:
                if m["mode"] not in ("color", "scene"):
                    raise Err("bad mode")
                new["mode"] = m["mode"]
            c.update(new)  # all-or-nothing: nothing above mutated cfg
        if new:
            self._bump(save=True)
        return {"rev": self.rev}

    def op_preview(self, m):
        return {"px": self.engine.preview()}

    def op_identify(self, m):
        i = m.get("index")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(self.cfg["fixtures"]):
            raise Err("bad fixture")
        self.engine.flash(i)

    def op_fixtures_set(self, m):
        addrs = self._check_addrs(m.get("addrs"))
        with self.lock:
            self.cfg["fixtures"] = addrs
            self._fit_colors(self.cfg)
        self._bump(save=True)

    def op_name_set(self, m):
        name = m.get("name")
        if not isinstance(name, str) or not name.strip():
            raise Err("name is empty")
        name = name.strip()
        if len(name) > 20 or len(name.encode()) > 20 or not name.isprintable():
            raise Err("name is too long (20 characters max)")
        with self.lock:
            self.cfg["name"] = name
        self._bump(save=True)
        if self.on_rename:
            self.on_rename(name)

    # ---- network
    def op_wifi_scan(self, m):
        return {"networks": self.net.scan()}

    def op_wifi_saved(self, m):
        return {"saved": self.net.saved()}

    def op_wifi_connect(self, m):
        ssid, psk = m.get("ssid"), m.get("psk", "")
        if not isinstance(ssid, str) or not 0 < len(ssid.encode()) <= 32:
            raise Err("bad network name")
        if not isinstance(psk, str) or (psk and not 8 <= len(psk) <= 64):
            raise Err("Wi-Fi passwords are 8 to 63 characters")
        try:
            self.net.connect(ssid, psk, bool(m.get("hidden")))
        finally:
            self.refresh_net()
        return {"net": self.net_state}

    def op_wifi_forget(self, m):
        name = m.get("name")
        if not isinstance(name, str) or not name:
            raise Err("bad network name")
        try:
            self.net.forget(name)
        finally:
            self.refresh_net()

    # ---- updates
    def op_update_begin(self, m):
        self.updater.begin(m.get("size"), m.get("sha256"), m.get("sig"))

    def op_update_abort(self, m):
        self.updater.abort()

    def op_update_commit(self, m):
        return self.finish_update(self.updater.commit())

    def finish_update(self, res):
        if res["restart"]:
            print("update installed: %s, restarting" % res["version"], flush=True)
            self.restart_soon()
        return res

    # ---- system
    def restart_soon(self, delay=1.5):
        """Exit shortly (after the reply has gone out); systemd starts the current release again."""
        if self.dev:
            print("dev mode: skipping restart", flush=True)
            return
        t = threading.Timer(delay, lambda: os.kill(os.getpid(), signal.SIGTERM))
        t.daemon = True
        t.start()

    def op_sys_logs(self, m):
        """Recent service log (this run and earlier ones), newest last."""
        try:
            r = subprocess.run(["journalctl", "-u", "dmxpi", "-n", "150", "--no-pager", "-o", "short"],
                               capture_output=True, text=True, timeout=15)
            text = r.stdout or r.stderr
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Err("could not read the log: %s" % e)
        return {"log": text[-30000:]}  # stays well inside one Bluetooth frame

    def op_sys_restart(self, m):
        self.restart_soon()

    def _systemctl(self, verb):
        self._save_now()
        if self.dev:
            print("dev mode: skipping systemctl", verb, flush=True)
            return
        t = threading.Timer(1.5, lambda: subprocess.call(["systemctl", verb]))
        t.daemon = True
        t.start()

    def op_sys_reboot(self, m):
        self._systemctl("reboot")

    def op_sys_shutdown(self, m):
        self._systemctl("poweroff")
