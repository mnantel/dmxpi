"""Runs scenes whose Python came from the user (or an AI tool), in a process of their own.

The controller runs as root and the lights must never stop, so this code is kept apart: the
child gives up root, has no network, cannot write files or start programs, and has a limit on
memory. If a scene hangs, crashes or takes too long, the child is ended and started again, and
the lights hold what they last showed.

The engine never waits for it. Each turn it takes the newest frame that has arrived and asks for
the next, so a scene run here is one frame (a thirtieth of a second) behind a built-in one.
"""
import json
import os
import queue
import random
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import stage

HANG = 2.5              # seconds for one frame before a scene is given up on
START = 8.0             # ...and for the first, which includes starting Python on a slow card
MEMORY = 320 << 20
NOBODY = 65534


# ---------------------------------------------------------------- the controller's side
class Broken(ValueError):
    """What went wrong in a scene, with "line" where it is known."""

    def __init__(self, text, line=None, file=None):
        super().__init__(text)
        self.line, self.file = line, file


class Host:
    """One child process, started when first needed."""

    def __init__(self):
        self.lock = threading.RLock()
        self.proc = None
        self.calls = {}             # request number -> what to do with the reply
        self.number = 0
        self.born = 0               # counts the children: a scene made in an earlier one must be made again
        self.starts = []

    def _start(self):
        if self.proc and self.proc.poll() is None:
            return
        now = time.monotonic()
        self.starts = [t for t in self.starts if now - t < 60] + [now]
        if len(self.starts) > 6:
            raise Broken("the scene keeps failing, so it is being left alone for a minute")
        code = "import sys; sys.path.insert(0, %r); from dmxpi import codehost; codehost.child()" % str(Path(__file__).resolve().parent.parent)
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, cwd="/", close_fds=True)
        self.born += 1
        self.calls, self.out = {}, queue.Queue()
        threading.Thread(target=self._write, args=(self.proc, self.out), name="scenes-out", daemon=True).start()
        threading.Thread(target=self._read, args=(self.proc, self.calls), name="scenes", daemon=True).start()

    def _write(self, proc, out):
        """A scene that hangs stops reading, and whoever writes to it then waits: this thread, not the lights."""
        while proc.poll() is None:
            try:
                proc.stdin.write(out.get(timeout=5))
                proc.stdin.flush()
            except queue.Empty:
                pass
            except (OSError, ValueError):
                break
        for f in (proc.stdin,):
            try:
                f.close()
            except OSError:
                pass

    def _read(self, proc, calls):
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            fn = calls.pop(m.get("r"), None)
            if fn:
                fn(m)
        proc.wait()
        proc.stdout.close()
        for fn in list(calls.values()):
            fn({"err": "the scene's process ended: it may have used too much memory"})
        calls.clear()

    def ask(self, m, fn):
        with self.lock:
            self._start()
            self.number += 1
            self.calls[self.number] = fn
            self.out.put(json.dumps(dict(m, r=self.number), separators=(",", ":")).encode() + b"\n")

    def call(self, m, timeout):
        """Ask and wait: for checking a scene, never from the engine."""
        done, box = threading.Event(), {}
        self.ask(m, lambda got: (box.update(got), done.set()))
        if not done.wait(timeout):
            self.kill()
            raise Broken("it took too long: is there a loop that never ends?")
        if "err" in box:
            raise Broken(box["err"], box.get("line"), box.get("file"))
        return box

    def kill(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
            self.proc = None

    def scene(self, key, entry, n, rng, lights=None):
        return Remote(self, key, entry, n, rng, lights)


class Remote:
    """Stands in for a Scene whose code runs in the child."""
    sync = sound = notes = None
    knobs, now, asked = (.5, .5), {}, None

    def __init__(self, host, key, entry, n, rng, lights):
        self.host, self.key, self.files, self.n = host, key, entry["files"], n
        self.lights, self.seed = lights, rng.randrange(1 << 30)
        self.meta = entry["meta"]
        self.fog = tuple(entry["meta"]["fog"]) if entry["meta"].get("fog") else None
        self.last = [((0.0,) * 6, None)] * n
        self.error = None           # what went wrong, once something has: {"err", "line", "file"}
        self.since = None           # when the frame being waited for was asked for
        self.made = None            # the child it was made in
        self.sent = None            # the lights as last sent
        self.told = None            # ...and what it was last told of the world
        self.asked_fog = None
        self.fresh = True
        self.prints = []
        self.tries = 0

    def _got(self, m, born):
        if born != self.made:
            return
        self.since = None
        if "err" in m:
            self.error = {"err": m["err"], "line": m.get("line"), "file": m.get("file")}
        elif "f" in m:
            self.last = [tuple(x) for x in m["f"]]
            self.asked_fog = m.get("g")
            self.fresh = False
        if m.get("p"):
            self.prints = (self.prints + m["p"])[-40:]

    def frame(self, t, act):
        now = time.monotonic()
        self.asked, self.asked_fog = self.asked_fog, None      # fog, for the engine
        if self.error:
            return self.last
        try:
            if self.since is not None:
                if now - self.since > (START if self.fresh else HANG):
                    self.since = None
                    self.error = {"err": "it took too long to work out a frame, so it was stopped", "line": None, "file": None}
                    self.host.kill()
                elif self.host.proc is None or self.host.proc.poll() is not None:     # ended by another scene's doing: start again there
                    self.since = self.made = None
                return self.last
            if self.made != self.host.born or self.host.proc is None or self.host.proc.poll() is not None:
                self.tries += 1
                if self.tries > 4:
                    raise Broken("the scene keeps ending")
                with self.host.lock:
                    self.host._start()
                    self.made = self.host.born
                self.sent = self.told = None
                self.host.ask({"op": "make", "h": id(self), "key": self.key, "files": self.files, "n": self.n, "seed": self.seed,
                               "lights": stage.pack(self.lights)}, lambda m, b=self.made: self._got(m, b) if "err" in m else None)
                self.sent = self.lights
            m = {"op": "frame", "h": id(self), "t": t, "a": act, "k": list(self.knobs), "b": self.sync, "s": self.sound, "o": self.notes}
            if self.lights is not self.sent:
                m["lights"], self.sent = stage.pack(self.lights), self.lights
            if self.now != self.told:
                m["w"] = self.told = self.now
            self.since = now
            self.host.ask(m, lambda m, b=self.made: self._got(m, b))
        except (Broken, OSError) as e:
            self.error = {"err": str(e), "line": None, "file": None}
        return self.last

    def __del__(self):
        try:
            if self.made == self.host.born and self.host.proc and self.host.proc.poll() is None:
                self.host.ask({"op": "drop", "h": id(self)}, lambda m: None)
        except Exception:
            pass


def check(host, key, files, timeout=20):
    """Try a scene out: how it is listed, how it looks, and how long a frame takes. Raises Broken."""
    from . import scenecode
    try:
        files = scenecode.check_files(files)
    except ValueError as e:
        raise Broken(str(e))
    got = host.call({"op": "check", "key": key, "files": files}, timeout)
    return {"meta": got["meta"], "look": got["look"], "ms": got["ms"], "aims": got["aims"], "prints": got.get("p", []), "files": files}


# ---------------------------------------------------------------- the child
def _lock_down():
    try:
        os.nice(6)                  # the lights themselves come first
    except OSError:
        pass
    if not sys.platform.startswith("linux"):
        return
    import resource
    root = os.geteuid() == 0
    if root and hasattr(os, "unshare"):
        for flag in ("CLONE_NEWNET", "CLONE_NEWIPC"):       # a network of its own, with nothing on it
            try:
                os.unshare(getattr(os, flag))
            except (OSError, AttributeError) as e:
                print("no", flag, e, file=sys.stderr)
    if root:
        os.setgroups([])
        os.setgid(NOBODY)
        os.setuid(NOBODY)
    try:                            # nothing it starts could ever gain rights again
        import ctypes
        ctypes.CDLL(None).prctl(38, 1, 0, 0, 0)
    except (OSError, AttributeError):
        pass
    for what, limit in ((resource.RLIMIT_AS, MEMORY), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NOFILE, 24), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, 0)):
        try:
            resource.setrlimit(what, (limit, limit))
        except (OSError, ValueError):
            pass


def _where(e):
    """(the line, the file) in the scene's own code that an error came from."""
    if isinstance(e, SyntaxError):
        return e.lineno, e.filename
    for f in reversed(traceback.extract_tb(e.__traceback__)):
        if "/" not in f.filename and "\\" not in f.filename and not f.filename.startswith("<"):
            return f.lineno, f.filename
    return None, None


def child():
    from . import scenecode, scenedata, scenes            # all of it before the rights to read much are gone
    import collections, functools, itertools, statistics, string, textwrap  # noqa: E401,F401  (what a scene is likely to want)
    wire = os.fdopen(os.dup(1), "wb", buffering=0)
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 1)
    inp = os.fdopen(os.dup(0), "rb")
    os.dup2(null, 0)
    said = []

    class Say:                      # print() in a scene shows in the editor
        def write(self, text):
            if len(said) < 40:
                said.extend(x[:200] for x in str(text).splitlines() if x.strip())

        def flush(self):
            pass
    sys.stdout = sys.stderr = Say()
    _lock_down()
    classes, live = {}, {}

    def class_for(m):
        sig = (m["key"], json.dumps(m["files"], sort_keys=True))
        if sig not in classes:
            if len(classes) > 20:
                classes.clear()
            cls = scenecode.load("u_" + m["key"], m["files"])
            cls.key = m["key"].split(".")[-1].strip("=")
            classes[sig] = cls
        return classes[sig]

    def rows(scene, t, act):
        out = []
        for x in scenes.tidy(scene.frame(t, act), scene.n):
            out.append([[round(v, 4) for v in x[0]]] + list(x[1:]))
        return out

    def answer(m):
        op = m["op"]
        if op == "make":
            cls = class_for(m)
            live[m["h"]] = cls(m["n"], random.Random(m["seed"]), stage.unpack(m["lights"]))
            return {}
        if op == "frame":
            s = live[m["h"]]
            if "lights" in m:
                s.lights = stage.unpack(m["lights"]) or s.lights
            s.sync, s.sound, s.knobs, s.notes = m["b"], m["s"], m["k"], m["o"]
            if "w" in m:
                s.now = scenes.Now(m["w"])
            out = {"f": rows(s, m["t"], m["a"])}
            if s.asked:
                out["g"], s.asked = s.asked, None
            return out
        if op == "drop":
            live.pop(m["h"], None)
            return {}
        if op == "check":
            cls = class_for(m)
            meta = scenecode.about(cls)
            worst, aims = 0.0, False
            for n in (1, 5, 12):            # any number of lights, with music and without
                s = cls(n, random.Random(3))
                t0, count = time.perf_counter(), 0
                for k in range(120):
                    if k == 60:
                        s.sync, s.notes = 0.0, [(60, 100, .1, 1)]
                        s.now = scenes.Now({"bpm": 120, "lively": True, "cc": {"1": .5}, "palette": [list(scenes.RED), list(scenes.WHITE)], "fog": True, "sunrise": 6.5, "sunset": 20.0})
                    if k >= 60:                 # a kick every half second, so that code waiting for one is tried out as well
                        s.sound = [.5, 1.0 if k % 15 < 3 else .1, .4, .8 if k % 7 < 2 else .2]
                    if s.sync is not None:
                        s.sync = (k - 60) / 15
                    got = rows(s, k / 30, (k % 11) / 10)
                    aims = aims or any(len(x) > 2 and scenes.AIMS & set(x[2]) for x in got)
                    count += 1
                    if time.perf_counter() - t0 > 3:
                        break
                worst = max(worst, 1000 * (time.perf_counter() - t0) / count)
            return {"meta": meta, "look": scenedata.look_of(cls(scenedata.LOOK_LIGHTS, random.Random(7))), "ms": round(worst, 2), "aims": aims}
        raise ValueError("unknown request")

    for line in inp:
        m = json.loads(line)
        try:
            out = answer(m)
        except BaseException as e:          # SystemExit and the like included: whatever a scene does, this loop goes on
            n, f = _where(e)
            text = e.msg if isinstance(e, SyntaxError) else str(e)
            out = {"err": "%s: %s" % (type(e).__name__, text) if not isinstance(e, ValueError) or n else text, "line": n, "file": f}
        if said:
            out["p"] = said[:]
            del said[:]
        out["r"] = m["r"]
        wire.write(json.dumps(out, separators=(",", ":")).encode() + b"\n")
