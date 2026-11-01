#!/usr/bin/env python3
"""How well is the microphone hearing him? Counts only, no words.

Reads the hearing numbers from the running dashboard (POST /health). Nothing
he says is stored for this; the numbers say where commands are being lost:

  ignored   speech starts dropped because AVI was making sound
  cut       utterances cut off when AVI began to talk
  clicks    sounds too short to be speech
  blank     utterances the fast model heard no words in
  near      "hey AVI" that was nearly heard; rescued = the careful model
            confirmed it, the rest were lost
  fillers   an um or a cough while waiting for a reply (the wait was kept)

Usage: scripts/mic_report.py
"""
import json
import urllib.request

from msi_host import host as _host  # noqa: E402

COUNTS = ("utterances", "woke", "commands", "ignored", "cut", "clicks",
          "blank", "near", "rescued", "fillers")


def post(path, body=None, timeout=30):
    req = urllib.request.Request(_host() + path,
                                 data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def report(hearing):
    """The lines to print for one /health "hearing" dict."""
    if not hearing:
        return ["hearing: not reported"]
    lines = [f"hearing: {hearing.get('state')}"
             + (f" ({hearing['why']})" if hearing.get("why") else "")]
    for key in COUNTS:
        if key in hearing:
            lines.append(f"  {key:<11}{hearing[key]}")
    if "level" in hearing:
        lines.append(f"  level      {hearing['level']} over a floor of "
                     f"{hearing.get('floor')}")
    heard = hearing.get("utterances") or 0
    lost = (hearing.get("ignored") or 0) + (hearing.get("near") or 0) \
        - (hearing.get("rescued") or 0)
    if heard or lost:
        lines.append(f"  lost       {max(lost, 0)} starts or wake words never "
                     f"answered, against {heard} utterances")
    if (hearing.get("ignored") or 0) > 2 * max(heard, 1):
        lines.append("  note: far more speech dropped while AVI was making "
                     "sound than heard; the echo gate may be shutting too long")
    if (hearing.get("near") or 0) > (hearing.get("rescued") or 0) + 3:
        lines.append("  note: wake words nearly heard and then lost; turn on "
                     "hearing_debug for 15 minutes to see what the models hear")
    return lines


def main():
    health = post("/health")
    print("\n".join(report(health.get("hearing"))))


if __name__ == "__main__":
    main()
