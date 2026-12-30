"""Foutteksten van de retourdienst in vier talen (BO02T099)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import override

from core.test_base import TwoTenantTestCase
from kassa.services.retour import process_retour
from orders.models import Order

TALEN = ("nl", "en", "de", "fr")


class RetourFoutenTests(TwoTenantTestCase):
    def _verkoop(self, **extra: Any) -> Order:
        waarden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "counter",
            "status": "completed",
            "order_date": timezone.now(),
            "total": Decimal("5.00"),
        }
        waarden.update(extra)
        return Order.objects.create(**waarden)

    def retour(
        self, order_id: int, reden: str = "kapot", methode: str = "contant"
    ) -> Callable[[], Any]:
        return lambda: process_retour(
            tenant=self.tenant, order_id=order_id, reden=reden, refund_methode=methode
        )

    def controleer(self, aanroep: Callable[[], Any], verwacht: tuple[str, str, str, str]) -> None:
        for taal, tekst in zip(TALEN, verwacht, strict=True):
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(ValueError) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), tekst)

    def test_foutteksten(self) -> None:
        verkoop = self._verkoop()
        self.controleer(
            self.retour(verkoop.pk, reden=" "),
            (
                "Reden is verplicht.",
                "A reason is required.",
                "Ein Grund ist erforderlich.",
                "Un motif est obligatoire.",
            ),
        )
        self.controleer(
            self.retour(verkoop.pk, methode="ruilen"),
            (
                "Ongeldige refund-methode.",
                "Invalid refund method.",
                "Ungültige Erstattungsart.",
                "Mode de remboursement invalide.",
            ),
        )
        self.controleer(
            self.retour(999999),
            (
                "Kassa-verkoop niet gevonden.",
                "Till sale not found.",
                "Kassenverkauf nicht gefunden.",
                "Vente en caisse introuvable.",
            ),
        )
        self.controleer(
            self.retour(verkoop.pk, methode="mollie"),
            (
                "Geen Mollie-betaling om terug te storten.",
                "No Mollie payment to refund.",
                "Keine Mollie-Zahlung zum Zurückerstatten.",
                "Aucun paiement Mollie à rembourser.",
            ),
        )
        bezig = self._verkoop(status="processing")
        self.controleer(
            self.retour(bezig.pk),
            (
                "Alleen een afgeronde kassa-verkoop kan retour.",
                "Only a completed till sale can be returned.",
                "Nur ein abgeschlossener Kassenverkauf kann retourniert werden.",
                "Seule une vente en caisse terminée peut être retournée.",
            ),
        )
        terug = self._verkoop(status="refunded")
        self.controleer(
            self.retour(terug.pk),
            (
                "Deze verkoop is al terugbetaald.",
                "This sale has already been refunded.",
                "Dieser Verkauf wurde bereits erstattet.",
                "Cette vente a déjà été remboursée.",
            ),
        )
