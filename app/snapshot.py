"""
Snapshot export: after each background Plaid sync, writes a small JSON
summary of the Dashboard/Trends figures to SNAPSHOT_DIR (a Google Drive
for desktop folder), for a dashboard in Claude Duet to read.

Aggregates and display data only -- never tokens, Plaid ids, account
ids, masks or anything from .env. Every figure goes through the same
helpers the app's pages use (spend_amount / earned_amount, the trailing
"typical" window, get_category_color_series), so it matches them.

A failed export never breaks the sync: export_snapshot() logs and returns.
"""
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from dotenv import load_dotenv
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import AccountType, CategoryKind, Transaction, TransactionType
from app.services import (
    earned_amount,
    get_all_balances,
    get_category_color_series,
    get_month_summary,
    get_pending_reimbursements,
    get_total_balance,
    get_trailing_average_expense,
    get_trailing_average_income,
    spend_amount,
)

load_dotenv()

SNAPSHOT_FILENAME = "expense-tracker-snapshot.json"
SCHEMA_VERSION = 1
TYPICAL_MONTHS = 12  # the Dashboard's trailing window
TREND_FULL_MONTHS = 6
RECENT_COUNT = 15
MAX_BYTES = 100 * 1024
UNCATEGORIZED = "Other"  # same bucket Trends puts uncategorized spend in

CENT = Decimal("0.01")

# Leading brand in an account's name ("BofA Checking" -> BofA). The app
# doesn't store the institution, so this is display-only best effort.
KNOWN_INSTITUTIONS = [
    "Bank of America", "BofA", "Chase", "American Express", "AMEX", "Discover",
    "Capital One", "Citi", "Wells Fargo", "Venmo", "PayPal", "Cash App", "Apple",
    "Ally", "Schwab", "Fidelity", "Vanguard", "Marcus", "SoFi", "US Bank", "PNC", "TD",
]

# "x1234", "...1234", "•••• 1234", "(1234)", "ending in 1234", "#1234",
# or any bare run of 4+ digits.
_MASK_RE = re.compile(
    r"\s*[\(\[]?\s*(?:ending(?:\s+in)?|acct|account|x+|\*+|•+|…|\.{2,}|#|-)\s*\d{2,}\s*[\)\]]?"
    r"|\s*[\(\[]?\b\d{4,}\b[\)\]]?",
    re.IGNORECASE,
)


def _cents(value) -> Decimal:
    """Rounded exactly like the app's `money` filter (float, 2 places), so
    figures match the Dashboard to the cent."""
    return Decimal(f"{float(value or 0):.2f}")


def _money(value) -> float:
    return float(_cents(value))


def _round_to_total(values: list[Decimal], total: Decimal) -> list[Decimal]:
    """Rounds each value to the cent so the rounded values sum to the
    rounded total exactly (largest remainder), instead of drifting a cent."""
    target = _cents(total)
    floors = [(v / CENT).to_integral_value(rounding="ROUND_FLOOR") * CENT for v in values]
    remainder = int(((target - sum(floors, Decimal(0))) / CENT).to_integral_value())
    order = sorted(range(len(values)), key=lambda i: -(values[i] - floors[i]))
    if remainder < 0:
        order = list(reversed(order))
    out = list(floors)
    for i in order[: abs(remainder)]:
        out[i] += CENT if remainder > 0 else -CENT
    return out


def _clean_name(name: str) -> str:
    cleaned = re.sub(r"\s{2,}", " ", _MASK_RE.sub("", name or "")).strip(" -–—·|")
    return cleaned or "Account"


def _institution(name: str) -> str | None:
    lowered = (name or "").lower()
    for brand in KNOWN_INSTITUTIONS:
        if lowered == brand.lower() or lowered.startswith(brand.lower() + " "):
            return brand
    return None


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


def _typical_window(db: Session, txn_type: TransactionType, living_only: bool) -> list[Transaction]:
    """The transactions behind the Dashboard's "typical" figure for the
    current month -- the same window as services._trailing_average with
    months=TYPICAL_MONTHS, all accounts. Divided by the months count that
    get_trailing_average_* returns."""
    today = date.today()
    this_month = date(today.year, today.month, 1)
    types = (
        [TransactionType.EXPENSE, TransactionType.INCOME]
        if txn_type == TransactionType.EXPENSE
        else [TransactionType.INCOME]
    )

    def scope(query):
        query = query.where(Transaction.type.in_(types))
        if living_only:
            query = query.where(Transaction.exclude_from_living == False)  # noqa: E712
        return query

    earliest = db.scalar(
        scope(select(func.min(Transaction.date)))
        .where(Transaction.type == txn_type, Transaction.date < this_month + relativedelta(months=1))
    )
    if earliest is None:
        return []
    if earliest < this_month:
        last_month, window_end = this_month - relativedelta(months=1), this_month
    else:
        last_month, window_end = this_month, this_month + relativedelta(months=1)
    start = max(
        last_month - relativedelta(months=TYPICAL_MONTHS - 1), date(earliest.year, earliest.month, 1)
    )
    return db.scalars(
        scope(select(Transaction)).where(Transaction.date >= start, Transaction.date < window_end)
    ).all()


def _category_name(t: Transaction) -> str:
    return t.category.name if t.category else UNCATEGORIZED


def build_snapshot(db: Session, last_sync_at: datetime | None = None) -> dict:
    today = date.today()
    this_month = date(today.year, today.month, 1)

    # --- summary: exactly the Dashboard's figures (current month, all accounts)
    s = get_month_summary(db, today.year, today.month)
    exp_avg, exp_months = get_trailing_average_expense(db, months=TYPICAL_MONTHS)
    liv_exp_avg, liv_exp_months = get_trailing_average_expense(db, months=TYPICAL_MONTHS, living_only=True)
    inc_avg, _ = get_trailing_average_income(db, months=TYPICAL_MONTHS)
    liv_inc_avg, _ = get_trailing_average_income(db, months=TYPICAL_MONTHS, living_only=True)

    def block(income, expense, t_income, t_expense):
        return {
            "income": _money(income),
            "expense": _money(expense),
            "net": float(_cents(income) - _cents(expense)),
            "typical_income": _money(t_income),
            "typical_expense": _money(t_expense),
            "typical_net": float(_cents(t_income) - _cents(t_expense)),
        }

    summary = {
        "living": block(s["living_income"], s["living_expenses"], liv_inc_avg, liv_exp_avg),
        "total": block(s["income"], s["expenses"], inc_avg, exp_avg),
    }

    # --- categories: this month's spend and typical, split by living so
    # living rows sum to the Living expense and all rows to the Total.
    month_amount: dict[tuple[str, bool], Decimal] = defaultdict(Decimal)
    for t in s["transactions"]:
        spent = spend_amount(t)
        if spent:
            month_amount[(_category_name(t), not t.exclude_from_living)] += spent

    typical_total: dict[str, Decimal] = defaultdict(Decimal)
    for t in _typical_window(db, TransactionType.EXPENSE, living_only=False):
        typical_total[_category_name(t)] += spend_amount(t)
    typical_living: dict[str, Decimal] = defaultdict(Decimal)
    for t in _typical_window(db, TransactionType.EXPENSE, living_only=True):
        typical_living[_category_name(t)] += spend_amount(t)
    typical: dict[tuple[str, bool], Decimal] = {}
    for name in set(typical_total) | set(typical_living):
        liv = typical_living[name] / liv_exp_months if liv_exp_months else Decimal(0)
        tot = typical_total[name] / exp_months if exp_months else Decimal(0)
        typical[(name, True)] = liv
        typical[(name, False)] = tot - liv

    keys = [
        k for k in set(month_amount) | set(typical)
        if month_amount.get(k, Decimal(0)) != 0 or typical.get(k, Decimal(0)) > 0
    ]
    keys.sort(key=lambda k: (not k[1], -month_amount.get(k, Decimal(0)), k[0]))
    living_keys = [k for k in keys if k[1]]
    other_keys = [k for k in keys if not k[1]]
    rounded_typical = dict(
        zip(living_keys, _round_to_total([typical.get(k, Decimal(0)) for k in living_keys], liv_exp_avg))
    )
    rounded_typical.update(
        zip(
            other_keys,
            _round_to_total(
                [typical.get(k, Decimal(0)) for k in other_keys],
                _cents(exp_avg) - _cents(liv_exp_avg),
            ),
        )
    )
    categories = [
        {
            "category": name,
            "living": living,
            "amount": _money(month_amount.get((name, living), Decimal(0))),
            "typical": _money(rounded_typical[(name, living)]),
        }
        for name, living in keys
    ]

    # --- trend: last 6 full months + this one, grouped exactly like the
    # Trends spending chart (same series labels, uncategorized -> Other,
    # each month's bar floored at zero in both the Living and Total view).
    trend_start = this_month - relativedelta(months=TREND_FULL_MONTHS)
    series = get_category_color_series(db, CategoryKind.EXPENSE)
    label_by_id = {cid: s_["label"] for s_ in series for cid in s_["category_ids"]}
    order = {s_["label"]: i for i, s_ in enumerate(series)}
    living_sum: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    total_sum: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for t in db.scalars(
        select(Transaction).where(
            Transaction.date >= trend_start,
            Transaction.date < this_month + relativedelta(months=1),
            Transaction.type.in_([TransactionType.EXPENSE, TransactionType.INCOME]),
        )
    ):
        spent = spend_amount(t)
        if not spent:
            continue
        key = (t.date.strftime("%Y-%m"), label_by_id.get(t.category_id, "Other"))
        total_sum[key] += spent
        if not t.exclude_from_living:
            living_sum[key] += spent
    trend = []
    for key in sorted(set(total_sum), key=lambda k: (k[0], order.get(k[1], len(order)), k[1])):
        living_value = max(living_sum.get(key, Decimal(0)), Decimal(0))
        excluded_value = max(total_sum[key], Decimal(0)) - living_value
        for living, value in ((True, living_value), (False, excluded_value)):
            if value:
                trend.append({"month": key[0], "category": key[1], "living": living, "amount": _money(value)})

    # --- balances: every account the app shows; cards as amount owed
    balances_raw = get_all_balances(db)
    balances = [
        {
            "name": _clean_name(account.name),
            "institution": _institution(_clean_name(account.name)),
            "type": "credit" if account.type == AccountType.CREDIT_CARD else "depository",
            "balance": _money(balance),
        }
        for account, balance in balances_raw
    ]

    pending = get_pending_reimbursements(db)

    # --- recent: newest first; positive = money out, negative = money in
    recent = []
    for t in db.scalars(
        select(Transaction).order_by(Transaction.date.desc(), Transaction.id.desc()).limit(RECENT_COUNT)
    ):
        if t.type == TransactionType.INCOME:
            amount, category = -t.amount, (t.category.name if t.category else None)
        elif t.type == TransactionType.EXPENSE:
            amount, category = t.amount, (t.category.name if t.category else None)
        else:  # transfer between your own accounts: out of the source account
            amount, category = t.amount, "Transfer"
        recent.append(
            {
                "date": t.date.isoformat(),
                # As the Dashboard shows it: the merchant/note, else the category, else the type.
                "description": t.note or (t.category.name if t.category else t.type.value.capitalize()),
                "category": category,
                "amount": _money(amount),
                "pending": bool(t.pending),
                "living": not t.exclude_from_living and t.type != TransactionType.TRANSFER,
            }
        )

    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(datetime.now(timezone.utc)),
    }
    if last_sync_at is not None:
        # ImportCapture.created_at is naive UTC.
        snapshot["last_sync_at"] = _iso(last_sync_at.replace(tzinfo=timezone.utc))
    snapshot.update(
        {
            "currency": "USD",
            "period": {
                "month": this_month.strftime("%Y-%m"),
                "start": this_month.isoformat(),
                "through": today.isoformat(),
                "typical_months": liv_exp_months,
            },
            "summary": summary,
            "categories": categories,
            "trend": trend,
            "balances": balances,
            "total_balance": _money(get_total_balance(balances_raw)),
            "pending_reimbursements": {
                "total": _money(sum((t.amount for t in pending), Decimal(0))),
                "count": len(pending),
            },
            "recent": recent,
        }
    )
    return snapshot


def write_snapshot(snapshot: dict, directory: str) -> str:
    """Atomic write: a .tmp file in the same folder, then os.replace onto
    the real name, so a reader (or Drive's uploader) never sees half a file."""
    data = json.dumps(snapshot, ensure_ascii=False, indent=1).encode("utf-8")
    if len(data) > MAX_BYTES:
        snapshot = {**snapshot, "recent": snapshot["recent"][:5]}
        data = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path = os.path.join(directory, SNAPSHOT_FILENAME)
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def export_snapshot() -> str | None:
    """Writes the snapshot if SNAPSHOT_DIR is set and exists; otherwise
    skips quietly. Never raises -- returns the path written, or None."""
    directory = os.getenv("SNAPSHOT_DIR", "").strip()
    if not directory:
        return None
    directory = os.path.expanduser(directory)
    if not os.path.isdir(directory):
        return None
    db = SessionLocal()
    try:
        from app.plaid_sync import get_last_synced  # here: plaid_sync imports this module

        path = write_snapshot(build_snapshot(db, get_last_synced(db)), directory)
        print(f"[snapshot] wrote {path}", flush=True)
        return path
    except Exception as e:
        print(f"[snapshot] FAILED -- {e!r}", flush=True)
        return None
    finally:
        db.close()
