from django.urls import path

from accounts.views import (
    lookup_view,
    session_view,
    signin_page,
    signin_view,
    signout_view,
    signup_page,
    signup_view,
)
from chat.views import chat_view, index, privacy_view, providers_view, terms_view
from gee.views import gee_callback, gee_start
from gis_tools.http_views import geotiff_view, tool_call_view, tools_view
from subscription.views import account_page, billing_checkout, billing_portal, billing_webhook

urlpatterns = [
    path("", index),
    path("account", account_page),
    path("sign-in", signin_page),
    path("sign-up", signup_page),
    path("privacy", privacy_view),
    path("terms", terms_view),
    path("api/chat", chat_view),
    path("api/providers", providers_view),
    path("api/tools", tools_view),
    path("api/tools/<str:name>", tool_call_view),
    path("api/geotiff", geotiff_view),
    path("api/account/lookup", lookup_view),
    path("auth/session", session_view),
    path("auth/signin", signin_view),
    path("auth/signup", signup_view),
    path("auth/signout", signout_view),
    path("auth/gee/start", gee_start),
    path("auth/gee/callback", gee_callback),
    path("api/billing/checkout", billing_checkout),
    path("api/billing/portal", billing_portal),
    path("api/billing/webhook", billing_webhook),
]
