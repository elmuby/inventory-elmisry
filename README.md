# Laptop Shop Manager

A browser-based system for a laptop shop. It covers stock, sales and receipts, resellers, profit and loss, and admin.
It runs on one computer in the shop. Every other device on the shop Wi-Fi (PCs, tablets, phones) uses it through a browser.

## What it does

| Shop activity | In the system |
|---|---|
| Recording serial numbers on paper | **Stock → Add laptop**: scan the serial with a USB/Bluetooth barcode scanner or a phone camera. Duplicate serials are rejected. **Save & add another** keeps the model and specs, so a batch of identical laptops only needs each serial scanned. |
| Selling and issuing receipts | **New sale**: scan laptops into the cart, enter the customer, payment method, discount and amount paid (change is worked out for you). A printable receipt follows, with the serial numbers and a barcode. It works on A4 or an 80mm thermal printer. |
| Resellers taking laptops to show customers | **Resellers → Give laptops**: choose the reseller, scan the laptops and set a return time (defaults to today's closing time). A handover slip prints for the reseller to sign. |
| Recording returns on paper | **Resellers → Record a return**: scan the serial and the laptop goes back to *In stock*. A late return is flagged. |
| Reseller sold the laptop | Click **Sold** on the laptop. The sale is recorded at the reseller price and their checkout is closed. |
| Sending resellers the list of available laptops | **Resellers → Send available list**: in-stock laptops at reseller prices. Send it on WhatsApp (to one reseller or any chat/group), copy the text, print, or save as PDF or CSV. |
| Separate reseller price | Each laptop has a selling price and a reseller price. Reseller sales and checkouts use the reseller price automatically. |
| Profit and loss | **Profit & loss** (admin): sales, cost of laptops sold, gross profit, expenses, net profit, broken down by sale type, staff, brand and day. Laptops sold at a loss and laptops missing a cost price are flagged. CSV export. |
| Return reminders | The dashboard and the bell icon show laptops **due soon** (default: within 60 minutes) and **overdue**. Pop-up alerts appear on every open screen. **Remind** opens WhatsApp or SMS with a reminder already written for the reseller. An optional email digest is available (see below). |
| Admin | Staff accounts (admin/staff roles, deactivating leavers), settings, an activity log of every sale, price change, checkout, return and void, expenses, voiding sales (laptops go back into stock), CSV stock import/export and database backup. |

**Staff vs admin:** staff can sell, add stock and handle resellers. Only admins see cost prices and profit, void sales, delete records, and manage accounts and settings. In Settings you can stop staff from changing prices at the till.

## Install and run

Requires Python 3.10+.

```bash
cd laptopshop
python -m venv .venv
```

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\activate
```

```bash
pip install -r requirements.txt
```

```bash
python run.py
```

Open <http://localhost:5000>. The first visit asks for the shop name, currency symbol and the owner's admin account.
Other devices on the same network open `http://<this computer's IP>:5000`.

To try it out with sample data first (use a separate database, not the real one):

```bash
DATABASE_URL=sqlite:////tmp/demo.db flask --app run seed-demo
```

```bash
DATABASE_URL=sqlite:////tmp/demo.db python run.py
```

The demo logins are `admin` / `admin123` and `staff` / `staff123`.

Data is stored in `instance/shop.db`. **Back it up regularly** (Admin → Download backup) and keep copies off the shop computer.

## Barcode scanning

* **USB or Bluetooth scanner** (recommended, and cheap): no setup needed. Scanners type like a keyboard, so click any scan box and scan. The navbar box on every page jumps straight to that laptop's record.
* **Phone or laptop camera**: the **Camera** button. Browsers only allow the camera on `https://` or `localhost`. To scan with phones over the shop Wi-Fi, put the app behind HTTPS (for example Caddy as a reverse proxy, or a Cloudflare Tunnel).
* Laptops with no readable serial barcode: tick them on the Stock page and **Print barcode labels**.

## Email reminders (optional)

In Admin → Settings, enter SMTP details and the address that should receive alerts, then click **Send test email**.
To get a list of overdue laptops automatically, schedule this command, for example every 30 minutes in cron or Windows Task Scheduler:

```bash
flask --app run send-reminders
```

## Tests

```bash
python -m pytest -q
```

## Project layout

```
app/
  models.py         database tables (Laptop, Reseller, ResellerCheckout, Sale, SaleItem, Expense, User, Setting, AuditLog)
  services.py       business rules: create/void sale, checkout/return (one place for all rules)
  notifications.py  due/overdue alerts, WhatsApp/SMS reminder links, email digest
  views/            pages: inventory, sales, resellers, reports, admin, auth, JSON api
  templates/        HTML (Bootstrap 5, works offline: no CDN)
  static/js/app.js  scanning, camera scanner, alert pop-ups
tests/              automated tests for every workflow
```

## Ideas for later

* Automatic SMS/WhatsApp reminders through a gateway (Twilio, Termii, WhatsApp Business API). Add a sender in `notifications.py`.
* Customer database and warranty/repair tracking by serial number.
* Partial payments and debts (a balance-owed field is already on each sale).
* Per-reseller pricing, or a reseller credit limit.
* Purchases from suppliers and supplier payments.
* Multiple branches, and PostgreSQL (set `DATABASE_URL`; the code uses SQLAlchemy).
* Database migrations (Flask-Migrate) once the schema starts to change.
