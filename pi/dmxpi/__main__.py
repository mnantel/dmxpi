"""dmxpi controller entry point: python -m dmxpi [--dev]"""
import argparse
import signal
import sys
import threading
from pathlib import Path

from . import ble as ble_mod
from .controller import Controller
from .httpd import make_server
from .version import __version__


def main():
    ap = argparse.ArgumentParser(prog="dmxpi")
    ap.add_argument("--base", help="install directory (default /opt/dmxpi, or ./devdata with --dev)")
    ap.add_argument("--port", type=int, help="web port (default 80, or 8080 with --dev)")
    ap.add_argument("--dev", action="store_true", help="run on a development machine: no restarts or reboots")
    ap.add_argument("--no-ble", action="store_true", help="do not start the Bluetooth service")
    args = ap.parse_args()
    base = Path(args.base or ("devdata" if args.dev else "/opt/dmxpi")).resolve()
    port = args.port or (8080 if args.dev else 80)

    print("dmxpi %s starting (base %s, port %d)" % (__version__, base, port), flush=True)
    ctl = Controller(base, dev=args.dev)
    ctl.start()

    httpd = make_server(ctl, port)
    ctl.port = port
    ctl.announce()
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()

    ble = ble_mod.BLE(ctl)
    ble_wanted = not args.no_ble and ble.start()

    stop = threading.Event()
    code = [0]
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *a: stop.set())

    def health():
        """Confirm a freshly installed update once it has proven itself; otherwise exit so
        launch.sh can count the failed start and roll back."""
        pending = base / "data" / "pending"
        if stop.wait(30) or not pending.exists():
            return
        if ble_wanted and ble.state != "ok":
            stop.wait(30)  # Bluetooth is the lifeline for future updates: give it a little longer
            if ble.state != "ok" and not stop.is_set():
                print("update not healthy (bluetooth: %s), restarting" % (ble.error or ble.state), flush=True)
                code[0] = 1
                stop.set()
                return
        if not stop.is_set():
            pending.unlink(missing_ok=True)
            print("update confirmed healthy", flush=True)

    threading.Thread(target=health, name="health", daemon=True).start()

    stop.wait()
    print("dmxpi stopping", flush=True)
    ctl.shutdown()
    sys.exit(code[0])


if __name__ == "__main__":
    main()
