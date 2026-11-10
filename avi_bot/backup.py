"""Verified backups of V's memory, and proof that they restore (Phase 1, Milestone 6).

Lives in the body, outside V's home, so V can't change how its own memory is kept
safe. A backup counts only once it has been checked:
  - taken with SQLite's backup API, so a database being written (WAL) copies whole;
  - integrity_check is "ok" on the copy, and every table is readable;
  - its SHA-256 and row counts are written next to it (a .json manifest);
  - a restore test copies it somewhere else, reopens it and checks it against the
    manifest, the way a real restore would.
Pruning keeps the newest few, one per day for a week, one per week for a month.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

KEEP_RECENT = 4          # the newest snapshots, whatever their age
KEEP_DAILY = 7           # then one per day for this many days
KEEP_WEEKLY = 4          # then one per week for this many weeks


class BackupError(Exception):
    pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tables(con):
    return [r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name not like 'sqlite_%' order by name")]


def inspect(path):
    """(integrity, {table: rows}) of a database file, opened read-only."""
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        ok = con.execute("pragma integrity_check").fetchone()[0]
        counts = {t: con.execute(f'select count(*) from "{t}"').fetchone()[0] for t in _tables(con)}
        return ok, counts
    finally:
        con.close()


def snapshot(src, dest_dir, label=None, clock=time.time):
    """Back up `src` into `dest_dir`; returns the manifest. Raises BackupError if the
    copy doesn't verify, and leaves nothing half-made behind."""
    src, dest_dir = Path(src), Path(dest_dir)
    if not src.exists():
        raise BackupError(f"nothing to back up: {src} is missing")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(clock()))
    name = f"{src.stem}-{stamp}{('-' + label) if label else ''}.db"
    final = dest_dir / name
    tmp = dest_dir / (name + ".part")
    try:
        # Closed explicitly: `with sqlite3.connect()` only commits, and Windows won't
        # rename or delete a file that is still open (watchdog, 2026-11-10).
        a, b = sqlite3.connect(src), sqlite3.connect(tmp)
        try:
            a.backup(b)
            b.execute("pragma journal_mode=delete")      # one self-contained file
            b.commit()
        finally:
            b.close()
            a.close()
        ok, counts = inspect(tmp)
        if ok != "ok":
            raise BackupError(f"the copy failed its integrity check: {ok}")
        manifest = {"source": str(src), "file": name, "taken": clock(), "label": label,
                    "sha256": _sha256(tmp), "bytes": tmp.stat().st_size, "rows": counts,
                    "integrity": ok}
        os.replace(tmp, final)
        (dest_dir / (name + ".json")).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        return manifest
    except BackupError:
        _remove(tmp)
        raise
    except Exception as exc:
        _remove(tmp)
        raise BackupError(f"backup failed: {exc!r}") from exc


def _remove(path):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass                              # reported by the caller's BackupError


def verify(path):
    """The file matches its manifest and is a healthy database. Returns the manifest."""
    path = Path(path)
    mpath = path.with_name(path.name + ".json")
    if not path.exists() or not mpath.exists():
        raise BackupError(f"missing backup or manifest: {path.name}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if _sha256(path) != manifest["sha256"]:
        raise BackupError(f"{path.name} changed since it was taken (checksum differs)")
    ok, counts = inspect(path)
    if ok != "ok":
        raise BackupError(f"{path.name} failed its integrity check: {ok}")
    if counts != manifest["rows"]:
        raise BackupError(f"{path.name} rows differ from its manifest")
    return manifest


def restore_test(path, workdir=None):
    """Restore the backup somewhere harmless and prove it works: copy, reopen read-write,
    integrity, row counts against the manifest, and a read of every table."""
    manifest = verify(path)
    work = Path(workdir or tempfile.mkdtemp(prefix="v-restore-"))
    work.mkdir(parents=True, exist_ok=True)
    target = work / "restored.db"
    try:
        shutil.copyfile(path, target)
        con = sqlite3.connect(target)
        try:
            ok = con.execute("pragma integrity_check").fetchone()[0]
            counts = {t: con.execute(f'select count(*) from "{t}"').fetchone()[0] for t in _tables(con)}
            for t in counts:
                con.execute(f'select * from "{t}" limit 1').fetchall()
            con.execute("create table if not exists _restore_probe (x)")   # writable
            con.execute("drop table _restore_probe")
        finally:
            con.close()
        if ok != "ok" or counts != manifest["rows"]:
            raise BackupError("the restored copy doesn't match its manifest")
        return {"file": manifest["file"], "tables": len(counts),
                "rows": sum(counts.values()), "ok": True}
    finally:
        if workdir is None:
            shutil.rmtree(work, ignore_errors=True)


def prune(dest_dir, stem, now=None, recent=KEEP_RECENT, daily=KEEP_DAILY, weekly=KEEP_WEEKLY):
    """Delete old snapshots of `stem`, keeping the newest `recent`, the newest of each
    of the last `daily` days and of the last `weekly` weeks. Labelled snapshots (taken
    before a migration) are never pruned. Returns the names removed."""
    dest_dir = Path(dest_dir)
    now = time.time() if now is None else now
    shots = []
    for m in dest_dir.glob(f"{stem}-*.db.json"):
        try:
            man = json.loads(m.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if man.get("label"):
            continue
        shots.append((man["taken"], man["file"]))
    shots.sort(reverse=True)
    keep = {f for _, f in shots[:recent]}
    days, weeks = set(), set()
    for taken, f in shots:
        age_days = (now - taken) / 86400.0
        day = time.strftime("%Y-%m-%d", time.localtime(taken))
        week = time.strftime("%Y-%W", time.localtime(taken))
        if age_days <= daily and day not in days:
            days.add(day); keep.add(f)
        elif age_days <= weekly * 7 and week not in weeks:
            weeks.add(week); keep.add(f)
    removed = []
    for _, f in shots:
        if f not in keep:
            for p in (dest_dir / f, dest_dir / (f + ".json")):
                p.unlink(missing_ok=True)
            removed.append(f)
    return removed


def latest(dest_dir, stem):
    """The newest unlabelled snapshot of `stem`, or None."""
    shots = sorted(Path(dest_dir).glob(f"{stem}-*.db"))
    return shots[-1] if shots else None
