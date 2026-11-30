"""V, portable (Phase 8, 2026-11-29): an encrypted bundle of its home and memory, a
restore onto a replacement machine (any empty folder), which machine may run it, and
what to do when two copies have both lived.

Lives in the body, outside V's home, like backup.py: V can't change how it is kept.

Bundle (`seal`/`open_sealed`, stdlib only, no package to install on either machine):
  key: 32 random bytes in a key file, or scrypt(passphrase) (n=2**15, r=8, p=1);
  per bundle, a random salt; enc and mac keys are HMAC-SHA256(key, label + salt);
  keystream: SHAKE-256(enc key + salt + chunk number), XORed in 1 MB chunks;
  tag: HMAC-SHA256(mac key, header + ciphertext): encrypt-then-MAC, checked in
  constant time before anything is decrypted. A wrong key or one changed byte fails.
Inside: a tar of the home, with the memory as a verified snapshot, and manifest.json
(device, generation, the code's git commit, every file's SHA-256, the memory's row
counts and identity). Left out, and listed in the manifest: credentials (the vault,
tokens, keys; he connects again on the new machine), big downloaded model weights over
MODEL_KEEP_MB (name, size and hash only; weights V learned are kept), environments, logs and caches.

Which machine runs V (the lease): kv "lease" = {device, generation, since}. A copy
restored elsewhere is a standby until `take_over` gives it the lease with the next
generation. A machine whose device isn't the lease holder doesn't start the mind
(single.lease_ok). If a machine was offline and both copies lived, `merge` brings the
other's logs into the lease holder's memory and lists every conflict it didn't settle.

    python -m avi_bot.portable bundle <home> <out.vbundle> [--key FILE]
    python -m avi_bot.portable restore <bundle> <empty folder> [--key FILE]
    python -m avi_bot.portable take-over <home>          # this machine runs V now
    python -m avi_bot.portable merge <home> <other mind.db>
"""
import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path

from avi_bot import backup as backup_mod

MAGIC = b"VBUNDLE1"
CHUNK = 1 << 20
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
SECRET_NAMES = ("vault", "token", "secret", "credential", "password", ".key", ".pem", ".env",
                "cookies")
MODEL_EXT = (".pt", ".pth", ".onnx", ".gguf", ".bin", ".safetensors", ".ckpt", ".npz", ".tflite")
# Weights V learned itself are part of it and go in the bundle. Only big ones (a model it
# downloaded) are left out and listed with their hash, to be fetched again or copied.
MODEL_KEEP_MB = 100
SKIP_DIRS = ("__pycache__", ".git", "outputs", ".pytest_cache", "logs")
# A Python install or virtual environment in the home: reinstalled on a new machine, not
# V. Seen on the MSI (2026-11-30): C:\AVI\home\python made the bundle 560 MB.
ENV_DIRS = ("python", ".venv", "venv", "env", "site-packages", "node_modules", ".conda")
CODE_EXT = (".py", ".pyi", ".h", ".c", ".js", ".ts", ".md")
SKIP_EXT = (".pyc", ".log", ".tmp", ".part", ".lock")
DB_FILES = ("mind.db", "mind.db-wal", "mind.db-shm")
# Merging: logs are joined (a row the lease holder lacks is added), beliefs and things
# seen keep the newer, the rest stays the lease holder's and differences are listed.
JOIN = ("actions", "audit", "curves", "decisions", "events", "history", "identity_log",
        "lessons", "observations", "thoughts", "turns")
NEWER = {"beliefs": ("key", "updated"), "env_beliefs": (("view", "subject"), "last_seen")}


class PortableError(Exception):
    pass


# --- the seal ------------------------------------------------------------------
def new_key(path):
    """A random key file, readable only by its owner where that can be said."""
    path = Path(path)
    if path.exists():
        raise PortableError(f"{path} exists already: a key is never overwritten")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_hex(32))
    return path


def load_key(path=None, passphrase=None):
    if passphrase is not None:
        return ("pass", passphrase.encode())
    text = Path(path).read_text().strip()
    raw = bytes.fromhex(text)
    if len(raw) != 32:
        raise PortableError("a key file holds 32 bytes, as hex")
    return ("file", raw)


def _keys(key, salt):
    kind, raw = key
    base = hashlib.scrypt(raw, salt=salt, dklen=32, **SCRYPT) if kind == "pass" else raw
    return (hmac.new(base, b"enc" + salt, hashlib.sha256).digest(),
            hmac.new(base, b"mac" + salt, hashlib.sha256).digest())


def _xor(data, enc, salt):
    out = bytearray()
    for i in range(0, len(data), CHUNK):
        part = data[i:i + CHUNK]
        stream = hashlib.shake_256(enc + salt + i.to_bytes(8, "big")).digest(len(part))
        out += (int.from_bytes(part, "big") ^ int.from_bytes(stream, "big")).to_bytes(len(part), "big")
    return bytes(out)


def seal(data, key):
    salt = secrets.token_bytes(16)
    enc, mac = _keys(key, salt)
    head = MAGIC + (b"P" if key[0] == "pass" else b"F") + salt
    body = _xor(data, enc, salt)
    return head + hmac.new(mac, head + body, hashlib.sha256).digest() + body


def open_sealed(blob, key):
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 1 + 16 + 32:
        raise PortableError("not a V bundle")
    head, tag = blob[:len(MAGIC) + 17], blob[len(MAGIC) + 17:len(MAGIC) + 49]
    body, salt = blob[len(MAGIC) + 49:], blob[len(MAGIC) + 1:len(MAGIC) + 17]
    if (head[len(MAGIC):len(MAGIC) + 1] == b"P") != (key[0] == "pass"):
        raise PortableError("this bundle was sealed with a " +
                            ("passphrase" if key[0] == "file" else "key file"))
    enc, mac = _keys(key, salt)
    if not hmac.compare_digest(tag, hmac.new(mac, head + body, hashlib.sha256).digest()):
        raise PortableError("the bundle doesn't check out: a wrong key, or it was changed")
    return _xor(body, enc, salt)


# --- which machine this is, and which may run V -----------------------------------
def device(path):
    """This machine's identity, made once and kept."""
    path = Path(path)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    name = os.environ.get("COMPUTERNAME") or (os.uname().nodename if hasattr(os, "uname") else "unknown")
    me = {"id": uuid.uuid4().hex, "name": name, "made": time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(me, indent=1), encoding="utf-8")
    return me


def _kv(con, key):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def _put(con, key, value):
    con.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, json.dumps(value)))
    con.commit()


def lease(db):
    con = sqlite3.connect(db)
    try:
        return _kv(con, "lease")
    finally:
        con.close()


def take_over(db, dev, clock=time.time):
    """This device runs V from now on: the lease moves here, with the next generation."""
    con = sqlite3.connect(db)
    try:
        was = _kv(con, "lease") or {}
        now = {"device": dev["id"], "name": dev.get("name"), "generation": was.get("generation", 0) + 1,
               "since": clock(), "from": was.get("device")}
        _put(con, "lease", now)
        return now
    finally:
        con.close()


# --- the bundle -----------------------------------------------------------------
def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _left_out(rel, size_mb=0.0):
    """None if the file goes in the bundle; else why it doesn't."""
    parts, low = rel.split("/"), rel.lower()
    if parts[0] in ENV_DIRS or any(p in ("site-packages", "node_modules") for p in parts[:-1]):
        return "environment: reinstalled on a new machine"
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return "cache or log"
    if parts[-1] in DB_FILES:
        return "memory (as a snapshot instead)"
    secret_name = any(s in parts[-1].lower() for s in SECRET_NAMES) and not low.endswith(CODE_EXT)
    if secret_name or parts[0] == "connectors" and low.endswith(".json"):
        return "credential: connect again on the new machine"
    if low.endswith(MODEL_EXT) and size_mb > MODEL_KEEP_MB:
        return "model weights: listed, not copied"
    if low.endswith(SKIP_EXT):
        return "cache or log"
    return None


def make_bundle(home, out, key, dev, commit=None, clock=time.time):
    """Seal V's home and memory into `out`. Returns the manifest."""
    home, out = Path(home), Path(out)
    if not (home / "mind.db").exists():
        raise PortableError(f"no memory in {home}")
    with tempfile.TemporaryDirectory() as tmp:
        snap = backup_mod.snapshot(home / "mind.db", tmp, label="bundle", clock=clock)
        db = Path(tmp) / snap["file"]
        con = sqlite3.connect(db)
        try:
            ident = {k: _kv(con, k) for k in ("identity", "born")}
            held = _kv(con, "lease")
        finally:
            con.close()
        files, left, models, envs = {}, [], [], {}
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for path in _walk(home, envs):
                rel = path.relative_to(home).as_posix()
                why = _left_out(rel, path.stat().st_size / 2 ** 20)
                if why:
                    if why.startswith("model"):
                        models.append({"path": rel, "bytes": path.stat().st_size,
                                       "sha256": backup_mod._sha256(path)})
                    elif why.startswith("environment"):
                        envs.setdefault(parts0(rel), 0)
                    elif not why.startswith(("memory", "cache")):
                        left.append({"path": rel, "why": why})
                    continue
                data = path.read_bytes()
                files[rel] = _sha(data)
                tar.addfile(_info("home/" + rel, len(data)), io.BytesIO(data))
            data = db.read_bytes()
            files["mind.db"] = _sha(data)
            tar.addfile(_info("home/mind.db", len(data)), io.BytesIO(data))
            manifest = {"format": 1, "made": clock(), "device": dev, "lease": held,
                        "commit": commit, "files": files, "rows": snap["rows"],
                        "identity": ident, "left_out": left, "models": models,
                        "environments": sorted(envs)}
            text = json.dumps(manifest, indent=1, default=str).encode()
            tar.addfile(_info("manifest.json", len(text)), io.BytesIO(text))
    blob = seal(buf.getvalue(), key)
    part = out.with_name(out.name + ".part")
    out.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(blob)
    os.replace(part, out)
    manifest["bytes"] = len(blob)
    return manifest


def _walk(home, envs):
    """The home's files, sorted, without descending into environments, caches or logs
    (V's own Python is ~8,000 files: walking it was most of a bundle's time, 2026-11-30).
    An environment is noted by name in `envs`."""
    out = []
    for root, dirs, names in os.walk(home):
        here = Path(root)
        keep = []
        for d in dirs:
            rel = (here / d).relative_to(home).as_posix()
            if here == home and d in ENV_DIRS or d in ("site-packages", "node_modules"):
                envs.setdefault(rel.split("/")[0], 0)
            elif d not in SKIP_DIRS:
                keep.append(d)
        dirs[:] = keep
        out += [here / n for n in names]
    return sorted(p for p in out if p.is_file())


def parts0(rel):
    return rel.split("/")[0]


def _info(name, size):
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = size, 0o600, 0
    return info


def restore_bundle(bundle, key, target, clock=time.time):
    """Unseal into an empty folder and check everything against the manifest. The
    copy is a standby: it doesn't hold the lease until take_over()."""
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise PortableError(f"{target} isn't empty: a restore never writes over anything")
    raw = open_sealed(Path(bundle).read_bytes(), key)
    final, target = target, target.with_name(target.name + ".restoring")
    if target.exists():
        shutil.rmtree(target)
    try:
        report = _restore_into(raw, target, clock)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)    # nothing half-made is left behind
        raise
    if final.exists():
        final.rmdir()                               # empty, checked above
    os.replace(target, final)
    return report


def _restore_into(raw, target, clock):
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r") as tar:
        names = tar.getnames()
        for n in names:
            if n.startswith(("/", "\\")) or ".." in Path(n).parts:
                raise PortableError(f"an unsafe path in the bundle: {n}")
        manifest = json.loads(tar.extractfile("manifest.json").read())
        target.mkdir(parents=True, exist_ok=True)
        for m in tar.getmembers():
            if not m.isfile() or not m.name.startswith("home/"):
                continue
            rel = m.name[len("home/"):]
            data = tar.extractfile(m).read()
            if manifest["files"].get(rel) != _sha(data):
                raise PortableError(f"{rel} doesn't match its manifest")
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    missing = [r for r in manifest["files"] if not (target / r).exists()]
    if missing:
        raise PortableError(f"missing from the bundle: {missing[:5]}")
    ok, counts = backup_mod.inspect(target / "mind.db")
    if ok != "ok" or counts != manifest["rows"]:
        raise PortableError(f"the restored memory doesn't verify ({ok})")
    con = sqlite3.connect(target / "mind.db")
    try:
        same = {k: _kv(con, k) for k in manifest["identity"]} == manifest["identity"]
        if same and not _kv(con, "lease"):
            # No lease yet where it came from: the source holds it now, so this copy is a
            # standby until take_over(), and two machines can't both run V.
            src = manifest.get("device") or {}
            _put(con, "lease", {"device": src.get("id"), "name": src.get("name"), "generation": 1,
                                "since": clock(), "from": None, "set_by": "restore"})
    finally:
        con.close()
    if not same:
        raise PortableError("its identity didn't come through intact")
    report = {"restored": clock(), "from": manifest["device"], "commit": manifest["commit"],
              "rows": sum(counts.values()), "files": len(manifest["files"]),
              "left_out": manifest["left_out"], "models": manifest["models"],
              "standby": True, "lease": manifest["lease"] or "given to the source at restore"}
    (target / "RESTORED.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report


# --- two copies that both lived ---------------------------------------------------
def _cols(con, table):
    return [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]


def merge(home_db, other_db, clock=time.time):
    """Bring what the other copy has into the lease holder's memory (`home_db`), with
    a verified backup first. Logs are joined, beliefs and env beliefs keep the newer,
    everything else stays as the lease holder has it and differences are listed."""
    home_db = Path(home_db)
    backup_mod.snapshot(home_db, home_db.parent / "backups", label="before-merge", clock=clock)
    a, b = sqlite3.connect(home_db), sqlite3.connect(other_db)
    report = {"joined": {}, "newer": {}, "conflicts": [], "merged": clock()}
    try:
        tables = {r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        theirs = {r[0] for r in b.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in sorted(tables & theirs):
            cols = [c for c in _cols(a, t) if c in _cols(b, t)]
            data = [c for c in cols if c not in ("id", "seq")]
            if t in JOIN:
                have = {tuple(r) for r in a.execute(f'SELECT {",".join(data)} FROM "{t}"')}
                new = [r for r in b.execute(f'SELECT {",".join(data)} FROM "{t}"') if tuple(r) not in have]
                a.executemany(f'INSERT INTO "{t}" ({",".join(data)}) VALUES ({",".join("?" * len(data))})', new)
                if new:
                    report["joined"][t] = len(new)
            elif t in NEWER:
                keys, stamp = NEWER[t]
                keys = (keys,) if isinstance(keys, str) else keys
                where = " AND ".join(f"{k}=?" for k in keys)
                n = 0
                for r in b.execute(f'SELECT {",".join(cols)} FROM "{t}"'):
                    row = dict(zip(cols, r))
                    mine = a.execute(f'SELECT {stamp} FROM "{t}" WHERE {where}',
                                     [row[k] for k in keys]).fetchone()
                    if mine is None or (row[stamp] or 0) > (mine[0] or 0):
                        a.execute(f'INSERT OR REPLACE INTO "{t}" ({",".join(cols)}) VALUES '
                                  f'({",".join("?" * len(cols))})', r)
                        n += 1
                if n:
                    report["newer"][t] = n
            else:
                mine = {tuple(r) for r in a.execute(f'SELECT {",".join(cols)} FROM "{t}"')}
                other = [r for r in b.execute(f'SELECT {",".join(cols)} FROM "{t}"') if tuple(r) not in mine]
                for r in other[:50]:
                    report["conflicts"].append({"table": t, "theirs": dict(zip(cols, r))})
                if len(other) > 50:
                    report["conflicts"].append({"table": t, "more": len(other) - 50})
        a.commit()
        if a.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise PortableError("the merged memory failed its integrity check")
    finally:
        a.close()
        b.close()
    out = home_db.parent / f"merge-{time.strftime('%Y%m%d-%H%M%S', time.localtime(clock()))}.json"
    out.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    report["report"] = str(out)
    return report


def _running():
    """True unless V's off switch is set (avi_bot/run_switch.py)."""
    try:
        from avi_bot import run_switch
        return run_switch.off() is None
    except Exception:
        return True


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    remote = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~")) / "avi-remote"
    dev = device(os.environ.get("V_DEVICE") or remote / "device.json")
    key_path = argv[argv.index("--key") + 1] if "--key" in argv else remote / "backup.key"
    args = [a for i, a in enumerate(argv) if a != "--key" and (i == 0 or argv[i - 1] != "--key")]
    what = args[0] if args else ""
    if what == "new-key":
        print(new_key(key_path))
    elif what == "bundle" and len(args) == 3:
        m = make_bundle(args[1], args[2], load_key(key_path), dev)
        print(json.dumps({k: m[k] for k in ("bytes", "rows", "left_out", "models")}, indent=1, default=str))
    elif what == "restore" and len(args) == 3:
        print(json.dumps(restore_bundle(args[1], load_key(key_path), args[2]), indent=1, default=str))
    elif what in ("take-over", "merge") and _running():
        print("V is switched on here: switch it off first (scripts/msi.sh off), so nothing "
              "writes its memory while this does")
        return 1
    elif what == "take-over" and len(args) == 2:
        print(json.dumps(take_over(Path(args[1]) / "mind.db", dev), indent=1))
    elif what == "merge" and len(args) == 3:
        print(json.dumps(merge(Path(args[1]) / "mind.db", args[2]), indent=1, default=str)[:4000])
    else:
        print(__doc__.split("\n\n")[-1])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
