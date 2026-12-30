"""Scenes as Python: every scene is a small codebase of its own, one or more files with the
scene's class in scene.py. The built-in ones are the folders in builtin/. The user's own, and
their versions of built-in ones, live in the controller's data folder.

Built-in scenes came with the signed software and run inside it. Code written by anyone else
never does: it is run by codehost.py, in a process of its own with no rights to speak of.
"""
import importlib.util
import re
import sys
import types
from pathlib import Path

from . import scenes as SC

FOLDER = Path(__file__).parent / "builtin"
MAIN = "scene.py"
MAX_FILES = 8
MAX_BYTES = 48000          # a scene's files together: with room to spare in one Bluetooth message
ORDER = ("warmglow fade ocean sunset aurora rainbow disco pulse cchase pstrobe embers candles uv uvfull fog ghosts deadair brew "
         "heartbeat lightning chase drip possessed strobe thunder blitz bouts keys notehit noterun organ vu basshit beatwheel "
         "shimmer heat sunburst neon icefire runner canopy offbeat ripple scatter riot switchback pinball buildup wildfire "
         "limelight searchlight ballyhoo fan crossfire skywave ringmaster huddle").split()


def check_files(files):
    """{file name: text}, checked. Raises ValueError."""
    if not isinstance(files, dict) or not isinstance(files.get(MAIN), str):
        raise ValueError("a scene is {file name: text} with a %s" % MAIN)
    if len(files) > MAX_FILES:
        raise ValueError("a scene is up to %d files" % MAX_FILES)
    for name, text in files.items():
        if not isinstance(name, str) or not re.match(r"^[a-z_][a-z0-9_]{0,30}\.(py|txt|json|md)$", name) or name == "__init__.py":
            raise ValueError("a file's name is like helpers.py: small letters, ending in .py, .txt, .json or .md")
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("%s is not text" % name)
    if sum(len(t.encode()) for t in files.values()) > MAX_BYTES:
        raise ValueError("a scene's files are up to %d KB together" % (MAX_BYTES // 1000))
    return dict(files)


def load(name, files):
    """Run a scene's files and give its Scene class. Its other files are modules beside it
    (`from . import helpers`); FILES holds the text of every one."""
    if "dmxkit" not in sys.modules:
        from . import kit
        sys.modules["dmxkit"] = kit
    pack = "dmxscene_" + re.sub(r"\W", "_", name)
    for old in [m for m in sys.modules if m == pack or m.startswith(pack + ".")]:
        del sys.modules[old]
    package = types.ModuleType(pack)
    package.__path__ = []
    sys.modules[pack] = package
    finder = _Finder(pack, files)
    sys.meta_path.insert(0, finder)
    try:
        module = __import__(pack + ".scene", fromlist=["x"])
    finally:
        sys.meta_path.remove(finder)
    found = [v for v in vars(module).values() if isinstance(v, type) and issubclass(v, SC.Scene) and v.__module__ == module.__name__
             and v.frame is not SC.Scene.frame]
    found = [c for c in found if not any(c in d.__mro__[1:] for d in found)]      # a base class of another one is not the scene
    if len(found) != 1:
        raise ValueError("%s needs one class made from Scene or Layers, with a frame(); this has %s" % (MAIN, len(found) or "none"))
    return found[0]


class _Finder:
    def __init__(self, pack, files):
        self.pack, self.files = pack, files

    def find_spec(self, name, path=None, target=None):
        if name.startswith(self.pack + ".") and name[len(self.pack) + 1:] + ".py" in self.files:
            return importlib.util.spec_from_loader(name, self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        short = module.__name__[len(self.pack) + 1:] + ".py"
        module.__dict__["FILES"] = self.files
        module.__dict__["__package__"] = self.pack
        exec(compile(self.files[short], short, "exec"), module.__dict__)


def about(cls, key=""):
    """How a scene is listed. Raises ValueError when what it says of itself makes no sense."""
    name, group, desc = cls.name, cls.group, cls.desc
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30 or not name.isprintable():
        raise ValueError("a scene needs a name of up to 30 characters")
    if group not in dict(SC.GROUPS):
        raise ValueError("group is one of " + ", ".join(k for k, _ in SC.GROUPS))
    if not isinstance(desc, str):
        raise ValueError("desc is a few words of text")
    out = {"key": key, "name": name.strip(), "group": group, "desc": desc.strip()[:120], "shuffle": bool(cls.shuffle)}
    from . import scenedata
    if issubclass(cls, scenedata.Layers) and cls.frame is scenedata.DataScene.frame:
        out.update(scenedata.about(cls.definition()), data=True)
    else:
        names = {n for c in cls.__mro__ if c.__module__ == cls.__module__ for f in vars(c).values() if hasattr(f, "__code__") for n in f.__code__.co_names}
        if issubclass(cls, SC.NoteScene) or "notes" in names:
            out["midi"] = True          # dark unless notes are being played
        if "beats" in names:
            out["beat"] = True          # steps on the beat while music is followed
        elif names & {"sound", "hear", "hit"}:
            out["mic"] = True
        knobs = cls.sliders
        if knobs:
            if not isinstance(knobs, dict) or set(knobs) - {"a", "b"} or any(not isinstance(v, str) or not 1 <= len(v.strip()) <= 14 for v in knobs.values()):
                raise ValueError('sliders is {"a": a name, "b": a name}, each up to 14 characters')
            out["knobs"] = {k: knobs[k].strip() for k in sorted(knobs)}
    if group == "moving" or getattr(cls, "moves", False):
        out["moves"] = True             # made for moving heads
    if cls.heads is not None:
        from . import parts
        out["heads"] = parts.check(cls.heads) if cls.heads else False
    if cls.fog is not None:
        if not isinstance(cls.fog, (tuple, list)) or len(cls.fog) != 2 or not 20 <= cls.fog[0] <= 3600 or not 1 <= cls.fog[1] <= min(20, cls.fog[0] / 2):
            raise ValueError("fog is (every, seconds): every 20 to 3600 seconds, for 1 to 20")
        out["fog"] = [float(x) for x in cls.fog]
    return out


def builtin_files(key):
    """The files of a built-in scene, or None."""
    if key not in SC.SCENE_BY_KEY:
        return None
    return {p.name: p.read_text() for p in sorted((FOLDER / key).iterdir()) if p.is_file() and p.suffix in (".py", ".txt", ".json", ".md")}


def load_builtin():
    if SC.SCENES:
        return
    there = sorted(p.name for p in FOLDER.iterdir() if (p / MAIN).is_file())
    for key in [k for k in ORDER if k in there] + [k for k in there if k not in ORDER]:
        cls = load("b_" + key, {p.name: p.read_text() for p in (FOLDER / key).iterdir() if p.is_file() and p.suffix in (".py", ".txt", ".json", ".md")})
        cls.key = key
        cls.about = about(cls, key)
        SC.SCENES.append(cls)
        SC.SCENE_BY_KEY[key] = cls


# ---- the user's own, as folders on the card
def read_store(folder):
    """{library id: {"files", "meta"}} from the controller's data folder. What cannot be read is left out."""
    import json
    out = {}
    if not folder.is_dir():
        return out
    for d in sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            sid = d.name.replace("over_", "=", 1) if d.name.startswith("over_") else d.name
            files = check_files({p.name: p.read_text() for p in d.iterdir() if p.is_file() and p.name != ".meta"})
            out[sid] = {"files": files, "meta": json.loads((d / ".meta").read_text())}
        except (OSError, ValueError) as e:
            print("scene %s could not be read: %s" % (d.name, e), flush=True)
    return out


def write_store(folder, sid, entry):
    """Save one scene's folder (entry None: remove it). The new one is complete before the old one goes."""
    import json
    import shutil
    name = sid.replace("=", "over_", 1)
    folder.mkdir(parents=True, exist_ok=True)
    there, fresh = folder / name, folder / (".new-" + name)
    shutil.rmtree(fresh, ignore_errors=True)
    if entry is not None:
        fresh.mkdir()
        for f, text in entry["files"].items():
            (fresh / f).write_text(text)
        (fresh / ".meta").write_text(json.dumps(entry["meta"]))
    if there.exists():
        shutil.rmtree(there)
    if entry is not None:
        fresh.rename(there)
