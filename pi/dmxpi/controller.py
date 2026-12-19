"""The controller: settings, persistence and the command protocol.

Every client (web UI over HTTP, iOS app over Bluetooth) sends the same JSON commands
to Controller.handle() and gets a JSON reply: {"ok": true, ...} or {"ok": false, "err": "..."}.
"""
import collections
import hmac
import json
import os
import random
import re
import secrets
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import netcfg, scenes as SC
from .dmx import OpenDMX
from .audio import Audio
from . import profiles
from . import scenedata
from .engine import FPS, Engine
from .updater import UpdateError, Updater
from .version import __version__

PROTO = 2
KDF_ITERS = 20000    # PBKDF2-HMAC-SHA256 rounds the clients use to turn a PIN into a key
MAX_FIXTURES = 16
MAX_FOG = 4
MAX_LIBRARY = 64
MAX_SCENES = 40           # scenes stored on the controller, beyond the built-in ones
FOG_EVERY = (30, 3600)   # automatic fog: seconds between puffs
FOG_FOR = (1, 20)        # seconds per puff, and the longest manual burst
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
    "music": False,           # follow the music, when a microphone is plugged in
    "fixtures": [1, 21, 41, 61],   # start address of each light
    "profiles": [],                # fixture definition id of each light
    "fog": [],                     # fog machines: [{"addr": 100, "profile": "generic/fog-1ch"}]
    "library": {},                 # fixture definitions sent to this controller, by id
    "fog_level": 1.0,              # how hard fog machines pump
    "fog_every": 0,                # automatic fog: seconds between puffs, 0 = off
    "fog_for": 5,                  # seconds per puff
    "fog_cues": False,             # let scenes that ask for fog use the fog machine
    "scene_lib": {},               # scenes sent to this controller, by id (see scenedata.py)
    "country": "",            # Wi-Fi regulatory country chosen in the UI ("" = as installed)
}
# Commands that can take seconds: transports run these off their event loop.
SLOW = {"wifi.scan", "wifi.connect", "wifi.saved", "wifi.forget", "update.commit", "sys.logs"}
SSH_USER = "dmx"  # created by tools/build_image.sh when the image is built with an SSH key


# Commands that work on a locked controller, and commands that need to know who is asking.
OPEN_OPS = {"hello", "auth"}
SESSION_OPS = {"hello", "auth", "pin.set"}
RESET_FILES = ["/boot/firmware/dmxpi-reset-pin", "/boot/firmware/dmxpi-reset-pin.txt",
               "/boot/dmxpi-reset-pin", "/boot/dmxpi-reset-pin.txt"]


class Err(Exception):
    """A problem to report to the client."""


class Session:
    """One client connection. When a PIN is set, only authenticated sessions may do anything."""

    def __init__(self, authed=False):
        self.authed = authed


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
        self.tokens = collections.deque(maxlen=32)   # HTTP clients that have proved they know the PIN
        self.nonces = collections.OrderedDict()      # challenge -> expiry
        self.auth_fails = 0
        self.auth_locked_until = 0.0
        self.net = netcfg.make()
        self.net_state = {"wifi": None, "ips": [], "host": ""}
        self.updater = Updater(self.base)
        self.dmx = OpenDMX(fps=FPS)
        self.audio = Audio(on_change=lambda: self._bump())
        self.engine = Engine(self.cfg, self.dmx, self.lock, on_shuffle=self._bump, audio=self.audio)
        self.on_rename = None       # set by the Bluetooth service
        self._save_timer = None
        self._stopping = threading.Event()
        self._check_pin_reset()

    # ---- lifecycle
    def start(self):
        if self.cfg["country"]:
            try:
                self.net.set_country(self.cfg["country"])
            except Exception as e:
                print("could not set Wi-Fi country:", e, flush=True)
        self.dmx.start()
        self.audio.start()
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
        saved = {}
        try:
            saved = json.loads((self.data / "config.json").read_text())
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])
                            or k in ("master", "strobe", "speed", "fog_level") and isinstance(v, (int, float))})
        except (OSError, ValueError):
            pass
        try:  # a hand-edited or damaged file must never stop the controller from starting
            cfg["library"] = {k: v for k, v in cfg["library"].items() if profiles.lookup(k, cfg["library"])}
            cfg["fixtures"], cfg["profiles"], cfg["fog"] = self._check_rig(cfg["fixtures"], cfg["profiles"], cfg["fog"], cfg["library"])
            cfg["fog_level"] = _unit(cfg["fog_level"], "fog_level")
            cfg["fog_every"] = self._fog_num(cfg["fog_every"], FOG_EVERY, True)
            cfg["fog_for"] = self._fog_num(cfg["fog_for"], FOG_FOR, False)
            cfg["colors"] = [_color(c) for c in cfg["colors"]]
            for k in ("master", "strobe", "speed"):
                cfg[k] = _unit(cfg[k], k)
            good = {}
            for sid, d in cfg["scene_lib"].items():
                try:
                    good[sid] = scenedata.check(d)
                except ValueError:
                    pass
            cfg["scene_lib"] = good
            if cfg["mode"] not in ("color", "scene") or not scenedata.known(cfg["scene"], good):
                raise Err("bad mode")
        except Err:
            cfg = json.loads(json.dumps(DEFAULTS))
        cfg["name"] = str(cfg["name"]).strip()[:20] or "DMXPi-" + self.id
        if not re.match(r"^([A-Z]{2})?$", cfg["country"]):
            cfg["country"] = ""
        cfg["pin"] = None
        try:
            pin = saved.get("pin") if isinstance(saved, dict) else None
            if isinstance(pin, dict) and len(bytes.fromhex(pin["salt"])) == 16 and len(bytes.fromhex(pin["key"])) == 32:
                cfg["pin"] = {"salt": pin["salt"], "key": pin["key"], "iters": int(pin.get("iters", KDF_ITERS))}
        except (KeyError, TypeError, ValueError):
            pass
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
    def _fog_num(v, limits, zero_ok):
        if isinstance(v, bool) or not isinstance(v, int) or not (limits[0] <= v <= limits[1] or zero_ok and v == 0):
            raise Err("fog timing must be %d to %d seconds" % limits)
        return v

    @staticmethod
    def _check_rig(addrs, ids, fog, library):
        """Validated (light addresses, light definition ids, fog machines). All or nothing."""
        if not isinstance(addrs, list) or not 1 <= len(addrs) <= MAX_FIXTURES:
            raise Err("between 1 and %d lights" % MAX_FIXTURES)
        if not isinstance(ids, list) or not isinstance(fog, list) or len(fog) > MAX_FOG:
            raise Err("up to %d fog machines" % MAX_FOG)
        ids = list(ids[:len(addrs)])
        while len(ids) < len(addrs):   # a light added without a type is the same as the one before it
            ids.append(ids[-1] if ids else profiles.DEFAULT_LIGHT)
        spans, fog_out = [], []
        for label, kind, addr, pid in ([("Light %d" % (i + 1), "light", a, p) for i, (a, p) in enumerate(zip(addrs, ids))]
                                       + [("Fog machine %d" % (i + 1), "fog", f.get("addr") if isinstance(f, dict) else None,
                                           f.get("profile", profiles.DEFAULT_FOG) if isinstance(f, dict) else None) for i, f in enumerate(fog)]):
            prof = profiles.lookup(pid, library) if isinstance(pid, str) else None
            if not prof or prof.kind != kind:
                raise Err("%s: unknown fixture type" % label)
            if isinstance(addr, bool) or not isinstance(addr, int) or not 1 <= addr <= 512 - prof.n + 1:
                raise Err("%s: the address must be between 1 and %d" % (label, 512 - prof.n + 1))
            spans.append((addr, addr + prof.n - 1, label))
            if kind == "fog":
                fog_out.append({"addr": addr, "profile": pid})
        spans.sort()
        for (a0, a1, la), (b0, b1, lb) in zip(spans, spans[1:]):
            if b0 <= a1:
                raise Err("%s (channels %d-%d) overlaps %s (channels %d-%d)" % (la, a0, a1, lb, b0, b1))
        return list(addrs), ids, fog_out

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
                "profiles": list(c["profiles"]), "fog": [dict(f) for f in c["fog"]],
                "fog_level": round(c["fog_level"], 3), "fog_every": c["fog_every"], "fog_for": c["fog_for"],
                "fog_cues": c["fog_cues"],
                "music": c["music"], "mic": self.audio.status, "mic_name": self.audio.device,
                "dmx": self.dmx.status(), "net": self.net_state,
                "pin": c["pin"] is not None, "country": c["country"],
            }

    def wait_state(self, rev, timeout):
        """Long-poll: returns the state once it differs from `rev`, or after the timeout."""
        with self.cond:
            self.cond.wait_for(lambda: self.rev != rev, timeout)
            return self.state()

    # ---- commands
    def handle(self, msg, sess=None):
        """sess is the client's Session; None means a trusted, in-process caller."""
        mid = msg.get("id") if isinstance(msg, dict) else None
        try:
            op = msg.get("op") if isinstance(msg, dict) else None
            fn = getattr(self, "op_" + op.replace(".", "_"), None) if isinstance(op, str) else None
            if not fn:
                raise Err("unknown command")
            if self.cfg["pin"] and sess is not None and not sess.authed and op not in OPEN_OPS:
                out = {"ok": False, "err": "locked", "locked": True}
                if mid is not None:
                    out["id"] = mid
                return out
            out = (fn(msg, sess) if op in SESSION_OPS else fn(msg)) or {}
            out["ok"] = True
        except (Err, UpdateError, netcfg.NetError) as e:
            out = {"ok": False, "err": str(e)}
        except Exception as e:
            print("command error:", repr(e), flush=True)
            out = {"ok": False, "err": "internal error: %s" % e}
        if mid is not None:
            out["id"] = mid
        return out

    # ---- PIN lock
    def _check_pin_reset(self):
        """Forgotten PIN: an empty file named dmxpi-reset-pin on the SD card's boot partition clears it."""
        for path in RESET_FILES:
            if os.path.exists(path):
                print("PIN reset requested by", path, flush=True)
                self.cfg["pin"] = None
                self._save_now()
                try:
                    os.remove(path)
                except OSError as e:
                    print("could not remove %s: %s" % (path, e), flush=True)

    def token_ok(self, token):
        return isinstance(token, str) and any(hmac.compare_digest(token, t) for t in list(self.tokens))

    def session_for(self, token):
        """Session for a stateless (HTTP) request carrying a token."""
        return Session(authed=self.cfg["pin"] is None or self.token_ok(token))

    def _challenge(self):
        now = time.monotonic()
        for n in [n for n, exp in self.nonces.items() if exp < now]:
            del self.nonces[n]
        while len(self.nonces) >= 64:
            self.nonces.popitem(last=False)
        nonce = secrets.token_hex(16)
        self.nonces[nonce] = now + 120
        return nonce

    def _grant(self, sess):
        token = secrets.token_hex(16)
        self.tokens.append(token)
        if sess is not None:
            sess.authed = True
        return token

    def op_auth(self, m, sess=None):
        """Prove knowledge of the PIN: proof = HMAC-SHA256(key, nonce), key = PBKDF2(PIN, salt)."""
        pin = self.cfg["pin"]
        if not pin:
            return {"token": ""}
        now = time.monotonic()
        if now < self.auth_locked_until:
            raise Err("too many wrong PINs; wait %d seconds" % (self.auth_locked_until - now + 1))
        nonce, proof = m.get("nonce"), m.get("proof")
        if not isinstance(nonce, str) or not isinstance(proof, str) or self.nonces.pop(nonce, 0) < now:
            raise Err("expired; try again")
        want = hmac.new(bytes.fromhex(pin["key"]), bytes.fromhex(nonce), "sha256").hexdigest()
        if not hmac.compare_digest(want, proof.lower()):
            self.auth_fails += 1
            if self.auth_fails >= 5:
                self.auth_locked_until = now + min(300, 15 * 2 ** (self.auth_fails - 5))
            raise Err("wrong PIN")
        self.auth_fails = 0
        return {"token": self._grant(sess)}

    def op_pin_set(self, m, sess=None):
        """Set or change the PIN. The client sends the derived key, never the PIN itself."""
        try:
            salt, key = bytes.fromhex(m.get("salt", "")), bytes.fromhex(m.get("key", ""))
        except (TypeError, ValueError):
            raise Err("bad PIN data")
        if len(salt) != 16 or len(key) != 32:
            raise Err("bad PIN data")
        with self.lock:
            self.cfg["pin"] = {"salt": salt.hex(), "key": key.hex(), "iters": KDF_ITERS}
            self.tokens.clear()   # everyone else has to enter the new PIN
        self.on_pin_change()
        token = self._grant(sess)
        self._bump(save=True)
        return {"token": token}

    def op_pin_clear(self, m):
        with self.lock:
            self.cfg["pin"] = None
            self.tokens.clear()
        self._bump(save=True)

    def on_pin_change(self):
        """Hook for transports that keep sessions (Bluetooth): others must authenticate again."""

    def op_hello(self, m, sess=None):
        pin = self.cfg["pin"]
        if pin and sess is not None and not sess.authed:
            return {"name": self.cfg["name"], "id": self.id, "version": __version__, "proto": PROTO,
                    "locked": True, "salt": pin["salt"], "iters": pin["iters"], "nonce": self._challenge()}
        return {
            "name": self.cfg["name"], "id": self.id, "version": __version__, "proto": PROTO,
            "locked": False, "iters": KDF_ITERS,
            "max_fixtures": MAX_FIXTURES, "max_fog": MAX_FOG, "format": profiles.FORMAT,
            "types": profiles.catalogue(self.cfg["library"]),
            "ssh": SSH_USER if os.path.exists("/home/%s/.ssh/authorized_keys" % SSH_USER) else None,
            "groups": [{"key": k, "name": n} for k, n in SC.GROUPS],
            "scenes": scenedata.listing(self.cfg["scene_lib"]), "scene_format": scenedata.FORMAT,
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
            for k in ("master", "strobe", "speed", "fog_level"):
                if k in m:
                    new[k] = _unit(m[k], k)
            if "fog_every" in m:
                new["fog_every"] = self._fog_num(m["fog_every"], FOG_EVERY, True)
            if "fog_for" in m:
                new["fog_for"] = self._fog_num(m["fog_for"], FOG_FOR, False)
            for k in ("shuffle", "music", "fog_cues"):
                if k in m:
                    if not isinstance(m[k], bool):
                        raise Err("bad " + k)
                    new[k] = m[k]
            if "scene" in m:
                if not scenedata.known(m["scene"], c["scene_lib"]):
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
        return {"px": self.engine.preview(), "fog": self.engine.fogging}

    def op_fog_burst(self, m):
        """Fog now, for a few seconds (0 stops a burst)."""
        if not self.cfg["fog"]:
            raise Err("no fog machine is set up")
        secs = m.get("seconds", self.cfg["fog_for"])
        if isinstance(secs, bool) or not isinstance(secs, (int, float)) or not 0 <= secs <= FOG_FOR[1]:
            raise Err("a burst is up to %d seconds" % FOG_FOR[1])
        self.engine.fog_burst(secs)

    def op_scene_put(self, m):
        """Store a scene description on this controller (from the app's library)."""
        try:
            d = scenedata.check(m.get("scene"))
        except ValueError as e:
            raise Err(str(e))
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            lib[d["id"]] = d
            if len(lib) > MAX_SCENES:
                raise Err("this controller already holds %d extra scenes" % MAX_SCENES)
            self.cfg["scene_lib"] = lib
            if self.cfg["scene"] == scenedata.PREFIX + d["id"]:
                self.engine.source = None      # it is playing: restart it with the new description
        self._bump(save=True)
        return {"scenes": scenedata.listing(lib)}

    def op_scene_remove(self, m):
        sid = m.get("id")
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            if not isinstance(sid, str) or lib.pop(sid, None) is None:
                raise Err("unknown scene")
            self.cfg["scene_lib"] = lib
            if self.cfg["scene"] == scenedata.PREFIX + sid:
                self.cfg["scene"] = SC.SCENES[0].key
        self._bump(save=True)
        return {"scenes": scenedata.listing(lib)}

    def op_type_put(self, m):
        """Store a fixture definition on this controller (from the app's library)."""
        try:
            prof = profiles.Profile(m.get("type"))
        except ValueError as e:
            raise Err(str(e))
        if prof.id in profiles.BUILTIN_BY_ID:
            raise Err("that fixture type is built in")
        with self.lock:
            lib = dict(self.cfg["library"])
            lib[prof.id] = prof.data
            if len(lib) > MAX_LIBRARY:
                raise Err("this controller already holds %d fixture types" % MAX_LIBRARY)
            # a changed definition must still fit where the fixtures using it are addressed
            self._check_rig(self.cfg["fixtures"], self.cfg["profiles"], self.cfg["fog"], lib)
            self.cfg["library"] = lib
        self._bump(save=True)
        return {"types": profiles.catalogue(lib)}

    def op_type_remove(self, m):
        pid = m.get("id")
        with self.lock:
            if pid in self.cfg["profiles"] or any(f["profile"] == pid for f in self.cfg["fog"]):
                raise Err("that fixture type is in use")
            lib = dict(self.cfg["library"])
            if lib.pop(pid, None) is None:
                raise Err("unknown fixture type")
            self.cfg["library"] = lib
        self._bump(save=True)
        return {"types": profiles.catalogue(lib)}

    def op_identify(self, m):
        i = m.get("index")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(self.cfg["fixtures"]):
            raise Err("bad fixture")
        self.engine.flash(i)

    def op_fixtures_set(self, m):
        with self.lock:
            c = self.cfg
            addrs, ids, fog = self._check_rig(m.get("addrs"), m.get("types", c["profiles"]), m.get("fog", c["fog"]), c["library"])
            c["fixtures"], c["profiles"], c["fog"] = addrs, ids, fog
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

    def op_wifi_country(self, m):
        cc = m.get("country")
        if not isinstance(cc, str) or not re.match(r"^[A-Z]{2}$", cc):
            raise Err("country is a two-letter code, like CA")
        self.net.set_country(cc)
        with self.lock:
            self.cfg["country"] = cc
        self._bump(save=True)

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
