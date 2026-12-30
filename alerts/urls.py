from __future__ import annotations

from django.urls import path

from alerts import views

app_name = "alerts"

urlpatterns = [
    path("api/alerts/unread/", views.unread_alerts, name="alert_unread_list"),
    path("api/alerts/<int:alert_id>/read/", views.mark_alert_read, name="alert_mark_read"),
    path("api/alerts/read-all/", views.mark_all_read, name="alert_mark_all_read"),
    path("api/alerts/mark-related-read/", views.mark_related_read, name="alert_mark_related_read"),
]
