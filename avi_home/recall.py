"""Which memories to show: the ones that bear on what's being talked about, not only
the newest (Phase 2.3, 2026-11-10).

The prompt used to carry the 12 most recently updated beliefs (4 while talking), so a
fact from last week was gone exactly when he asked about it. Here each memory is
scored against his words and the conversation: rare shared words count for more
(as in BM25), his newest words count double, and a little is added for being recent.
A few of the newest are always kept, so something he told it a minute ago is there
even when the words don't match. No model and no index: a few hundred short texts.
"""
import math
import re

STOP = frozenset("""a an the and or but if so to of in on at for with from by as is are was were be been
am do does did have has had i you he she it we they me my your his her its our their this that these those
what which who when where why how not no yes can could would should will just about into than then there
here up down out over again very s t don""".split())
WORD = re.compile(r"[a-z0-9']+")


def stem(w):
    for end in ("'s", "ing", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[: -len(end)]
    return w


def tokens(text):
    return [stem(w) for w in WORD.findall((text or "").lower()) if w not in STOP and len(w) > 1]


def rank(items, text_of, query, newest="", limit=12, keep_recent=2, updated_of=None, now=None,
         scored=False):
    """`items` newest first. Up to `limit` of them: the `keep_recent` newest, then the
    best matches to `query` (+ `newest`, counted double). Each is returned with its
    score, as (item, score); with nothing to match on, simply the newest."""
    items = list(items)
    if len(items) <= limit and not scored:     # all of them fit: no need to choose
        return [(it, 0.0) for it in items]
    q = tokens(query) + tokens(newest) * 2
    docs = [tokens(text_of(it)) for it in items]
    if not q:
        return [(it, 0.0) for it in items[:limit]]
    n = len(docs)
    df = {}
    for d in docs:
        for w in set(d):
            df[w] = df.get(w, 0) + 1
    avg = sum(len(d) for d in docs) / max(1, n)
    qf = {}
    for w in q:
        qf[w] = qf.get(w, 0) + 1
    scored = []
    for i, (it, d) in enumerate(zip(items, docs)):
        s = 0.0
        if d:
            for w, k in qf.items():
                f = d.count(w)
                if f:
                    idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                    s += min(k, 2) * idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / avg))
        if s and updated_of is not None and now is not None:
            age_days = max(0.0, (now - (updated_of(it) or 0)) / 86400.0)
            s *= 1.0 + 0.15 / (1.0 + age_days)          # a small nudge to the fresher of two
        scored.append((s, i, it))
    keep = {i for _, i, _ in scored[:keep_recent]}
    best = sorted((x for x in scored if x[1] not in keep and x[0] > 0), key=lambda x: (-x[0], x[1]))
    for s, i, _ in best[: max(0, limit - len(keep))]:
        keep.add(i)
    for s, i, _ in scored:                               # room left: fill with the newest
        if len(keep) >= limit:
            break
        keep.add(i)
    return [(it, s) for s, i, it in scored if i in keep]


def age(now, ts):
    """ "today", "3 days ago", "5 weeks ago": how old a memory is, in his words."""
    if not ts:
        return "undated"
    d = (now - ts) / 86400.0
    if d < 1:
        return "today"
    if d < 14:
        return f"{int(d)} day{'s' if int(d) != 1 else ''} ago"
    return f"{int(d // 7)} weeks ago"
