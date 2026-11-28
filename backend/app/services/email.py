from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmailSender(Protocol):
    async def send_verification(self, recipient: str, verification_url: str) -> None: ...


class SMTPEmailSender:
    async def send_verification(self, recipient: str, verification_url: str) -> None:
        if not settings.smtp_host:
            logger.warning("Development email verification link for %s: %s", recipient, verification_url)
            return
        await asyncio.to_thread(self._send, recipient, verification_url)

    @staticmethod
    def _send(recipient: str, verification_url: str) -> None:
        message = EmailMessage()
        message["Subject"] = "Verify your Jobeller email"
        message["From"] = settings.smtp_from_email
        message["To"] = recipient
        message.set_content(
            "Open this link to verify your Jobeller email and set your password:\n\n"
            f"{verification_url}\n\n"
            f"This link expires in {settings.email_verification_expire_hours} hours."
        )

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(message)


email_sender = SMTPEmailSender()


def get_email_sender() -> EmailSender:
    return email_sender
