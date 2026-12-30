"""Mails bij een gewijzigde afhaal- of bezorgdatum en afhaallocatie in de mailtaal (77T011)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.services import send_pickup_date_changed, send_pickup_location_changed
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class AfhaaldatumMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.email = "anna@example.com"
        self.customer.save()

    def order(self, taal: str, soort: str = "pickup") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            delivery_date=date(2026, 3, 16) if soort == "delivery" else None,
            fulfilment_type=soort,
            status="confirmed",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            language=taal,
        )

    def laatste(self) -> tuple[str, str]:
        bericht = mail.outbox[-1]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk(self) -> None:
        send_pickup_date_changed(self.order("nl"), old_date=date(2026, 3, 14))
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Je afhaaldatum is gewijzigd")
        self.assertIn("De afhaaldatum van je bestelling is gewijzigd &zwnj;", tekst)
        self.assertIn("Hoi Anna,", tekst)
        self.assertIn(
            "De afhaaldatum van je bestelling is gewijzigd van zaterdag 14 maart"
            " naar zondag 15 maart.",
            tekst,
        )
        send_pickup_date_changed(self.order("nl", "delivery"))
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Je bezorgdatum is gewijzigd")
        self.assertIn("De bezorgdatum van je bestelling is gewijzigd naar maandag 16 maart.", tekst)
        send_pickup_location_changed(self.order("nl"), old_location_name="Markt <b>")
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Je afhaallocatie is gewijzigd")
        self.assertIn("gewijzigd van Markt &lt;b&gt; naar", tekst)
        self.assertIn("Wijzig je bestelling", tekst)

    def test_duits_frans_engels(self) -> None:
        send_pickup_date_changed(self.order("de"), old_date=date(2026, 3, 14))
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Dein Abholdatum hat sich geändert")
        self.assertIn(
            "Das Abholdatum deiner Bestellung wurde von Samstag, 14. März auf Sonntag, 15. März"
            " geändert.",
            tekst,
        )
        self.assertIn("Bestellung ändern", tekst)
        self.assertNotIn("gewijzigd", tekst)
        send_pickup_date_changed(self.order("fr", "delivery"))
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Votre date de livraison a changé")
        self.assertIn(
            "La date de livraison de votre commande est désormais le lundi 16 mars.", tekst
        )
        send_pickup_location_changed(self.order("en"))
        subject, tekst = self.laatste()
        self.assertEqual(subject, "Your collection point has changed")
        self.assertIn("The collection point of your order has changed to", tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            send_pickup_date_changed(self.order("de"), old_date=date(2026, 3, 14))
            subject, tekst = self.laatste()
        self.assertEqual(subject, "Je afhaaldatum is gewijzigd")
        self.assertIn("van zaterdag 14 maart naar zondag 15 maart.", tekst)
        self.assertNotIn("geändert", tekst)
