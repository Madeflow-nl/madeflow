from __future__ import annotations

from django.urls import path

from .dead_letter_api import ResendDeadLetterView
from .views import dead_letter_list_view, mailgun_webhook_view
from .webhook_tracking import FailClosedPostmarkTrackingWebhookView

urlpatterns = [
    path("webhooks/mailgun/", mailgun_webhook_view, name="mailgun_webhook"),
    path(
        "webhooks/postmark/",
        FailClosedPostmarkTrackingWebhookView.as_view(),
        name="postmark_tracking_webhook",
    ),
    path("niet-verzonden/", dead_letter_list_view, name="dead_letter_list"),
    path(
        "dead-letter/<int:failed_id>/resend/",
        ResendDeadLetterView.as_view(),
        name="api_resend_dead_letter",
    ),
]
