"""Database models.

Money is stored as Numeric(12, 2) and handled as Decimal in Python.
All timestamps are naive local time (the shop's server clock).
"""
from datetime import datetime
from decimal import Decimal

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()

Money = db.Numeric(12, 2, asdecimal=True)
ZERO = Decimal("0.00")


def now():
    return datetime.now().replace(microsecond=0)


# ---------------------------------------------------------------- users
class User(UserMixin, db.Model):
    ROLE_ADMIN = "admin"
    ROLE_STAFF = "staff"
    ROLES = (ROLE_ADMIN, ROLE_STAFF)

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(40))
    role = db.Column(db.String(16), nullable=False, default=ROLE_STAFF)
    password_hash = db.Column(db.String(255), nullable=False)
    is_active_user = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=now)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self):  # used by Flask-Login to block deactivated users
        return self.is_active_user

    @property
    def is_admin(self):
        return self.role == self.ROLE_ADMIN


# ---------------------------------------------------------------- stock
class Laptop(db.Model):
    IN_STOCK = "in_stock"
    WITH_RESELLER = "with_reseller"
    SOLD = "sold"
    FAULTY = "faulty"
    STATUSES = {
        IN_STOCK: "In stock",
        WITH_RESELLER: "With reseller",
        SOLD: "Sold",
        FAULTY: "Faulty / on hold",
    }
    CONDITIONS = ("New", "Open box", "UK used", "Used", "Refurbished")

    id = db.Column(db.Integer, primary_key=True)
    serial_number = db.Column(db.String(100), unique=True, nullable=False, index=True)
    brand = db.Column(db.String(60), nullable=False)
    model = db.Column(db.String(120), nullable=False)
    processor = db.Column(db.String(120))
    ram = db.Column(db.String(40))
    storage = db.Column(db.String(60))
    screen = db.Column(db.String(40))
    condition = db.Column(db.String(30), default="New")
    notes = db.Column(db.Text)

    cost_price = db.Column(Money)  # what the shop paid; admin-only
    selling_price = db.Column(Money, nullable=False)  # walk-in customer price
    reseller_price = db.Column(Money)  # price given to resellers

    status = db.Column(db.String(20), nullable=False, default=IN_STOCK, index=True)
    supplier = db.Column(db.String(120))
    added_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    updated_at = db.Column(db.DateTime, nullable=False, default=now, onupdate=now)

    added_by = db.relationship("User")
    checkouts = db.relationship(
        "ResellerCheckout", back_populates="laptop", order_by="ResellerCheckout.checked_out_at.desc()"
    )
    sale_items = db.relationship("SaleItem", back_populates="laptop")

    @property
    def title(self):
        return f"{self.brand} {self.model}"

    @property
    def specs(self):
        return " / ".join(p for p in (self.processor, self.ram, self.storage, self.screen) if p)

    @property
    def status_label(self):
        return self.STATUSES.get(self.status, self.status)

    @property
    def effective_reseller_price(self):
        return self.reseller_price if self.reseller_price is not None else self.selling_price

    @property
    def open_checkout(self):
        return next((c for c in self.checkouts if c.status == ResellerCheckout.OUT), None)

    def to_dict(self, include_cost=False):
        d = {
            "id": self.id,
            "serial_number": self.serial_number,
            "title": self.title,
            "brand": self.brand,
            "model": self.model,
            "specs": self.specs,
            "condition": self.condition,
            "status": self.status,
            "status_label": self.status_label,
            "selling_price": str(self.selling_price),
            "reseller_price": str(self.effective_reseller_price),
        }
        if include_cost:
            d["cost_price"] = str(self.cost_price) if self.cost_price is not None else None
        return d


# ---------------------------------------------------------------- resellers
class Reseller(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    business_name = db.Column(db.String(120))
    phone = db.Column(db.String(40), nullable=False)
    whatsapp = db.Column(db.String(40))
    email = db.Column(db.String(120))
    address = db.Column(db.String(255))
    id_document = db.Column(db.String(120))  # e.g. ID card number kept for security
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=now)

    checkouts = db.relationship(
        "ResellerCheckout", back_populates="reseller", order_by="ResellerCheckout.checked_out_at.desc()"
    )

    @property
    def display_name(self):
        return f"{self.name} ({self.business_name})" if self.business_name else self.name

    @property
    def open_checkouts(self):
        return [c for c in self.checkouts if c.status == ResellerCheckout.OUT]


class ResellerCheckout(db.Model):
    """One laptop taken out by a reseller to show a customer.

    Laptops taken together share a `batch_code` so one handover slip can be printed.
    """

    OUT = "out"
    RETURNED = "returned"
    SOLD = "sold"
    STATUSES = {OUT: "Out with reseller", RETURNED: "Returned", SOLD: "Sold by reseller"}

    id = db.Column(db.Integer, primary_key=True)
    batch_code = db.Column(db.String(32), nullable=False, index=True)
    laptop_id = db.Column(db.Integer, db.ForeignKey("laptop.id"), nullable=False)
    reseller_id = db.Column(db.Integer, db.ForeignKey("reseller.id"), nullable=False)
    agreed_price = db.Column(Money, nullable=False)  # reseller price at the time of checkout
    checked_out_at = db.Column(db.DateTime, nullable=False, default=now)
    due_at = db.Column(db.DateTime, nullable=False, index=True)
    checked_out_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    status = db.Column(db.String(16), nullable=False, default=OUT, index=True)
    returned_at = db.Column(db.DateTime)
    received_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    return_condition = db.Column(db.String(255))
    sale_id = db.Column(db.Integer, db.ForeignKey("sale.id"))
    notes = db.Column(db.Text)
    last_reminder_at = db.Column(db.DateTime)

    laptop = db.relationship("Laptop", back_populates="checkouts")
    reseller = db.relationship("Reseller", back_populates="checkouts")
    checked_out_by = db.relationship("User", foreign_keys=[checked_out_by_id])
    received_by = db.relationship("User", foreign_keys=[received_by_id])
    sale = db.relationship("Sale")

    @property
    def status_label(self):
        return self.STATUSES.get(self.status, self.status)

    @property
    def is_overdue(self):
        return self.status == self.OUT and self.due_at < now()

    def minutes_left(self):
        return int((self.due_at - now()).total_seconds() // 60)


# ---------------------------------------------------------------- sales
class Sale(db.Model):
    RETAIL = "retail"
    RESELLER = "reseller"
    TYPES = {RETAIL: "Walk-in customer", RESELLER: "Reseller"}
    PAYMENT_METHODS = ("Cash", "Bank transfer", "POS / Card", "Mixed", "Other")

    id = db.Column(db.Integer, primary_key=True)
    receipt_number = db.Column(db.String(32), unique=True, index=True)
    sale_type = db.Column(db.String(16), nullable=False, default=RETAIL)
    customer_name = db.Column(db.String(120))
    customer_phone = db.Column(db.String(40))
    customer_email = db.Column(db.String(120))
    reseller_id = db.Column(db.Integer, db.ForeignKey("reseller.id"))
    payment_method = db.Column(db.String(30), nullable=False, default="Cash")
    discount = db.Column(Money, nullable=False, default=ZERO)
    amount_paid = db.Column(Money)
    notes = db.Column(db.Text)
    staff_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    is_void = db.Column(db.Boolean, nullable=False, default=False)
    voided_at = db.Column(db.DateTime)
    void_reason = db.Column(db.String(255))

    staff = db.relationship("User")
    reseller = db.relationship("Reseller")
    items = db.relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan")

    @property
    def subtotal(self):
        return sum((i.unit_price for i in self.items), ZERO)

    @property
    def total(self):
        return self.subtotal - (self.discount or ZERO)

    @property
    def cost_total(self):
        return sum((i.cost_price or ZERO for i in self.items), ZERO)

    @property
    def has_missing_cost(self):
        return any(i.cost_price is None for i in self.items)

    @property
    def profit(self):
        return self.total - self.cost_total

    @property
    def balance_due(self):
        if self.amount_paid is None:
            return ZERO
        return max(self.total - self.amount_paid, ZERO)

    @property
    def change_due(self):
        if self.amount_paid is None:
            return ZERO
        return max(self.amount_paid - self.total, ZERO)

    @property
    def buyer_name(self):
        if self.sale_type == self.RESELLER and self.reseller:
            return self.reseller.display_name
        return self.customer_name or "Walk-in customer"


class SaleItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sale.id"), nullable=False)
    laptop_id = db.Column(db.Integer, db.ForeignKey("laptop.id"), nullable=False)
    # Snapshots so later price edits never change historic receipts or profit.
    description = db.Column(db.String(255), nullable=False)
    serial_number = db.Column(db.String(100), nullable=False)
    list_price = db.Column(Money, nullable=False)
    unit_price = db.Column(Money, nullable=False)
    cost_price = db.Column(Money)

    sale = db.relationship("Sale", back_populates="items")
    laptop = db.relationship("Laptop", back_populates="sale_items")

    @property
    def profit(self):
        if self.cost_price is None:
            return None
        return self.unit_price - self.cost_price


# ---------------------------------------------------------------- money out
class Expense(db.Model):
    CATEGORIES = ("Rent", "Salaries", "Electricity / Fuel", "Transport", "Repairs", "Internet / Phone", "Other")

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, index=True)
    category = db.Column(db.String(40), nullable=False, default="Other")
    description = db.Column(db.String(255), nullable=False)
    amount = db.Column(Money, nullable=False)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=now)

    recorded_by = db.relationship("User")


# ---------------------------------------------------------------- admin
class Setting(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(64), nullable=False, index=True)
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=now, index=True)

    user = db.relationship("User")
