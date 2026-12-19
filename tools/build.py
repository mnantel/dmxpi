#!/usr/bin/env python3
"""Build the signed controller bundle and refresh the copies the iOS app ships.

  dist/dmxpi-<version>.tgz / .json        the bundle and its signature
  ios/DMXPi/Resources/controller.tgz/.json  what the app pushes to an out-of-date Pi
  ios/DMXPi/Resources/index.html            the UI the app shows (same page the Pi serves)
  ios/DMXPi/Resources/library.json          the fixture library the app starts with
  site/dmxpi/fixtures-v1.json               the fixture library the app downloads

The signing key lives in keys/update.key and is created on first run. Its public half
(keys/update.pub) is installed on each Pi by pi/install.sh. Keep keys/ backed up: a Pi
only accepts updates signed with the key it was installed with.

Runs on the stock macOS python3; also invoked by the Xcode build.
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
from dmxpi import ed25519, profiles  # noqa: E402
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


def make_bundle(version):
    """A reproducible .tgz: same sources -> same bytes -> same signature."""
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
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0, filename="") as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


LIBRARY_MAGIC = b"dmxpi-library\0"


def make_library(secret):
    """The signed fixture library: {"sig": hex, "body": json text}. Every definition is checked."""
    fixtures = {}
    for path in sorted((ROOT / "library" / "fixtures").rglob("*.json")):
        try:
            prof = profiles.Profile(json.loads(path.read_text()))
        except ValueError as e:
            sys.exit("%s: %s" % (path.relative_to(ROOT), e))
        if prof.id in fixtures:
            sys.exit("%s: id %s is used twice" % (path.relative_to(ROOT), prof.id))
        fixtures[prof.id] = prof.data
    listing = [fixtures[k] for k in sorted(fixtures)]
    # the serial goes up whenever the content changes, so apps can tell newer from older
    stamp = ROOT / "library" / "serial.json"
    digest = hashlib.sha256(json.dumps(listing, sort_keys=True).encode()).hexdigest()
    last = json.loads(stamp.read_text()) if stamp.exists() else {"serial": 0, "sha256": ""}
    if last["sha256"] != digest:
        last = {"serial": last["serial"] + 1, "sha256": digest}
        stamp.write_text(json.dumps(last) + "\n")
    body = json.dumps({"format": profiles.FORMAT, "serial": last["serial"], "fixtures": listing}, sort_keys=True, separators=(",", ":"))
    sig = ed25519.sign(secret, LIBRARY_MAGIC + hashlib.sha256(body.encode()).digest()).hex()
    return (json.dumps({"sig": sig, "body": body}) + "\n").encode(), last["serial"], len(listing)


def write_if_changed(path, data):
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def main():
    version = re.search(r'"([^"]+)"', (ROOT / "pi" / "dmxpi" / "version.py").read_text()).group(1)
    secret = load_key()
    blob = make_bundle(version)
    sha = hashlib.sha256(blob).digest()
    meta = {"version": version, "size": len(blob), "sha256": sha.hex(),
            "sig": ed25519.sign(secret, MAGIC + sha).hex()}
    meta_bytes = (json.dumps(meta, indent=1) + "\n").encode()
    # the app also needs the public key, to check a downloaded fixture library
    app_meta = (json.dumps(dict(meta, pub=ed25519.public_key(secret).hex()), indent=1) + "\n").encode()
    library, serial, count = make_library(secret)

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
    write_if_changed(ROOT / "site" / "dmxpi" / ("fixtures-v%d.json" % profiles.FORMAT), library)
    write_if_changed(res / "index.html", (ROOT / "pi" / "dmxpi" / "web" / "index.html").read_bytes())
    print("dmxpi %s  %d bytes  sha256 %s" % (version, len(blob), sha.hex()[:16]))
    print("fixture library %d: %d fixtures" % (serial, count))
    return meta


if __name__ == "__main__":
    main()
