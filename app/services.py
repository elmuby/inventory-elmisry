"""Business rules for sales and reseller checkouts.

Views call these functions so the rules live in one place (and are easy to test).
Each function validates, changes the session and writes an audit entry; the caller commits.
"""
from .models import ZERO, Laptop, ResellerCheckout, Sale, SaleItem, db, now
from .utils import audit, format_money, make_batch_code, make_receipt_number


class ServiceError(Exception):
    pass


def find_laptop_by_serial(serial):
    serial = (serial or "").strip()
    if not serial:
        return None
    laptop = Laptop.query.filter_by(serial_number=serial).first()
    if laptop is None:  # scanners and people disagree about letter case
        laptop = Laptop.query.filter(db.func.upper(Laptop.serial_number) == serial.upper()).first()
    return laptop


def create_sale(
    *,
    staff,
    lines,
    sale_type=Sale.RETAIL,
    reseller=None,
    customer_name=None,
    customer_phone=None,
    customer_email=None,
    payment_method="Cash",
    discount=ZERO,
    amount_paid=None,
    notes=None,
):
    """Record a sale.

    `lines` is a list of (laptop, unit_price). A laptop must be in stock, or—for a
    reseller sale—currently out with that same reseller (their open checkout is closed).
    """
    if not lines:
        raise ServiceError("Add at least one laptop to the sale.")
    if sale_type == Sale.RESELLER and reseller is None:
        raise ServiceError("Choose the reseller for a reseller sale.")
    seen = set()
    checkouts_to_close = []
    for laptop, price in lines:
        if laptop.id in seen:
            raise ServiceError(f"{laptop.serial_number} is in the sale twice.")
        seen.add(laptop.id)
        if price is None or price < 0:
            raise ServiceError(f"Enter a valid price for {laptop.serial_number}.")
        if laptop.status == Laptop.IN_STOCK:
            continue
        open_co = laptop.open_checkout
        if laptop.status == Laptop.WITH_RESELLER and open_co is not None:
            if sale_type == Sale.RESELLER and reseller is not None and open_co.reseller_id == reseller.id:
                checkouts_to_close.append(open_co)
                continue
            raise ServiceError(
                f"{laptop.serial_number} is out with {open_co.reseller.display_name}. "
                "Return it first, or record the sale under that reseller."
            )
        raise ServiceError(f"{laptop.serial_number} cannot be sold (status: {laptop.status_label}).")

    discount = discount or ZERO
    subtotal = sum((p for _, p in lines), ZERO)
    if discount > subtotal:
        raise ServiceError("Discount cannot be more than the total.")

    sale = Sale(
        sale_type=sale_type,
        reseller=reseller if sale_type == Sale.RESELLER else None,
        customer_name=(customer_name or "").strip() or None,
        customer_phone=(customer_phone or "").strip() or None,
        customer_email=(customer_email or "").strip() or None,
        payment_method=payment_method or "Cash",
        discount=discount,
        amount_paid=amount_paid,
        notes=(notes or "").strip() or None,
        staff=staff,
        created_at=now(),
    )
    for laptop, price in lines:
        list_price = laptop.effective_reseller_price if sale_type == Sale.RESELLER else laptop.selling_price
        sale.items.append(
            SaleItem(
                laptop=laptop,
                description=f"{laptop.title}" + (f" — {laptop.specs}" if laptop.specs else ""),
                serial_number=laptop.serial_number,
                list_price=list_price,
                unit_price=price,
                cost_price=laptop.cost_price,
            )
        )
        laptop.status = Laptop.SOLD
    db.session.add(sale)
    db.session.flush()  # assigns sale.id
    sale.receipt_number = make_receipt_number(sale.id, sale.created_at)

    for co in checkouts_to_close:
        co.status = ResellerCheckout.SOLD
        co.returned_at = now()
        co.received_by = staff
        co.sale = sale

    price_changes = [
        f"{i.serial_number}: {format_money(i.list_price)}→{format_money(i.unit_price)}"
        for i in sale.items
        if i.unit_price != i.list_price
    ]
    audit(
        "sale.create",
        f"{sale.receipt_number} to {sale.buyer_name}, {len(sale.items)} item(s), total {format_money(sale.total)}"
        + (f"; price changes: {', '.join(price_changes)}" if price_changes else ""),
    )
    return sale


def void_sale(sale, reason):
    if sale.is_void:
        raise ServiceError("This sale is already void.")
    if not (reason or "").strip():
        raise ServiceError("Give a reason for voiding the sale.")
    sale.is_void = True
    sale.voided_at = now()
    sale.void_reason = reason.strip()
    for item in sale.items:
        item.laptop.status = Laptop.IN_STOCK
    for co in ResellerCheckout.query.filter_by(sale_id=sale.id).all():
        co.status = ResellerCheckout.RETURNED
        co.notes = ((co.notes or "") + f"\nSale {sale.receipt_number} voided; laptop back in stock.").strip()
    audit("sale.void", f"{sale.receipt_number}: {reason.strip()}")


def checkout_to_reseller(*, staff, reseller, laptops, due_at, notes=None):
    if not reseller.is_active:
        raise ServiceError(f"{reseller.display_name} is deactivated.")
    if not laptops:
        raise ServiceError("Scan at least one laptop.")
    if due_at <= now():
        raise ServiceError("The return time must be in the future.")
    for laptop in laptops:
        if laptop.status != Laptop.IN_STOCK:
            raise ServiceError(f"{laptop.serial_number} is not in stock (status: {laptop.status_label}).")
    batch = make_batch_code()
    created = []
    for laptop in laptops:
        co = ResellerCheckout(
            batch_code=batch,
            laptop=laptop,
            reseller=reseller,
            agreed_price=laptop.effective_reseller_price,
            checked_out_at=now(),
            due_at=due_at,
            checked_out_by=staff,
            notes=(notes or "").strip() or None,
        )
        laptop.status = Laptop.WITH_RESELLER
        db.session.add(co)
        created.append(co)
    audit(
        "reseller.checkout",
        f"{batch}: {len(laptops)} laptop(s) to {reseller.display_name}, due {due_at:%d %b %H:%M}: "
        + ", ".join(l.serial_number for l in laptops),
    )
    return batch, created


def return_from_reseller(checkout, *, staff, condition=None):
    if checkout.status != ResellerCheckout.OUT:
        raise ServiceError(f"This laptop is already {checkout.status_label.lower()}.")
    checkout.status = ResellerCheckout.RETURNED
    checkout.returned_at = now()
    checkout.received_by = staff
    checkout.return_condition = (condition or "").strip() or None
    checkout.laptop.status = Laptop.IN_STOCK
    late = " (late)" if checkout.returned_at > checkout.due_at else ""
    audit(
        "reseller.return",
        f"{checkout.laptop.serial_number} returned by {checkout.reseller.display_name}{late}"
        + (f"; condition: {checkout.return_condition}" if checkout.return_condition else ""),
    )
