"""Fill the database with demo data.

    python seed.py           adds the demo data once; running it again changes nothing
    python seed.py --reset   deletes ALL data first, then adds the demo data
"""
import sys
from datetime import date

from werkzeug.security import generate_password_hash

from algorithms import compute_splits
from db import connect, init_db

DEMO_PASSWORD = "password123"

USERS = [
    ("demo", "Hamza Khan", "demo@example.com"),
    ("ali", "Ali Raza", "ali@example.com"),
    ("sara", "Sara Ahmed", "sara@example.com"),
    ("omar", "Omar Farooq", "omar@example.com"),
]
EVERYONE = {"demo": None, "ali": None, "sara": None, "omar": None}

# (months ago, day, title, amount, category, paid by, split type, shares)
GROUPS = [
    {
        "name": "Hostel Roommates",
        "description": "Rent, bills and groceries for Room 12",
        "created_by": "demo",
        "members": ["demo", "ali", "sara", "omar"],
        "expenses": [
            (3, 1, "September room rent", 48000, "Rent", "demo", "equal", EVERYONE),
            (3, 6, "Electricity bill", 9640, "Utilities", "ali", "equal", EVERYONE),
            (3, 18, "Kitchen utensils and rice cooker", 7350, "Shopping", "sara", "exact",
             {"demo": 2000, "ali": 2000, "sara": 1850, "omar": 1500}),
            (2, 1, "October room rent", 48000, "Rent", "ali", "equal", EVERYONE),
            (2, 9, "Monthly groceries", 12480, "Food", "demo", "percent",
             {"demo": 30, "ali": 30, "sara": 20, "omar": 20}),
            (2, 21, "Fiber internet, two months", 6000, "Utilities", "omar", "equal", EVERYONE),
            (1, 1, "November room rent", 48000, "Rent", "sara", "equal", EVERYONE),
            (1, 14, "Cricket match tickets", 5400, "Entertainment", "demo", "equal",
             {"demo": None, "ali": None, "omar": None}),
            (0, 1, "December room rent", 48000, "Rent", "demo", "equal", EVERYONE),
            (0, 3, "Gas heater repair", 3200, "Utilities", "ali", "equal", EVERYONE),
            (0, 5, "Biryani night", 4150, "Food", "omar", "exact",
             {"demo": 1200, "ali": 1150, "sara": 800, "omar": 1000}),
        ],
        "settlements": [(1, 5, "omar", "demo", 9000)],
    },
    {
        "name": "Northern Areas Trip",
        "description": "Hunza and Skardu, one week by road",
        "created_by": "sara",
        "members": ["demo", "ali", "sara", "omar"],
        "expenses": [
            (2, 11, "Jeep rental to Hunza", 42000, "Transport", "sara", "equal", EVERYONE),
            (2, 12, "Guest house in Karimabad", 36000, "Other", "ali", "percent",
             {"demo": 25, "ali": 25, "sara": 30, "omar": 20}),
            (2, 13, "Dinner at Baltit cafe", 8760, "Food", "demo", "equal", EVERYONE),
            (2, 14, "Attabad Lake boating", 6000, "Entertainment", "omar", "equal", EVERYONE),
            (2, 15, "Fuel for the return drive", 15300, "Transport", "demo", "equal", EVERYONE),
            (2, 16, "Dry fruit and pashmina shawls", 11200, "Shopping", "sara", "exact",
             {"demo": 4200, "sara": 5500, "omar": 1500}),
        ],
        "settlements": [(1, 2, "omar", "sara", 10000)],
        "reminder": ("sara", "demo", 7155, "Hi Hamza, please send my share of the trip when you can. Thanks!"),
    },
]

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def day_in_month(months_ago, day):
    """A date `months_ago` months back, never later than today."""
    today = date.today()
    index = today.year * 12 + today.month - 1 - months_ago
    return min(date(index // 12, index % 12 + 1, day), today)


def seed(reset=False):
    """Insert the demo data. Returns True if anything was added."""
    init_db()
    conn = connect()
    try:
        with conn:  # one transaction: either everything is added or nothing is
            if reset:
                for table in ("reminders", "settlements", "expense_splits", "expenses", "group_members", "groups", "users"):
                    conn.execute(f"DELETE FROM {table}")  # table names are fixed above, not user input
            elif conn.execute("SELECT 1 FROM users WHERE email = ?", (USERS[0][2],)).fetchone():
                return False

            ids = {}
            for key, name, email in USERS:
                existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                ids[key] = existing["id"] if existing else conn.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, generate_password_hash(DEMO_PASSWORD)),
                ).lastrowid

            for group in GROUPS:
                started = day_in_month(3, 1).isoformat()
                group_id = conn.execute(
                    "INSERT INTO groups (name, description, created_by, created_at) VALUES (?, ?, ?, ?)",
                    (group["name"], group["description"], ids[group["created_by"]], f"{started} 09:00:00"),
                ).lastrowid
                conn.executemany("INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
                                 [(group_id, ids[key]) for key in group["members"]])

                for months_ago, day, title, amount, category, payer, split_type, shares in group["expenses"]:
                    when = day_in_month(months_ago, day)
                    if title.endswith("room rent"):  # keep the month in the title true to its date
                        title = f"{MONTHS[when.month - 1]} room rent"
                    expense_id = conn.execute(
                        """INSERT INTO expenses
                           (group_id, paid_by, title, amount, category, split_type, expense_date, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (group_id, ids[payer], title, amount, category, split_type,
                         when.isoformat(), f"{when.isoformat()} 18:00:00"),
                    ).lastrowid
                    owed = compute_splits(amount, split_type, [(ids[k], v) for k, v in shares.items()])
                    conn.executemany(
                        "INSERT INTO expense_splits (expense_id, user_id, owed_amount) VALUES (?, ?, ?)",
                        [(expense_id, user_id, share) for user_id, share in owed.items()])

                for months_ago, day, payer, receiver, amount in group["settlements"]:
                    when = day_in_month(months_ago, day).isoformat()
                    conn.execute(
                        """INSERT INTO settlements (group_id, payer_id, receiver_id, amount, settled_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (group_id, ids[payer], ids[receiver], amount, f"{when} 20:00:00"))

                if "reminder" in group:
                    sender, receiver, amount, message = group["reminder"]
                    conn.execute(
                        """INSERT INTO reminders (group_id, sender_id, receiver_id, amount, message)
                           VALUES (?, ?, ?, ?, ?)""",
                        (group_id, ids[sender], ids[receiver], amount, message))
        return True
    finally:
        conn.close()


if __name__ == "__main__":
    if seed(reset="--reset" in sys.argv[1:]):
        print("Demo data added.")
    else:
        print("Demo data is already there, so nothing changed. Use --reset to start over.")
    print(f"Sign in with {USERS[0][2]} / {DEMO_PASSWORD}")
