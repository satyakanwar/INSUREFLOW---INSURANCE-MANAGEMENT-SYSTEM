"""Mock email/SMS providers. Real providers implement the same send() signature."""

import logging
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

log = logging.getLogger("notification.providers")


class EmailProvider(Protocol):
    name: str

    def send(self, to: str, subject: str, body: str) -> None: ...


class SmsProvider(Protocol):
    name: str

    def send(self, to: str, text: str) -> None: ...


class MockEmailProvider:
    """Writes each email as an .eml file you can open in any mail client (var/mail/)."""

    name = "mock-email"

    def __init__(self, directory: str) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = "InsureFlow <no-reply@insureflow.example>"
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        name = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{to.split('@')[0][:20]}.eml"
        (self.dir / name).write_bytes(bytes(msg))
        log.info("Mock email to %s: %s (saved %s)", mask(to), subject, name)


class MockSmsProvider:
    name = "mock-sms"

    def __init__(self, directory: str) -> None:
        self.file = Path(directory) / "sms.log"
        self.file.parent.mkdir(parents=True, exist_ok=True)

    def send(self, to: str, text: str) -> None:
        with self.file.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {to} {text}\n")
        log.info("Mock SMS to %s", mask(to))


def mask(value: str) -> str:
    if "@" in value:
        name, domain = value.split("@", 1)
        return f"{name[:2]}***@{domain}"
    return f"{value[:3]}*****{value[-2:]}" if len(value) > 5 else "***"
