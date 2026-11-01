"""Does AVI's email work? Runs as its account through run_once. Sends one message to
its own address and reads it back, so nobody else gets anything. Prints no address or
password."""
import sys
import time
import uuid
from pathlib import Path

HOME = Path(r"C:\AVI\home")
sys.path.insert(0, str(HOME))


def main():
    from email_tool import Mail
    mail = Mail(str(HOME / "connectors" / "vault.json"))
    print("login saved:", mail.ready())
    address, _ = mail.login()
    print("inbox readable, messages seen:", len(mail.read(limit=3)))
    subject = "AVI self-test " + uuid.uuid4().hex[:8]
    print("sent:", str(mail.send(address, subject, "A test of AVI's own email."))[:80].replace(address, "(its address)"))
    for _ in range(12):
        time.sleep(5)
        if any(subject in str(m.get("subject")) for m in mail.read(limit=10)):
            print("PASS  it sent itself a message and read it back")
            return
    print("FAIL  sent, but it never showed up in the inbox")


if __name__ == "__main__":
    main()
