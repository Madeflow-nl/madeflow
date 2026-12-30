from __future__ import annotations

from django.urls import path

from gifts.views import participant, quote, signup

urlpatterns = [
    path("", signup.signup, name="gift-signup-form"),
    path("config/", signup.config, name="gift-config"),
    path("csrf/", signup.csrf, name="gift-csrf"),
    path("aanmelden/", signup.signup, {"json_only": True}, name="gift-signup"),
    path("opnieuw/", signup.resend, name="gift-resend"),
    path("prijs/", quote.quote, name="gift-quote"),
    path("bevestig/", participant.confirm_click, name="gift-confirm-click"),
    path("aangemeld/", participant.signup_confirmed, name="gift-signup-confirmed"),
    # Oude mailknop (vóór sep 2026): stuurt door naar de bestelflow, muteert niets.
    path("bevestigen/<str:token>/", participant.confirm, name="gift-confirm"),
    path("doorgeven/<str:token>/", participant.share, name="gift-share"),
    path(
        "doorgeven/<str:token>/voorbeeld/",
        participant.share,
        {"preview": True},
        name="gift-preview",
    ),
]
