from datetime import timedelta
from decimal import Decimal as D

import pytest

from app import create_app
from app.models import Laptop, Reseller, ResellerCheckout, Sale, User, db, now


@pytest.fixture()
def app(tmp_path):
    app = create_app(
        {"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}", "WTF_CSRF_ENABLED": False, "TESTING": True}
    )
    with app.app_context():
        db.create_all()
        admin = User(username="boss", full_name="Boss", role=User.ROLE_ADMIN)
        admin.set_password("secret1")
        staff = User(username="ada", full_name="Ada", role=User.ROLE_STAFF)
        staff.set_password("secret1")
        db.session.add_all([admin, staff])
        db.session.commit()
    yield app


def login(client, username):
    return client.post("/login", data={"username": username, "password": "secret1"}, follow_redirects=True)


@pytest.fixture()
def admin(app):
    c = app.test_client()
    login(c, "boss")
    return c


@pytest.fixture()
def staff(app):
    c = app.test_client()
    login(c, "ada")
    return c


def add_laptop(client, serial, sell="300000", resell="280000", cost="250000"):
    return client.post(
        "/inventory/new",
        data={"serial_number": serial, "brand": "HP", "model": "EliteBook 840", "ram": "16GB",
              "selling_price": sell, "reseller_price": resell, "cost_price": cost, "condition": "Used"},
        follow_redirects=True,
    )


def add_reseller(app, name="Tunde"):
    with app.app_context():
        r = Reseller(name=name, phone="08000000001")
        db.session.add(r)
        db.session.commit()
        return r.id


def lap(app, serial):
    with app.app_context():
        return db.session.execute(db.select(Laptop).filter_by(serial_number=serial)).scalar_one()


def test_first_run_redirects_to_setup(tmp_path):
    app = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'x.db'}", "WTF_CSRF_ENABLED": False})
    c = app.test_client()
    assert c.get("/").headers["Location"].endswith("/setup")
    r = c.post("/setup", data={"shop_name": "Shop", "full_name": "Owner", "username": "owner",
                               "password": "abcdef", "password2": "abcdef", "currency_symbol": "$"},
               follow_redirects=True)
    assert b"Setup complete" in r.data
    assert c.get("/setup").status_code == 302


def test_add_laptop_and_duplicate_serial(admin, app):
    assert b"added to stock" in add_laptop(admin, "SN001").data
    r = add_laptop(admin, "sn001")  # case-insensitive duplicate
    assert b"already recorded" in r.data
    assert lap(app, "SN001").cost_price == D("250000.00")


def test_staff_cannot_set_or_see_cost(staff, app):
    add_laptop(staff, "SN002", cost="1")
    assert lap(app, "SN002").cost_price is None
    assert staff.get("/reports/").status_code == 403
    r = staff.get("/api/laptops/lookup?serial=SN002").get_json()
    assert "cost_price" not in r["laptop"]


def test_lookup_endpoint(admin):
    add_laptop(admin, "ABC123")
    assert admin.get("/api/laptops/lookup?serial=abc123").get_json()["found"] is True
    r = admin.get("/api/laptops/lookup?serial=NOPE")
    assert r.status_code == 404 and r.get_json()["found"] is False


def test_retail_sale_receipt_and_profit(admin, app):
    add_laptop(admin, "S1")
    add_laptop(admin, "S2", sell="200000", cost="210000")  # will sell at a loss
    l1, l2 = lap(app, "S1"), lap(app, "S2")
    r = admin.post("/sales/new", data={
        "sale_type": "retail", "laptop_id": [l1.id, l2.id], "price": ["300,000", "200000"],
        "discount": "10000", "customer_name": "Chidi", "payment_method": "Cash", "amount_paid": "500000",
    }, follow_redirects=True)
    assert b"SALES RECEIPT" in r.data and b"Chidi" in r.data and b"<svg" in r.data
    with app.app_context():
        sale = Sale.query.one()
        assert sale.receipt_number.startswith("RCP-")
        assert sale.total == D("490000.00")
        assert sale.profit == D("490000") - D("460000")
        assert sale.change_due == D("10000.00")
        assert {i.laptop.status for i in sale.items} == {Laptop.SOLD}
    report = admin.get("/reports/?preset=today").data
    assert b"Sold at a loss (1)" in report
    # selling it again is refused
    r = admin.post("/sales/new", data={"sale_type": "retail", "laptop_id": [l1.id], "price": ["1"]}, follow_redirects=True)
    assert b"cannot be sold" in r.data


def test_staff_price_lock(staff, app):
    with app.app_context():
        from app.utils import set_setting
        set_setting("staff_can_edit_price", "0")
        db.session.commit()
    add_laptop(staff, "S9")
    staff.post("/sales/new", data={"sale_type": "retail", "laptop_id": [lap(app, "S9").id], "price": ["5"]})
    with app.app_context():
        assert Sale.query.one().total == D("300000.00")


def test_reseller_checkout_return_and_alerts(staff, app):
    rid = add_reseller(app)
    add_laptop(staff, "R1")
    add_laptop(staff, "R2")
    due = (now() + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    r = staff.post("/resellers/checkout", data={
        "reseller_id": rid, "laptop_id": [lap(app, "R1").id, lap(app, "R2").id], "due_at": due,
    }, follow_redirects=True)
    assert b"HANDOVER SLIP" in r.data
    assert lap(app, "R1").status == Laptop.WITH_RESELLER
    alerts = staff.get("/api/alerts").get_json()
    assert len(alerts["due_soon"]) == 2 and alerts["overdue"] == []

    # cannot sell to a walk-in while a reseller has it
    r = staff.post("/sales/new", data={"sale_type": "retail", "laptop_id": [lap(app, "R1").id], "price": ["1"]}, follow_redirects=True)
    assert b"is out with" in r.data

    # make it overdue
    with app.app_context():
        for co in ResellerCheckout.query.all():
            co.due_at = now() - timedelta(minutes=5)
        db.session.commit()
    assert len(staff.get("/api/alerts").get_json()["overdue"]) == 2
    assert b"OVERDUE" in staff.get("/").data
    assert b"wa.me" in staff.get("/resellers/out").data

    # return by scanning serial
    r = staff.post("/resellers/return", data={"serial": "r1", "condition": "OK"}, follow_redirects=True)
    assert b"Returned:" in r.data
    assert lap(app, "R1").status == Laptop.IN_STOCK

    # reseller sold the other one: sale at reseller price closes the checkout
    r = staff.post("/sales/new", data={"sale_type": "reseller", "reseller_id": rid,
                                       "laptop_id": [lap(app, "R2").id], "price": ["280000"]}, follow_redirects=True)
    assert b"SALES RECEIPT" in r.data
    with app.app_context():
        co = ResellerCheckout.query.filter_by(status=ResellerCheckout.SOLD).one()
        assert co.sale.sale_type == Sale.RESELLER
        assert co.sale.items[0].list_price == D("280000.00")
    assert staff.get("/api/alerts").get_json()["overdue"] == []


def test_checkout_rejects_past_due_and_unavailable(staff, app):
    rid = add_reseller(app)
    add_laptop(staff, "P1")
    past = (now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    r = staff.post("/resellers/checkout", data={"reseller_id": rid, "laptop_id": [lap(app, "P1").id], "due_at": past}, follow_redirects=True)
    assert b"must be in the future" in r.data
    assert lap(app, "P1").status == Laptop.IN_STOCK


def test_void_sale_restores_stock(admin, staff, app):
    add_laptop(admin, "V1")
    staff.post("/sales/new", data={"sale_type": "retail", "laptop_id": [lap(app, "V1").id], "price": ["300000"]})
    with app.app_context():
        sale_id = Sale.query.one().id
    assert staff.post(f"/sales/{sale_id}/void", data={"reason": "x"}).status_code == 403
    admin.post(f"/sales/{sale_id}/void", data={"reason": "Customer returned it"})
    assert lap(app, "V1").status == Laptop.IN_STOCK
    with app.app_context():
        assert db.session.get(Sale, sale_id).is_void


def test_price_list_uses_reseller_price(admin, app):
    add_reseller(app)
    add_laptop(admin, "PL1", sell="500000", resell="450000")
    r = admin.get("/resellers/price-list")
    assert b"450,000.00" in r.data and b"wa.me" in r.data
    assert b"500,000" not in r.data
    assert b"450000" in admin.get("/resellers/price-list.csv").data


def test_admin_pages_and_permissions(admin, staff):
    for url in ("/admin/users", "/admin/settings", "/admin/audit", "/admin/expenses", "/reports/", "/inventory/import"):
        assert admin.get(url).status_code == 200, url
        assert staff.get(url).status_code == 403, url
    r = admin.post("/admin/expenses", data={"date": now().strftime("%Y-%m-%d"), "category": "Rent",
                                            "description": "Shop rent", "amount": "50000"}, follow_redirects=True)
    assert b"Expense recorded" in r.data
    assert b"Shop rent" in admin.get("/admin/audit?q=expense").data


def test_deactivated_user_cannot_login(admin, app):
    with app.app_context():
        uid = User.query.filter_by(username="ada").one().id
    admin.post(f"/admin/users/{uid}", data={"username": "ada", "full_name": "Ada", "role": "staff"})
    c = app.test_client()
    assert b"deactivated" in login(c, "ada").data


def test_csv_import(admin, app):
    import io
    csv_data = "serial_number,brand,model,selling_price,cost_price\nIMP1,Dell,Latitude,100000,80000\nIMP1,Dell,Dup,1,1\n,Dell,NoSerial,1,1\n"
    r = admin.post("/inventory/import", data={"file": (io.BytesIO(csv_data.encode()), "stock.csv")},
                   content_type="multipart/form-data", follow_redirects=True)
    assert b"Imported 1 laptop" in r.data and b"Row 3" in r.data and b"Row 4" in r.data


def test_every_page_renders_with_demo_data(app):
    with app.app_context():
        from app.demo import seed
        seed()
    c = app.test_client()
    login(c, "boss")
    with app.app_context():
        sale_id = Sale.query.first().id
        lid = Laptop.query.first().id
        rid = Reseller.query.first().id
        batch = ResellerCheckout.query.first().batch_code
    for url in ["/", "/inventory/", "/inventory/?status=all", f"/inventory/{lid}", f"/inventory/{lid}/edit",
                f"/inventory/labels?id={lid}", "/inventory/new", "/sales/new", f"/sales/new?laptop={lid}", "/sales/",
                f"/sales/{sale_id}/receipt", "/resellers/", f"/resellers/{rid}", "/resellers/checkout",
                "/resellers/out", "/resellers/return", "/resellers/price-list", f"/resellers/handover/{batch}",
                "/reports/", "/reports/?preset=year", "/reports/sales.csv", "/inventory/export.csv",
                "/admin/backup", "/account/password"]:
        assert c.get(url).status_code == 200, url
