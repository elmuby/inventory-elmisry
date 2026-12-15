import os

import click
from flask import Flask, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect

from .models import User, db
from .utils import all_settings, format_money

csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or _load_or_create_secret(app.instance_path),
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", "sqlite:///" + os.path.join(app.instance_path, "shop.db")
        ),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        WTF_CSRF_TIME_LIMIT=None,
    )
    if config:
        app.config.update(config)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)

    from .views import admin, api, auth, dashboard, inventory, reports, resellers, sales

    for bp in (auth.bp, dashboard.bp, inventory.bp, sales.bp, resellers.bp, reports.bp, admin.bp, api.bp):
        app.register_blueprint(bp)

    with app.app_context():
        db.create_all()

    @app.before_request
    def require_setup():
        """Until the first admin exists, send everyone to the setup page."""
        if request.endpoint in ("auth.setup", "static") or app.config.get("TESTING_SKIP_SETUP"):
            return None
        if User.query.first() is None:
            return redirect(url_for("auth.setup"))
        return None

    @app.context_processor
    def inject_globals():
        from .notifications import due_alerts

        settings = all_settings()
        ctx = {"settings": settings, "shop_name": settings["shop_name"], "currency": settings["currency_symbol"]}
        if current_user.is_authenticated:
            overdue, due_soon = due_alerts()
            ctx["nav_overdue"] = len(overdue)
            ctx["nav_due_soon"] = len(due_soon)
        return ctx

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403, message="Only an admin can do that."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, message="That page or record does not exist."), 404

    app.jinja_env.filters["money"] = format_money
    app.jinja_env.filters["dt"] = lambda v, fmt="%d %b %Y %H:%M": v.strftime(fmt) if v else "—"

    _register_cli(app)
    return app


def _load_or_create_secret(instance_path):
    path = os.path.join(instance_path, "secret_key")
    if not os.path.exists(path):
        import secrets

        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def _register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--name", prompt="Full name")
    @click.password_option()
    def create_admin(username, name, password):
        """Create an admin account (e.g. if every admin is locked out)."""
        user = User(username=username.strip().lower(), full_name=name, role=User.ROLE_ADMIN)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Admin '{user.username}' created.")

    @app.cli.command("send-reminders")
    def send_reminders():
        """Email the owner a list of overdue / due-soon reseller laptops. Schedule with cron."""
        from .notifications import send_overdue_digest

        ok, message = send_overdue_digest()
        click.echo(message)
        if not ok:
            raise SystemExit(1)

    @app.cli.command("seed-demo")
    def seed_demo():
        """Fill an empty database with demo data to try the system out."""
        from .demo import seed

        click.echo(seed())
