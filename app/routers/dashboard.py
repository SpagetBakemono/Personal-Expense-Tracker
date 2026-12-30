from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AccountType, Transaction
from app.services import (
    get_all_balances,
    get_balance_history,
    get_budget,
    get_category_tiles,
    get_month_options,
    get_month_summary,
    get_pending_reimbursements,
    get_total_balance,
    relative_time,
)
from app.plaid_sync import get_last_synced, get_sync_alerts
from app.templating import templates

router = APIRouter()


def _parse_month(value: str | None) -> date | None:
    if not value:
        return None
    try:
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    except (ValueError, TypeError):
        return None


@router.get("/")
def dashboard(
    request: Request,
    account_id: str | None = None,
    month: str | None = None,
    all: str | None = None,
    db: Session = Depends(get_db),
):
    today = date.today()
    this_month = date(today.year, today.month, 1)
    # A future month has nothing to show and no "typical" history to
    # anchor to -- cap at the current month rather than rendering an
    # empty page that looks broken.
    selected_month = min(_parse_month(month) or this_month, this_month)

    balances = get_all_balances(db)
    total_balance = get_total_balance(balances)

    # account_id arrives as a string because the "All accounts" option's
    # empty value (?account_id=) would otherwise fail int parsing outright
    # (FastAPI 422s on "" for an int param, missing or not).
    parsed_account_id = int(account_id) if account_id else None
    selected_account = next((a for a, _ in balances if a.id == parsed_account_id), None)
    # An account_id that doesn't match any real account (stale link, typo'd
    # URL) falls back to unfiltered rather than silently showing nothing.
    effective_account_id = selected_account.id if selected_account else None

    first_txn = db.scalar(select(func.min(Transaction.date)))
    first_month = date(first_txn.year, first_txn.month, 1) if first_txn else this_month
    prev_month = selected_month - relativedelta(months=1)
    next_month = selected_month + relativedelta(months=1)

    summary = get_month_summary(
        db, selected_month.year, selected_month.month, effective_account_id
    )
    previous = get_month_summary(db, prev_month.year, prev_month.month, effective_account_id)

    cards = [(a, b) for a, b in balances if a.type == AccountType.CREDIT_CARD]
    # Drawn back to front: the biggest three, with the one you're filtering
    # by (if any) in front.
    card_stack = sorted(
        (c for c in cards if c[1] > 0 or c[0].id == effective_account_id),
        key=lambda c: (c[0].id == effective_account_id, c[1]),
    )[-3:]
    # The last few months, one bar a day (charts.js draws it).
    balance_days = [
        {"date": p["date"].isoformat(), "balance": float(p["balance"])}
        for p in get_balance_history(
            db, max(first_month, this_month - relativedelta(months=3)), this_month, "day"
        )
    ]
    last_synced = get_last_synced(db)

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "summary": summary,
            "balances": balances,
            "total_balance": total_balance,
            "selected_account_id": effective_account_id,
            "selected_account": selected_account,
            "has_cards": bool(cards),
            "cards_owed": sum((b for _, b in cards), Decimal(0)),
            "card_stack": card_stack,
            "charts": {"balance_days": balance_days},
            "scopes": [
                ("dash_living", summary["living_expenses"], summary["living_income"], summary["living_net"],
                 get_category_tiles(summary["by_category_living"], previous["by_category_living"])),
                ("dash_total", summary["expenses"], summary["income"], summary["net"],
                 get_category_tiles(summary["by_category"], previous["by_category"])),
            ],
            # The budget covers every account, so it's only shown for all of them.
            "budget": None if effective_account_id else get_budget(db, selected_month),
            "pending": get_pending_reimbursements(db, effective_account_id),
            "sync_alerts": get_sync_alerts(db),
            "last_synced": relative_time(last_synced) if last_synced else None,
            "month_name": selected_month.strftime("%B"),
            "month_value": selected_month.strftime("%Y-%m"),
            "prev_month_value": prev_month.strftime("%Y-%m") if selected_month > first_month else None,
            "next_month_value": next_month.strftime("%Y-%m") if selected_month < this_month else None,
            "prev_month_name": prev_month.strftime("%b"),
            "month_options": get_month_options(min(first_month, selected_month), this_month),
            # Transactions list: the 10 most recent, or every one (?all=1).
            "show_all_transactions": bool(all),
            "recent_limit": 10,
        },
    )
