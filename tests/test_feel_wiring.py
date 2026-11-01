"""The move check's place in the body: read from source, because server.py needs
the MSI's modules (cv2, torch) to import. What it must never do, who it tells,
and that the status line says it."""
import ast
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "avi_bot" / "dashboard" / "server.py"


def methods(*names):
    tree = ast.parse(SERVER.read_text())
    return [n for cls in ast.walk(tree)
            if isinstance(cls, ast.ClassDef) and cls.name == "Arm"
            for n in cls.body
            if isinstance(n, ast.FunctionDef) and n.name in names]


class NeverGetsInTheWay(unittest.TestCase):
    """The agreement with him: background, CPU only, never delays a move."""

    NAMES = ("feel_loop", "feel_step", "feel_measure")

    def test_the_thread_exists_with_its_methods(self):
        self.assertEqual(len(methods(*self.NAMES)), len(self.NAMES))
        self.assertIn('name="feel"', SERVER.read_text())

    def test_it_never_commands_holds_or_locks_the_arm(self):
        banned = {"set", "set_pose", "hold", "push", "play", "play_move", "perform",
                  "recall", "acquire", "arrive", "halt", "judged_move", "babble",
                  "snapshot"}
        for fn in methods(*self.NAMES):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, banned,
                                     f"{fn.name} calls {node.func.attr}")
                if isinstance(node, ast.With):
                    for item in node.items:
                        self.assertNotIn("survey_lock", ast.unparse(item.context_expr))
            src = ast.unparse(fn)
            self.assertNotIn("encoder", src)
            self.assertNotIn("_jepa_grid", src)

    def test_it_only_looks_at_the_survey_lock(self):
        text = "\n".join(ast.unparse(fn) for fn in methods(*self.NAMES))
        self.assertIn("survey_lock.locked()", text)

    def test_the_old_check_is_still_off_by_default(self):
        (fn,) = methods("check_moves")
        self.assertIn("False", ast.unparse(fn))


class TheMind(unittest.TestCase):
    def test_both_events_wake_the_mind(self):
        """QUIET_EVENTS is read from the mind's source, which is not touched."""
        tree = ast.parse((ROOT / "avi_home" / "mind.py").read_text())
        quiet = next(ast.literal_eval(n.value) for n in ast.walk(tree)
                     if isinstance(n, ast.Assign) and any(
                         isinstance(t, ast.Name) and t.id == "QUIET_EVENTS"
                         for t in n.targets))
        for kind in ("arm_not_moving", "arm_moving_again"):
            self.assertNotIn(kind, quiet)
            self.assertIn(f'"{kind}"', SERVER.read_text())

    def test_the_body_state_carries_a_compact_feel_entry(self):
        (fn,) = methods("body_state")
        self.assertIn("self.feel.brief()", ast.unparse(fn))


class TheStatusLine(unittest.TestCase):
    """Runs the served page's own status line in node, with a fake /avi."""

    HARNESS = r"""
const els = {};
const mk = id => els[id] || (els[id] = {id, textContent: "", hidden: false, style: {}, append() {}});
global.document = {
  querySelector: () => ({addEventListener() {}}),
  querySelectorAll: () => [{addEventListener() {}}, {addEventListener() {}}],
  getElementById: mk, createElement: () => ({append() {}, style: {}})};
let payload, tick;
global.fetch = async () => ({json: async () => payload});
global.setInterval = f => { tick = f; return 0; };
%s
(async () => {
  const out = [];
  for (const a of %s) {
    payload = a;
    await tick();
    out.push(els["avi-line"].textContent);
  }
  console.log(JSON.stringify(out));
})();
"""
    BASE = {"enabled": True, "mind": {"alive": True, "beat_s": 3}, "thoughts_left": 50,
            "used_today": 5, "reserved": 5, "last": None, "now": 1000,
            "hearing": "on", "senses": True, "arm": "ok", "held_s": 0}

    def page_script(self):
        text = SERVER.read_text()
        html = re.search(r'PAGE = b"""(.*?)"""', text, re.S).group(1)
        html = html.encode().decode("unicode_escape")
        return next(c.split("</script>")[0] for c in html.split("<script>")[1:]
                    if "async function line()" in c)

    def lines(self, *feels):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        payloads = [dict(self.BASE, feel=f) for f in feels]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "status.js"
            path.write_text(self.HARNESS % (self.page_script(), json.dumps(payloads)))
            r = subprocess.run([node, str(path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_it_says_how_many_moves_agree(self):
        (line,) = self.lines({"judged": 13, "agreed": 12, "cant_tell": 2,
                              "not_moving": False, "dead_run": 0})
        self.assertIn("Move check: 12 of 13 agree.", line)
        self.assertNotIn("Warning", line)

    def test_it_warns_plainly_when_the_arm_is_not_moving(self):
        (line,) = self.lines({"judged": 6, "agreed": 2, "cant_tell": 0,
                              "not_moving": True, "dead_run": 4})
        self.assertTrue(line.startswith("Warning: AVI's arm doesn't seem to be moving."))
        self.assertIn("The last 4 moves didn't change the camera picture.", line)

    def test_it_says_nothing_when_there_is_nothing_to_say(self):
        quiet, none, missing = self.lines(
            {"judged": 0, "agreed": 0, "cant_tell": 0, "not_moving": False,
             "dead_run": 0}, None, None)
        for line in (quiet, none, missing):
            self.assertNotIn("Move check", line)
        (dark,) = self.lines({"judged": 0, "agreed": 0, "cant_tell": 3,
                              "not_moving": False, "dead_run": 0})
        self.assertIn("can't tell", dark)

    def test_the_page_stays_ascii(self):
        text = SERVER.read_text()
        page = re.search(r'PAGE = b"""(.*?)"""', text, re.S).group(1)
        self.assertEqual([c for c in page if ord(c) > 127], [])


if __name__ == "__main__":
    unittest.main()
