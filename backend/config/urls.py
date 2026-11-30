from django.urls import path

from chat.views import chat_view, index, providers_view
from gee.views import gee_callback, gee_start
from gis_tools.http_views import tool_call_view, tools_view

urlpatterns = [
    path("", index),
    path("api/chat", chat_view),
    path("api/providers", providers_view),
    path("api/tools", tools_view),
    path("api/tools/<str:name>", tool_call_view),
    path("auth/gee/start", gee_start),
    path("auth/gee/callback", gee_callback),
]
