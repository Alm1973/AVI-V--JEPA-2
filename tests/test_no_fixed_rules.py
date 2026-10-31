"""His design rule: AVI reasons from experience. No time windows, no speak-up caps,
no tool whitelist, in any part of it. This fails if one comes back.

Measuring settings (how long a silence ends a sentence) are fine: they decide what
AVI perceives. These decide what it does.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANNED = [
    r"\bQUIET_FROM\b", r"\bQUIET_TO\b", r"quiet_hours", r"is_quiet_hours", r"should_play",
    r"energy_for_hour", r"MAX_REMARKS", r"REMARKS_PER_DAY", r"BehaviourSelector",
    r"BreakCoach", r"EVENING_HOUR", r"CHECK_HOURS", r"\.heads_up\b", r"\.rundown\b",
    r"scan_policy", r"desk_scan_every_min",
]
ALLOWED_TOOLS_WORDS = [r"\bALLOWED_TOOLS\b", r"\bTOOL_WHITELIST\b", r"\bwhitelisted_tools\b"]


def code():
    for folder in ("avi_bot", "avi_home"):
        for path in (ROOT / folder).rglob("*.py"):
            yield path


class NoFixedRules(unittest.TestCase):
    def test_no_time_windows_or_caps_come_back(self):
        found = []
        for path in code():
            text = path.read_text(encoding="utf-8")
            for pattern in BANNED:
                if re.search(pattern, text):
                    found.append(f"{path.relative_to(ROOT)}: {pattern}")
        self.assertEqual(found, [])

    def test_the_mind_has_no_tool_whitelist(self):
        for path in (ROOT / "avi_home").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for pattern in ALLOWED_TOOLS_WORDS:
                self.assertIsNone(re.search(pattern, text), f"{path}: {pattern}")

    def test_the_minds_tools_include_a_shell(self):
        text = (ROOT / "avi_home" / "tools.py").read_text(encoding="utf-8")
        for name in ('"shell"', '"python"', '"web_fetch"', '"screen_act"', '"make_skill"',
                     '"connect"'):
            self.assertIn(name, text)

    def test_the_mind_only_uses_the_clock_as_a_fact(self):
        """The hour goes into what it reads and its models, and into no `if`."""
        for path in (ROOT / "avi_home").rglob("*.py"):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\bif\b.*(tm_hour|\.hour\b|\bhour\b)", line):
                    self.assertIn("state.py", str(path), f"{path}:{n}: {line}")
                    self.assertIn("part_of_day", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
