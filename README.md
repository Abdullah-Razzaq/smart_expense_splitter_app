# Hisaab: Smart Expense Splitter & Budget Tracker

Split shared costs, see who owes whom, settle up in the fewest payments the app can find, remind people to pay you back, and track your own spending. Built with Flask, SQLite, plain HTML/CSS/JavaScript and Chart.js.

## Run it

You need Python 3.10 or newer. On Windows, keep the project in a folder with a short path, such as `Documents\expense-splitter`, because installing packages can fail when paths go over 260 characters. Then open a terminal in this folder.

**Windows (PowerShell)**

```powershell
py -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
.\venv\Scripts\python seed.py
.\venv\Scripts\python app.py
```

**macOS / Linux**

```bash
python3 -m venv venv
./venv/bin/python -m pip install -r requirements.txt
./venv/bin/python seed.py
./venv/bin/python app.py
```

Open http://localhost:5000. Internet is only needed to load Chart.js; everything else works offline.

If port 5000 is busy, set another one first: `$env:PORT = 5001` (PowerShell) or `export PORT=5001`.

## Demo accounts

All four use the password `password123`.

| Name | Email |
|---|---|
| Hamza Khan | demo@example.com |
| Ali Raza | ali@example.com |
| Sara Ahmed | sara@example.com |
| Omar Farooq | omar@example.com |

`python seed.py` can be run again safely. `python seed.py --reset` deletes **all** data, including accounts you made, and starts over.

## Optional: receipt scanning

The app works without this. With Tesseract installed, a receipt photo fills in the title, amount, category and date. Without it, the photo is still attached and you can type the details or paste the receipt text.

- **Windows:** install from https://github.com/UB-Mannheim/tesseract/wiki. The default location is found automatically.
- **macOS:** `brew install tesseract`
- **Ubuntu / Debian:** `sudo apt install tesseract-ocr`

If it is installed somewhere else, set `TESSERACT_CMD` to the full path of the program. Restart the app afterwards.

## Files

| File | What it does |
|---|---|
| `app.py` | Pages, sign-in, validation and the REST API |
| `db.py` | Database tables, connection and the balance query |
| `algorithms.py` | Splitting, debt simplification and receipt parsing (no Flask or SQL) |
| `seed.py` | Demo data |
| `static/js/api.js` | Fetch wrapper, toasts, theme, menu; loaded on every page |
| `static/js/dashboard.js`, `group.js` | One file per page |

## Notes for the viva

- **Balance:** paid − share of expenses + settlements paid − settlements received. The balances in a group always add up to zero.
- **Debt simplification:** repeatedly match the largest debtor with the largest creditor. Each payment clears at least one person, so *n* people need at most *n* − 1 payments. It is greedy: fast and close to the minimum, but not guaranteed to be the absolute minimum, because finding that is NP-hard.
- **Rounding:** splits are calculated in whole cents. Rs 100 between three people becomes 33.34 + 33.33 + 33.33, never 99.99.
- **SQL injection:** every value from a user is passed as a `?` parameter.
- **XSS:** text from users is escaped by Jinja in templates and by `esc()` in JavaScript.
- **Sessions:** Flask keeps the user id in a signed, HttpOnly cookie. It cannot be changed without the secret key, which is generated on first run in `.secret_key`. The user is looked up in the database on every request.
- **CSRF:** the cookie is `SameSite=Lax`, so other sites cannot send it with POST or DELETE requests.
- **Double settlement:** the server locks the database, checks the current balances, and refuses a payment larger than the debt. Two people pressing "Mark as settled" together cannot record it twice.
- **Reminders:** you can only remind someone who owes you in the current settle-up plan. The server works out the amount, and allows one reminder per person per group every 24 hours. The other person sees it on their dashboard until they dismiss it or the debt is settled. Reminders stay inside the app; it does not send emails or SMS.
- **Permissions:** only members can see a group. Any member can add or delete expenses; only the creator can delete the group.
- **Spending** on the dashboard means your own share, not the full bills you paid.
