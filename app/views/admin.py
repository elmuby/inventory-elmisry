import os
import sqlite3
import tempfile
from datetime import datetime

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from ..models import AuditLog, Expense, User, db, now
from ..notifications import send_email, send_overdue_digest
from ..utils import DEFAULT_SETTINGS, admin_required, all_settings, audit, set_setting, to_decimal

bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------------------------------------------------------------- users
@bp.route("/users")
@admin_required
def users():
    return render_template("admin/users.html", users=User.query.order_by(User.full_name).all())


@bp.route("/users/new", methods=["GET", "POST"])
@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@admin_required
def user_form(user_id=None):
    user = db.get_or_404(User, user_id) if user_id else User(role=User.ROLE_STAFF)
    if request.method == "POST":
        f = request.form
        errors = []
        username = f.get("username", "").strip().lower()
        if not username or not f.get("full_name", "").strip():
            errors.append("Username and full name are required.")
        clash = User.query.filter_by(username=username).first()
        if clash and clash.id != user.id:
            errors.append("That username is taken.")
        role = f.get("role") if f.get("role") in User.ROLES else User.ROLE_STAFF
        password = f.get("password", "")
        if user_id is None and len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if password and len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        active = bool(f.get("is_active_user"))
        if user.id == current_user.id and (role != User.ROLE_ADMIN or not active):
            errors.append("You cannot remove your own admin access or deactivate yourself.")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            user.username = username
            user.full_name = f["full_name"].strip()
            user.phone = f.get("phone", "").strip() or None
            user.role = role
            user.is_active_user = active
            if password:
                user.set_password(password)
            if user_id is None:
                db.session.add(user)
            audit("user.save", f"{user.username} ({user.role}{'' if active else ', inactive'})" + ("; password set" if password else ""))
            db.session.commit()
            flash("User saved.", "success")
            return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=user, roles=User.ROLES)


# ---------------------------------------------------------------- settings
SETTING_KEYS = [k for k in DEFAULT_SETTINGS]


@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "save":
            for key in SETTING_KEYS:
                if key == "smtp_password" and not request.form.get(key):
                    continue  # blank means "keep the saved password"
                if key == "staff_can_edit_price":
                    set_setting(key, "1" if request.form.get(key) else "0")
                    continue
                if key in request.form:
                    set_setting(key, request.form.get(key, "").strip())
            audit("settings.save", "")
            db.session.commit()
            flash("Settings saved.", "success")
        elif action == "test_email":
            ok, msg = send_email(all_settings()["alert_email"], "Test email from the shop system", "Email works.")
            flash(msg, "success" if ok else "danger")
        elif action == "send_digest":
            ok, msg = send_overdue_digest()
            flash(msg, "success" if ok else "danger")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", s=all_settings())


# ---------------------------------------------------------------- audit log
@bp.route("/audit")
@admin_required
def audit_log():
    q = request.args.get("q", "").strip()
    query = AuditLog.query
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(AuditLog.action.ilike(like), AuditLog.details.ilike(like)))
    page = query.order_by(AuditLog.created_at.desc()).paginate(per_page=100)
    return render_template("admin/audit.html", page=page, q=q)


# ---------------------------------------------------------------- expenses
@bp.route("/expenses", methods=["GET", "POST"])
@admin_required
def expenses():
    if request.method == "POST":
        f = request.form
        try:
            exp = Expense(
                date=datetime.strptime(f.get("date", ""), "%Y-%m-%d").date(),
                category=f.get("category") or "Other",
                description=f.get("description", "").strip(),
                amount=to_decimal(f.get("amount")),
                recorded_by=current_user,
            )
            if not exp.description:
                raise ValueError("Description is required.")
        except ValueError as e:
            flash(str(e) if "does not match" not in str(e) else "Enter a valid date.", "danger")
        else:
            db.session.add(exp)
            audit("expense.add", f"{exp.date} {exp.category}: {exp.description} {exp.amount}")
            db.session.commit()
            flash("Expense recorded.", "success")
        return redirect(url_for("admin.expenses"))
    rows = Expense.query.order_by(Expense.date.desc(), Expense.id.desc()).limit(200).all()
    return render_template("admin/expenses.html", rows=rows, categories=Expense.CATEGORIES, today=now().date())


@bp.route("/expenses/<int:expense_id>/delete", methods=["POST"])
@admin_required
def delete_expense(expense_id):
    exp = db.get_or_404(Expense, expense_id)
    audit("expense.delete", f"{exp.date} {exp.category}: {exp.description} {exp.amount}")
    db.session.delete(exp)
    db.session.commit()
    flash("Expense deleted.", "success")
    return redirect(url_for("admin.expenses"))


# ---------------------------------------------------------------- backup
@bp.route("/backup")
@admin_required
def backup():
    """Download a consistent copy of the SQLite database."""
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite:///"):
        flash("Backups from this page only work with the built-in SQLite database.", "warning")
        return redirect(url_for("admin.settings"))
    src_path = uri.replace("sqlite:///", "", 1)
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    with sqlite3.connect(src_path) as src, sqlite3.connect(tmp) as dst:
        src.backup(dst)
    audit("backup.download", "")
    db.session.commit()
    return send_file(tmp, as_attachment=True, download_name=f"shop-backup-{now():%Y%m%d-%H%M}.db")
