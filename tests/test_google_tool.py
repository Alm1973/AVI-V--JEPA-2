"""His Google account, read-only, through fake services."""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "avi_home"))
import google_tool as G       # noqa: E402


class Call:
    def __init__(self, out, log, name, kw):
        self.out, self.log, self.name, self.kw = out, log, name, kw

    def execute(self):
        self.log.append((self.name, self.kw))
        return self.out(self.name, self.kw)


class Fake:
    """Any chain like service.users().messages().list(**kw).execute()."""
    def __init__(self, out, log, path=""):
        self.out, self.log, self.path = out, log, path

    def __getattr__(self, name):
        def step(**kw):
            path = f"{self.path}.{name}" if self.path else name
            return Call(self.out, self.log, path, kw) if kw else Fake(self.out, self.log, path)
        return step


def answers(path, kw):
    b64 = base64.urlsafe_b64encode(b"See you at 5 for robotics.").decode().rstrip("=")
    return {
        "users.messages.list": {"messages": [{"id": "m1"}]},
        "users.messages.get": {"snippet": "See you at 5", "payload": {
            "headers": [{"name": "From", "value": "coach@x.org"},
                        {"name": "Subject", "value": "Practice"}],
            "mimeType": "multipart/alternative",
            "parts": [{"mimeType": "text/html", "body": {"data": "PGI+"}},
                      {"mimeType": "text/plain", "body": {"data": b64}}]}},
        "files.list": {"files": [{"id": "d1", "name": "Essay draft",
                                  "mimeType": "application/vnd.google-apps.document"}]},
        "files.get": {"name": "Essay draft", "mimeType": "application/vnd.google-apps.document"},
        "files.export": b"Why robotics: I built AVI.",
        "events.list": {"items": [{"summary": "SAT", "start": {"dateTime": "2026-11-07T08:00"}}]},
        "files.create": {"id": "new1", "webViewLink": "https://docs.google.com/document/d/new1"},
        "documents.batchUpdate": {},
    }[path]


class GoogleTest(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.g = G.Google(tempfile.mkdtemp(), build=lambda n, v: Fake(answers, self.log),
                          media=lambda data, mimetype: ("upload", data, mimetype))

    def test_not_connected_says_how(self):
        self.assertIn("google-connect", G.Google(tempfile.mkdtemp()).run("calendar"))

    def test_mail_search_and_read(self):
        found = json.loads(self.g.run("gmail_search", query="from:coach"))
        self.assertEqual(found[0]["subject"], "Practice")
        self.assertEqual(self.log[0][1]["q"], "from:coach")
        mail = json.loads(self.g.run("gmail_read", id="m1"))
        self.assertEqual(mail["text"], "See you at 5 for robotics.")

    def test_a_doc_is_read_as_text(self):
        self.assertIn("Essay draft", self.g.run("drive_search", query="robot's"))
        self.assertIn("fullText contains 'robot\\'s'", self.log[0][1]["q"])
        self.assertIn("I built AVI", json.loads(self.g.run("drive_read", id="d1"))["text"])

    def test_calendar_and_bad_input(self):
        self.assertIn("SAT", self.g.run("calendar", days=7))
        self.assertIn("actions:", self.g.run("delete_everything"))
        self.assertIn("which", self.g.run("drive_read"))

    def test_it_reads_everything_but_writes_only_its_own_docs(self):
        writes = [s for s in G.SCOPES if not s.endswith("readonly")]
        self.assertEqual(writes, ["https://www.googleapis.com/auth/drive.file"])

    def test_it_makes_a_doc_and_adds_to_it(self):
        made = json.loads(self.g.run("doc_create", title="Cats", text="Cats are great."))
        self.assertEqual(made["id"], "new1")
        self.assertEqual(self.log[-1][1]["body"]["mimeType"], G.DOC_MIME)
        self.assertEqual(self.g.run("doc_append", id="new1", text="More."), "added")
        self.assertIn("which doc", self.g.run("doc_append", text="x"))
        self.assertIn("what should", self.g.run("doc_create", title="Empty"))


if __name__ == "__main__":
    unittest.main()
