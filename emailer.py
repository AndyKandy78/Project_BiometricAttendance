"""SMTP / Gmail helper for sending monthly attendance Excel reports and test emails."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from settings import SettingsManager

logger = logging.getLogger(__name__)


def _send_message(
    host: str,
    port: int,
    user: str,
    password: str,
    msg: EmailMessage,
    timeout: int = 15,
) -> None:
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(user, password)
            server.send_message(msg)


def _validate_smtp_credentials(settings: SettingsManager) -> tuple[str, int, str, str]:
    host = settings.get("smtp_host", "smtp.gmail.com").strip()
    port = settings.get_int("smtp_port", 587)
    user = settings.get("smtp_user", "").strip()
    password = settings.get("smtp_password", "").strip()

    if not host:
        raise ValueError("SMTP Server is required (e.g. smtp.gmail.com).")
    if not user:
        raise ValueError("Sender Email (Gmail / SMTP) is required.")
    if not password:
        raise ValueError("App Password is required.")
    return host, port, user, password


def _validate_email_settings(settings: SettingsManager) -> tuple[str, int, str, str, list[str]]:
    host, port, user, password = _validate_smtp_credentials(settings)
    admin_raw = settings.get("admin_email", "").strip()
    recipients = [r.strip() for r in admin_raw.split(",") if r.strip()]
    if not recipients:
        raise ValueError("Admin Email (To) is required.")
    return host, port, user, password, recipients


def send_monthly_report_email(
    settings: SettingsManager,
    xlsx_path: str | Path,
    year: int,
    month_name: str,
    staff_count: int,
) -> None:
    """Send the monthly .xlsx report to the configured Admin email address(es)."""
    host, port, user, password, recipients = _validate_email_settings(settings)
    attachment = Path(xlsx_path)
    if not attachment.exists():
        raise FileNotFoundError(f"Report file not found: {attachment}")

    clinic_name = settings.get("clinic_name", "Clinic")
    msg = EmailMessage()
    msg["Subject"] = f"Monthly Attendance Report — {month_name} {year} ({clinic_name})"
    msg["From"] = user
    msg["To"] = ", ".join(recipients)
    msg.set_content(
        f"Hello Admin,\n\n"
        f"Please find attached the monthly biometric attendance report for {month_name} {year} "
        f"({clinic_name}).\n"
        f"Total active staff included: {staff_count}\n\n"
        f"Sent automatically by the Biometric Attendance System.\n"
    )

    data = attachment.read_bytes()
    msg.add_attachment(
        data,
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=attachment.name,
    )
    _send_message(host, port, user, password, msg)
    logger.info("Emailed monthly report %s to %s", attachment.name, recipients)


def send_test_email(settings: SettingsManager) -> None:
    """Send a quick test email to verify Gmail / SMTP credentials."""
    host, port, user, password, recipients = _validate_email_settings(settings)
    clinic_name = settings.get("clinic_name", "Clinic")

    msg = EmailMessage()
    msg["Subject"] = f"Test Email — {clinic_name} Biometric Attendance"
    msg["From"] = user
    msg["To"] = ", ".join(recipients)
    msg.set_content(
        f"Hello Admin,\n\n"
        f"Your Gmail / SMTP settings for {clinic_name} Biometric Attendance are working correctly.\n"
        f"Monthly .xlsx reports will be emailed here automatically on the 1st of each month.\n"
    )
    _send_message(host, port, user, password, msg)
    logger.info("Sent test email to %s", recipients)


def send_employee_report_email(
    settings: SettingsManager,
    to_email: str,
    emp_name: str,
    xlsx_path: str | Path,
    year: int,
    month_name: str,
    summary_text: str,
) -> None:
    """Send an individual employee's monthly .xlsx attendance report to their email."""
    host, port, user, password = _validate_smtp_credentials(settings)
    recipient = to_email.strip()
    if not recipient:
        raise ValueError(f"No email address for {emp_name}.")
    attachment = Path(xlsx_path)
    if not attachment.exists():
        raise FileNotFoundError(f"Report file not found: {attachment}")

    clinic_name = settings.get("clinic_name", "Clinic")
    msg = EmailMessage()
    msg["Subject"] = f"Your Attendance Report — {month_name} {year} ({clinic_name})"
    msg["From"] = user
    msg["To"] = recipient
    msg.set_content(
        f"Hello {emp_name},\n\n"
        f"Please find attached your personal attendance report for {month_name} {year} "
        f"at {clinic_name}.\n\n"
        f"{summary_text}\n\n"
        f"Sent automatically by the Biometric Attendance System.\n"
    )

    msg.add_attachment(
        attachment.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=attachment.name,
    )
    _send_message(host, port, user, password, msg)
    logger.info("Emailed individual report %s to %s (%s)", attachment.name, emp_name, recipient)
