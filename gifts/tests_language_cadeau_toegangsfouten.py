"""Toegangsfouten van de cadeauroutes in de taal van de aanvraag (49T048); NL woordelijk gelijk."""

from __future__ import annotations

import json

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.utils import translation
from rest_framework.exceptions import ParseError, PermissionDenied, Throttled

from core.test_base import TwoTenantTestCase
from gifts.http_security import (
    client_key,
    enforce_gift_csrf,
    limit_mailbox,
    no_store,
    personal_tenant,
)

CAMPAGNE = {
    "nl": "De cadeaucampagne is niet beschikbaar.",
    "en": "The gift campaign is not available.",
    "de": "Die Geschenkaktion ist nicht verfügbar.",
    "fr": "La campagne cadeau n’est pas disponible.",
}
OVERIG = {
    "nl": (
        "Deze cadeaulink hoort niet bij deze winkel.",
        "Open het formulier opnieuw vanuit deze website.",
        "Het formulier is te groot.",
        "Onbetrouwbare verbindingsgegevens.",
        "Probeer het over een minuut nog eens.",
    ),
    "en": (
        "This gift link does not belong to this shop.",
        "Please open the form again from this website.",
        "The form is too large.",
        "Untrusted connection details.",
        "Please try again in a minute.",
    ),
    "de": (
        "Dieser Geschenklink gehört nicht zu diesem Shop.",
        "Öffne das Formular noch einmal über diese Website.",
        "Das Formular ist zu groß.",
        "Nicht vertrauenswürdige Verbindungsdaten.",
        "Versuch es in einer Minute noch einmal.",
    ),
    "fr": (
        "Ce lien cadeau n’appartient pas à cette boutique.",
        "Veuillez rouvrir le formulaire depuis ce site.",
        "Le formulaire est trop volumineux.",
        "Données de connexion non fiables.",
        "Veuillez réessayer dans une minute.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"], GIFT_PUBLIC_CAMPAIGNS={})
class CadeauToegangsfoutenTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.host = self.tenant.get_shop_domain()
        self.origin = f"https://{self.host}"
        self.factory = RequestFactory()

    def test_403_zonder_campagne_in_de_paginataal(self) -> None:
        for taal, detail in CAMPAGNE.items():
            with self.subTest(taal=taal):
                client = Client()
                client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
                response = client.get("/cadeau/config/", HTTP_HOST=self.host)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"detail": detail})

    def _fout(self, functie, *args) -> str:  # type: ignore[no-untyped-def]
        with self.assertRaises((PermissionDenied, ParseError, Throttled)) as ctx:
            functie(*args)
        return str(ctx.exception.detail)

    def test_overige_fouten_in_vier_talen(self) -> None:
        andere = self.factory.get("/cadeau/", HTTP_HOST="elders.example")
        andere.tenant = self.tenant  # type: ignore[attr-defined]
        vreemd = self.factory.post(
            "/cadeau/", {}, secure=True, HTTP_HOST=self.host, HTTP_ORIGIN="https://x.example"
        )
        groot = self.factory.post(
            "/cadeau/",
            data="x" * 9000,
            content_type="text/plain",
            secure=True,
            HTTP_HOST=self.host,
            HTTP_ORIGIN=self.origin,
        )
        doorgegeven = self.factory.get("/cadeau/", HTTP_X_GIFT_CLIENT_IP="203.0.113.9")
        for taal, (link, herkomst, te_groot, verbinding, minuut) in OVERIG.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(self._fout(personal_tenant, andere), link)
                origins = frozenset({self.origin})
                self.assertEqual(self._fout(enforce_gift_csrf, vreemd, origins), herkomst)
                self.assertEqual(self._fout(enforce_gift_csrf, groot, origins), te_groot)
                self.assertEqual(self._fout(client_key, "g", doorgegeven), verbinding)
                cache.clear()
                for _ in range(3):
                    limit_mailbox(self.tenant, "signup", "a@example.com")
                # DRF plakt er zijn eigen wachtzin achter (NL krijgt die in het Engels; vondst).
                self.assertTrue(
                    self._fout(limit_mailbox, self.tenant, "signup", "a@example.com").startswith(
                        f"{minuut} "
                    )
                )

    def test_storing_in_vier_talen(self) -> None:
        verwacht = {
            "nl": "Probeer het later nog eens.",
            "en": "Please try again later.",
            "de": "Versuch es später noch einmal.",
            "fr": "Veuillez réessayer plus tard.",
        }

        def weiger(request: object) -> HttpResponse:
            raise DjangoPermissionDenied

        for taal, detail in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                response = no_store(weiger)(None)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(json.loads(response.content), {"detail": detail})
