import csv
import io
from datetime import datetime
from itertools import groupby

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import Laptop, Reseller, ResellerCheckout, Sale, db, now
from ..notifications import reminder_text, sms_link, whatsapp_link
from ..services import (
    ServiceError,
    checkout_to_reseller,
    find_laptop_by_serial,
    return_from_reseller,
)
from ..utils import admin_required, audit, default_due_time, flash_errors, format_money, get_setting, safe_next

bp = Blueprint("resellers", __name__, url_prefix="/resellers")

FIELDS = ("name", "business_name", "phone", "whatsapp", "email", "address", "id_document", "notes")


@bp.route("/")
@login_required
def index():
    show = request.args.get("show", "active")
    query = Reseller.query
    if show == "active":
        query = query.filter_by(is_active=True)
    resellers = query.order_by(Reseller.name).all()
    return render_template("resellers/list.html", resellers=resellers, show=show)


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<int:reseller_id>/edit", methods=["GET", "POST"])
@login_required
def form(reseller_id=None):
    reseller = db.get_or_404(Reseller, reseller_id) if reseller_id else Reseller()
    if request.method == "POST":
        for field in FIELDS:
            setattr(reseller, field, request.form.get(field, "").strip() or None)
        errors = []
        if not reseller.name or not reseller.phone:
            errors.append("Name and phone number are required.")
        if errors:
            flash_errors(errors)
        else:
            if reseller_id is None:
                db.session.add(reseller)
            audit("reseller.save", reseller.display_name)
            db.session.commit()
            flash("Reseller saved.", "success")
            return redirect(url_for("resellers.detail", reseller_id=reseller.id))
    return render_template("resellers/form.html", reseller=reseller)


@bp.route("/<int:reseller_id>")
@login_required
def detail(reseller_id):
    reseller = db.get_or_404(Reseller, reseller_id)
    open_cos = reseller.open_checkouts
    remind = None
    if open_cos:
        text = reminder_text(open_cos)
        phone = reseller.whatsapp or reseller.phone
        remind = {"whatsapp": whatsapp_link(phone, text), "sms": sms_link(reseller.phone, text), "text": text}
    sales = Sale.query.filter_by(reseller_id=reseller.id).order_by(Sale.created_at.desc()).limit(50).all()
    return render_template(
        "resellers/detail.html", reseller=reseller, open_cos=open_cos, remind=remind, sales=sales
    )


@bp.route("/<int:reseller_id>/active", methods=["POST"])
@admin_required
def toggle_active(reseller_id):
    reseller = db.get_or_404(Reseller, reseller_id)
    if reseller.is_active and reseller.open_checkouts:
        flash("This reseller still has laptops out. Record their return or sale first.", "danger")
    else:
        reseller.is_active = not reseller.is_active
        audit("reseller.active", f"{reseller.display_name}: {'active' if reseller.is_active else 'deactivated'}")
        db.session.commit()
        flash("Reseller " + ("reactivated." if reseller.is_active else "deactivated."), "success")
    return redirect(url_for("resellers.detail", reseller_id=reseller.id))


# ---------------------------------------------------------------- checkout & return
@bp.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    resellers = Reseller.query.filter_by(is_active=True).order_by(Reseller.name).all()
    if request.method == "POST":
        f = request.form
        reseller = db.session.get(Reseller, int(f["reseller_id"])) if f.get("reseller_id") else None
        try:
            if reseller is None:
                raise ServiceError("Choose the reseller taking the laptops.")
            try:
                due_at = datetime.strptime(f.get("due_at", ""), "%Y-%m-%dT%H:%M")
            except ValueError as e:
                raise ServiceError("Enter a valid return date and time.") from e
            laptops = [db.session.get(Laptop, int(i)) for i in f.getlist("laptop_id")]
            if any(l is None for l in laptops):
                raise ServiceError("A scanned laptop no longer exists.")
            if len({l.id for l in laptops}) != len(laptops):
                raise ServiceError("The same laptop was scanned twice.")
            batch, _ = checkout_to_reseller(
                staff=current_user, reseller=reseller, laptops=laptops, due_at=due_at, notes=f.get("notes")
            )
            db.session.commit()
        except ServiceError as e:
            db.session.rollback()
            flash(str(e), "danger")
        else:
            flash(f"{len(laptops)} laptop(s) checked out to {reseller.display_name}.", "success")
            return redirect(url_for("resellers.handover", batch_code=batch))
    return render_template(
        "resellers/checkout.html",
        resellers=resellers,
        default_due=default_due_time().strftime("%Y-%m-%dT%H:%M"),
        preset_reseller=request.args.get("reseller", ""),
    )


@bp.route("/handover/<batch_code>")
@login_required
def handover(batch_code):
    """Printable slip the reseller signs when taking laptops (replaces the paper record)."""
    cos = ResellerCheckout.query.filter_by(batch_code=batch_code).all()
    if not cos:
        abort(404)
    return render_template("resellers/handover.html", cos=cos, batch_code=batch_code, reseller=cos[0].reseller)


@bp.route("/out")
@login_required
def outstanding():
    cos = (
        ResellerCheckout.query.filter_by(status=ResellerCheckout.OUT)
        .join(Reseller)
        .order_by(Reseller.name, ResellerCheckout.due_at)
        .all()
    )
    groups = []
    for reseller, items in groupby(cos, key=lambda c: c.reseller):
        items = list(items)
        text = reminder_text(items)
        groups.append(
            {
                "reseller": reseller,
                "items": items,
                "overdue": any(c.is_overdue for c in items),
                "whatsapp": whatsapp_link(reseller.whatsapp or reseller.phone, text),
                "sms": sms_link(reseller.phone, text),
            }
        )
    groups.sort(key=lambda g: (not g["overdue"], min(c.due_at for c in g["items"])))
    return render_template("resellers/outstanding.html", groups=groups, now=now())


@bp.route("/return", methods=["GET", "POST"])
@login_required
def return_laptop():
    """Record a return, either by scanning the serial or from a Return button (checkout_id)."""
    if request.method == "POST":
        f = request.form
        co = None
        if f.get("checkout_id"):
            co = db.session.get(ResellerCheckout, int(f["checkout_id"]))
        else:
            laptop = find_laptop_by_serial(f.get("serial"))
            if laptop is None:
                flash(f"No laptop with serial '{f.get('serial', '')}' is in the system.", "danger")
            elif laptop.open_checkout is None:
                flash(f"{laptop.serial_number} is not out with a reseller (status: {laptop.status_label}).", "warning")
            else:
                co = laptop.open_checkout
        if co is not None:
            try:
                return_from_reseller(co, staff=current_user, condition=f.get("condition"))
                db.session.commit()
                flash(
                    f"Returned: {co.laptop.title} ({co.laptop.serial_number}) from {co.reseller.display_name}.",
                    "success",
                )
            except ServiceError as e:
                db.session.rollback()
                flash(str(e), "danger")
        return redirect(safe_next(f.get("next")) or url_for("resellers.return_laptop"))
    recent = (
        ResellerCheckout.query.filter(ResellerCheckout.returned_at.isnot(None))
        .order_by(ResellerCheckout.returned_at.desc())
        .limit(15)
        .all()
    )
    return render_template("resellers/return.html", recent=recent)


@bp.route("/checkout/<int:checkout_id>/extend", methods=["POST"])
@login_required
def extend(checkout_id):
    co = db.get_or_404(ResellerCheckout, checkout_id)
    try:
        due_at = datetime.strptime(request.form.get("due_at", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        flash("Enter a valid date and time.", "danger")
        return redirect(safe_next(request.form.get("next")) or url_for("resellers.outstanding"))
    if co.status != ResellerCheckout.OUT or due_at <= now():
        flash("Only open checkouts can be extended, to a time in the future.", "danger")
    else:
        audit("reseller.extend", f"{co.laptop.serial_number} ({co.reseller.display_name}) {co.due_at:%d %b %H:%M} → {due_at:%d %b %H:%M}")
        co.due_at = due_at
        db.session.commit()
        flash("Return time updated.", "success")
    return redirect(safe_next(request.form.get("next")) or url_for("resellers.outstanding"))


# ---------------------------------------------------------------- available list for resellers
def _available_laptops():
    return (
        Laptop.query.filter_by(status=Laptop.IN_STOCK)
        .order_by(Laptop.brand, Laptop.model, Laptop.selling_price)
        .all()
    )


def price_list_text(laptops):
    lines = [f"*{get_setting('shop_name')}* — available laptops ({now():%d %b %Y})", ""]
    for i, l in enumerate(laptops, 1):
        spec = f" | {l.specs}" if l.specs else ""
        lines.append(f"{i}. {l.title}{spec} | {l.condition or ''} | {format_money(l.effective_reseller_price)}")
    if get_setting("shop_phone"):
        lines += ["", f"Call/WhatsApp: {get_setting('shop_phone')}"]
    return "\n".join(lines)


@bp.route("/price-list")
@login_required
def price_list():
    """The list of available laptops at reseller prices, ready to print or send on WhatsApp."""
    laptops = _available_laptops()
    text = price_list_text(laptops)
    resellers = Reseller.query.filter_by(is_active=True).order_by(Reseller.name).all()
    links = [(r, whatsapp_link(r.whatsapp or r.phone, text)) for r in resellers]
    return render_template(
        "resellers/price_list.html",
        laptops=laptops,
        text=text,
        share_link=whatsapp_link("", text),
        links=links,
    )


@bp.route("/price-list.csv")
@login_required
def price_list_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Brand", "Model", "Specs", "Condition", "Reseller price"])
    for l in _available_laptops():
        w.writerow([l.brand, l.model, l.specs, l.condition, l.effective_reseller_price])
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=available-laptops-{now():%Y%m%d}.csv"},
    )
