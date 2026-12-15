from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..models import User, db
from ..utils import audit, safe_next, set_setting

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(request.form.get("password", "")):
            if not user.is_active_user:
                flash("This account has been deactivated. Contact the admin.", "danger")
            else:
                login_user(user, remember=bool(request.form.get("remember")))
                audit("auth.login", user.username)
                db.session.commit()
                return redirect(safe_next(request.args.get("next")) or url_for("dashboard.index"))
        else:
            flash("Wrong username or password.", "danger")
    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    """First-run page: create the owner/admin account and basic shop details."""
    if User.query.first() is not None:
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        f = request.form
        errors = []
        if not f.get("shop_name", "").strip():
            errors.append("Shop name is required.")
        if not f.get("username", "").strip() or not f.get("full_name", "").strip():
            errors.append("Username and your name are required.")
        if len(f.get("password", "")) < 6:
            errors.append("Password must be at least 6 characters.")
        if f.get("password") != f.get("password2"):
            errors.append("Passwords do not match.")
        if not errors:
            for key in ("shop_name", "shop_address", "shop_phone", "currency_symbol"):
                set_setting(key, f.get(key, "").strip())
            user = User(
                username=f["username"].strip().lower(),
                full_name=f["full_name"].strip(),
                role=User.ROLE_ADMIN,
            )
            user.set_password(f["password"])
            db.session.add(user)
            db.session.commit()
            login_user(user)
            flash("Setup complete. Welcome!", "success")
            return redirect(url_for("dashboard.index"))
        for e in errors:
            flash(e, "danger")
    return render_template("auth/setup.html")


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        f = request.form
        if not current_user.check_password(f.get("current", "")):
            flash("Current password is wrong.", "danger")
        elif len(f.get("new", "")) < 6:
            flash("New password must be at least 6 characters.", "danger")
        elif f.get("new") != f.get("new2"):
            flash("New passwords do not match.", "danger")
        else:
            current_user.set_password(f["new"])
            audit("auth.password_change", current_user.username)
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(url_for("dashboard.index"))
    return render_template("auth/password.html")
