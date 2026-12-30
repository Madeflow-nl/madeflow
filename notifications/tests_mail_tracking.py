"""Tracking per mail en voettekst van niet-bestelmails (transactionele mail, 2 dec 2026).

Gevonden bij de doorloop van de boekhoudwizard: de geheime boekhouderlink liep via
``track.pstmrk.it`` en de voettekst sprak van een bestelling.
"""

from __future__ import annotations

import json
from typing import Any
from unittest import mock

import requests
from django.template.loader import render_to_string
from django.test import override_settings

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context import _build_brand_context
from notifications.services import send_email

_POSTMARK = "anymail.backends.postmark.EmailBackend"
_ANYMAIL = {"POSTMARK_SERVER_TOKEN": "test-only"}


class PostmarkPayloadTests(MadeFlowTestCase):
    """Wat er werkelijk naar Postmark gaat, niet alleen het attribuut op de mail."""

    def payload(self, email_type: str) -> dict[str, Any]:
        verstuurd: list[dict[str, Any]] = []

        def nep_post(_self: requests.Session, *_args: Any, **kw: Any) -> Any:
            verstuurd.append(json.loads(kw["data"]))
            antwoord = requests.Response()
            antwoord.status_code = 200
            antwoord._content = json.dumps(
                {"To": "b@example.com", "MessageID": "x", "ErrorCode": 0, "Message": "OK"}
            ).encode()
            return antwoord

        with (
            override_settings(EMAIL_BACKEND=_POSTMARK, ANYMAIL=_ANYMAIL),
            mock.patch.object(requests.Session, "request", nep_post),
        ):
            self.assertTrue(
                send_email(
                    template_name="emails/accountant_done.html",
                    context={
                        "subject": "Je boekhouder is klaar",
                        "name": "Eigenaar",
                        "tenant_name": self.tenant.name,
                        "review_url": "https://bakkerij-backoffice.test/orders/geheim/",
                    },
                    recipient_email="b@example.com",
                    email_type=email_type,
                )
            )
        self.assertEqual(len(verstuurd), 1)
        return verstuurd[0]

    def test_transactionele_mail_zonder_linktracking_en_pixel(self) -> None:
        data = self.payload("accountant_finished")
        self.assertEqual(data["TrackLinks"], "None")
        self.assertIs(data["TrackOpens"], False)

    def test_afmeldbare_mail_vraagt_zelf_de_pixel_en_laat_links_aan_de_server(self) -> None:
        data = self.payload("review_rating")
        self.assertIs(data["TrackOpens"], True)
        self.assertNotIn("TrackLinks", data)


class VoettekstNietBestelmailTests(MadeFlowTestCase):
    """Boekhouder- en medewerkersmail zeggen niet dat je iets besteld hebt."""

    def render(self, template: str, extra: dict[str, Any]) -> str:
        context = _build_brand_context(self.tenant, BrandKit.load(self.tenant))
        context.update(extra)
        return render_to_string(template, context)

    def test_boekhoudermail(self) -> None:
        html = self.render(
            "emails/accountant_invite.html",
            {"invite_url": "https://x.test/orders/boekhouder/bhw_x/", "invite_days": 14},
        )
        self.assertNotIn("bestelling hebt geplaatst", html)
        self.assertIn(
            f"omdat {self.tenant.name} je vraagt de boekhouding in MadeFlow in te richten", html
        )

    def test_medewerkersmail(self) -> None:
        html = self.render(
            "emails/staff_member_access.html",
            {"set_password_url": "https://x.test/wachtwoord/", "role": "Medewerker"},
        )
        self.assertNotIn("bestelling hebt geplaatst", html)
        self.assertIn(f"omdat {self.tenant.name} je toegang geeft tot het bestelsysteem", html)
