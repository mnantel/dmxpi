"""Enttec Open DMX USB (raw FTDI FT232R) output via pyftdi/libusb.

The kernel serial driver can't produce DMX breaks reliably, so we talk to the FTDI
chip directly over USB. A thread continuously sends the 512-slot universe and keeps
retrying while the adapter is unplugged, so it can be hot-plugged at any time.
"""
import threading
import time

from .pace import Pace

FRAME_TX_TIME = 513 * 11 / 250000  # ~22.6ms on the wire


class OpenDMX:
    def __init__(self, fps=30):
        self.fps = fps
        self.data = bytearray(513)  # slot 0 = start code (0)
        self.lock = threading.Lock()
        self.fresh = threading.Event()  # new channel values are waiting to go out
        self.pace = Pace(.06)       # how evenly frames leave
        self.ftdi = None
        self.error = "connecting"
        self.connected = False
        self.running = False
        self.thread = None

    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="dmx", daemon=True)
        self.thread.start()

    def stop(self):
        """Stop the sender; leaves the fixtures blacked out."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        if self.ftdi:
            try:
                self.blackout()
                for _ in range(3):
                    self._send()
                    time.sleep(FRAME_TX_TIME + 0.005)
                self.ftdi.close()
            except Exception:
                pass
            self.ftdi = None
            self.connected = False

    def set_universe(self, buf):
        """Replace all 512 channels."""
        new = bytes(buf[:512]).ljust(512, b"\0")
        with self.lock:
            if self.data[1:513] != new:
                self.data[1:513] = new
                self.fresh.set()

    def blackout(self):
        with self.lock:
            self.data[1:] = bytes(512)

    def status(self):
        return "ok" if self.connected else (self.error or "connecting")

    def _open(self):
        try:
            from pyftdi.ftdi import Ftdi
            from pyftdi.usbtools import UsbTools
        except ImportError:
            raise RuntimeError("pyftdi is not installed")
        UsbTools.flush_cache()  # forget adapters that were unplugged
        url = None
        for dev, _ in Ftdi.list_devices():
            url = "ftdi://0x%04x:0x%04x:%s/1" % (dev.vid, dev.pid, dev.sn) if dev.sn else "ftdi:///1"
            break
        if not url:
            raise RuntimeError("no DMX adapter found")
        f = Ftdi()
        f.open_from_url(url)
        f.reset()
        f.set_baudrate(250000)
        f.set_line_property(8, 2, "N")
        f.set_flowctrl("")
        f.set_rts(False)
        f.purge_buffers()
        self.ftdi = f

    def _send(self):
        with self.lock:
            frame = bytes(self.data)
            self.fresh.clear()
        self.ftdi.set_break(True)
        time.sleep(0.00015)   # break >= 88us
        self.ftdi.set_break(False)
        time.sleep(0.00002)   # mark-after-break >= 8us
        self.ftdi.write_data(frame)

    def _loop(self):
        period = 1.0 / self.fps
        while self.running:
            t0 = time.monotonic()
            try:
                if self.ftdi is None:
                    self._open()
                    self.error, self.connected = None, True
                self._send()
                self.pace.mark()
            except Exception as e:
                self.error, self.connected = (str(e) or e.__class__.__name__), False
                try:
                    if self.ftdi:
                        self.ftdi.close()
                except Exception:
                    pass
                self.ftdi = None
                for _ in range(20):  # retry in 2s, but stop promptly
                    if not self.running:
                        break
                    time.sleep(0.1)
                continue
            # Never break before the previous frame has left the chip. The write above returns while
            # up to a FIFO's worth of the frame (about 11 ms) is still going out, so the wait is counted
            # from here, not from the start: a break sent sooner cuts the frame short, and now and then
            # cuts it inside the channels in use, which shows as a flicker. In practice a frame takes
            # about 50 ms in all, so the adapter runs at 20 frames a second.
            time.sleep(max(period - (time.monotonic() - t0), FRAME_TX_TIME + 0.002))
