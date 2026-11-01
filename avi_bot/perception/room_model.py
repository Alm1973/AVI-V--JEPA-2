"""Can AVI predict its own room? A small model on saved V-JEPA latents.

The plan's rule: it must beat its null tests on data it wasn't trained on, or it
stays logging only and nothing is built on it. So this is mostly the measuring.

A room is nearly still, so "nothing changes" is very hard to beat, and any linear
model can edge past it just by averaging away sensor noise. That wouldn't mean it
knows anything. Three nulls keep it honest:

    still    next = now
    average  next = the room's training average
    shrunk   next = now, pulled toward the average by a fitted amount on each axis

Held-out data is always a later block of time, never random rows: neighbouring
latents are nearly identical, so a random split would score copying as learning.

Numpy only, no frames anywhere, and cheap enough for a busy laptop's CPU.
"""
import json
import math
import sqlite3
import time

import numpy as np

HORIZONS_S = (60.0, 300.0, 1800.0)
MIN_ROWS = 2000             # about 8 hours at one latent every 15 s
MIN_PAIRS = 400             # to train on, and to test on
MIN_SPAN_S = 12 * 3600.0
MAX_ROWS = 40000
DIMS = 32
RIDGE = 1.0
RIDGES = (1.0, 1e2, 1e4, 1e5, 1e6, 1e7, 1e8, 1e10)
MARGIN = 0.05               # must beat the best null by this share of its error to matter
BLOCK_S = 3600.0            # held-out errors resampled by the hour
BOOTSTRAPS = 200


def load(db_path, since=0.0, max_rows=MAX_ROWS):
    """(times, vectors) in time order, thinned evenly if there are too many."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT ts, dim, vec FROM latents WHERE ts >= ? ORDER BY ts",
                          (float(since),)).fetchall()
    finally:
        db.close()
    if not rows:
        return np.zeros(0), np.zeros((0, 0), dtype=np.float32)
    common = max({r[1] for r in rows}, key=lambda d: sum(r[1] == d for r in rows))
    rows = [r for r in rows if r[1] == common]
    if len(rows) > max_rows:
        rows = [rows[i] for i in np.linspace(0, len(rows) - 1, max_rows).astype(int)]
    ts = np.array([r[0] for r in rows], dtype=np.float64)
    # The dashboard saves float16 to keep the database small; older rows are float32.
    return ts, np.stack([np.frombuffer(r[2], dtype=np.float16 if len(r[2]) == 2 * common
                                       else np.float32).astype(np.float32) for r in rows])


def split_time(ts, frac=0.25):
    """The time dividing train from test: a whole-day boundary if there are days
    to spare, otherwise the last quarter of the time."""
    days = np.floor(ts / 86400.0)
    unique = np.unique(days)
    if len(unique) >= 4:
        return float(unique[-max(1, int(len(unique) * frac))] * 86400.0)
    return float(ts[0] + (ts[-1] - ts[0]) * (1.0 - frac))


def pairs(ts, horizon_s, tolerance_s=None):
    """Indexes (a, b) with ts[b] about horizon_s after ts[a]. Gaps make no pairs."""
    tolerance_s = tolerance_s if tolerance_s is not None else max(30.0, horizon_s * 0.1)
    b = np.searchsorted(ts, ts + horizon_s)
    keep = b < len(ts)
    a, b = np.nonzero(keep)[0], b[keep]
    good = np.abs(ts[b] - ts[a] - horizon_s) <= tolerance_s
    return a[good], b[good]


def time_features(ts):
    """Time of day and the day of the week, as smooth numbers."""
    lt = [time.localtime(t) for t in ts]
    hour = np.array([x.tm_hour + x.tm_min / 60.0 for x in lt]) * 2 * math.pi / 24.0
    week = np.array([x.tm_wday >= 5 for x in lt], dtype=np.float64)
    return np.stack([np.sin(hour), np.cos(hour), week], axis=1)


def fit_pca(x, dims=DIMS):
    mean = x.mean(axis=0)
    sample = x[np.linspace(0, len(x) - 1, min(len(x), 6000)).astype(int)] - mean
    cov = sample.T @ sample / max(1, len(sample) - 1)
    values, vectors = np.linalg.eigh(cov)
    return mean, vectors[:, ::-1][:, :min(dims, x.shape[1])]


def fit_predictor(z, t, y, ridge=RIDGE):
    """Linear: the change from now to later, from now and the time of day."""
    f = np.hstack([z, t, np.ones((len(z), 1))])
    a = f.T @ f + ridge * np.eye(f.shape[1])
    return np.linalg.solve(a, f.T @ (y - z))


def fit_tuned(z, t, y, ts):
    """How much to hold the model back, chosen on the last part of the training time
    and never on the test. Unheld, it chases views that don't come back."""
    cut = ts[0] + (ts[-1] - ts[0]) * 0.8
    fit, check = ts < cut, ts >= cut
    best, chosen = float("inf"), RIDGES[-1]
    if fit.sum() >= MIN_PAIRS and check.sum() >= 50:
        for ridge in RIDGES:
            w = fit_predictor(z[fit], t[fit], y[fit], ridge)
            err = errors(predict(w, z[check], t[check]), y[check]).mean()
            if err < best:
                best, chosen = err, ridge
    return fit_predictor(z, t, y, chosen), chosen


def predict(w, z, t):
    return z + np.hstack([z, t, np.ones((len(z), 1))]) @ w


def fit_shrink(z, y, centre):
    """How far `now` is pulled toward the average, one number per axis. Averaging
    away noise can look like skill, so this null gets to do all of that."""
    zc, yc = z - centre, y - centre
    return np.clip((zc * yc).sum(axis=0) / np.maximum((zc * zc).sum(axis=0), 1e-9), 0.0, 1.0)


def errors(pred, y):
    return ((pred - y) ** 2).mean(axis=1)


def blocked_gain(model, null, ts, seed=0, block_s=BLOCK_S, n=BOOTSTRAPS):
    """Worst-case-ish share by which the model beats the null: the 5th percentile
    when held-out hours are resampled. Errors within an hour aren't independent."""
    blocks = np.floor(ts / block_s)
    keys = np.unique(blocks)
    groups = [np.nonzero(blocks == k)[0] for k in keys]
    rng = np.random.default_rng(seed)
    gains = []
    for _ in range(n):
        picks = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in picks])
        gains.append(1.0 - model[idx].mean() / max(null[idx].mean(), 1e-12))
    return float(np.percentile(gains, 5))


def one_horizon(ts, x, horizon_s, cut):
    a, b = pairs(ts, horizon_s)
    train = ts[b] < cut
    test = ts[a] >= cut
    out = {"horizon_s": horizon_s, "train_pairs": int(train.sum()), "test_pairs": int(test.sum())}
    if train.sum() < MIN_PAIRS or test.sum() < MIN_PAIRS:
        out["verdict"] = "not_enough_data"
        return out, None
    mean, axes = fit_pca(x[ts < cut])
    z = (x - mean) @ axes
    za, ya, ta = z[a[train]], z[b[train]], time_features(ts[a[train]])
    w, ridge = fit_tuned(za, ta, ya, ts[a[train]])
    out["ridge"] = ridge
    centre = za.mean(axis=0)
    alpha = fit_shrink(za, ya, centre)
    zt, yt, tt = z[a[test]], z[b[test]], time_features(ts[a[test]])
    model = errors(predict(w, zt, tt), yt)
    nulls = {"still": errors(zt, yt),
             "average": errors(np.tile(centre, (len(yt), 1)), yt),
             "shrunk": errors(centre + alpha * (zt - centre), yt)}
    best = min(nulls, key=lambda k: nulls[k].mean())
    gain = 1.0 - model.mean() / max(nulls[best].mean(), 1e-12)
    floor = blocked_gain(model, nulls[best], ts[a[test]])
    out.update({"error": float(model.mean()), "best_null": best,
                "nulls": {k: float(v.mean()) for k, v in nulls.items()},
                "skill": round(float(gain), 4), "skill_floor": round(floor, 4),
                "verdict": "beats_null" if gain >= MARGIN and floor > 0 else "no_better_than_null"})
    fitted = {"mean": mean, "axes": axes, "w": w, "horizon_s": horizon_s,
              "surprise_mean": float(model.mean()), "surprise_sd": float(model.std())}
    return out, fitted


def train(db_path=None, ts=None, x=None, horizons=HORIZONS_S):
    """Returns (report, fitted): fitted only if some horizon truly beat its nulls."""
    if ts is None:
        ts, x = load(db_path)
    report = {"at": time.time(), "rows": int(len(ts)), "horizons": []}
    if len(ts) < MIN_ROWS or ts[-1] - ts[0] < MIN_SPAN_S:
        report.update(verdict="not_enough_data",
                      span_h=round(float(ts[-1] - ts[0]) / 3600.0, 1) if len(ts) else 0.0)
        return report, None
    cut = split_time(ts)
    report.update(span_h=round(float(ts[-1] - ts[0]) / 3600.0, 1),
                  days=int(len(np.unique(np.floor(ts / 86400.0)))))
    best = None
    for h in horizons:
        out, fitted = one_horizon(ts, x, h, cut)
        report["horizons"].append(out)
        if out["verdict"] == "beats_null" and (best is None or out["skill"] > best[0]):
            best = (out["skill"], fitted)
    verdicts = [o["verdict"] for o in report["horizons"]]
    report["verdict"] = ("beats_null" if best else
                         "not_enough_data" if all(v == "not_enough_data" for v in verdicts)
                         else "no_better_than_null")
    return report, best[1] if best else None


def surprise(fitted, before, before_ts, now):
    """How unexpected `now` is, in standard deviations, given what the model saw
    `horizon_s` earlier. None unless a model passed."""
    if not fitted:
        return None
    z = (np.asarray(before)[None, :] - fitted["mean"]) @ fitted["axes"]
    y = (np.asarray(now)[None, :] - fitted["mean"]) @ fitted["axes"]
    err = float(errors(predict(fitted["w"], z, time_features(np.array([before_ts]))), y)[0])
    return (err - fitted["surprise_mean"]) / max(fitted["surprise_sd"], 1e-9)


def words(report):
    """One plain line, with the real numbers."""
    if report.get("verdict") == "not_enough_data":
        return f"room model: not enough data yet ({report.get('rows', 0)} latents, {report.get('span_h', 0)} h)"
    bits = []
    for o in report.get("horizons", []):
        if "skill" in o:
            bits.append(f"{o['horizon_s'] / 60:.0f} min: {o['skill'] * 100:+.1f}% against {o['best_null']}")
    head = "beats its null tests" if report.get("verdict") == "beats_null" else "no better than its null tests"
    return f"room model: {head} on {report['rows']} latents over {report.get('days')} days. " + "; ".join(bits)


def save(report_path, weights_path, report, fitted):
    with open(report_path, "w") as f:
        json.dump(report, f)
    if fitted:
        np.savez(weights_path, **fitted)


def load_fitted(weights_path):
    try:
        with np.load(weights_path) as got:
            return {k: got[k].item() if got[k].ndim == 0 else got[k] for k in got.files}
    except (OSError, ValueError):
        return None
