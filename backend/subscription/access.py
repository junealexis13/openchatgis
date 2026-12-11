"""Decide when a signed-in user spends Premium tokens or brings their own keys."""

import logging
import os
from dataclasses import dataclass

from gee.credentials import connection_note, secret_values, server_connection_note, server_service_account
from gis_tools.base import ToolContext
from subscription.allowance import CHAT_COST, GEE_TOOLS, HOSTED_MODEL, HOSTED_PROVIDER, tool_cost
from subscription.ledger import InsufficientTokens, LedgerError, load_account, settle, spend

log = logging.getLogger("subscription.access")

OUT_OF_TOKENS = (
    "Premium tokens are not enough for this step. "
    "They refill when the subscription renews. "
    "You can also use your own API key and Earth Engine login in Settings."
)
BILLING_DOWN = "Billing is not available right now."

_PREMIUM_STATUSES = frozenset({"active", "past_due"})


class AccessError(Exception):
    pass


@dataclass
class ChatChoice:
    provider: str
    model: str
    api_key: str
    base_url: str
    event_id: int | None


def openai_api_key():
    return "".join(os.environ.get("OPENAI_API_KEY", "").split())


def _premium(account):
    return account["plan"] == "premium" and account["status"] in _PREMIUM_STATUSES


def page_flags(user_id):
    flags = {"hosted_model": False, "hosted_gee": False}
    if not user_id:
        return flags
    try:
        account = load_account(user_id)
    except LedgerError:
        return flags
    premium = _premium(account)
    flags["hosted_model"] = premium and bool(openai_api_key())
    flags["hosted_gee"] = premium and bool(server_service_account()[0])
    return flags


def _client_ready(ctx):
    if (ctx.gee_service_account or "").strip():
        return True
    return bool((ctx.gee_refresh_token or "").strip() and (ctx.gee_project or "").strip())


class Meter:
    """Reserves tokens around one chat turn and the tools it calls."""

    def __init__(self, user_id, client_ctx):
        self.user_id = (user_id or "").strip()
        self.client_ctx = client_ctx or ToolContext()
        self.server_gee_json, self.server_gee_project = server_service_account()
        self.openai_key = openai_api_key()
        try:
            self.account = load_account(self.user_id) if self.user_id else _empty_account()
            self.ledger_ok = True
        except LedgerError:
            self.account = _empty_account()
            self.ledger_ok = False

    def connection_note(self, client_ctx):
        if _premium(self.account) and self.server_gee_json:
            return server_connection_note()
        return connection_note(
            client_ctx.gee_refresh_token,
            client_ctx.gee_project,
            client_ctx.gee_service_account,
        )

    def secret_materials(self):
        values = []
        if self.openai_key:
            values.append(self.openai_key)
        if self.server_gee_json:
            values.extend(secret_values("", self.server_gee_json))
        return values

    def begin_chat(self, provider, model, api_key, base_url):
        browser_key = "".join((api_key or "").split())
        if _premium(self.account) and self.openai_key and self.user_id:
            if not self.ledger_ok:
                if browser_key:
                    return ChatChoice(provider, model, browser_key, base_url or "", None)
                raise AccessError(BILLING_DOWN)
            try:
                event_id = spend(self.user_id, "chat", CHAT_COST, True)
            except InsufficientTokens:
                if browser_key:
                    return self._byok_chat(provider, model, browser_key, base_url)
                raise AccessError(OUT_OF_TOKENS)
            except LedgerError:
                if browser_key:
                    return ChatChoice(provider, model, browser_key, base_url or "", None)
                raise AccessError(BILLING_DOWN)
            return ChatChoice(HOSTED_PROVIDER, HOSTED_MODEL, self.openai_key, "", event_id)
        if not browser_key:
            raise AccessError("API key is required.")
        return self._byok_chat(provider, model, browser_key, base_url)

    def fail_chat(self, event_id):
        if event_id is None or not self.user_id:
            return
        try:
            settle(self.user_id, event_id, False)
        except LedgerError:
            log.info("could not refund a chat turn")

    def before_tool(self, name, args, client_ctx):
        client_ctx = client_ctx or self.client_ctx
        if not self.user_id or not self.ledger_ok:
            if not self.ledger_ok and _needs_server(name, self) and not _client_ready(client_ctx):
                return None, None, BILLING_DOWN
            return client_ctx, None, None

        cost = tool_cost(name, args or {})
        if _needs_server(name, self) and cost > 0:
            try:
                event_id = spend(self.user_id, name, cost, True)
            except InsufficientTokens:
                if _client_ready(client_ctx):
                    return client_ctx, self._record(name, False), None
                self._refuse(name)
                return None, None, OUT_OF_TOKENS
            except LedgerError:
                if _client_ready(client_ctx):
                    return client_ctx, None, None
                return None, None, BILLING_DOWN
            return self._server_ctx(client_ctx.lookup), event_id, None

        return client_ctx, self._record(name, False), None

    def after_tool(self, event_id, result):
        if event_id is None or not self.user_id:
            return
        if result.ok and not result.prompt:
            return
        try:
            settle(self.user_id, event_id, bool(result.ok))
        except LedgerError:
            log.info("could not settle a tool charge")

    def _byok_chat(self, provider, model, browser_key, base_url):
        return ChatChoice(
            provider,
            model or "",
            browser_key,
            base_url or "",
            self._record("chat", False),
        )

    def _record(self, kind, hosted):
        if not self.user_id or not self.ledger_ok:
            return None
        try:
            return spend(self.user_id, kind, 0, hosted)
        except LedgerError:
            return None

    def _refuse(self, kind):
        event_id = self._record(kind, True)
        if event_id is not None:
            self.fail_chat(event_id)

    def _server_ctx(self, lookup):
        return ToolContext(
            gee_project=self.server_gee_project,
            gee_service_account=self.server_gee_json,
            lookup=lookup,
        )


def _needs_server(name, meter):
    return name in GEE_TOOLS and _premium(meter.account) and bool(meter.server_gee_json)


def _empty_account():
    return {
        "plan": "basic",
        "status": "none",
        "stripe_customer_id": "",
        "current_period_end": None,
        "remaining": 0,
        "allowance": 0,
        "period_end": None,
    }
