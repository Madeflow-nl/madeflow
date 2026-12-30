"""De melding en ritmes van de wijzig-modal in vier talen (BO04T090)."""

from __future__ import annotations

import json
import re
from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from core.models import TenantStaff
from orders.models import Order
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

MELDING_MEE = {
    "nl": "Dit geldt ook voor de bestelling die al klaarstaat: ",
    "en": "This also applies to the order that is already prepared: ",
    "de": "Das gilt auch für die bereits bereitstehende Bestellung: ",
    "fr": "Cela vaut aussi pour la commande déjà prête : ",
}
MELDING_ONLINE = {
    "nl": "is online betaald en blijft zoals hij was",
    "en": "has been paid online and stays as it was",
    "de": "wurde online bezahlt und bleibt unverändert",
    "fr": "a été payée en ligne et reste inchangée",
}
RITME = {"nl": "Wekelijks", "en": "Weekly", "de": "Wöchentlich", "fr": "Chaque semaine"}


class WijzigFormulierTaalTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def _data(self, taal: str) -> dict[str, Any]:
        user = User.objects.create_user(username=f"wijzig_{taal}", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER, language_preference=taal
        )
        client = Client()
        client.force_login(user)
        response = client.get(f"/herhalingen/{self.schedule.pk}/wijzigen/")
        self.assertEqual(response.status_code, 200)
        gevonden = re.search(
            r'<script id="rec-wijzig-data"[^>]*>(.*?)</script>', response.content.decode(), re.S
        )
        assert gevonden is not None
        return json.loads(gevonden.group(1))  # type: ignore[no-any-return]

    def test_melding_ritmes_en_datums_per_taal(self) -> None:
        for taal, begin in MELDING_MEE.items():
            data = self._data(taal)
            with self.subTest(taal=taal):
                self.assertTrue(data["melding"]["tekst"].startswith(begin))
                self.assertEqual(data["ritmes"][0]["label"], RITME[taal])
                self.assertEqual(
                    data["periode_labels"]["weekly"],
                    {"nl": "Per week", "en": "Per week", "de": "Pro Woche", "fr": "Par semaine"}[
                        taal
                    ],
                )

    def test_melding_online_betaald_per_taal(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(payment_method="mollie", status="processing")
        for taal, tekst in MELDING_ONLINE.items():
            with self.subTest(taal=taal):
                self.assertIn(tekst, self._data(taal)["melding"]["tekst"])
