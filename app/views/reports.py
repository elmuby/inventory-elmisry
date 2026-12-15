import csv
import io
from collections import OrderedDict, defaultdict
from datetime import datetime, timedelta

from flask import Blueprint, Response, render_template, request

from ..models import ZERO, Expense, Laptop, Sale, SaleItem, db, now
from ..utils import admin_required, day_bounds

bp = Blueprint("reports", __name__, url_prefix="/reports")

PRESETS = OrderedDict(
    [("today", "Today"), ("week", "This week"), ("month", "This month"), ("last_month", "Last month"), ("year", "This year")]
)


def _range():
    today = now().date()
    preset = request.args.get("preset")
    if preset == "today":
        return today, today, preset
    if preset == "week":
        return today - timedelta(days=today.weekday()), today, preset
    if preset == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last, preset
    if preset == "year":
        return today.replace(month=1, day=1), today, preset
    try:
        start = datetime.strptime(request.args["from"], "%Y-%m-%d").date()
        end = datetime.strptime(request.args["to"], "%Y-%m-%d").date()
        return min(start, end), max(start, end), None
    except (KeyError, ValueError):
        return today.replace(day=1), today, "month"


def build_report(start, end):
    """Profit & loss for sales made between start and end (inclusive dates)."""
    lo, hi = day_bounds(start)[0], day_bounds(end)[1]
    sales = (
        Sale.query.filter(Sale.created_at >= lo, Sale.created_at < hi, Sale.is_void.is_(False))
        .order_by(Sale.created_at)
        .all()
    )
    expenses = Expense.query.filter(Expense.date >= start, Expense.date <= end).order_by(Expense.date).all()

    revenue = sum((s.total for s in sales), ZERO)
    discounts = sum((s.discount or ZERO for s in sales), ZERO)
    cogs = sum((s.cost_total for s in sales), ZERO)
    gross = revenue - cogs
    expense_total = sum((e.amount for e in expenses), ZERO)

    by_type = defaultdict(lambda: {"count": 0, "revenue": ZERO, "profit": ZERO})
    by_staff = defaultdict(lambda: {"count": 0, "revenue": ZERO, "profit": ZERO})
    by_brand = defaultdict(lambda: {"count": 0, "revenue": ZERO, "profit": ZERO})
    by_day = OrderedDict()
    items = []
    for s in sales:
        for bucket in (by_type[Sale.TYPES[s.sale_type]], by_staff[s.staff.full_name]):
            bucket["count"] += len(s.items)
            bucket["revenue"] += s.total
            bucket["profit"] += s.profit
        day = by_day.setdefault(s.created_at.date(), {"count": 0, "revenue": ZERO, "profit": ZERO})
        day["count"] += len(s.items)
        day["revenue"] += s.total
        day["profit"] += s.profit
        # Spread the sale discount over its items in proportion to price, for per-item profit.
        subtotal = s.subtotal or ZERO
        for i in s.items:
            share = (s.discount * i.unit_price / subtotal).quantize(ZERO) if subtotal and s.discount else ZERO
            net = i.unit_price - share
            profit = None if i.cost_price is None else net - i.cost_price
            items.append({"sale": s, "item": i, "net": net, "profit": profit})
            b = by_brand[i.laptop.brand]
            b["count"] += 1
            b["revenue"] += net
            b["profit"] += profit or ZERO

    expense_by_cat = defaultdict(lambda: ZERO)
    for e in expenses:
        expense_by_cat[e.category] += e.amount

    return {
        "start": start,
        "end": end,
        "sales": sales,
        "items": items,
        "expenses": expenses,
        "revenue": revenue,
        "discounts": discounts,
        "cogs": cogs,
        "gross": gross,
        "expense_total": expense_total,
        "net": gross - expense_total,
        "units": sum(len(s.items) for s in sales),
        "loss_items": [r for r in items if r["profit"] is not None and r["profit"] < 0],
        "missing_cost": [r for r in items if r["profit"] is None],
        "by_type": dict(by_type),
        "by_staff": dict(by_staff),
        "by_brand": dict(sorted(by_brand.items(), key=lambda kv: kv[1]["profit"], reverse=True)),
        "by_day": by_day,
        "expense_by_cat": dict(expense_by_cat),
    }


@bp.route("/")
@admin_required
def index():
    start, end, preset = _range()
    report = build_report(start, end)
    stock = (
        db.session.query(
            db.func.count(Laptop.id),
            db.func.coalesce(db.func.sum(Laptop.cost_price), 0),
            db.func.coalesce(db.func.sum(Laptop.selling_price), 0),
        )
        .filter(Laptop.status.in_([Laptop.IN_STOCK, Laptop.WITH_RESELLER]))
        .one()
    )
    return render_template("reports/index.html", r=report, presets=PRESETS, preset=preset, stock=stock)


@bp.route("/sales.csv")
@admin_required
def export_csv():
    start, end, _ = _range()
    report = build_report(start, end)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Receipt", "Type", "Buyer", "Staff", "Serial", "Item", "List price", "Sold for (after discount)", "Cost", "Profit"])
    for row in report["items"]:
        s, i = row["sale"], row["item"]
        w.writerow([
            s.created_at.strftime("%Y-%m-%d %H:%M"), s.receipt_number, Sale.TYPES[s.sale_type], s.buyer_name,
            s.staff.full_name, i.serial_number, i.description, i.list_price, row["net"],
            "" if i.cost_price is None else i.cost_price, "" if row["profit"] is None else row["profit"],
        ])
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=sales-{start}-to-{end}.csv"},
    )
