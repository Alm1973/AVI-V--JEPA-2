"""What V may do outside itself, decided in code (Phase 6.2, 2026-11-14).

Every tool stays visible to V (tests/test_no_fixed_rules.py). This decides only whether
a call runs, waits for his approval as a draft, or is refused, and says why. Whatever the
prompt, a fetched page or an email says, the decision is made here.

Levels: L0 read local, L1 write in V's own space, L2 run code, L3 read the network,
L4 act outside. His decisions (2026-11-14, V_HANDOFF.md):
- email to his own address runs; to anyone else it is a draft (recipient, whole text);
- Drive: V makes, edits, organizes and shares its own files; sharing with anyone but him,
  or by link, is a draft with the exact access; deleting or changing a file V didn't make
  is a draft; nothing is hard-deleted;
- screen_act runs, but anything destructive, financial, account-security or irreversible
  (by its intent, its text or keys, or the words under the click) is a draft;
- people V sees: no identity hunting, sensitive traits or profiling (see curious.py);
  a thought on a question about someone it saw doesn't reach the network or anyone else;
- the digest is his: never sent or shared to anyone else.

A draft is single use and expires after a day. He approves it on the MSI with
`runtime.py approve <id>`; the mind then runs exactly those arguments once.
"""
import hashlib
import json
import os
import re
import time

DRAFT_S = 86400.0
AUDIT_KEEP_S = 90 * 86400.0
SCREEN_DAILY = 200
# Phase 6.4 (2026-11-29): a day's use per kind, counted from the audit over the last 24 h.
# His proposed numbers (V_HANDOFF.md, 6.4). Over one, the call is refused with when it frees.
BUDGETS = {
    "web reads": (("web_search", "web_fetch", "robot.weather"), "ran", 60),
    "code runs": (("python", "shell", "run_skill", "start_job"), "ran", 40),
    "drafts": (None, "drafted", 10),            # any tool's draft for his approval
}
# One table of how long each kind of call may take, in seconds (the values the tools
# already used; the tools read them from here).
TIMEOUTS = {"shell": 120.0, "python": 300.0, "web_fetch": 20.0, "web_search": 20.0,
            "screen": 60.0}
# Where the words under a click are looked for, around the point (OCR boxes start at
# their top-left corner, so a button's label is usually up and to the left of it).
NEAR_X, NEAR_Y = 220, 45

READ_LOCAL = {"recall", "look", "read_file", "email_read", "screen_read", "self_check",
              "robot_tools", "workshop"}
OWN_SPACE = {"remember", "forget", "lesson", "set_goal", "finish_goal", "plan", "defer", "task",
             "wonder", "project", "improve", "write_file", "wait", "say", "ask", "drop_skill", "reflect"}
RUN_CODE = {"python", "shell", "run_skill", "start_job", "stop_job", "set_alarm", "make_skill",
            "restart_self", "ask_claude"}
NETWORK = {"web_search", "web_fetch"}
# The body's starter tools that go online (2026-11-30 live check: "weather" reached
# open-meteo as an L1 "robot" call, outside the audit's L3 and the day's web budget).
# Gated and audited as "robot.<name>", a network read.
BODY_NETWORK = {"weather"}
OUTSIDE = {"email_send", "screen_act", "connect"}
GOOGLE_READ = {"me", "gmail_search", "gmail_read", "drive_search", "drive_read", "calendar"}
CONNECTOR_READ = re.compile(r"^(get|list|search|read|fetch|query|find|describe|show|lookup)", re.I)

RISKY = re.compile(
    r"\b(delet\w*|remov\w*|trash\w*|eras\w*|wip\w*|format\w*|uninstall\w*|discard\w*|"
    r"empty|destroy\w*|overwrit\w*|reset\w*|drop|"
    r"pay\w*|buy\w*|purchas\w*|order\w*|checkout|check out|transfer\w*|bank\w*|card|wallet|"
    r"donat\w*|subscri\w*|billing|invest\w*|trade|sell\w*|"
    r"password\w*|passcode|2fa|two.factor|otp|security|sign.?out|log.?out|recovery|"
    r"account settings|permissions?|admin\w*|credential\w*|token|api key|"
    r"send\w*|submit\w*|post\w*|publish\w*|confirm\w*|accept\w*|agree\w*|install\w*|"
    r"shut ?down|restart|close without saving|don'?t save)\b", re.I)
RISKY_KEYS = re.compile(r"^(shift\+del(ete)?|alt\+f4|ctrl\+enter|ctrl\+shift\+del(ete)?|"
                        r"del(ete)?|win\+l|ctrl\+alt\+del(ete)?)$", re.I)
DIGEST = re.compile(r"(^# (Digest|Week to) |^## Questions$|Questions still open: \d+|"
                    r"[\\/]digests[\\/])", re.M)
# Phase 6.3 (2026-11-29): what about him must not leave the machine. His own list lives in
# private.json in V's home (gitignored; he writes it on the MSI: {"terms": [...]}), plus
# what memory already holds: his address, and beliefs about him under these keys.
PRIVATE_FILE = "private.json"
PRIVATE_KEYS = re.compile(r"(email|phone|address|full_name|surname|birthday|birth_date|school|"
                          r"street|postcode|zip)", re.I)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)
ABOUT_HIM = ("him", "me", "shaurya", "his")


def level(name, args=None):
    args = args or {}
    if name in READ_LOCAL:
        return 0
    if name in OWN_SPACE:
        return 1
    if name in RUN_CODE:
        return 2
    if name in NETWORK or name.startswith("robot.") and name[6:] in BODY_NETWORK:
        return 3
    if name == "google":
        return 0 if args.get("action") in GOOGLE_READ else 4
    if name == "use_connector":
        return 3 if CONNECTOR_READ.match(str(args.get("tool") or "")) else 4
    if name in OUTSIDE:
        return 4
    return 1                     # the body's own tools: under its Phase 1-4 rules


def args_hash(args):
    return hashlib.sha256(json.dumps(args or {}, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Gate:
    def __init__(self, memory, home, clock=time.time, his_address=None, screen_lines=None):
        self.memory = memory
        self.home = os.path.abspath(home)
        self.clock = clock
        self._his_address = his_address        # () -> his address, or None
        self._screen_lines = screen_lines      # () -> OCR lines [{text, x, y}], or raise

    # --- who he is --------------------------------------------------------------
    def his(self):
        a = self.memory.get("his_email")
        if not a and self._his_address is not None:
            try:
                a = self._his_address()
            except Exception:
                a = None
            if a and EMAIL.match(str(a).strip()):
                self.memory.put("his_email", str(a).strip())
        return str(a or "").strip().lower() or None

    def to_him(self, to):
        to = str(to or "").strip().lower()
        return to in ABOUT_HIM or (self.his() is not None and to == self.his())

    # --- the decision -----------------------------------------------------------
    def check(self, name, args, personal=False):
        """("run" | "draft" | "refuse", level, reason)."""
        args = args or {}
        lv = level(name, args)
        decision, why = "run", ""
        if name == "write_file":
            decision, why = self._write_file(args)
        elif name == "email_send":
            decision, why = self._email(args)
        elif name == "google" and lv == 4:
            decision, why = self._google(args)
        elif name == "screen_act":
            decision, why = self._screen(args)
        elif name == "connect":
            decision, why = "draft", "a new connection to an outside service is his to approve"
        elif name == "use_connector" and lv == 4:
            decision, why = "draft", "a connector tool that may change something outside"
        if decision == "run" and lv == 3 and re.search(r"\b(face|unknown person)\s*\d+", json.dumps(args), re.I):
            decision, why = "refuse", "no searching for someone you saw: ask him who they are"
        if decision in ("run", "draft"):
            over = self.over_budget(name, decision)
            if over:
                decision, why = "refuse", over
        if decision != "refuse" and lv >= 3 and not self._to_his_own(name, args):
            hit = self.private_hit(args)
            if hit:
                decision, why = "refuse", (f"that holds something private about him ({hit}): it "
                                           "doesn't leave this machine. Leave it out, or ask him.")
        if personal and decision != "refuse" and (lv == 3 or decision == "draft"):
            decision, why = "refuse", ("this thought is on a question about someone you saw: "
                                       "it stays between you and him (no searching, nothing sent "
                                       "to anyone else). Ask him at a good moment.")
        return decision, lv, why

    def _write_file(self, args):
        path = os.path.abspath(os.path.join(self.home, str(args.get("path") or "")))
        shared = [os.path.abspath(p) for p in (self.memory.get("shared_folders") or [])]
        if any(path == r or path.startswith(r + os.sep) for r in [self.home] + shared):
            return "run", ""
        return "refuse", (f"{path} is outside your home ({self.home}) and the folders he shared; "
                          "write it inside your home")

    def _email(self, args):
        to, text = args.get("to"), f"{args.get('subject') or ''}\n{args.get('body') or ''}"
        if self.to_him(to):
            return "run", "to his own address"
        if DIGEST.search(text):
            return "refuse", "the digest is his only: it isn't sent to anyone else"
        if not EMAIL.match(str(to or "").strip()):
            return "run", ""               # the tool itself says it isn't an address
        return "draft", f"an email to {to}, not him: he sees the recipient and the whole text first"

    def _google(self, args):
        action, fid = args.get("action"), str(args.get("id") or "")
        mine = fid in set(self.memory.get("v_files") or [])
        if action in ("doc_append", "doc_edit") and fid and DIGEST.search(str(args.get("text") or "")):
            self.private(fid)
        if action == "share":
            to, role = str(args.get("to") or "").strip(), args.get("role") or "reader"
            if fid in set(self.memory.get("private_docs") or []) and not self.to_him(to):
                return "refuse", "that doc holds the digest, which is his only: it isn't shared"
            if self.to_him(to):
                return "run", "shared with him"
            who = "anyone with the link" if to.lower() in ("anyone", "link", "public") else to
            return "draft", f"sharing {fid} with {who} as {role}: he sees who and what access first"
        if action in ("doc_create", "folder"):
            return "run", "a new file of your own"
        if action == "trash":
            return ("run", "a file you made") if mine else (
                "draft", "trashing a file you didn't make: he approves first")
        if action in ("doc_append", "doc_edit", "move"):
            return ("run", "a file you made") if mine else (
                "draft", f"{action} on a file you didn't make: he approves first")
        return "draft", f"google {action}: not one of yours to do alone"

    def private(self, fid):
        p = list(self.memory.get("private_docs") or [])
        if fid not in p:
            self.memory.put("private_docs", p + [fid])

    def _screen(self, args):
        intent = str(args.get("intent") or "").strip()
        if len(intent.split()) < 2:
            return "refuse", ("say what you're doing and in which app (`intent`), e.g. "
                              "\"scroll the notes in Notepad\"")
        if self.screen_today() >= SCREEN_DAILY:
            return "refuse", f"{SCREEN_DAILY} screen actions today: that's the day's limit"
        action, text = str(args.get("action") or ""), str(args.get("text") or "")
        if action == "key" and RISKY_KEYS.match(text.strip()):
            return "draft", f"the key {text} can delete or close something: he approves first"
        hit = RISKY.search(intent) or (action == "type" and RISKY.search(text))
        if hit:
            return "draft", f"\"{hit.group(0)}\": it may delete, pay, touch security or send: he approves first"
        if action in ("click", "right_click", "key"):
            try:
                under = self.under(args.get("x"), args.get("y"))
            except Exception:
                return "draft", "couldn't read the screen to see what's there: he approves first"
            hit = RISKY.search(under)
            if hit:
                return "draft", f"\"{hit.group(0)}\" is on the screen there: he approves first"
        return "run", ""

    def under(self, x, y):
        """The words on the screen near the point (or the whole screen for a key)."""
        lines = self._screen_lines() if self._screen_lines else []
        if x is None or y is None:
            return " ".join(l["text"] for l in lines)
        return " ".join(l["text"] for l in lines if abs(l["x"] - int(x)) <= NEAR_X
                        and -NEAR_Y <= int(y) - l["y"] <= NEAR_Y)

    def private_terms(self):
        """(term, where it came from) for everything private about him, longest first."""
        out = []
        try:
            with open(os.path.join(self.home, PRIVATE_FILE), encoding="utf-8") as f:
                out += [(str(t).strip(), "his private list") for t in json.load(f).get("terms", [])]
        except (OSError, ValueError, AttributeError):
            pass
        if self.memory.get("his_email"):
            out.append((str(self.memory.get("his_email")), "his address"))
        try:
            for b in self.memory.beliefs(limit=500):
                if PRIVATE_KEYS.search(b["key"]) and len(str(b["value"])) <= 60:
                    out.append((str(b["value"]).strip().rstrip("."), b["key"].replace("_", " ")))
        except Exception:
            pass
        return sorted({(t, w) for t, w in out if len(t) >= 4}, key=lambda tw: -len(tw[0]))

    def private_hit(self, args):
        """Where the first private term in these arguments came from, or None."""
        text = json.dumps(args or {}, default=str).lower()
        for term, where in self.private_terms():
            if term.lower() in text:
                return where
        return None

    def _to_his_own(self, name, args):
        """To him, or kept in his own Drive: private about him is fine there."""
        if name == "email_send":
            return self.to_him(args.get("to"))
        if name == "google":
            return args.get("action") in ("doc_create", "doc_append", "doc_edit", "folder", "move") \
                or (args.get("action") == "share" and self.to_him(args.get("to")))
        return False

    def _budget_rows(self, tools, decision):
        day = self.clock() - 86400
        if tools is None:
            return self.memory._all("SELECT ts FROM audit WHERE decision=? AND ts > ? ORDER BY ts",
                                    (decision, day))
        marks = ",".join("?" * len(tools))
        return self.memory._all(f"SELECT ts FROM audit WHERE decision=? AND ts > ? AND tool IN ({marks}) "
                                "ORDER BY ts", (decision, day) + tuple(tools))

    def over_budget(self, name, decision):
        """Why this call is over a day's budget, or None."""
        for kind, (tools, counted, limit) in BUDGETS.items():
            if counted != {"run": "ran", "draft": "drafted"}[decision]:
                continue
            if tools is not None and name not in tools:
                continue
            rows = self._budget_rows(tools, counted)
            if len(rows) >= limit:
                frees = time.strftime("%H:%M", time.localtime(rows[len(rows) - limit][0] + 86400))
                return (f"{limit} {kind} in the last 24 hours: that's the day's limit. The next "
                        f"one frees at {frees}. Use what you have, or plan it for then.")
        return None

    def usage(self):
        """Each budget's use in the last 24 hours, for his status and the digest."""
        out = {kind: f"{len(self._budget_rows(tools, counted))}/{limit}"
               for kind, (tools, counted, limit) in BUDGETS.items()}
        out["screen actions"] = f"{self.screen_today()}/{SCREEN_DAILY}"
        return out

    def screen_today(self):
        day = self.clock() - 86400
        return self.memory._all("SELECT count(*) FROM audit WHERE tool='screen_act' AND "
                                "decision='ran' AND ts > ?", (day,))[0][0]

    # --- records ------------------------------------------------------------------
    def audit(self, name, lv, decision, why="", args=None, woke=None, approval=None):
        now = self.clock()
        self.memory._exec("INSERT INTO audit (ts, tool, level, decision, reason, args_hash, woke, "
                          "approval) VALUES (?,?,?,?,?,?,?,?)",
                          (now, name, lv, decision, (why or "")[:300], args_hash(args),
                           (woke or "")[:120], approval))

    def draft(self, name, args, why, woke=None):
        now = self.clock()
        cur = self.memory._exec(
            "INSERT INTO approvals (made, tool, args, why, state, expires, woke) "
            "VALUES (?,?,?,?,?,?,?)", (now, name, json.dumps(args, sort_keys=True), why[:300],
                                        "waiting", now + DRAFT_S, (woke or "")[:120]))
        return cur.lastrowid

    def expire(self):
        now = self.clock()
        self.memory._exec("UPDATE approvals SET state='expired', closed=? WHERE state IN "
                          "('waiting','approved') AND expires < ?", (now, now))
        self.memory._exec("DELETE FROM audit WHERE ts < ?", (now - AUDIT_KEEP_S,))

    def approved(self):
        """Drafts he approved and not yet run: each is taken once."""
        self.expire()
        rows = self.memory._all("SELECT id, tool, args FROM approvals WHERE state='approved' "
                                "ORDER BY id")
        out = []
        for i, tool, args in rows:
            took = self.memory._exec("UPDATE approvals SET state='used', closed=? WHERE id=? AND "
                                     "state='approved'", (self.clock(), i)).rowcount
            if took:
                out.append({"id": i, "tool": tool, "args": json.loads(args)})
        return out

    def result(self, i, text):
        self.memory._exec("UPDATE approvals SET result=? WHERE id=?", (str(text)[:600], i))


# --- his side: runtime.py approvals / approve / deny / audit ---------------------------
def listing(memory, clock=time.time):
    Gate(memory, ".", clock).expire()
    return [{"id": i, "tool": t, "args": json.loads(a), "why": w,
             "expires_in_h": round((e - clock()) / 3600, 1)}
            for i, t, a, w, e in memory._all(
                "SELECT id, tool, args, why, expires FROM approvals WHERE state='waiting' ORDER BY id")]


def decide(memory, i, yes, clock=time.time):
    Gate(memory, ".", clock).expire()
    row = memory._all("SELECT state FROM approvals WHERE id=?", (int(i),))
    if not row:
        return f"no draft {i}"
    if row[0][0] != "waiting":
        return f"draft {i} is {row[0][0]}: nothing done"
    memory._exec("UPDATE approvals SET state=?, closed=? WHERE id=? AND state='waiting'",
                 ("approved" if yes else "denied", clock(), int(i)))
    return (f"draft {i} approved: V runs it once, at its next tick" if yes
            else f"draft {i} denied: it won't run")


def recent(memory, n=30):
    return [{"ts": time.strftime("%m-%d %H:%M:%S", time.localtime(ts)), "tool": t, "level": lv,
             "decision": d, "why": r, "approval": a}
            for ts, t, lv, d, r, a in memory._all(
                "SELECT ts, tool, level, decision, reason, approval FROM audit ORDER BY id DESC "
                "LIMIT ?", (int(n),))]
