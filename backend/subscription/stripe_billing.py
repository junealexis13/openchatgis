"""Stripe Checkout, the customer portal, and subscription webhooks.

Fulfillment happens here, from verified events, not on the browser's return URL.
"""

import logging
import os
import random
import string
from datetime import datetime, timezone

import stripe
from stripe import StripeClient

from subscription.allowance import (
    PREMIUM_CURRENCY,
    PREMIUM_PRICE_CENTS,
    PRICE_LOOKUP_KEY,
)
from subscription.ledger import (
    LedgerError,
    attach_subscription,
    claim_event,
    customer_id_for,
    grant_allowance,
    mark_past_due,
    save_customer,
    set_subscription,
    transaction,
    user_for_customer,
)

log = logging.getLogger("subscription.stripe")

API_VERSION = "2026-11-18.endive"
_HANDLED = {
    "checkout.session.completed",
    "invoice.paid",
    "invoice.payment_failed",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "charge.dispute.created",
    "charge.refunded",
    "radar.early_fraud_warning.created",
}
_GRANT_REASONS = {"subscription_create", "subscription_cycle"}

_client = None


class BillingError(Exception):
    pass


def stripe_configured():
    return bool(os.environ.get("STRIPE_API_KEY", "").strip())


def webhook_configured():
    return stripe_configured() and bool(os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip())


def stripe_client():
    global _client
    key = os.environ.get("STRIPE_API_KEY", "").strip()
    if not key:
        raise BillingError("Stripe is not configured.")
    if _client is None:
        _client = StripeClient(key, stripe_version=API_VERSION)
    return _client


def price_label():
    price_id = os.environ.get("STRIPE_PRICE_ID", "").strip()
    if not price_id or not stripe_configured():
        return "5 USD per month"
    try:
        price = stripe_client().v1.prices.retrieve(price_id)
    except stripe.StripeError as exc:
        _log_stripe(exc)
        return "5 USD per month"
    amount = _attr(price, "unit_amount")
    currency = str(_attr(price, "currency") or "usd").upper()
    if not isinstance(amount, int):
        return "5 USD per month"
    major = amount / 100
    text = f"{major:.0f}" if amount % 100 == 0 else f"{major:.2f}"
    return f"{text} {currency} per month"


def start_checkout(user_id, email, origin):
    if not stripe_configured():
        raise BillingError("Stripe is not configured.")
    client = stripe_client()
    customer_id = _customer_for(client, user_id, email)
    suffix = "".join(random.choice(string.ascii_lowercase) for _ in range(8))
    try:
        session = client.v1.checkout.sessions.create(
            params={
                "mode": "subscription",
                "customer": customer_id,
                "line_items": [{"price": _price_id(client), "quantity": 1}],
                "success_url": f"{origin}/account?checkout=success",
                "cancel_url": f"{origin}/account?checkout=cancel",
                "client_reference_id": user_id,
                "integration_identifier": f"openchatgis_premium_{suffix}",
            }
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("Checkout could not be started.") from exc
    url = _attr(session, "url") or ""
    if not url:
        raise BillingError("Checkout could not be started.")
    return url


def start_portal(user_id, origin):
    if not stripe_configured():
        raise BillingError("Stripe is not configured.")
    customer_id = customer_id_for(user_id)
    if not customer_id:
        raise BillingError("There is no billing account yet.")
    client = stripe_client()
    try:
        session = client.v1.billing_portal.sessions.create(
            params={
                "customer": customer_id,
                "return_url": f"{origin}/account",
                "configuration": _portal_configuration(client, origin),
            }
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("The billing portal could not be opened.") from exc
    url = _attr(session, "url") or ""
    if not url:
        raise BillingError("The billing portal could not be opened.")
    return url


def handle_webhook(payload, signature):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
    if not secret or not stripe_configured():
        raise BillingError("Webhook is not configured.")
    try:
        event = stripe_client().construct_event(payload, signature, secret)
    except stripe.SignatureVerificationError as exc:
        raise BillingError("Invalid webhook signature.") from exc
    except ValueError as exc:
        raise BillingError("Invalid webhook payload.") from exc

    event_type = _attr(event, "type") or ""
    event_id = _attr(event, "id") or ""
    if event_type not in _HANDLED or not event_id:
        return
    data = _attr(event, "data")
    obj = _attr(data, "object")
    try:
        with transaction() as conn:
            if not claim_event(conn, event_id, event_type):
                return
            _apply(conn, event_type, obj)
    except LedgerError as exc:
        raise BillingError("Billing storage is not available.") from exc


def _apply(conn, event_type, obj):
    if event_type == "checkout.session.completed":
        _on_checkout(conn, obj)
    elif event_type == "invoice.paid":
        _on_invoice_paid(conn, obj)
    elif event_type == "invoice.payment_failed":
        mark_past_due(conn, _id(_attr(obj, "customer")))
    elif event_type == "customer.subscription.updated":
        _on_subscription(conn, obj, ended=False)
    elif event_type == "customer.subscription.deleted":
        _on_subscription(conn, obj, ended=True)
    elif event_type == "charge.refunded":
        _suspend(conn, _id(_attr(obj, "customer")))
    elif event_type in {"charge.dispute.created", "radar.early_fraud_warning.created"}:
        _suspend(conn, _customer_from_charge(obj))


def _on_checkout(conn, session):
    if _attr(session, "mode") != "subscription":
        return
    if _attr(session, "status") not in {None, "complete"}:
        return
    customer_id = _id(_attr(session, "customer"))
    subscription_id = _id(_attr(session, "subscription"))
    if not customer_id:
        raise BillingError("Checkout is missing a customer.")
    if not user_for_customer(customer_id):
        raise BillingError("Checkout customer is not linked to an account.")
    period_end = None
    if subscription_id:
        period_end, _status, _plan, _zero = _subscription_state(subscription_id, ended=False)
    if attach_subscription(conn, customer_id, subscription_id, period_end) == 0:
        raise BillingError("Checkout customer is not linked to an account.")


def _on_invoice_paid(conn, invoice):
    reason = _attr(invoice, "billing_reason") or ""
    if reason not in _GRANT_REASONS:
        return
    customer_id = _id(_attr(invoice, "customer"))
    invoice_id = _id(_attr(invoice, "id"))
    user_id = user_for_customer(customer_id)
    if not user_id or not invoice_id:
        raise BillingError("Paid invoice is not linked to an account.")
    subscription_id = _invoice_subscription_id(invoice)
    period_end = None
    if subscription_id:
        period_end, _status, _plan, _zero = _subscription_state(subscription_id, ended=False)
    granted = grant_allowance(conn, user_id, period_end, invoice_id)
    if granted and subscription_id:
        set_subscription(conn, customer_id, subscription_id, "premium", "active", period_end, False)


def _on_subscription(conn, subscription, *, ended):
    status_name = _attr(subscription, "status") or ""
    if not ended and status_name == "incomplete":
        return
    customer_id = _id(_attr(subscription, "customer"))
    subscription_id = _id(_attr(subscription, "id"))
    period_end = _from_unix(_period_end_unix(subscription))
    plan, status, zero = _plan_for_status(status_name, ended=ended)
    set_subscription(conn, customer_id, subscription_id, plan, status, period_end, zero)


def _suspend(conn, customer_id):
    if not customer_id:
        log.info("stripe risk event had no customer")
        return
    set_subscription(conn, customer_id, "", "basic", "suspended", None, True)


def _customer_from_charge(obj):
    charge_id = _id(_attr(obj, "charge"))
    if not charge_id:
        return ""
    try:
        charge = stripe_client().v1.charges.retrieve(charge_id)
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("Could not read the disputed charge.") from exc
    return _id(_attr(charge, "customer"))


def _subscription_state(subscription_id, *, ended):
    try:
        subscription = stripe_client().v1.subscriptions.retrieve(subscription_id)
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("Could not read the subscription.") from exc
    status_name = _attr(subscription, "status") or ""
    period_end = _from_unix(_period_end_unix(subscription))
    plan, status, zero = _plan_for_status(status_name, ended=ended)
    return period_end, status, plan, zero


def _plan_for_status(status_name, *, ended):
    if ended or status_name in {"canceled", "unpaid", "incomplete_expired"}:
        return "basic", "canceled", True
    if status_name in {"active", "trialing"}:
        return "premium", "active", False
    if status_name in {"past_due", "paused"}:
        return "premium", "past_due", False
    return "basic", "canceled", True


def _customer_params(user_id, email):
    params = {"metadata": {"supabase_user_id": user_id}}
    if email:
        params["email"] = email
    return params


def _customer_for(client, user_id, email):
    existing = customer_id_for(user_id)
    if existing:
        return existing
    try:
        customer = client.v1.customers.create(
            params=_customer_params(user_id, email)
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("A billing customer could not be created.") from exc
    customer_id = _id(_attr(customer, "id"))
    if not customer_id:
        raise BillingError("A billing customer could not be created.")
    try:
        saved = save_customer(user_id, customer_id)
    except LedgerError as exc:
        raise BillingError("Billing storage is not available.") from exc
    return saved or customer_id


def _price_id(client):
    configured = os.environ.get("STRIPE_PRICE_ID", "").strip()
    if configured:
        return configured
    try:
        found = client.v1.prices.list(
            params={"lookup_keys": [PRICE_LOOKUP_KEY], "active": True, "limit": 1}
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("The Premium price could not be loaded.") from exc
    data = _attr(found, "data") or []
    if data:
        return _id(_attr(data[0], "id"))
    try:
        product = client.v1.products.create(params={"name": "openChatGIS Premium"})
        price = client.v1.prices.create(
            params={
                "product": _id(_attr(product, "id")),
                "unit_amount": PREMIUM_PRICE_CENTS,
                "currency": PREMIUM_CURRENCY,
                "recurring": {"interval": "month"},
                "lookup_key": PRICE_LOOKUP_KEY,
            }
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        try:
            found = client.v1.prices.list(
                params={"lookup_keys": [PRICE_LOOKUP_KEY], "limit": 1}
            )
        except stripe.StripeError:
            raise BillingError("The Premium price could not be created.") from exc
        data = _attr(found, "data") or []
        if data:
            return _id(_attr(data[0], "id"))
        raise BillingError("The Premium price could not be created.") from exc
    return _id(_attr(price, "id"))


def _portal_configuration(client, origin):
    try:
        found = client.v1.billing_portal.configurations.list(
            params={"active": True, "limit": 1}
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("The billing portal could not be opened.") from exc
    data = _attr(found, "data") or []
    if data:
        return _id(_attr(data[0], "id"))
    try:
        created = client.v1.billing_portal.configurations.create(
            params={
                "default_return_url": f"{origin}/account",
                "features": {
                    "invoice_history": {"enabled": True},
                    "payment_method_update": {"enabled": True},
                    "subscription_cancel": {
                        "enabled": True,
                        "mode": "at_period_end",
                        "proration_behavior": "none",
                    },
                },
            }
        )
    except stripe.StripeError as exc:
        _log_stripe(exc)
        raise BillingError("The billing portal could not be opened.") from exc
    return _id(_attr(created, "id"))


def _invoice_subscription_id(invoice):
    parent = _attr(invoice, "parent")
    details = _attr(parent, "subscription_details")
    subscription = _id(_attr(details, "subscription"))
    if subscription:
        return subscription
    return _id(_attr(invoice, "subscription"))


def _period_end_unix(subscription):
    direct = _attr(subscription, "current_period_end")
    if isinstance(direct, int):
        return direct
    items = _attr(subscription, "items")
    data = _attr(items, "data") or []
    if not data:
        return None
    end = _attr(data[0], "current_period_end")
    return end if isinstance(end, int) else None


def _from_unix(value):
    if not isinstance(value, int):
        return None
    return datetime.fromtimestamp(value, timezone.utc)


def _id(value):
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    return str(_attr(value, "id") or "")


def _attr(obj, name):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _log_stripe(exc):
    log.info(
        "stripe request failed: %s %s",
        type(exc).__name__,
        getattr(exc, "code", "") or "",
    )
