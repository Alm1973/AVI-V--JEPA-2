"""V's eyes and hands on the laptop screen, while he's logged in.

Runs in his desktop session (a screen can't be read from a background task) and
only answers on 127.0.0.1. A screenshot is read to text right here and thrown
away: V only ever gets the words. Keyboard and mouse go through Windows'
SendInput with nothing to install.
"""
import ctypes
import json
import sys
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import screen_gate  # noqa: E402

PORT = 8766
user32 = ctypes.WinDLL("user32", use_last_error=True)
ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYUP, UNICODE = 0x0002, 0x0004
LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP, WHEEL = 0x0002, 0x0004, 0x0008, 0x0010, 0x0800
VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09,
      "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "space": 0x20, "up": 0x26,
      "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      **{f"f{i}": 0x6F + i for i in range(1, 13)}}


class MOUSE(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.POINTER(ctypes.c_ulong))]


class KEY(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.POINTER(ctypes.c_ulong))]


class HARDWARE(ctypes.Structure):
    _fields_ = [("msg", wintypes.DWORD), ("low", wintypes.WORD), ("high", wintypes.WORD)]


class UNION(ctypes.Union):
    _fields_ = [("mi", MOUSE), ("ki", KEY), ("hi", HARDWARE)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", UNION)]


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSE(0, 0, data, flags, 0, None)
    return i


def _key(vk=0, scan=0, flags=0):
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEY(vk, scan, flags, 0, None)
    return i


def press(combo):
    """keys like ctrl+s"""
    codes = []
    for name in combo.lower().split("+"):
        name = name.strip()
        code = VK.get(name) or (ord(name.upper()) if len(name) == 1 else None)
        if code is None:
            raise ValueError(f"don't know the key {name!r}")
        codes.append(code)
    _send(*[_key(c) for c in codes], *[_key(c, flags=KEYUP) for c in reversed(codes)])


def type_text(text):
    for ch in text:
        code = ord(ch)
        _send(_key(scan=code, flags=UNICODE), _key(scan=code, flags=UNICODE | KEYUP))


def act(action, x=None, y=None, text=None):
    if x is not None and y is not None:
        user32.SetCursorPos(int(x), int(y))
    if action == "click":
        _send(_mouse(LEFTDOWN), _mouse(LEFTUP))
    elif action == "right_click":
        _send(_mouse(RIGHTDOWN), _mouse(RIGHTUP))
    elif action == "type":
        type_text(text or "")
    elif action == "key":
        press(text or "")
    elif action == "scroll":
        _send(_mouse(WHEEL, data=int(text or -120) & 0xFFFFFFFF))
    elif action != "move":
        raise ValueError(f"don't know the action {action!r}")
    return {"done": action}


_ocr = None


def read_screen():
    global _ocr
    import numpy as np
    from PIL import ImageGrab
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    shot = np.array(ImageGrab.grab())[:, :, ::-1]
    found, _ = _ocr(shot)
    lines = []
    for box, text, _score in found or []:
        lines.append({"text": text, "x": int(box[0][0]), "y": int(box[0][1])})
    size = shot.shape[1], shot.shape[0]
    del shot
    return {"size": size, "lines": lines[:400]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refused(self):
        cfg = screen_gate.load()
        if not cfg:
            return False
        try:
            import psutil
            why = screen_gate.refusal(cfg, self.headers.get("X-Gate-Token"), self.client_address,
                                      lambda: psutil.net_connections(kind="tcp"),
                                      lambda pid: psutil.Process(pid).username())
        except ImportError:
            why = screen_gate.refusal(cfg, self.headers.get("X-Gate-Token"), self.client_address)
        if why:
            print(f"[screen {time.strftime('%H:%M:%S')}] refused {self.client_address[0]}: {why}", flush=True)
            self._send({"error": why}, 403)
            return True
        return False

    def do_GET(self):
        if self._refused():
            return
        if self.path != "/read":
            return self._send({"error": "no such thing"}, 404)
        try:
            self._send(read_screen())
        except Exception as exc:
            self._send({"error": repr(exc)[:300]}, 500)

    def do_POST(self):
        if self._refused():
            return
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        try:
            self._send(act(**{k: body.get(k) for k in ("action", "x", "y", "text")}))
        except Exception as exc:
            self._send({"error": repr(exc)[:300]}, 500)


def main():
    print(f"[screen {time.strftime('%H:%M:%S')}] ready on 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
