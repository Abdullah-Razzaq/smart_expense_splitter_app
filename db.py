"""SQLite connection helper, schema and the shared balance query."""
import os
import sqlite3

from flask import g

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")

CATEGORIES = ("Food", "Rent", "Transport", "Utilities", "Entertainment", "Shopping", "Other")
SPLIT_TYPES = ("equal", "exact", "percent")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS groups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by  INTEGER NOT NULL REFERENCES users(id),
    created_at  DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS group_members (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    UNIQUE (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id     INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    paid_by      INTEGER NOT NULL REFERENCES users(id),
    title        TEXT NOT NULL,
    amount       REAL NOT NULL CHECK (amount > 0),
    category     TEXT NOT NULL CHECK (category IN
                 ('Food', 'Rent', 'Transport', 'Utilities', 'Entertainment', 'Shopping', 'Other')),
    split_type   TEXT NOT NULL CHECK (split_type IN ('equal', 'exact', 'percent')),
    expense_date DATE NOT NULL,
    receipt_path TEXT,
    created_at   DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS expense_splits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_id  INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    owed_amount REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settlements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    payer_id    INTEGER NOT NULL REFERENCES users(id),
    receiver_id INTEGER NOT NULL REFERENCES users(id),
    amount      REAL NOT NULL CHECK (amount > 0),
    settled_at  DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS reminders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    sender_id   INTEGER NOT NULL REFERENCES users(id),
    receiver_id INTEGER NOT NULL REFERENCES users(id),
    amount      REAL NOT NULL CHECK (amount > 0),
    message     TEXT NOT NULL DEFAULT '',
    created_at  DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
    read_at     DATETIME
);

CREATE INDEX IF NOT EXISTS idx_members_user      ON group_members(user_id);
CREATE INDEX IF NOT EXISTS idx_expenses_group    ON expenses(group_id, expense_date);
CREATE INDEX IF NOT EXISTS idx_splits_expense    ON expense_splits(expense_id);
CREATE INDEX IF NOT EXISTS idx_splits_user       ON expense_splits(user_id);
CREATE INDEX IF NOT EXISTS idx_settlements_group ON settlements(group_id);
CREATE INDEX IF NOT EXISTS idx_reminders_receiver ON reminders(receiver_id, read_at);
"""


def connect():
    """Open a new connection. SQLite needs foreign keys switched on per connection."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    """Return the connection for the current request, opening it on first use."""
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_error=None):
    """Close the request's connection. Anything not committed is rolled back."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    """Create any missing tables and indexes. Safe to run on every startup."""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def get_member_totals(conn, group_id):
    """Return every member of a group with their totals and net balance.

    balance = paid - owed + settlements paid - settlements received
    Positive means the group owes them; negative means they owe the group.
    """
    rows = conn.execute(
        """
        SELECT u.id, u.name, u.email,
               (SELECT COALESCE(SUM(e.amount), 0) FROM expenses e
                 WHERE e.group_id = gm.group_id AND e.paid_by = u.id) AS paid,
               (SELECT COALESCE(SUM(s.owed_amount), 0) FROM expense_splits s
                  JOIN expenses e ON e.id = s.expense_id
                 WHERE e.group_id = gm.group_id AND s.user_id = u.id) AS owed,
               (SELECT COALESCE(SUM(t.amount), 0) FROM settlements t
                 WHERE t.group_id = gm.group_id AND t.payer_id = u.id) AS sent,
               (SELECT COALESCE(SUM(t.amount), 0) FROM settlements t
                 WHERE t.group_id = gm.group_id AND t.receiver_id = u.id) AS received
          FROM group_members gm
          JOIN users u ON u.id = gm.user_id
         WHERE gm.group_id = ?
         ORDER BY gm.id
        """,
        (group_id,),
    ).fetchall()

    members = []
    for row in rows:
        balance = round(row["paid"] - row["owed"] + row["sent"] - row["received"], 2)
        members.append({
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "paid": round(row["paid"], 2),
            "owed": round(row["owed"], 2),
            "balance": balance + 0.0,  # turns -0.0 into 0.0
        })
    return members
