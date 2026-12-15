from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import Laptop, Reseller, Sale, SaleItem, db, now
from ..services import ServiceError, create_sale, void_sale
from ..utils import admin_required, barcode_svg, day_bounds, get_setting, to_decimal

bp = Blueprint("sales", __name__, url_prefix="/sales")


def _staff_may_edit_price():
    return current_user.is_admin or get_setting("staff_can_edit_price") == "1"


@bp.route("/new", methods=["GET", "POST"])
@login_required
def pos():
    resellers = Reseller.query.filter_by(is_active=True).order_by(Reseller.name).all()
    if request.method == "POST":
        f = request.form
        sale_type = f.get("sale_type", Sale.RETAIL)
        reseller = db.session.get(Reseller, int(f["reseller_id"])) if f.get("reseller_id") else None
        try:
            lines = []
            for laptop_id, price in zip(f.getlist("laptop_id"), f.getlist("price")):
                laptop = db.session.get(Laptop, int(laptop_id))
                if laptop is None:
                    raise ServiceError("A scanned laptop no longer exists.")
                list_price = laptop.effective_reseller_price if sale_type == Sale.RESELLER else laptop.selling_price
                lines.append((laptop, to_decimal(price) if _staff_may_edit_price() else list_price))
            sale = create_sale(
                staff=current_user,
                lines=lines,
                sale_type=sale_type,
                reseller=reseller,
                customer_name=f.get("customer_name"),
                customer_phone=f.get("customer_phone"),
                customer_email=f.get("customer_email"),
                payment_method=f.get("payment_method"),
                discount=to_decimal(f.get("discount"), allow_empty=True) if _staff_may_edit_price() else None,
                amount_paid=to_decimal(f.get("amount_paid"), allow_empty=True),
                notes=f.get("notes"),
            )
            db.session.commit()
        except (ServiceError, ValueError) as e:
            db.session.rollback()
            flash(str(e), "danger")
        else:
            flash(f"Sale recorded. Receipt {sale.receipt_number}.", "success")
            return redirect(url_for("sales.receipt", sale_id=sale.id))

    # Optional: start a sale with a laptop already in the cart (from the laptop page).
    preload = []
    for lid in request.args.getlist("laptop"):
        laptop = db.session.get(Laptop, int(lid)) if lid.isdigit() else None
        if laptop:
            preload.append(laptop.to_dict())
    return render_template(
        "sales/pos.html",
        resellers=resellers,
        payment_methods=Sale.PAYMENT_METHODS,
        can_edit_price=_staff_may_edit_price(),
        preload=preload,
        preset_reseller=request.args.get("reseller", ""),
    )


@bp.route("/")
@login_required
def index():
    today = now().date()
    try:
        start = datetime.strptime(request.args.get("from", ""), "%Y-%m-%d").date()
    except ValueError:
        start = today
    try:
        end = datetime.strptime(request.args.get("to", ""), "%Y-%m-%d").date()
    except ValueError:
        end = today
    q = request.args.get("q", "").strip()
    query = Sale.query
    # A search with no dates looks through all sales; otherwise limit to the date range.
    if not q or request.args.get("from") or request.args.get("to"):
        query = query.filter(Sale.created_at >= day_bounds(start)[0], Sale.created_at < day_bounds(end)[1])
    if q:
        like = f"%{q}%"
        query = query.filter(
            db.or_(
                Sale.receipt_number.ilike(like),
                Sale.customer_name.ilike(like),
                Sale.customer_phone.ilike(like),
                Sale.items.any(SaleItem.serial_number.ilike(like)),
            )
        )
    sales = query.order_by(Sale.created_at.desc()).all()
    return render_template("sales/list.html", sales=sales, start=start, end=end, q=q)


@bp.route("/<int:sale_id>/receipt")
@login_required
def receipt(sale_id):
    sale = db.get_or_404(Sale, sale_id)
    return render_template("sales/receipt.html", sale=sale, barcode=barcode_svg(sale.receipt_number))


@bp.route("/<int:sale_id>/void", methods=["POST"])
@admin_required
def void(sale_id):
    sale = db.get_or_404(Sale, sale_id)
    try:
        void_sale(sale, request.form.get("reason", ""))
        db.session.commit()
        flash(f"Sale {sale.receipt_number} voided; laptops are back in stock.", "success")
    except ServiceError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("sales.receipt", sale_id=sale.id))
