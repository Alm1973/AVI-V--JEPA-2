"""Who may use the screen helper (lockdown stage S2, 2026-11-30).

Bypass B4: the helper answers anyone on 127.0.0.1, so V's own code could click on his
desktop without `screen_act`'s check. With %USERPROFILE%\\avi-remote\\screen-gate.json
({"token": "...", "mind_user": "avi"}) present, a request must carry the gate's token
(X-Gate-Token), which only avi-gate can read, and a caller whose process belongs to V's
account is refused even with it. Without the file, nothing changes.
"""
import hmac
import json
import os


def config_path():
    return os.environ.get("V_SCREEN_GATE") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "avi-remote", "screen-gate.json")


def load(path=None):
    try:
        with open(path or config_path(), encoding="utf-8-sig") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) and cfg.get("token") else None
    except (OSError, ValueError):
        return None


def owner_of(client, connections, username_of):
    """The account that owns the local socket a request came from, or None if unknown."""
    for conn in connections():
        if conn.laddr and conn.laddr[1] == client[1] and conn.laddr[0] == client[0]:
            try:
                return str(username_of(conn.pid)).split("\\")[-1]
            except Exception:
                return None
    return None


def refusal(cfg, token, client, connections=None, username_of=None):
    """Why this request is refused, or None. cfg None: the gate isn't on, allow."""
    if not cfg:
        return None
    if not token or not hmac.compare_digest(str(token), str(cfg["token"])):
        return "the screen takes requests only from the gate"
    user = cfg.get("mind_user")
    if user and connections is not None:
        owner = owner_of(client, connections, username_of)
        if owner and owner.lower() == str(user).lower():
            return "V's own account can't use the screen directly"
    return None
