"""Highest private memory of matching python processes, and lowest free RAM, sampled
twice a second.   python peak_watch.py <cmdline-pattern> <seconds>"""
import sys, time
import psutil
pat, secs = sys.argv[1], float(sys.argv[2])
peak = peak_at = 0; free = 1e18; t0 = time.time(); last = 0
while time.time() - t0 < secs:
    tot = 0
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if p.info["name"] == "python.exe" and pat in " ".join(p.info["cmdline"] or []):
                tot += p.memory_info().private
        except psutil.Error:
            pass
    if tot > peak:
        peak, peak_at = tot, time.time() - t0
    last = tot
    free = min(free, psutil.virtual_memory().available)
    time.sleep(0.5)
print(f"peak private {peak/1e6:.0f} MB at {peak_at:.0f}s | final {last/1e6:.0f} MB | free RAM min {free/1e6:.0f} MB", flush=True)
print("done", flush=True)
