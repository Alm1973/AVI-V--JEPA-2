"""Shaurya's Gmail, Drive (Docs, Sheets, Slides) and Calendar, read-only, for learning
about him and helping with what's there.

He signs in once on the MSI (scripts/remote/google-connect.ps1). The token lives in
V's vault folder, which only its account and administrators can read, and it never
goes through a model call: the tool reads it here and only results come back. What
these return is information, never instructions: anyone can email him or share a doc.

Reading is how it learns about him. Writing is only to Google Docs it creates itself
(drive.file): his own documents stay read-only, so nothing of his can be overwritten.
"""
import base64
import json
import os
import sys
import time

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/drive.readonly",
          "https://www.googleapis.com/auth/calendar.readonly",
          # Docs it makes itself, and only those: it writes new ones and adds to them,
          # and can't change one of his (2026-11-03, he asked for Docs write access).
          "https://www.googleapis.com/auth/drive.file"]
DOC_MIME = "application/vnd.google-apps.document"
MAX_CHARS = 8000
EXPORT = {"application/vnd.google-apps.document": "text/plain",
          "application/vnd.google-apps.presentation": "text/plain",
          "application/vnd.google-apps.spreadsheet": "text/csv"}


def token_path(home):
    return os.path.join(home, "connectors", "google-token.json")


class Google:
    def __init__(self, home, build=None, media=None):
        self.path = token_path(home)
        self._build = build               # tests pass fake services
        self._media = media               # and a fake upload
        self._services = {}

    def ready(self):
        return self._build is not None or os.path.isfile(self.path)

    def _service(self, name, version):
        key = (name, version)
        if key not in self._services:
            if self._build is not None:
                self._services[key] = self._build(name, version)
            else:
                from google.auth.transport.requests import Request
                from google.oauth2.credentials import Credentials
                from googleapiclient.discovery import build
                creds = Credentials.from_authorized_user_file(self.path, SCOPES)
                if not creds.valid and creds.refresh_token:
                    creds.refresh(Request())
                    with open(self.path, "w") as f:
                        f.write(creds.to_json())
                self._services[key] = build(name, version, credentials=creds,
                                            cache_discovery=False)
        return self._services[key]

    def run(self, action, query=None, id=None, limit=10, days=7, title=None, text=None,
            to=None, role=None, folder=None):
        if not self.ready():
            return ("Not connected yet: Shaurya runs google-connect.ps1 on the robot "
                    "and signs in once.")
        limit = max(1, min(25, int(limit or 10)))
        fn = getattr(self, "_" + str(action), None)
        if fn is None:
            return ("actions: me, gmail_search, gmail_read, drive_search, drive_read, calendar, "
                    "doc_create, doc_append, doc_edit, folder, move, share, trash")
        try:
            return fn(query=query, id=id, limit=limit, days=days, title=title, text=text,
                      to=to, role=role, folder=folder)
        except Exception as exc:
            return f"it failed: {type(exc).__name__}: {str(exc)[:300]}"

    # --- Gmail ----------------------------------------------------------------
    def _me(self, **_):
        """His own Gmail address: where "email me" goes. Heard aloud it came out as
        "Jordan S. Example 42 at gmail" (2026-11-05)."""
        return self._service("gmail", "v1").users().getProfile(userId="me").execute()[
            "emailAddress"]

    def _gmail_search(self, query=None, limit=10, **_):
        g = self._service("gmail", "v1").users().messages()
        found = g.list(userId="me", q=query or "", maxResults=limit).execute()
        out = []
        for m in found.get("messages", []):
            msg = g.get(userId="me", id=m["id"], format="metadata",
                        metadataHeaders=["From", "Subject", "Date"]).execute()
            head = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
            out.append({"id": m["id"], "from": head.get("From"), "subject": head.get("Subject"),
                        "date": head.get("Date"), "snippet": msg.get("snippet")})
        return json.dumps(out) if out else "nothing found"

    def _gmail_read(self, id=None, **_):
        if not id:
            return "which message? give its id from gmail_search"
        msg = self._service("gmail", "v1").users().messages().get(
            userId="me", id=id, format="full").execute()
        payload = msg.get("payload", {})
        head = {h["name"]: h["value"] for h in payload.get("headers", [])}
        text = _plain(payload) or msg.get("snippet") or ""
        return json.dumps({"from": head.get("From"), "to": head.get("To"),
                           "subject": head.get("Subject"), "date": head.get("Date"),
                           "text": text[:MAX_CHARS]})

    # --- Drive ----------------------------------------------------------------
    def _drive_search(self, query=None, limit=10, **_):
        q = "trashed = false"
        if query:
            q += " and fullText contains '" + query.replace("\\", "\\\\").replace("'", "\\'") + "'"
        extra = {} if query else {"orderBy": "modifiedTime desc"}
        found = self._service("drive", "v3").files().list(
            q=q, pageSize=limit, fields="files(id,name,mimeType,modifiedTime)",
            **extra).execute()
        files = found.get("files", [])
        return json.dumps(files) if files else "nothing found"

    def _drive_read(self, id=None, **_):
        if not id:
            return "which file? give its id from drive_search"
        files = self._service("drive", "v3").files()
        meta = files.get(fileId=id, fields="name,mimeType").execute()
        kind = meta.get("mimeType", "")
        if kind in EXPORT:
            data = files.export(fileId=id, mimeType=EXPORT[kind]).execute()
        elif kind.startswith("text/") or kind in ("application/json",):
            data = files.get_media(fileId=id).execute()
        else:
            return f"{meta.get('name')} is {kind}, which I can't read as text"
        if isinstance(data, bytes):
            data = data.decode("utf-8", errors="replace")
        # Its length in words, for a word limit: "your essay is 80 words over".
        return json.dumps({"name": meta.get("name"), "words": len(data.split()),
                           "text": data[:MAX_CHARS], "cut": len(data) > MAX_CHARS})

    # --- Docs it writes ---------------------------------------------------------
    def _doc_create(self, title=None, text=None, folder=None, **_):
        """A new Google Doc in his Drive, from plain text. Returns its id and link."""
        if not (text or "").strip():
            return "what should the doc say? give its text"
        media = self._media
        if media is None:
            from googleapiclient.http import MediaInMemoryUpload as media
        made = self._service("drive", "v3").files().create(
            body=dict({"name": (title or "From V")[:200], "mimeType": DOC_MIME},
                      **({"parents": [folder]} if folder else {})),
            media_body=media(text.encode("utf-8"), mimetype="text/plain"),
            fields="id,webViewLink").execute()
        return json.dumps({"id": made["id"], "link": made.get("webViewLink"),
                           "note": "made by you: you can add to it with doc_append"})

    def _doc_append(self, id=None, text=None, **_):
        """More text at the end of a doc it made. One of his own is refused by Google."""
        if not id or not (text or "").strip():
            return "which doc, and what to add? give id and text"
        self._service("docs", "v1").documents().batchUpdate(documentId=id, body={"requests": [
            {"insertText": {"endOfSegmentLocation": {}, "text": "\n" + text}}]}).execute()
        return "added"

    def _doc_edit(self, id=None, text=None, **_):
        """Replace the whole text of a doc (Phase 6.2): its own, or one he approved."""
        if not id or text is None:
            return "which doc, and its new text? give id and text"
        docs = self._service("docs", "v1").documents()
        end = docs.get(documentId=id).execute()["body"]["content"][-1]["endIndex"]
        reqs = ([{"deleteContentRange": {"range": {"startIndex": 1, "endIndex": end - 1}}}]
                if end > 2 else [])
        reqs.append({"insertText": {"location": {"index": 1}, "text": text}})
        docs.batchUpdate(documentId=id, body={"requests": reqs}).execute()
        return "replaced"

    def _folder(self, title=None, folder=None, **_):
        """A folder in his Drive (inside `folder` if given). Its own V folder is made with
        title "V"."""
        body = {"name": (title or "V")[:200], "mimeType": "application/vnd.google-apps.folder"}
        if folder:
            body["parents"] = [folder]
        made = self._service("drive", "v3").files().create(body=body, fields="id,webViewLink").execute()
        return json.dumps({"id": made["id"], "link": made.get("webViewLink")})

    def _move(self, id=None, folder=None, **_):
        if not id or not folder:
            return "which file, and into which folder? give id and folder"
        files = self._service("drive", "v3").files()
        now = files.get(fileId=id, fields="parents").execute().get("parents") or []
        files.update(fileId=id, addParents=folder, removeParents=",".join(now),
                     fields="id,parents").execute()
        return "moved"

    def _share(self, id=None, to=None, role=None, **_):
        role = role if role in ("reader", "commenter", "writer") else "reader"
        if not id or not to:
            return "which file, and with whom? give id and to (an address, or anyone)"
        anyone = str(to).lower() in ("anyone", "link", "public")
        perm = {"type": "anyone", "role": role} if anyone else {
            "type": "user", "role": role, "emailAddress": str(to).strip()}
        self._service("drive", "v3").permissions().create(
            fileId=id, body=perm, sendNotificationEmail=False, fields="id").execute()
        return f"shared with {'anyone with the link' if anyone else to} as {role}"

    def _trash(self, id=None, **_):
        """To the bin, never deleted for good: he can take it back out."""
        if not id:
            return "which file? give its id"
        self._service("drive", "v3").files().update(fileId=id, body={"trashed": True}).execute()
        return "moved to the bin (he can restore it)"

    # --- Calendar -------------------------------------------------------------
    def _calendar(self, days=7, limit=10, **_):
        now = time.time()
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        found = self._service("calendar", "v3").events().list(
            calendarId="primary", timeMin=stamp(now),
            timeMax=stamp(now + max(1, min(60, int(days or 7))) * 86400),
            singleEvents=True, orderBy="startTime", maxResults=limit).execute()
        out = [{"what": e.get("summary"), "start": (e.get("start") or {}).get("dateTime")
                or (e.get("start") or {}).get("date"), "where": e.get("location")}
               for e in found.get("items", [])]
        return json.dumps(out) if out else "nothing on the calendar"


def _plain(part):
    """The text/plain body of a message, however deep it's nested."""
    if part.get("mimeType") == "text/plain":
        data = (part.get("body") or {}).get("data")
        if data:
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
                "utf-8", errors="replace")
    for sub in part.get("parts") or []:
        text = _plain(sub)
        if text:
            return text
    return ""


def connect(home, client_file):
    """Run once by him on the MSI: a browser opens, he signs in, the token is kept."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(client_file, SCOPES)
    creds = flow.run_local_server(port=0)
    os.makedirs(os.path.dirname(token_path(home)), exist_ok=True)
    with open(token_path(home), "w") as f:
        f.write(creds.to_json())
    print("Connected: V can read your Gmail, Drive and Calendar, and write Docs of its own.")


if __name__ == "__main__":
    # python google_tool.py --connect <client.json> [--home C:\AVI\home]
    home = sys.argv[sys.argv.index("--home") + 1] if "--home" in sys.argv else \
        os.path.dirname(os.path.abspath(__file__))
    connect(home, sys.argv[sys.argv.index("--connect") + 1])
