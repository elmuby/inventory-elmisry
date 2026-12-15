import csv
import io

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import Laptop, db
from ..utils import admin_required, audit, barcode_svg, flash_errors, to_decimal

bp = Blueprint("inventory", __name__, url_prefix="/inventory")

TEXT_FIELDS = ("brand", "model", "processor", "ram", "storage", "screen", "condition", "supplier", "notes")
CSV_COLUMNS = (
    "serial_number", "brand", "model", "processor", "ram", "storage", "screen", "condition",
    "cost_price", "selling_price", "reseller_price", "supplier", "notes",
)


def _apply_form(laptop, form, is_new):
    """Copy form values onto `laptop`. Returns a list of error messages."""
    errors = []
    serial = form.get("serial_number", "").strip()
    if not serial:
        errors.append("Serial number is required.")
    else:
        clash = Laptop.query.filter(db.func.upper(Laptop.serial_number) == serial.upper()).first()
        if clash and clash.id != laptop.id:
            errors.append(f"Serial number {serial} is already recorded ({clash.title}).")
    for field in TEXT_FIELDS:
        setattr(laptop, field, form.get(field, "").strip() or None)
    if not laptop.brand or not laptop.model:
        errors.append("Brand and model are required.")
    try:
        laptop.selling_price = to_decimal(form.get("selling_price"))
    except ValueError as e:
        errors.append(f"Selling price: {e}")
    try:
        laptop.reseller_price = to_decimal(form.get("reseller_price"), allow_empty=True)
    except ValueError as e:
        errors.append(f"Reseller price: {e}")
    if current_user.is_admin:  # cost price is hidden from staff
        try:
            laptop.cost_price = to_decimal(form.get("cost_price"), allow_empty=True)
        except ValueError as e:
            errors.append(f"Cost price: {e}")
    if not errors and is_new is False and laptop.serial_number != serial:
        audit("laptop.serial_change", f"{laptop.serial_number} → {serial}")
    laptop.serial_number = serial
    return errors


@bp.route("/")
@login_required
def index():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "available")
    query = Laptop.query
    if status == "available":
        query = query.filter(Laptop.status.in_([Laptop.IN_STOCK, Laptop.WITH_RESELLER]))
    elif status in Laptop.STATUSES:
        query = query.filter_by(status=status)
    if q:
        like = f"%{q}%"
        query = query.filter(
            db.or_(
                Laptop.serial_number.ilike(like),
                Laptop.brand.ilike(like),
                Laptop.model.ilike(like),
                Laptop.processor.ilike(like),
            )
        )
    laptops = query.order_by(Laptop.created_at.desc()).limit(500).all()
    return render_template("inventory/list.html", laptops=laptops, q=q, status=status, statuses=Laptop.STATUSES)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    laptop = Laptop(condition="New")
    if request.method == "POST":
        errors = _apply_form(laptop, request.form, is_new=True)
        if errors:
            flash_errors(errors)
        else:
            laptop.added_by = current_user
            db.session.add(laptop)
            audit("laptop.add", f"{laptop.serial_number} {laptop.title}")
            db.session.commit()
            flash(f"{laptop.title} ({laptop.serial_number}) added to stock.", "success")
            if request.form.get("add_another"):
                return redirect(url_for("inventory.new", copy=laptop.id))
            return redirect(url_for("inventory.detail", laptop_id=laptop.id))
    elif request.args.get("copy"):
        # "Save & add another": pre-fill the same model/specs, new serial.
        src = db.session.get(Laptop, int(request.args["copy"]))
        if src:
            for f in TEXT_FIELDS + ("selling_price", "reseller_price", "cost_price"):
                setattr(laptop, f, getattr(src, f))
            laptop.notes = None
    if request.method == "GET" and request.args.get("serial"):
        laptop.serial_number = request.args["serial"].strip()
    return render_template("inventory/form.html", laptop=laptop, conditions=Laptop.CONDITIONS)


@bp.route("/<int:laptop_id>")
@login_required
def detail(laptop_id):
    laptop = db.get_or_404(Laptop, laptop_id)
    return render_template("inventory/detail.html", laptop=laptop)


@bp.route("/<int:laptop_id>/edit", methods=["GET", "POST"])
@login_required
def edit(laptop_id):
    laptop = db.get_or_404(Laptop, laptop_id)
    if laptop.status == Laptop.SOLD and not current_user.is_admin:
        abort(403)
    if request.method == "POST":
        old = (laptop.selling_price, laptop.reseller_price, laptop.cost_price)
        errors = _apply_form(laptop, request.form, is_new=False)
        if errors:
            db.session.rollback()
            flash_errors(errors)
            laptop = db.get_or_404(Laptop, laptop_id)
        else:
            new = (laptop.selling_price, laptop.reseller_price, laptop.cost_price)
            detail = f"{laptop.serial_number}"
            if old != new:
                detail += f"; prices (sell/reseller/cost) {old} → {new}"
            audit("laptop.edit", detail)
            db.session.commit()
            flash("Laptop updated.", "success")
            return redirect(url_for("inventory.detail", laptop_id=laptop.id))
    return render_template("inventory/form.html", laptop=laptop, conditions=Laptop.CONDITIONS)


@bp.route("/<int:laptop_id>/status", methods=["POST"])
@login_required
def set_status(laptop_id):
    """Toggle between In stock and Faulty / on hold. Sales and checkouts change status themselves."""
    laptop = db.get_or_404(Laptop, laptop_id)
    target = request.form.get("status")
    if target not in (Laptop.IN_STOCK, Laptop.FAULTY) or laptop.status not in (Laptop.IN_STOCK, Laptop.FAULTY):
        flash("That status change is not allowed here.", "danger")
    else:
        laptop.status = target
        audit("laptop.status", f"{laptop.serial_number} → {laptop.status_label}")
        db.session.commit()
        flash(f"Marked as {laptop.status_label}.", "success")
    return redirect(url_for("inventory.detail", laptop_id=laptop.id))


@bp.route("/<int:laptop_id>/delete", methods=["POST"])
@admin_required
def delete(laptop_id):
    laptop = db.get_or_404(Laptop, laptop_id)
    if laptop.checkouts or laptop.sale_items:
        flash("This laptop has sales or reseller history, so it cannot be deleted. Mark it faulty instead.", "danger")
        return redirect(url_for("inventory.detail", laptop_id=laptop.id))
    audit("laptop.delete", f"{laptop.serial_number} {laptop.title}")
    db.session.delete(laptop)
    db.session.commit()
    flash("Laptop deleted.", "success")
    return redirect(url_for("inventory.index"))


@bp.route("/labels")
@login_required
def labels():
    """Printable barcode stickers, for laptops whose serial sticker is missing or hard to scan."""
    ids = [int(i) for i in request.args.getlist("id") if i.isdigit()]
    laptops = Laptop.query.filter(Laptop.id.in_(ids)).all() if ids else []
    labels = [(l, barcode_svg(l.serial_number)) for l in laptops]
    return render_template("inventory/labels.html", labels=labels)


@bp.route("/export.csv")
@admin_required
def export_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS + ("status", "date_added"))
    for l in Laptop.query.order_by(Laptop.created_at).all():
        writer.writerow([getattr(l, c) if getattr(l, c) is not None else "" for c in CSV_COLUMNS] + [l.status, l.created_at])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=laptops.csv"})


@bp.route("/import", methods=["GET", "POST"])
@admin_required
def import_csv():
    """Bulk-load existing stock from a spreadsheet saved as CSV."""
    results = None
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Choose a CSV file.", "danger")
        else:
            text = file.read().decode("utf-8-sig", errors="replace")
            reader = csv.DictReader(io.StringIO(text))
            results = {"added": 0, "errors": []}
            for n, row in enumerate(reader, start=2):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                laptop = Laptop()
                errors = _apply_form(laptop, row, is_new=True)
                if errors:
                    results["errors"].append(f"Row {n}: " + " ".join(errors))
                    continue
                laptop.added_by = current_user
                db.session.add(laptop)
                db.session.flush()
                results["added"] += 1
            audit("laptop.import", f"{results['added']} added, {len(results['errors'])} rows skipped")
            db.session.commit()
            flash(f"Imported {results['added']} laptop(s).", "success" if results["added"] else "warning")
    return render_template("inventory/import.html", results=results, columns=CSV_COLUMNS)
