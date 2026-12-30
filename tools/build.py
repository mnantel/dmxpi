#!/usr/bin/env python3
"""Build the signed controller bundle and refresh the copies the iOS app ships.

  dist/dmxpi-<version>.tgz / .json        the bundle and its signature
  ios/DMXPi/Resources/controller.tgz/.json  what the app pushes to an out-of-date Pi
  ios/DMXPi/Resources/index.html            the UI the app shows (same page the Pi serves)
  ios/DMXPi/Resources/library.json          the fixture library the app starts with
  ios/DMXPi/Resources/demo.json             a recorded controller for the app's demo mode
  site/dmxpi/fixtures-v2.json               the fixture library the app downloads
  site/dmxpi/fixtures-v1.json               the same without moving heads and the like, for apps up to 1.5

The signing key lives in keys/update.key and is created on first run. Its public half
(keys/update.pub) is installed on each Pi by pi/install.sh. Keep keys/ backed up: a Pi
only accepts updates signed with the key it was installed with.

Runs on the stock macOS python3; also invoked by the Xcode build.

  tools/build.py --committed    for a checkout without the signing key (GitHub's builds, or
      anyone else's): signs nothing and changes nothing in the source tree. It checks that the
      signed bundle committed under ios/DMXPi/Resources was built from this source and carries a
      good signature for keys/update.pub, then copies it to dist/.
"""
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pi"))
from dmxpi import ed25519, profiles, scenedata  # noqa: E402
from dmxpi.updater import MAGIC  # noqa: E402


def load_key():
    keys = ROOT / "keys"
    key = keys / "update.key"
    if not key.exists():
        keys.mkdir(exist_ok=True)
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(os.urandom(32).hex() + "\n")
        print("created signing key", key)
    secret = bytes.fromhex(key.read_text().strip())
    pub = ed25519.public_key(secret).hex()
    pubfile = keys / "update.pub"
    if not pubfile.exists() or pubfile.read_text().strip() != pub:
        pubfile.write_text(pub + "\n")
    return secret


def make_tar(version):
    """The bundle before compression: the same sources always give the same bytes."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tf:
        def add(name, data):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
            tf.addfile(ti, io.BytesIO(data))
        add("VERSION", (version + "\n").encode())
        pkg = ROOT / "pi" / "dmxpi"
        for path in sorted(pkg.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store":
                add("dmxpi/" + path.relative_to(pkg).as_posix(), path.read_bytes())
    return raw.getvalue()


def make_bundle(version):
    """A reproducible .tgz: same sources -> same bytes -> same signature."""
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0, filename="") as gz:
        gz.write(make_tar(version))
    return out.getvalue()


def use_committed(version):
    """No signing key here: use the bundle the key's owner built and committed, after checking it."""
    res = ROOT / "ios" / "DMXPi" / "Resources"
    blob = (res / "controller.tgz").read_bytes()
    meta = json.loads((res / "controller.json").read_text())
    pub = (ROOT / "keys" / "update.pub").read_text().strip()
    sha = hashlib.sha256(blob).digest()
    problem = None
    if meta.get("version") != version:
        problem = "it is version %s but the source is %s" % (meta.get("version"), version)
    elif gzip.decompress(blob) != make_tar(version):      # compare unpacked: zlib versions pack differently
        problem = "it was not built from this source"
    elif not ed25519.verify(bytes.fromhex(pub), MAGIC + sha, bytes.fromhex(meta["sig"])):
        problem = "its signature does not match keys/update.pub"
    if problem:
        sys.exit("The committed controller bundle is out of date: %s.\n"
                 "Whoever holds keys/update.key needs to run tools/build.py and commit the result." % problem)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    for old in list(dist.glob("dmxpi-*.tgz")) + list(dist.glob("dmxpi-*.json")):
        old.unlink()
    (dist / ("dmxpi-%s.tgz" % version)).write_bytes(blob)
    meta.pop("pub", None)
    (dist / ("dmxpi-%s.json" % version)).write_text(json.dumps(meta, indent=1) + "\n")
    print("dmxpi %s  %d bytes  sha256 %s  (committed bundle, signature good)" % (version, len(blob), sha.hex()[:16]))


LIBRARY_MAGIC = b"dmxpi-library\0"
SCENES_MAGIC = b"dmxpi-scenes\0"


def signed(secret, magic, field, items, fmt, stamp):
    """{"sig": hex, "body": json text} for a list of items, with a serial that goes up when they change."""
    digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
    last = json.loads(stamp.read_text()) if stamp.exists() else {"serial": 0, "sha256": ""}
    if last["sha256"] != digest:
        last = {"serial": last["serial"] + 1, "sha256": digest}
        stamp.write_text(json.dumps(last) + "\n")
    body = json.dumps({"format": fmt, "serial": last["serial"], field: items}, sort_keys=True, separators=(",", ":"))
    sig = ed25519.sign(secret, magic + hashlib.sha256(body.encode()).digest()).hex()
    return (json.dumps({"sig": sig, "body": body}) + "\n").encode(), last["serial"], len(items)


def collect(folder, check):
    """Every definition under library/<folder>, checked, sorted by id. A bad file stops the build."""
    found = {}
    for path in sorted((ROOT / "library" / folder).rglob("*.json")):
        try:
            item = check(json.loads(path.read_text()))
        except ValueError as e:
            sys.exit("%s: %s" % (path.relative_to(ROOT), e))
        if item["id"] in found:
            sys.exit("%s: id %s is used twice" % (path.relative_to(ROOT), item["id"]))
        found[item["id"]] = item
    return [found[k] for k in sorted(found)]


def make_library(secret, fmt=profiles.FORMAT):
    """The signed fixture library: in an older format, only what software from that time can use."""
    items = [d for d in collect("fixtures", lambda d: profiles.Profile(d).data) if profiles.Profile(d).format <= fmt]
    return signed(secret, LIBRARY_MAGIC, "fixtures", items, fmt, ROOT / "library" / ("serial.json" if fmt == 1 else "serial-v%d.json" % fmt))


def make_scenes(secret):
    """The signed scene library."""
    return signed(secret, SCENES_MAGIC, "scenes", collect("scenes", scenedata.check),
                  scenedata.FORMAT, ROOT / "library" / "serial-scenes.json")


def make_demo(version, scene_library):
    """What the app's demo mode plays back: a controller's greeting, and a few seconds of every
    scene recorded as on-screen colours. Lets people (and app reviewers) try the app with no Pi."""
    import random
    import tempfile
    from dmxpi import engine, scenes as SC
    from dmxpi.controller import Controller
    with tempfile.TemporaryDirectory() as tmp:
        hello = Controller(tmp, dev=True).handle({"op": "hello"})
    hello.update(name="Demo rig", id="demo", version=version, ssh=None)
    hello["state"]["shows_rev"] = 1         # a random number on a real controller: fixed here, so the file only changes when something did
    hello.pop("ok", None)
    hello["state"].update(rev=1, name="Demo rig", version=version, dmx="ok", mic="ok", mic_name="Demo microphone",
                          fog=[{"addr": 100, "profile": profiles.DEFAULT_FOG}],
                          net={"wifi": {"ssid": "Demo Wi-Fi", "signal": 82}, "ips": [], "host": "dmxpi"})
    lights, fps, seconds = 4, 4, 12
    frames = {}
    for key in [s.key for s in SC.SCENES] + [scenedata.PREFIX + d["id"] for d in scene_library]:
        lib = {d["id"]: d for d in scene_library}
        scene = scenedata.make(key, lights, random.Random(7), lib)
        out = bytearray()
        for k in range(seconds * 30):                    # run at the real frame rate, keep every few frames
            frame = scene.frame(k / 30, .5)
            if k % (30 // fps) == 0:
                for item in frame:
                    out += bytes(round(255 * min(max(v, 0.0), 1.0)) for v in engine.display_rgb(item[0]))
        frames[key] = out.hex()
    return (json.dumps({"hello": hello, "fps": fps, "lights": lights, "frames": frames}, sort_keys=True, separators=(",", ":")) + "\n").encode()


def write_if_changed(path, data):
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def main():
    version = re.search(r'"([^"]+)"', (ROOT / "pi" / "dmxpi" / "version.py").read_text()).group(1)
    if sys.argv[1:] == ["--committed"]:
        return use_committed(version)
    secret = load_key()
    library, serial, count = make_library(secret)
    write_if_changed(ROOT / "site" / "dmxpi" / "fixtures-v1.json", make_library(secret, 1)[0])
    scenes, scene_serial, scene_count = make_scenes(secret)
    web = ROOT / "pi" / "dmxpi" / "web"          # the Pi serves the libraries to browsers, so they go in the bundle
    write_if_changed(web / "library.json", library)
    write_if_changed(web / "scenes.json", scenes)
    blob = make_bundle(version)
    sha = hashlib.sha256(blob).digest()
    meta = {"version": version, "size": len(blob), "sha256": sha.hex(),
            "sig": ed25519.sign(secret, MAGIC + sha).hex()}
    meta_bytes = (json.dumps(meta, indent=1) + "\n").encode()
    # the app also needs the public key, to check a downloaded fixture library
    app_meta = (json.dumps(dict(meta, pub=ed25519.public_key(secret).hex()), indent=1) + "\n").encode()

    dist = ROOT / "dist"
    if dist.exists():
        for old in list(dist.glob("dmxpi-*.tgz")) + list(dist.glob("dmxpi-*.json")):
            old.unlink()
    write_if_changed(dist / ("dmxpi-%s.tgz" % version), blob)
    write_if_changed(dist / ("dmxpi-%s.json" % version), meta_bytes)
    res = ROOT / "ios" / "DMXPi" / "Resources"
    write_if_changed(res / "controller.tgz", blob)
    write_if_changed(res / "controller.json", app_meta)
    write_if_changed(res / "library.json", library)
    write_if_changed(res / "scenes.json", scenes)
    write_if_changed(res / "demo.json", make_demo(version, collect("scenes", scenedata.check)))
    write_if_changed(ROOT / "site" / "dmxpi" / ("scenes-v%d.json" % scenedata.FORMAT), scenes)
    write_if_changed(ROOT / "site" / "dmxpi" / ("fixtures-v%d.json" % profiles.FORMAT), library)
    write_if_changed(res / "index.html", (ROOT / "pi" / "dmxpi" / "web" / "index.html").read_bytes())
    print("dmxpi %s  %d bytes  sha256 %s" % (version, len(blob), sha.hex()[:16]))
    print("fixture library %d: %d fixtures" % (serial, count))
    print("scene library %d: %d scenes" % (scene_serial, scene_count))
    return meta


if __name__ == "__main__":
    main()
