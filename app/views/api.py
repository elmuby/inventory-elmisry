"""Small JSON endpoints used by the scanning screens and the alert pop-ups."""
from flask import Blueprint, jsonify, request, url_for
from flask_login import current_user, login_required

from ..notifications import due_alerts
from ..services import find_laptop_by_serial

bp = Blueprint("api", __name__, url_prefix="/api")


@bp.route("/laptops/lookup")
@login_required
def lookup():
    serial = request.args.get("serial", "")
    laptop = find_laptop_by_serial(serial)
    if laptop is None:
        return jsonify(
            found=False,
            message=f"Serial '{serial.strip()}' is not in the system.",
            add_url=url_for("inventory.new", serial=serial.strip()),
        ), 404
    data = laptop.to_dict(include_cost=current_user.is_admin)
    data["url"] = url_for("inventory.detail", laptop_id=laptop.id)
    co = laptop.open_checkout
    if co:
        data["checkout"] = {
            "id": co.id,
            "reseller_id": co.reseller_id,
            "reseller": co.reseller.display_name,
            "due_at": co.due_at.strftime("%d %b %H:%M"),
        }
    return jsonify(found=True, laptop=data)


@bp.route("/alerts")
@login_required
def alerts():
    overdue, due_soon = due_alerts()

    def row(c):
        return {
            "id": c.id,
            "reseller": c.reseller.display_name,
            "phone": c.reseller.phone,
            "laptop": c.laptop.title,
            "serial": c.laptop.serial_number,
            "due_at": c.due_at.strftime("%d %b %H:%M"),
        }

    return jsonify(
        overdue=[row(c) for c in overdue],
        due_soon=[row(c) for c in due_soon],
        url=url_for("resellers.outstanding"),
    )
