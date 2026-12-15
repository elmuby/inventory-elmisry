"""Demo data so the system can be tried out (`flask seed-demo`). Never run on the real shop database."""
from datetime import timedelta
from decimal import Decimal as D

from .models import Expense, Laptop, Reseller, User, db, now
from .services import checkout_to_reseller, create_sale
from .utils import set_setting

STOCK = [
    ("HP", "EliteBook 840 G6", "Core i5 8th Gen", "16GB", "256GB SSD", '14"', "UK used", 180000, 230000, 210000),
    ("HP", "EliteBook 840 G6", "Core i5 8th Gen", "16GB", "256GB SSD", '14"', "UK used", 180000, 230000, 210000),
    ("Dell", "Latitude 7490", "Core i7 8th Gen", "16GB", "512GB SSD", '14"', "UK used", 210000, 270000, 250000),
    ("Dell", "XPS 13 9310", "Core i7 11th Gen", "16GB", "512GB SSD", '13.3"', "Open box", 520000, 640000, 600000),
    ("Lenovo", "ThinkPad T480", "Core i5 8th Gen", "8GB", "256GB SSD", '14"', "UK used", 150000, 195000, 180000),
    ("Lenovo", "IdeaPad 3", "Ryzen 5 5500U", "8GB", "512GB SSD", '15.6"', "New", 330000, 395000, 375000),
    ("Apple", "MacBook Air M1", "Apple M1", "8GB", "256GB SSD", '13.3"', "UK used", 480000, 590000, 560000),
    ("Apple", "MacBook Pro 14 M2 Pro", "Apple M2 Pro", "16GB", "512GB SSD", '14"', "New", 1450000, 1650000, 1590000),
    ("Asus", "VivoBook 15", "Core i3 11th Gen", "8GB", "256GB SSD", '15.6"', "New", 260000, 310000, 295000),
    ("Acer", "Aspire 5", "Core i5 12th Gen", "8GB", "512GB SSD", '15.6"', "New", 340000, 410000, 390000),
]


def seed():
    if Laptop.query.first() is not None:
        return "The database already has laptops; demo data was not added."
    admin = User.query.filter_by(role=User.ROLE_ADMIN).first()
    if admin is None:
        admin = User(username="admin", full_name="Shop Owner", role=User.ROLE_ADMIN)
        admin.set_password("admin123")
        db.session.add(admin)
        set_setting("shop_name", "Demo Laptop Store")
    staff = User.query.filter_by(username="staff").first()
    if staff is None:
        staff = User(username="staff", full_name="Sales Staff", role=User.ROLE_STAFF)
        staff.set_password("staff123")
        db.session.add(staff)

    laptops = []
    for n, (brand, model, cpu, ram, disk, screen, cond, cost, sell, resell) in enumerate(STOCK, 1):
        laptop = Laptop(
            serial_number=f"DEMO{n:04d}{brand[:2].upper()}",
            brand=brand, model=model, processor=cpu, ram=ram, storage=disk, screen=screen,
            condition=cond, cost_price=D(cost), selling_price=D(sell), reseller_price=D(resell),
            added_by=admin, created_at=now() - timedelta(days=10),
        )
        db.session.add(laptop)
        laptops.append(laptop)

    r1 = Reseller(name="Tunde", business_name="TechHub Gadgets", phone="+2348000000001", whatsapp="+2348000000001")
    r2 = Reseller(name="Amaka", business_name="Amaka Computers", phone="+2348000000002")
    db.session.add_all([r1, r2])
    db.session.flush()

    s1 = create_sale(staff=staff, lines=[(laptops[0], D(230000))], customer_name="Walk-in buyer", payment_method="Cash")
    s1.created_at = now() - timedelta(days=2)
    create_sale(staff=staff, lines=[(laptops[4], D(190000))], customer_name="Chidi", customer_phone="08000000003",
                payment_method="Bank transfer")
    checkout_to_reseller(staff=staff, reseller=r1, laptops=[laptops[2], laptops[6]], due_at=now() + timedelta(minutes=40))
    _, overdue = checkout_to_reseller(staff=staff, reseller=r2, laptops=[laptops[8]], due_at=now() + timedelta(minutes=1))
    overdue[0].due_at = now() - timedelta(hours=1)  # show an overdue example
    create_sale(staff=staff, lines=[(laptops[5], D(375000))], sale_type="reseller", reseller=r2,
                payment_method="Bank transfer")
    db.session.add(Expense(date=now().date(), category="Electricity / Fuel", description="Generator fuel",
                           amount=D(15000), recorded_by=admin))
    db.session.commit()
    return "Demo data added. Logins: admin / admin123 (if created) and staff / staff123."
