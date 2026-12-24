"""Hisaab: smart expense splitter and budget tracker.

Page routes return HTML shells. All data travels through the JSON API below,
which the JavaScript in static/js calls with fetch().
"""
import os
import re
import secrets
import time
from datetime import date, datetime
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   render_template_string, request, send_from_directory, session, url_for)
from PIL import Image
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from algorithms import compute_splits, parse_receipt, parse_receipt_text, simplify_debts, to_cents
from db import BASE_DIR, CATEGORIES, SPLIT_TYPES, close_db, get_db, get_member_totals, init_db
from seed import seed

APP_NAME = "Hisaab"
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
IMAGE_TYPES = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 50_000_000
REMINDER_WAIT = "-24 hours"  # one reminder per person, per group, in this window
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")


def load_secret_key():
    """Reuse one random key between restarts so people stay signed in."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(BASE_DIR, ".secret_key")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as file:
            file.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as file:
        return file.read().strip()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=load_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,   # JavaScript cannot read the cookie
    SESSION_COOKIE_SAMESITE="Lax",  # other sites cannot send it with POST or DELETE (CSRF)
    MAX_CONTENT_LENGTH=MAX_IMAGE_BYTES + 100 * 1024,  # image plus form overhead
)
app.json.sort_keys = False
app.teardown_appcontext(close_db)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class ApiError(Exception):
    """Raise anywhere in an API route to answer with {"error": message}."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


@app.errorhandler(ApiError)
def handle_api_error(error):
    return jsonify(error=error.message), error.status


@app.errorhandler(HTTPException)
def handle_http_error(error):
    message = "The file is larger than 5 MB." if error.code == 413 else error.description
    if request.path.startswith("/api/"):
        return jsonify(error=message), error.code
    return render_template_string(
        """{% extends "base.html" %}{% block title %}{{ name }}{% endblock %}
        {% block content %}<section class="card empty"><h1>{{ name }}</h1><p>{{ message }}</p>
        <a class="btn btn-primary" href="/">Go to the dashboard</a></section>{% endblock %}""",
        name=error.name, message=message), error.code


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    app.logger.exception("Unhandled error", exc_info=error)
    if request.path.startswith("/api/"):
        return jsonify(error="Something went wrong on the server. Try again."), 500
    return "Something went wrong on the server. Try again.", 500


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# Auth and validation helpers
# ---------------------------------------------------------------------------
@app.before_request
def load_user():
    """Look up the signed-in user once per request."""
    g.user = None
    if request.endpoint == "static":
        return
    user_id = session.get("user_id")
    if user_id is not None:
        g.user = get_db().execute(
            "SELECT id, name, email, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
        if g.user is None:  # the account no longer exists
            session.clear()


@app.context_processor
def inject_template_globals():
    return {"app_name": APP_NAME, "user": g.get("user"), "today": date.today().isoformat(),
            "categories": CATEGORIES}


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            raise ApiError("Sign in to continue.", 401)
        return view(*args, **kwargs)
    return wrapped


def page_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("login_page"))
        return view(*args, **kwargs)
    return wrapped


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Send the request body as a JSON object.")
    return data


def text_field(data, key, label, max_length, required=True):
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(f"{label} must be text.")
    value = " ".join(value.split())
    if required and not value:
        raise ApiError(f"{label} is required.")
    if len(value) > max_length:
        raise ApiError(f"{label} can be at most {max_length} characters.")
    return value


def amount_field(data):
    try:
        cents = to_cents(data.get("amount"))
    except ValueError as error:
        raise ApiError(f"Amount: {error}") from None
    if cents <= 0:
        raise ApiError("Amount must be greater than zero.")
    return cents / 100


def require_group(group_id):
    """Return the group if the current user belongs to it."""
    conn = get_db()
    group = conn.execute(
        """SELECT g.*, u.name AS created_by_name FROM groups g
           JOIN users u ON u.id = g.created_by WHERE g.id = ?""", (group_id,)).fetchone()
    if group is None:
        raise ApiError("This group does not exist.", 404)
    if not is_member(group_id, g.user["id"]):
        raise ApiError("You are not a member of this group.", 403)
    return group


def is_member(group_id, user_id):
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return False
    return get_db().execute("SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                            (group_id, user_id)).fetchone() is not None


def group_plan(group_id):
    """The current simplified payments of a group."""
    members = get_member_totals(get_db(), group_id)
    return simplify_debts({m["id"]: m["balance"] for m in members})


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return redirect(url_for("dashboard_page" if g.user else "login_page"))


@app.get("/login")
def login_page():
    if g.user:
        return redirect(url_for("dashboard_page"))
    return render_template("login.html")


@app.get("/dashboard")
@page_login_required
def dashboard_page():
    return render_template("dashboard.html")


@app.get("/groups/<int:group_id>")
@page_login_required
def group_page(group_id):
    try:
        group = require_group(group_id)
    except ApiError as error:
        flash(error.message)
        return redirect(url_for("dashboard_page"))
    return render_template("group.html", group=group)


@app.get("/expenses/<int:expense_id>/receipt")
@page_login_required
def receipt_image(expense_id):
    """Show a stored receipt, but only to members of the expense's group."""
    row = get_db().execute(
        """SELECT e.receipt_path FROM expenses e
           JOIN group_members gm ON gm.group_id = e.group_id AND gm.user_id = ?
           WHERE e.id = ?""", (g.user["id"], expense_id)).fetchone()
    if row is None or not row["receipt_path"]:
        abort(404, "This receipt does not exist.")
    return send_from_directory(UPLOAD_DIR, row["receipt_path"])


# ---------------------------------------------------------------------------
# API: auth
# ---------------------------------------------------------------------------
def user_json(user):
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


def start_session(user_id):
    session.clear()
    session["user_id"] = user_id


@app.post("/api/auth/register")
def register():
    data = json_body()
    name = text_field(data, "name", "Name", 60)
    email = text_field(data, "email", "Email", 120).lower()
    password = data.get("password")
    if not EMAIL_PATTERN.fullmatch(email):
        raise ApiError("Enter a valid email address, like name@example.com.")
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise ApiError("Password must be 8 to 128 characters long.")

    conn = get_db()
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise ApiError("An account with this email already exists. Sign in instead.", 409)
    user_id = conn.execute("INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                           (name, email, generate_password_hash(password))).lastrowid
    conn.commit()
    start_session(user_id)
    return jsonify(user={"id": user_id, "name": name, "email": email}), 201


@app.post("/api/auth/login")
def login():
    data = json_body()
    email = text_field(data, "email", "Email", 120).lower()
    password = data.get("password")
    if not isinstance(password, str) or not password:
        raise ApiError("Password is required.")
    user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password):
        # Same message for both cases, so nobody can probe which emails exist.
        raise ApiError("Email or password is incorrect.", 401)
    start_session(user["id"])
    return jsonify(user=user_json(user))


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/auth/me")
@api_login_required
def me():
    return jsonify(user=user_json(g.user))


# ---------------------------------------------------------------------------
# API: groups
# ---------------------------------------------------------------------------
def user_groups(user_id):
    """Every group the user belongs to, with member count and their net balance."""
    conn = get_db()
    rows = conn.execute(
        """SELECT g.id, g.name, g.description, g.created_by, g.created_at,
                  (SELECT COUNT(*) FROM group_members x WHERE x.group_id = g.id) AS member_count,
                  (SELECT COALESCE(SUM(e.amount), 0) FROM expenses e WHERE e.group_id = g.id) AS total_spent
             FROM groups g JOIN group_members gm ON gm.group_id = g.id
            WHERE gm.user_id = ? ORDER BY g.created_at DESC, g.id DESC""", (user_id,)).fetchall()
    groups = []
    for row in rows:
        members = get_member_totals(conn, row["id"])
        mine = next(m["balance"] for m in members if m["id"] == user_id)
        groups.append({**dict(row), "total_spent": round(row["total_spent"], 2), "your_balance": mine,
                       "member_names": [m["name"] for m in members]})
    return groups


@app.get("/api/groups")
@api_login_required
def list_groups():
    return jsonify(groups=user_groups(g.user["id"]))


@app.post("/api/groups")
@api_login_required
def create_group():
    data = json_body()
    name = text_field(data, "name", "Group name", 60)
    description = text_field(data, "description", "Description", 200, required=False)
    conn = get_db()
    group_id = conn.execute("INSERT INTO groups (name, description, created_by) VALUES (?, ?, ?)",
                            (name, description, g.user["id"])).lastrowid
    conn.execute("INSERT INTO group_members (group_id, user_id) VALUES (?, ?)", (group_id, g.user["id"]))
    conn.commit()
    return jsonify(group={"id": group_id, "name": name, "description": description}), 201


@app.get("/api/groups/<int:group_id>")
@api_login_required
def group_details(group_id):
    group = require_group(group_id)
    conn = get_db()
    members = get_member_totals(conn, group_id)
    names = {m["id"]: m["name"] for m in members}

    # One query for all splits, then sort them into their expenses.
    splits_by_expense = {}
    for split in conn.execute(
            """SELECT s.expense_id, s.user_id, u.name, s.owed_amount FROM expense_splits s
               JOIN expenses e ON e.id = s.expense_id JOIN users u ON u.id = s.user_id
               WHERE e.group_id = ? ORDER BY s.id""", (group_id,)):
        splits_by_expense.setdefault(split["expense_id"], []).append(
            {"user_id": split["user_id"], "name": split["name"], "owed_amount": split["owed_amount"]})

    expenses = []
    for row in conn.execute(
            """SELECT e.*, u.name AS paid_by_name FROM expenses e JOIN users u ON u.id = e.paid_by
               WHERE e.group_id = ? ORDER BY e.expense_date DESC, e.id DESC""", (group_id,)):
        expense = dict(row)
        expense["has_receipt"] = bool(expense.pop("receipt_path"))
        expense["splits"] = splits_by_expense.get(row["id"], [])
        expenses.append(expense)

    plan = simplify_debts({m["id"]: m["balance"] for m in members})
    for payment in plan:
        payment["from_name"] = names[payment["from_id"]]
        payment["to_name"] = names[payment["to_id"]]
        payment["reminded_at"] = None
        payment["can_remind"] = False
        if g.user["id"] in (payment["from_id"], payment["to_id"]):  # reminders are private to the pair
            payment["reminded_at"] = conn.execute(
                """SELECT MAX(created_at) FROM reminders
                   WHERE group_id = ? AND sender_id = ? AND receiver_id = ?""",
                (group_id, payment["to_id"], payment["from_id"])).fetchone()[0]
            payment["can_remind"] = (payment["to_id"] == g.user["id"]
                                     and not reminded_recently(group_id, payment["from_id"]))

    settlements = [dict(row) for row in conn.execute(
        """SELECT t.id, t.payer_id, p.name AS payer_name, t.receiver_id, r.name AS receiver_name,
                  t.amount, t.settled_at
             FROM settlements t JOIN users p ON p.id = t.payer_id JOIN users r ON r.id = t.receiver_id
            WHERE t.group_id = ? ORDER BY t.settled_at DESC, t.id DESC""", (group_id,))]

    return jsonify(
        group={**dict(group), "is_creator": group["created_by"] == g.user["id"]},
        members=members, expenses=expenses, settlement_plan=plan, settlements=settlements,
        total_spent=round(sum(e["amount"] for e in expenses), 2))


@app.post("/api/groups/<int:group_id>/members")
@api_login_required
def add_member(group_id):
    require_group(group_id)
    email = text_field(json_body(), "email", "Email", 120).lower()
    conn = get_db()
    user = conn.execute("SELECT id, name, email FROM users WHERE email = ?", (email,)).fetchone()
    if user is None:
        raise ApiError(f"No account uses {email}. Ask them to register first.", 404)
    if is_member(group_id, user["id"]):
        raise ApiError(f"{user['name']} is already in this group.", 409)
    conn.execute("INSERT INTO group_members (group_id, user_id) VALUES (?, ?)", (group_id, user["id"]))
    conn.commit()
    return jsonify(member=user_json(user)), 201


@app.delete("/api/groups/<int:group_id>")
@api_login_required
def delete_group(group_id):
    group = require_group(group_id)
    if group["created_by"] != g.user["id"]:
        raise ApiError(f"Only {group['created_by_name']}, who created this group, can delete it.", 403)
    conn = get_db()
    receipts = [row["receipt_path"] for row in conn.execute(
        "SELECT receipt_path FROM expenses WHERE group_id = ? AND receipt_path IS NOT NULL", (group_id,))]
    conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))  # everything inside cascades
    conn.commit()
    for name in receipts:
        remove_upload(name)
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# API: expenses and settlements
# ---------------------------------------------------------------------------
@app.post("/api/groups/<int:group_id>/expenses")
@api_login_required
def add_expense(group_id):
    """Body: title, amount, category, expense_date, paid_by, split_type, and
    splits: [{"user_id": 1, "value": 25}, ...]. Leave splits out of an equal
    split to include every member. For exact, value is money; for percent, a percentage.
    """
    require_group(group_id)
    data = json_body()
    conn = get_db()

    title = text_field(data, "title", "Title", 100)
    amount = amount_field(data)
    if data.get("category") not in CATEGORIES:
        raise ApiError("Choose a category from the list.")
    if data.get("split_type") not in SPLIT_TYPES:
        raise ApiError("Split type must be equal, exact or percent.")

    try:
        expense_date = datetime.strptime(str(data.get("expense_date", "")), "%Y-%m-%d").date()
    except ValueError:
        raise ApiError("Enter the date as YYYY-MM-DD.") from None
    if expense_date > date.today():
        raise ApiError("The date cannot be in the future.")
    if expense_date.year < 2000:
        raise ApiError("The date cannot be before the year 2000.")

    if not is_member(group_id, data.get("paid_by")):
        raise ApiError("The person who paid must be a member of this group.")

    member_ids = [row["user_id"] for row in conn.execute(
        "SELECT user_id FROM group_members WHERE group_id = ? ORDER BY id", (group_id,))]
    splits = data.get("splits")
    if splits is None and data["split_type"] == "equal":
        entries = [(user_id, None) for user_id in member_ids]
    else:
        if not isinstance(splits, list) or not all(isinstance(item, dict) for item in splits):
            raise ApiError("Send splits as a list of people with their shares.")
        entries = [(item.get("user_id"), item.get("value")) for item in splits]
        if any(isinstance(uid, bool) or not isinstance(uid, int) or uid not in member_ids
               for uid, _ in entries):
            raise ApiError("Everyone in the split must be a member of this group.")
        if len({uid for uid, _ in entries}) != len(entries):
            raise ApiError("Each person can appear in the split only once.")
    try:
        owed = compute_splits(amount, data["split_type"], entries)
    except ValueError as error:
        raise ApiError(str(error)) from None

    receipt = data.get("receipt_path") or None
    if receipt is not None:
        # Only accept a file this user uploaded, and never a path outside uploads/.
        if (not isinstance(receipt, str) or receipt != secure_filename(receipt)
                or not receipt.startswith(f"u{g.user['id']}_")
                or not os.path.isfile(os.path.join(UPLOAD_DIR, receipt))):
            raise ApiError("The attached receipt was not found. Upload it again.")
        if conn.execute("SELECT 1 FROM expenses WHERE receipt_path = ?", (receipt,)).fetchone():
            raise ApiError("This receipt is already attached to another expense.", 409)

    expense_id = conn.execute(
        """INSERT INTO expenses (group_id, paid_by, title, amount, category, split_type, expense_date, receipt_path)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (group_id, data["paid_by"], title, amount, data["category"], data["split_type"],
         expense_date.isoformat(), receipt)).lastrowid
    conn.executemany("INSERT INTO expense_splits (expense_id, user_id, owed_amount) VALUES (?, ?, ?)",
                     [(expense_id, user_id, share) for user_id, share in owed.items()])
    conn.commit()  # the expense and its splits are saved together
    return jsonify(expense={"id": expense_id, "title": title, "amount": amount,
                            "splits": [{"user_id": u, "owed_amount": s} for u, s in owed.items()]}), 201


@app.delete("/api/expenses/<int:expense_id>")
@api_login_required
def delete_expense(expense_id):
    """Any member of the group can delete an expense, for example to fix a typo."""
    conn = get_db()
    expense = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
    if expense is None:
        raise ApiError("This expense no longer exists.", 404)
    require_group(expense["group_id"])
    conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))  # its splits cascade
    conn.commit()
    if expense["receipt_path"]:
        remove_upload(expense["receipt_path"])
    return jsonify(ok=True)


@app.post("/api/groups/<int:group_id>/settle")
@api_login_required
def settle(group_id):
    require_group(group_id)
    data = json_body()
    payer_id, receiver_id = data.get("payer_id"), data.get("receiver_id")
    amount = amount_field(data)
    if not is_member(group_id, payer_id) or not is_member(group_id, receiver_id):
        raise ApiError("Both people must be members of this group.")
    if payer_id == receiver_id:
        raise ApiError("The payer and the receiver must be different people.")

    conn = get_db()
    # Lock the database before reading balances. If two people press "Mark as
    # settled" together, the second one sees the new balance and is refused.
    conn.execute("BEGIN IMMEDIATE")
    members = {m["id"]: m for m in get_member_totals(conn, group_id)}
    payer, receiver = members[payer_id], members[receiver_id]
    if -payer["balance"] + 0.005 < amount or receiver["balance"] + 0.005 < amount:
        conn.rollback()
        raise ApiError(f"{payer['name']} does not owe {receiver['name']} that much. "
                       "The balances may have just changed.", 409)
    settlement_id = conn.execute(
        "INSERT INTO settlements (group_id, payer_id, receiver_id, amount) VALUES (?, ?, ?, ?)",
        (group_id, payer_id, receiver_id, amount)).lastrowid
    # The debt was just paid, so old reminders about it are finished.
    conn.execute("""UPDATE reminders SET read_at = datetime('now', 'localtime')
                    WHERE group_id = ? AND sender_id = ? AND receiver_id = ? AND read_at IS NULL""",
                 (group_id, receiver_id, payer_id))
    conn.commit()
    return jsonify(settlement={"id": settlement_id, "payer_id": payer_id, "receiver_id": receiver_id,
                               "amount": amount}), 201


# ---------------------------------------------------------------------------
# API: payment reminders
# ---------------------------------------------------------------------------
def reminded_recently(group_id, debtor_id):
    """True if the current user reminded this person within the waiting time."""
    return get_db().execute(
        """SELECT 1 FROM reminders WHERE group_id = ? AND sender_id = ? AND receiver_id = ?
           AND created_at > datetime('now', 'localtime', ?)""",
        (group_id, g.user["id"], debtor_id, REMINDER_WAIT)).fetchone() is not None


@app.post("/api/groups/<int:group_id>/remind")
@api_login_required
def send_reminder(group_id):
    """Ask someone who owes the current user to pay. Body: debtor_id, message (optional)."""
    require_group(group_id)
    data = json_body()
    debtor_id = data.get("debtor_id")
    message = text_field(data, "message", "Message", 200, required=False)
    if not is_member(group_id, debtor_id):
        raise ApiError("This person is not a member of this group.")

    conn = get_db()
    name = conn.execute("SELECT name FROM users WHERE id = ?", (debtor_id,)).fetchone()["name"]
    conn.execute("BEGIN IMMEDIATE")  # so a double click cannot send two reminders
    # The amount comes from the settle-up plan, never from the browser.
    payment = next((p for p in group_plan(group_id)
                    if p["from_id"] == debtor_id and p["to_id"] == g.user["id"]), None)
    if payment is None:
        conn.rollback()
        raise ApiError(f"{name} has nothing to pay you in this group right now.", 409)
    if reminded_recently(group_id, debtor_id):
        conn.rollback()
        raise ApiError(f"You already reminded {name} in the last 24 hours.", 429)
    reminder_id = conn.execute(
        "INSERT INTO reminders (group_id, sender_id, receiver_id, amount, message) VALUES (?, ?, ?, ?, ?)",
        (group_id, g.user["id"], debtor_id, payment["amount"], message)).lastrowid
    conn.commit()
    return jsonify(reminder={"id": reminder_id, "debtor_id": debtor_id, "amount": payment["amount"],
                             "message": message}), 201


@app.get("/api/reminders")
@api_login_required
def list_reminders():
    """Open reminders sent to the current user, newest first, one per group and sender."""
    rows = get_db().execute(
        """SELECT r.id, r.group_id, gr.name AS group_name, r.sender_id, u.name AS sender_name,
                  r.message, r.created_at
             FROM reminders r JOIN groups gr ON gr.id = r.group_id JOIN users u ON u.id = r.sender_id
            WHERE r.receiver_id = ? AND r.read_at IS NULL
            ORDER BY r.created_at DESC, r.id DESC""", (g.user["id"],)).fetchall()
    plans, seen, reminders = {}, set(), []
    for row in rows:
        group_id, pair = row["group_id"], (row["group_id"], row["sender_id"])
        if group_id not in plans:
            plans[group_id] = {p["to_id"]: p["amount"] for p in group_plan(group_id)
                               if p["from_id"] == g.user["id"]}
        # Balances may have changed since, so show today's amount and hide paid debts.
        amount = plans[group_id].get(row["sender_id"])
        if amount and pair not in seen:
            seen.add(pair)
            reminders.append({**dict(row), "amount": amount})
    return jsonify(reminders=reminders)


@app.post("/api/reminders/<int:reminder_id>/dismiss")
@api_login_required
def dismiss_reminder(reminder_id):
    """Hide a reminder, with any older ones from the same person in the same group."""
    conn = get_db()
    reminder = conn.execute("SELECT * FROM reminders WHERE id = ? AND receiver_id = ?",
                            (reminder_id, g.user["id"])).fetchone()
    if reminder is None:
        raise ApiError("This reminder does not exist.", 404)
    conn.execute("""UPDATE reminders SET read_at = datetime('now', 'localtime')
                    WHERE group_id = ? AND sender_id = ? AND receiver_id = ? AND read_at IS NULL""",
                 (reminder["group_id"], reminder["sender_id"], g.user["id"]))
    conn.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# API: receipt scanning
# ---------------------------------------------------------------------------
def remove_upload(name):
    try:
        os.remove(os.path.join(UPLOAD_DIR, secure_filename(name)))
    except OSError:
        pass  # already gone


def clean_old_uploads():
    """Delete scanned images older than a day that never became an expense."""
    used = {row["receipt_path"] for row in get_db().execute(
        "SELECT receipt_path FROM expenses WHERE receipt_path IS NOT NULL")}
    for entry in os.scandir(UPLOAD_DIR):
        if (entry.is_file() and re.match(r"u\d+_", entry.name) and entry.name not in used
                and time.time() - entry.stat().st_mtime > 24 * 60 * 60):
            remove_upload(entry.name)


@app.post("/api/ocr/scan")
@api_login_required
def scan_receipt():
    """Send a 'receipt' image, or 'raw_text' to run only the regex parser."""
    raw_text = request.form.get("raw_text", "").strip()
    if raw_text and "receipt" not in request.files:
        return jsonify(parse_receipt_text(raw_text[:10000]))

    file = request.files.get("receipt")
    if file is None or not file.filename:
        raise ApiError("Choose a receipt image to upload.")
    extension = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if extension not in IMAGE_TYPES:
        raise ApiError("Use a PNG, JPG or WEBP image.", 415)
    file.seek(0, os.SEEK_END)
    if file.tell() > MAX_IMAGE_BYTES:
        raise ApiError("The file is larger than 5 MB.", 413)
    file.seek(0)

    # The extension can lie, so check that the content really is an image.
    try:
        with Image.open(file.stream, formats=sorted(set(IMAGE_TYPES.values()))) as image:
            too_big = image.width * image.height > MAX_IMAGE_PIXELS
            image.verify()
    except Exception:
        raise ApiError("This file is not a readable PNG, JPG or WEBP image.", 415) from None
    if too_big:
        raise ApiError("This image has too many pixels. Use one under 50 megapixels.", 413)
    file.seek(0)

    clean_old_uploads()
    # Kept short on purpose: Windows refuses full paths longer than 260 characters.
    stem = secure_filename(file.filename.rsplit(".", 1)[0])[:10] or "receipt"
    filename = f"u{g.user['id']}_{secrets.token_hex(6)}_{stem}.{extension}"
    path = os.path.join(UPLOAD_DIR, filename)
    try:
        file.save(path)
    except OSError as error:
        app.logger.error("Could not save receipt: %s", error)
        raise ApiError("The server could not save this image. Check that the uploads folder "
                       "exists and that the project is not in a very deep folder.", 500) from None
    # A failed read is still a 200: the upload worked and the form stays usable.
    return jsonify({**parse_receipt(path), "receipt_path": filename})


# ---------------------------------------------------------------------------
# API: dashboard
# ---------------------------------------------------------------------------
@app.get("/api/dashboard")
@api_login_required
def dashboard():
    conn = get_db()
    user_id = g.user["id"]
    balances = [group["your_balance"] for group in user_groups(user_id)]
    you_owe = round(-sum(b for b in balances if b < 0), 2) + 0.0
    owed_to_you = round(sum(b for b in balances if b > 0), 2)

    # The last six calendar months, oldest first, including months with no spending.
    today = date.today()
    current = today.year * 12 + today.month - 1
    months = [date(i // 12, i % 12 + 1, 1) for i in range(current - 5, current + 1)]
    since = months[0].isoformat()

    # "Spending" is the user's own share of each expense, not the full bill they paid.
    by_month = {row["month"]: row["total"] for row in conn.execute(
        """SELECT strftime('%Y-%m', e.expense_date) AS month, SUM(s.owed_amount) AS total
             FROM expense_splits s JOIN expenses e ON e.id = s.expense_id
            WHERE s.user_id = ? AND e.expense_date >= ? GROUP BY month""", (user_id, since))}
    trend = [{"month": m.strftime("%Y-%m"), "label": m.strftime("%b"),
              "total": round(by_month.get(m.strftime("%Y-%m"), 0), 2)} for m in months]

    by_category = {row["category"]: round(row["total"], 2) for row in conn.execute(
        """SELECT e.category, SUM(s.owed_amount) AS total
             FROM expense_splits s JOIN expenses e ON e.id = s.expense_id
            WHERE s.user_id = ? AND e.expense_date >= ? GROUP BY e.category""", (user_id, since))}

    recent = [dict(row) for row in conn.execute(
        """SELECT e.id, e.title, e.amount, e.category, e.expense_date, e.group_id, g.name AS group_name,
                  e.paid_by, p.name AS paid_by_name, COALESCE(s.owed_amount, 0) AS your_share
             FROM expenses e
             JOIN group_members gm ON gm.group_id = e.group_id AND gm.user_id = ?
             JOIN groups g ON g.id = e.group_id
             JOIN users p ON p.id = e.paid_by
             LEFT JOIN expense_splits s ON s.expense_id = e.id AND s.user_id = ?
            ORDER BY e.expense_date DESC, e.id DESC LIMIT 8""", (user_id, user_id))]

    return jsonify(
        you_owe=you_owe, owed_to_you=owed_to_you, net_balance=round(owed_to_you - you_owe, 2),
        month_spend=trend[-1]["total"],
        category_breakdown={c: by_category[c] for c in CATEGORIES if c in by_category},
        monthly_trend=trend, recent_expenses=recent)


def prepare():
    """Get the app ready to run: folders, tables and, on first run, demo data."""
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    init_db()
    seed()


if __name__ == "__main__":
    prepare()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)),
            debug=os.environ.get("FLASK_DEBUG") == "1")
