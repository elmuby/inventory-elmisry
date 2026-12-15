from flask import Blueprint, render_template
from flask_login import current_user, login_required

from ..models import ZERO, Laptop, Sale, db, now
from ..notifications import due_alerts
from ..utils import day_bounds

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    counts = dict(db.session.query(Laptop.status, db.func.count(Laptop.id)).group_by(Laptop.status).all())
    start, end = day_bounds(now().date())
    today_sales = (
        Sale.query.filter(Sale.created_at >= start, Sale.created_at < end, Sale.is_void.is_(False))
        .order_by(Sale.created_at.desc())
        .all()
    )
    overdue, due_soon = due_alerts()
    stats = {
        "in_stock": counts.get(Laptop.IN_STOCK, 0),
        "with_reseller": counts.get(Laptop.WITH_RESELLER, 0),
        "sold": counts.get(Laptop.SOLD, 0),
        "faulty": counts.get(Laptop.FAULTY, 0),
        "today_count": sum(len(s.items) for s in today_sales),
        "today_revenue": sum((s.total for s in today_sales), ZERO),
    }
    if current_user.is_admin:
        stats["today_profit"] = sum((s.profit for s in today_sales), ZERO)
        stats["stock_value"] = (
            db.session.query(db.func.coalesce(db.func.sum(Laptop.cost_price), 0))
            .filter(Laptop.status.in_([Laptop.IN_STOCK, Laptop.WITH_RESELLER]))
            .scalar()
        )
    return render_template(
        "dashboard.html", stats=stats, today_sales=today_sales, overdue=overdue, due_soon=due_soon
    )
