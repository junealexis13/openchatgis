from django.urls import path

from chat.views import chat_view, index, privacy_view, providers_view, terms_view
from gee.views import gee_callback, gee_start
from gis_tools.http_views import tool_call_view, tools_view

urlpatterns = [
    path("", index),
    path("privacy", privacy_view),
    path("terms", terms_view),
    path("api/chat", chat_view),
    path("api/providers", providers_view),
    path("api/tools", tools_view),
    path("api/tools/<str:name>", tool_call_view),
    path("auth/gee/start", gee_start),
    path("auth/gee/callback", gee_callback),
]
