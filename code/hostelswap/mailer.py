"""Send plain-text email over SMTP, configured from the environment.

    SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM

Without SMTP_HOST a local run logs the message instead, so the reset flow
can be tried with no mail server. Production never pretends: it logs an
error and reports that nothing was sent.
"""

import logging
import smtplib
from email.message import EmailMessage

from . import db

log = logging.getLogger("hostelswap.mail")


def send(to: str, subject: str, body: str) -> bool:
    host = db._setting("SMTP_HOST")
    if not host:
        if db.is_production():
            log.error("SMTP_HOST is not set; could not send %r to a student", subject)
            return False
        log.info("mail (not sent, no SMTP_HOST) to %s\n%s\n%s", to, subject, body)
        return True

    sender = db._setting("SMTP_FROM") or db._setting("SMTP_USER") or "no-reply@localhost"
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message.set_content(body)
    try:
        with smtplib.SMTP(host, int(db._setting("SMTP_PORT") or 587), timeout=15) as smtp:
            smtp.starttls()
            user = db._setting("SMTP_USER")
            if user:
                smtp.login(user, db._setting("SMTP_PASSWORD") or "")
            smtp.send_message(message)
    except Exception:  # noqa: BLE001
        log.exception("could not send mail %r", subject)
        return False
    return True
