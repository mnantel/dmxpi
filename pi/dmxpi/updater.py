"""Installs signed controller bundles.

Layout under the base directory (/opt/dmxpi):
  releases/<version>-<sha8>/dmxpi/...   unpacked bundles
  current  -> releases/...              what launch.sh runs
  previous -> releases/...              what launch.sh falls back to
  update.pub                            Ed25519 public key (hex) bundles must be signed with
  data/pending                          exists until a freshly installed release proves healthy

A bundle is a .tgz holding VERSION and the dmxpi/ package. The signature covers
MAGIC + sha256(bundle).
"""
import hashlib
import os
import re
import shutil
import tarfile
import threading
from pathlib import Path

from . import ed25519

MAGIC = b"dmxpi-update\0"
MAX_BUNDLE = 8 * 1024 * 1024
MAX_UNPACKED = 32 * 1024 * 1024
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]{0,31}$")


class UpdateError(Exception):
    pass


def _hex(value, nbytes, what):
    try:
        b = bytes.fromhex(str(value))
    except ValueError:
        b = b""
    if len(b) != nbytes:
        raise UpdateError("bad " + what)
    return b


class Updater:
    def __init__(self, base):
        self.base = Path(base)
        self.lock = threading.Lock()
        self.session = None  # {"f", "path", "size", "sha", "sig", "got"}

    # ---- chunked upload (Bluetooth)
    def begin(self, size, sha256, sig):
        if not isinstance(size, int) or not 0 < size <= MAX_BUNDLE:
            raise UpdateError("bad bundle size")
        sha, sg = _hex(sha256, 32, "checksum"), _hex(sig, 64, "signature")
        with self.lock:
            self._close()
            (self.base / "data").mkdir(parents=True, exist_ok=True)
            path = self.base / "data" / "update.part"
            self.session = {"f": open(path, "wb"), "path": path, "size": size, "sha": sha, "sig": sg, "got": 0}

    def write(self, chunk):
        with self.lock:
            s = self.session
            if not s:
                raise UpdateError("no update in progress")
            if s["got"] + len(chunk) > s["size"]:
                self._close()
                raise UpdateError("more data than announced")
            s["f"].write(chunk)
            s["got"] += len(chunk)
            return s["got"]

    def commit(self):
        with self.lock:
            s = self.session
            if not s:
                raise UpdateError("no update in progress")
            s["f"].close()
            self.session = None
            try:
                if s["got"] != s["size"]:
                    raise UpdateError("incomplete upload (%d of %d bytes)" % (s["got"], s["size"]))
                return self._install(s["path"], s["sha"], s["sig"])
            finally:
                s["path"].unlink(missing_ok=True)

    def abort(self):
        with self.lock:
            self._close()

    def _close(self):
        if self.session:
            self.session["f"].close()
            self.session["path"].unlink(missing_ok=True)
            self.session = None

    # ---- whole bundle at once (HTTP)
    def install_blob(self, blob, sig):
        self.begin(len(blob), hashlib.sha256(blob).hexdigest(), sig)
        self.write(blob)
        return self.commit()

    # ---- verify + unpack + switch
    def _install(self, path, sha, sig):
        try:
            pub = bytes.fromhex((self.base / "update.pub").read_text().strip())
        except (OSError, ValueError):
            raise UpdateError("this controller has no update key installed")
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                h.update(block)
        if h.digest() != sha:
            raise UpdateError("checksum mismatch (transfer corrupted)")
        if not ed25519.verify(pub, MAGIC + sha, sig):
            raise UpdateError("bundle signature is not valid for this controller")

        releases = self.base / "releases"
        releases.mkdir(parents=True, exist_ok=True)
        try:
            with tarfile.open(path, "r:gz") as tf:
                members = tf.getmembers()
                total = 0
                for m in members:
                    parts = Path(m.name).parts
                    if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in parts or not parts:
                        raise UpdateError("unsafe path in bundle: " + m.name)
                    total += m.size
                if total > MAX_UNPACKED:
                    raise UpdateError("bundle too large")
                try:
                    version = tf.extractfile("VERSION").read().decode().strip()
                except (KeyError, AttributeError, UnicodeDecodeError):
                    raise UpdateError("bundle has no VERSION")
                if not VERSION_RE.match(version):
                    raise UpdateError("bad version in bundle")
                name = "%s-%s" % (version, sha.hex()[:8])
                if self._link("current") == name:
                    return {"version": version, "restart": False}  # this exact build is already running
                tmp = releases / (name + ".tmp")
                shutil.rmtree(tmp, ignore_errors=True)
                for m in members:
                    dest = tmp / m.name
                    if m.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with open(dest, "wb") as out:
                        shutil.copyfileobj(tf.extractfile(m), out)
        except (tarfile.TarError, EOFError, OSError) as e:
            raise UpdateError("bad bundle: %s" % e)
        if not (tmp / "dmxpi" / "__main__.py").is_file():
            shutil.rmtree(tmp, ignore_errors=True)
            raise UpdateError("bundle does not contain the controller")

        dest = releases / name
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
        cur = self._link("current")
        if cur:
            self._point("previous", cur)
        (self.base / "data").mkdir(exist_ok=True)
        (self.base / "data" / "pending").write_text("0\n")
        self._point("current", name)
        os.sync()
        keep = {name, cur}
        for d in releases.iterdir():
            if d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
        return {"version": version, "restart": True}

    def _link(self, which):
        try:
            return Path(os.readlink(self.base / which)).name
        except OSError:
            return None

    def _point(self, which, name):
        tmp = self.base / (which + ".new")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(os.path.join("releases", name), tmp)
        os.replace(tmp, self.base / which)
