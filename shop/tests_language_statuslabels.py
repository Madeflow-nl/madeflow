"""Statuswoord en volgstappen van de bestelstatus in vier talen (tekstbatch 81T007)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from orders.models import Order
from shop.services.klant_status import klant_statuslabel

TOT = datetime(2099, 10, 9, 12, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))  # een vrijdag
VOOR = TOT - timedelta(days=1)

STATUS = {
    "nl": ("Besteld", "Wacht op betaling", "Klaar om op te halen", "Opgehaald", "Ligt vast"),
    "en": ("Ordered", "Awaiting payment", "Ready for collection", "Collected", "Locked in"),
    "de": ("Bestellt", "Wartet auf Zahlung", "Bereit zur Abholung", "Abgeholt", "Steht fest"),
    "fr": ("Commandée", "En attente de paiement", "Prête à être retirée", "Retirée", "Définitive"),
}
MOMENT = {
    "nl": "Besteld, wijzigen kan tot vr 9 okt 12:00",
    "en": "Ordered, changes possible until Fri 9 Oct 12:00",
    "de": "Bestellt, änderbar bis Fr 9. Okt 12:00",
    "fr": "Commandée, modifiable jusqu’au ven 9 oct 12:00",
}
STAPPEN = {
    "nl": ["Besteld", "Ingepakt", "Onderweg", "Bezorgd"],
    "en": ["Ordered", "Packed", "On its way", "Delivered"],
    "de": ["Bestellt", "Verpackt", "Unterwegs", "Zugestellt"],
    "fr": ["Commandée", "Emballée", "En route", "Livrée"],
}


@override_settings(ALLOWED_HOSTS=["*"])
class StatuslabelLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("4.50"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_statuswoord_volgt_de_actieve_taal(self) -> None:
        order = self._order()
        for language, (besteld, wacht, klaar, opgehaald, vast) in STATUS.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(klant_statuslabel(order, wijzigen_tot=None), besteld)
                self.assertEqual(klant_statuslabel(order, TOT, wijzigen_tot=TOT), vast)
                order.status = "pending"
                self.assertEqual(klant_statuslabel(order), wacht)
                order.status = "ready_pickup"
                self.assertEqual(klant_statuslabel(order), klaar)
                order.status = "completed"
                self.assertEqual(klant_statuslabel(order), opgehaald)
                order.status = "processing"

    def test_deadline_is_een_hele_zin_met_moment_in_de_taal(self) -> None:
        order = self._order()
        for language, zin in MOMENT.items():
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(klant_statuslabel(order, VOOR, wijzigen_tot=TOT), zin)

    def test_status_api_volgt_de_paginataal_en_houdt_de_codes(self) -> None:
        order = self._order(fulfilment_type="delivery", shipping_method="pakket")
        token = order.set_tracking_token()
        order.save()
        for language in STAPPEN:
            with self.subTest(language=language):
                client = Client()
                client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                response = client.get(f"/api/orders/{token}/status/", HTTP_HOST=self.TENANT_DOMAIN)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["status"], "processing")
                self.assertTrue(data["status_label"].startswith(STATUS[language][0]))
                self.assertEqual(
                    [s["label"] for s in data["verzending"]["stappen"]], STAPPEN[language]
                )
                self.assertEqual(
                    [s["sleutel"] for s in data["verzending"]["stappen"]],
                    ["besteld", "ingepakt", "onderweg", "bezorgd"],
                )
