"""Reseller return reminders.

Three channels exist today:
  * in-app: dashboard + navbar badge + browser pop-up notifications (polled by static/js/app.js)
  * click-to-send WhatsApp / SMS links that open a pre-written reminder for the reseller
  * an email digest to the owner (`flask send-reminders`, run from cron/Task Scheduler)

To add an automatic SMS/WhatsApp gateway later, implement a new function next to
`send_email` and call it from `send_overdue_digest`.
"""
import re
import smtplib
from datetime import timedelta
from email.message import EmailMessage
from urllib.parse import quote

from .models import ResellerCheckout, now
from .utils import format_money, get_setting


def due_alerts():
    """Return (overdue, due_soon) lists of open checkouts."""
    minutes = int(get_setting("reminder_minutes") or 60)
    current = now()
    open_q = ResellerCheckout.query.filter_by(status=ResellerCheckout.OUT)
    overdue = open_q.filter(ResellerCheckout.due_at < current).order_by(ResellerCheckout.due_at).all()
    due_soon = (
        open_q.filter(ResellerCheckout.due_at >= current, ResellerCheckout.due_at <= current + timedelta(minutes=minutes))
        .order_by(ResellerCheckout.due_at)
        .all()
    )
    return overdue, due_soon


def reminder_text(checkouts):
    shop = get_setting("shop_name")
    first = checkouts[0]
    lines = [f"Hello {first.reseller.name}, this is {shop}."]
    lines.append("Please return the following laptop(s) or confirm the sale:")
    for c in checkouts:
        lines.append(f"- {c.laptop.title} (S/N {c.laptop.serial_number}), due {c.due_at:%d %b %H:%M}")
    lines.append("Thank you.")
    return "\n".join(lines)


def _digits(phone):
    return re.sub(r"\D", "", phone or "")


def whatsapp_link(phone, text):
    """wa.me link. Numbers should include the country code for WhatsApp to open the right chat."""
    digits = _digits(phone)
    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    return f"{base}?text={quote(text)}"


def sms_link(phone, text):
    return f"sms:{phone or ''}?body={quote(text)}"


def send_email(to, subject, body):
    host = get_setting("smtp_host")
    if not host or not to:
        return False, "Email is not configured (Admin → Settings)."
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = get_setting("smtp_sender") or get_setting("smtp_user")
    msg["To"] = to
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, int(get_setting("smtp_port") or 587), timeout=20) as smtp:
            smtp.starttls()
            if get_setting("smtp_user"):
                smtp.login(get_setting("smtp_user"), get_setting("smtp_password"))
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        return False, f"Email failed: {exc}"
    return True, "Email sent."


def overdue_digest_text():
    overdue, due_soon = due_alerts()
    if not overdue and not due_soon:
        return None
    lines = [f"{get_setting('shop_name')} — laptops out with resellers ({now():%d %b %Y %H:%M})", ""]
    for title, rows in (("OVERDUE", overdue), ("DUE SOON", due_soon)):
        if rows:
            lines.append(f"{title}:")
            for c in rows:
                lines.append(
                    f"  {c.reseller.display_name} ({c.reseller.phone}) — {c.laptop.title} "
                    f"S/N {c.laptop.serial_number} — due {c.due_at:%d %b %H:%M} — "
                    f"{format_money(c.agreed_price)}"
                )
            lines.append("")
    return "\n".join(lines)


def send_overdue_digest():
    body = overdue_digest_text()
    if body is None:
        return True, "Nothing is due or overdue."
    return send_email(get_setting("alert_email"), "Laptops due back from resellers", body)
