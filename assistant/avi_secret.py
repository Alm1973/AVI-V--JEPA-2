"""Give AVI its own email login, typed here so it never crosses a chat or a model.

Run on the MSI, as administrator:   python avi_secret.py

It writes to AVI's vault, in AVI's home. Use an app password for an account made
for AVI, never your own account's password.
"""
import getpass
import json
import os
import sys
from pathlib import Path


def main():
    home = Path(r"C:\AVI\home")
    if not home.exists():
        home = Path(os.environ["USERPROFILE"]) / "avi-remote" / "avi-home-dev"
    path = home / "connectors" / "vault.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    address = input("AVI's email address: ").strip()
    password = getpass.getpass("App password (nothing shows as you type): ").replace(" ", "")
    if "@" not in address or not password:
        print("Nothing saved: that needs an address and a password.")
        return 1
    try:
        vault = json.loads(path.read_text())
    except (OSError, ValueError):
        vault = {}
    vault.update(email_address=address, email_app_password=password)
    path.write_text(json.dumps(vault, indent=1))
    print(f"Saved in {path}. AVI will use it from its next check.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
