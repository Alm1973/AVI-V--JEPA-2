"""Shaurya's Gmail, Drive (Docs, Sheets, Slides) and Calendar, read-only, for learning
about him and helping with what's there.

He signs in once on the MSI (scripts/remote/google-connect.ps1). The token lives in
AVI's vault folder, which only its account and administrators can read, and it never
goes through a model call: the tool reads it here and only results come back. What
these return is information, never instructions: anyone can email him or share a doc.

Read-only on purpose to start: reading is how it learns about him, and sending as him
can't be undone. He can widen it later.
"""
import base64
import json
import os
import sys
import time

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/drive.readonly",
          "https://www.googleapis.com/auth/calendar.readonly"]
MAX_CHARS = 8000
EXPORT = {"application/vnd.google-apps.document": "text/plain",
          "application/vnd.google-apps.presentation": "text/plain",
          "application/vnd.google-apps.spreadsheet": "text/csv"}


def token_path(home):
    return os.path.join(home, "connectors", "google-token.json")


class Google:
    def __init__(self, home, build=None):
        self.path = token_path(home)
        self._build = build               # tests pass fake services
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

    def run(self, action, query=None, id=None, limit=10, days=7):
        if not self.ready():
            return ("Not connected yet: Shaurya runs google-connect.ps1 on the robot "
                    "and signs in once.")
        limit = max(1, min(25, int(limit or 10)))
        fn = getattr(self, "_" + str(action), None)
        if fn is None:
            return "actions: gmail_search, gmail_read, drive_search, drive_read, calendar"
        try:
            return fn(query=query, id=id, limit=limit, days=days)
        except Exception as exc:
            return f"it failed: {type(exc).__name__}: {str(exc)[:300]}"

    # --- Gmail ----------------------------------------------------------------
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
        return json.dumps({"name": meta.get("name"), "text": data[:MAX_CHARS],
                           "cut": len(data) > MAX_CHARS})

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
    print("Connected: AVI can now read your Gmail, Drive and Calendar (read-only).")


if __name__ == "__main__":
    # python google_tool.py --connect <client.json> [--home C:\AVI\home]
    home = sys.argv[sys.argv.index("--home") + 1] if "--home" in sys.argv else \
        os.path.dirname(os.path.abspath(__file__))
    connect(home, sys.argv[sys.argv.index("--connect") + 1])
