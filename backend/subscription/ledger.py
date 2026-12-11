"""Token ledger in Postgres. The browser cannot write these tables."""

import logging
import os
from contextlib import contextmanager

import psycopg

from subscription.allowance import PREMIUM_MONTHLY_TOKENS

log = logging.getLogger("subscription.ledger")


class LedgerError(Exception):
    pass


class InsufficientTokens(LedgerError):
    pass


def configured():
    return bool(_database_url())


def _database_url():
    raw = os.environ.get("DATABASE_URL", "").strip()
    if not raw:
        return ""
    if "sslmode=" in raw:
        return raw
    join = "&" if "?" in raw else "?"
    return f"{raw}{join}sslmode=require"


@contextmanager
def _connection():
    url = _database_url()
    if not url:
        raise LedgerError("Billing storage is not configured.")
    try:
        conn = psycopg.connect(url, prepare_threshold=None, connect_timeout=10)
    except Exception as exc:
        log.info("billing database connection failed: %s", type(exc).__name__)
        raise LedgerError("Billing storage is not available.") from exc
    try:
        yield conn
        conn.commit()
    except LedgerError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        log.info("billing database query failed: %s", type(exc).__name__)
        raise LedgerError("Billing storage is not available.") from exc
    finally:
        conn.close()


def load_account(user_id):
    """Return plan, status, balance, and Stripe ids. Missing storage stays Basic."""
    empty = {
        "plan": "basic",
        "status": "none",
        "stripe_customer_id": "",
        "current_period_end": None,
        "remaining": 0,
        "allowance": 0,
        "period_end": None,
    }
    if not user_id:
        return empty
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute("select private.ensure_account(%s::uuid)", (user_id,))
            cur.fetchone()
            cur.execute(
                """
                select s.plan, s.status, coalesce(s.stripe_customer_id, ''),
                       s.current_period_end, b.remaining, b.allowance, b.period_end
                from public.subscriptions s
                join public.token_balances b on b.user_id = s.user_id
                where s.user_id = %s::uuid
                """,
                (user_id,),
            )
            row = cur.fetchone()
    if row is None:
        return empty
    return {
        "plan": row[0],
        "status": row[1],
        "stripe_customer_id": row[2] or "",
        "current_period_end": row[3],
        "remaining": row[4],
        "allowance": row[5],
        "period_end": row[6],
    }


def recent_usage(user_id, limit=20):
    if not user_id:
        return []
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                select kind, tokens, ok, hosted, created_at
                from public.usage_events
                where user_id = %s::uuid
                order by created_at desc
                limit %s
                """,
                (user_id, limit),
            )
            rows = cur.fetchall()
    return [
        {
            "kind": row[0],
            "tokens": row[1],
            "ok": row[2],
            "hosted": row[3],
            "created_at": row[4],
        }
        for row in rows
    ]


def spend(user_id, kind, tokens, hosted):
    """Reserve tokens and record the process. Raises InsufficientTokens when short."""
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select remaining, event_id from private.spend_tokens(%s::uuid, %s, %s, %s)",
                (user_id, kind, int(tokens), bool(hosted)),
            )
            _remaining, event_id = cur.fetchone()
    if event_id is None:
        raise InsufficientTokens()
    return int(event_id)


def settle(user_id, event_id, ok):
    """Return a reserved charge and mark the process."""
    if not user_id or event_id is None:
        return
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select private.settle_tokens(%s::uuid, %s, %s)",
                (user_id, int(event_id), bool(ok)),
            )
            cur.fetchone()


def save_customer(user_id, customer_id):
    """Store a Stripe customer id unless this account already has one."""
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select private.save_customer(%s::uuid, %s)",
                (user_id, customer_id),
            )
            row = cur.fetchone()
    return (row[0] or "") if row else ""


def customer_id_for(user_id):
    account = load_account(user_id)
    return account["stripe_customer_id"]


def user_for_customer(customer_id):
    if not customer_id:
        return ""
    with _connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                select user_id::text
                from public.subscriptions
                where stripe_customer_id = %s
                """,
                (customer_id,),
            )
            row = cur.fetchone()
    return row[0] if row else ""


def claim_event(conn, event_id, event_type):
    with conn.cursor() as cur:
        cur.execute(
            "select private.claim_billing_event(%s, %s)",
            (event_id, event_type),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def grant_allowance(conn, user_id, period_end, invoice_id, allowance=PREMIUM_MONTHLY_TOKENS):
    with conn.cursor() as cur:
        cur.execute(
            "select private.grant_allowance(%s::uuid, %s, %s, %s)",
            (user_id, allowance, period_end, invoice_id),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def set_subscription(conn, customer_id, subscription_id, plan, status, period_end, zero_tokens):
    with conn.cursor() as cur:
        cur.execute(
            "select private.set_subscription(%s, %s, %s, %s, %s, %s)",
            (customer_id or "", subscription_id or "", plan, status, period_end, bool(zero_tokens)),
        )
        row = cur.fetchone()
    return row[0] if row else None


def attach_subscription(conn, customer_id, subscription_id, period_end):
    """Record the Stripe subscription id. The plan changes when an invoice is paid."""
    with conn.cursor() as cur:
        cur.execute(
            """
            update public.subscriptions
            set stripe_subscription_id = coalesce(nullif(%s, ''), stripe_subscription_id),
                current_period_end = coalesce(%s, current_period_end),
                updated_at = now()
            where stripe_customer_id = %s
            """,
            (subscription_id or "", period_end, customer_id),
        )
        return cur.rowcount


def mark_past_due(conn, customer_id):
    with conn.cursor() as cur:
        cur.execute("select private.mark_past_due(%s)", (customer_id,))
        cur.fetchone()


def transaction():
    return _connection()
