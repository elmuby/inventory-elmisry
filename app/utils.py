"""Shared helpers: settings, money, permissions, audit log, barcodes."""
import io
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from .models import AuditLog, Setting, db, now

# ---------------------------------------------------------------- settings
DEFAULT_SETTINGS = {
    "shop_name": "My Laptop Shop",
    "shop_address": "",
    "shop_phone": "",
    "shop_email": "",
    "currency_symbol": "",
    "receipt_footer": "Thank you for your patronage. Goods sold in good condition.",
    "warranty_text": "",
    "closing_time": "18:00",  # default return deadline for reseller checkouts
    "reminder_minutes": "60",  # warn this many minutes before a checkout is due
    "staff_can_edit_price": "1",  # allow staff to change the price at the point of sale
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_sender": "",
    "alert_email": "",  # where overdue-laptop digests are emailed
}


def get_setting(key):
    row = db.session.get(Setting, key)
    if row is None or row.value is None:
        return DEFAULT_SETTINGS.get(key, "")
    return row.value


def all_settings():
    values = dict(DEFAULT_SETTINGS)
    for row in Setting.query.all():
        if row.value is not None:
            values[row.key] = row.value
    return values


def set_setting(key, value):
    row = db.session.get(Setting, key)
    if row is None:
        row = Setting(key=key)
        db.session.add(row)
    row.value = value


# ---------------------------------------------------------------- money
def to_decimal(value, allow_empty=False):
    """Parse user input such as '450,000' or '450000.50' into Decimal."""
    if value is None or str(value).strip() == "":
        if allow_empty:
            return None
        raise ValueError("Amount is required")
    cleaned = str(value).replace(",", "").replace(" ", "").strip()
    try:
        amount = Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"'{value}' is not a valid amount") from exc
    if amount < 0:
        raise ValueError("Amount cannot be negative")
    return amount


def format_money(value, symbol=None):
    if value is None:
        return "—"
    if symbol is None:
        symbol = get_setting("currency_symbol")
    value = Decimal(value)
    sign = "-" if value < 0 else ""
    return f"{sign}{symbol}{abs(value):,.2f}"


# ---------------------------------------------------------------- time
def parse_hhmm(value, fallback="18:00"):
    try:
        return datetime.strptime(value or fallback, "%H:%M").time()
    except ValueError:
        return datetime.strptime(fallback, "%H:%M").time()


def default_due_time():
    """Today at closing time; if closing time has passed, two hours from now."""
    closing = parse_hhmm(get_setting("closing_time"))
    current = now()
    due = datetime.combine(current.date(), closing)
    if due <= current:
        due = current + timedelta(hours=2)
    return due.replace(second=0)


def day_bounds(day):
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


# ---------------------------------------------------------------- permissions
def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login", next=request.path))
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def audit(action, details=""):
    db.session.add(
        AuditLog(
            user_id=current_user.id if current_user and current_user.is_authenticated else None,
            action=action,
            details=details,
        )
    )


def safe_next(target):
    """Only allow redirects to paths on this site."""
    return target if target and target.startswith("/") and not target.startswith("//") else None


def flash_errors(errors):
    for e in errors:
        flash(e, "danger")


# ---------------------------------------------------------------- identifiers
def make_receipt_number(sale_id, when=None):
    when = when or now()
    return f"RCP-{when:%y%m%d}-{sale_id:05d}"


def make_batch_code():
    return f"CO-{now():%y%m%d}-{secrets.token_hex(2).upper()}"


def barcode_svg(value):
    """Code128 barcode as inline SVG markup (for receipts and labels)."""
    import barcode
    from barcode.writer import SVGWriter

    buf = io.BytesIO()
    barcode.get("code128", value, writer=SVGWriter()).write(
        buf, options={"module_height": 9, "font_size": 6, "text_distance": 3, "quiet_zone": 2}
    )
    svg = buf.getvalue().decode("utf-8")
    # Drop the XML prolog/doctype so the SVG can be embedded inline in HTML.
    return svg[svg.index("<svg"):]
