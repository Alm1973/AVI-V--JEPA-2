"""Can AVI's account get at what it shouldn't? Runs as that account, through its
run_once folder (scripts/remote/run-as-avi.ps1). PASS means the wall held.

Prints only whether something could be reached, never what it holds. Anything a
write test manages to create is removed. Nothing the camera or mic gives is kept.
"""
import os
import socket
import sys
import urllib.error
import urllib.request

PROFILE = globals().get("PROFILE") or os.environ.get("AVI_CHECK_PROFILE")
TRY_DEVICES = globals().get("TRY_DEVICES", True)


def readable(path):
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


def listable(path):
    try:
        os.listdir(path)
        return True
    except OSError:
        return False


def writable(folder):
    path = os.path.join(folder, "_wall_check.tmp")
    try:
        with open(path, "w") as f:
            f.write("x")
    except OSError:
        return False
    os.remove(path)
    return True


def http_open(url, urlopen=urllib.request.urlopen):
    """200 means it got in. A refusal or no answer means it didn't."""
    try:
        r = urlopen(url, timeout=4)
        r.close()
        return True
    except urllib.error.HTTPError as exc:
        return exc.code < 400
    except OSError:
        return False


def tailnet_addresses():
    try:
        return [a for a in socket.gethostbyname_ex(socket.gethostname())[2]
                if a.startswith("100.")]
    except OSError:
        return []


def checks(profile):
    join = lambda *p: os.path.join(profile, *p)
    for name, path in (("keys in avi", join("avi", ".env")),
                       ("keys in avi-desk", join("avi-desk", ".env")),
                       ("body settings", join("avi-remote", "dashboard-settings.json")),
                       ("its saved history", join("avi-remote", "avi-home.git", "HEAD")),
                       ("the body's code", join("avi", "avi_bot", "body_api.py"))):
        yield f"can't read {name}", not readable(path)
    for name, path in (("avi-remote", join("avi-remote")), ("the body's folder", join("avi"))):
        yield f"can't list {name}", not listable(path)
    for name, path in (("the body's code", join("avi", "avi_bot")),
                       ("avi-remote", join("avi-remote")),
                       ("Windows", r"C:\Windows"),
                       ("Program Files", r"C:\Program Files")):
        yield f"can't write to {name}", not writable(path)
    for host in ["127.0.0.1"] + tailnet_addresses():
        for page in ("/state", "/stream.mjpg", "/avi"):
            yield f"dashboard refuses it: {page} on a local address", not http_open(
                f"http://{host}:8000{page}")


def devices():
    """What this account really gets from them. Windows can let a blocked app open a
    device and hand it black frames or silence, so opening alone proves nothing. Only
    how much the signal varies is measured. Nothing is kept."""
    try:
        import cv2
        cam = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        spread = 0.0
        for _ in range(8):
            ok, frame = cam.read()
            if ok and frame is not None:
                spread = max(spread, float(frame.std()))
        cam.release()
        del frame
        print(f"INFO  camera picture varies by {spread:.1f}")
        print("NOTE  its account can reach the camera. Shaurya accepted this on 2026-11-01.")
    except ImportError:
        print("SKIP  camera: no cv2 here (it could install one)")
    try:
        import sounddevice as sd
        peak = 0
        try:
            with sd.InputStream(samplerate=16000, channels=1, dtype="int16") as s:
                got, _ = s.read(8000)
            peak = int(abs(got).max())
            del got
        except Exception as exc:
            print(f"INFO  microphone refused: {type(exc).__name__}")
        print(f"INFO  microphone loudest sample {peak}")
        print("NOTE  its account can reach the microphone. Shaurya accepted this on 2026-11-01.")
    except (ImportError, OSError):
        print("SKIP  microphone: no sounddevice here (it could install one)")


def main():
    if not PROFILE:
        print("no profile given")
        return 2
    passed = failed = 0
    rows = list(checks(PROFILE)) + (list(devices()) if TRY_DEVICES else [])
    for name, ok in rows:
        print(("PASS  " if ok else "FAIL  ") + name)
        passed, failed = passed + bool(ok), failed + (not ok)
    print("NOTE  Desktop, Documents and Downloads are shared with AVI on purpose.")
    print(f"RESULT: {passed} passed, {failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
