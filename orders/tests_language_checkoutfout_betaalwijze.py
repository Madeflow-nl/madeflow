"""Checkoutfouten over de betaalwijze in de taal van de aanvraag (49T047); NL woordelijk gelijk."""

from __future__ import annotations

from unittest.mock import patch

from django.utils import translation

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.services.checkout_payment_validation import (
    block_cod_bij_bezorgen,
    validate_checkout_payment,
)
from orders.services.webshop_checkout import CheckoutValidationError
from products.models import PriceCategory

VERWACHT = {
    "nl": (
        "Betaalwijze 'bitcoin' is niet beschikbaar.",
        "Betaalwijze 'cod' is niet beschikbaar.",
        "Je hebt geen toestemming om op rekening te bestellen.",
        "Online betalen is voor deze winkel nog niet ingesteld.",
    ),
    "en": (
        "Payment method 'bitcoin' is not available.",
        "Payment method 'cod' is not available.",
        "You are not allowed to order on account.",
        "Online payment has not been set up for this shop yet.",
    ),
    "de": (
        "Die Zahlungsart 'bitcoin' ist nicht verfügbar.",
        "Die Zahlungsart 'cod' ist nicht verfügbar.",
        "Du darfst nicht auf Rechnung bestellen.",
        "Online bezahlen ist für diesen Shop noch nicht eingerichtet.",
    ),
    "fr": (
        "Le mode de paiement « bitcoin » n’est pas disponible.",
        "Le mode de paiement « cod » n’est pas disponible.",
        "Vous n’êtes pas autorisé à commander sur facture.",
        "Le paiement en ligne n’est pas encore configuré pour cette boutique.",
    ),
}


class CheckoutfoutBetaalwijzeTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.categorie = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account", "cod"],
        )
        self.tenant.mollie_api_key = ""
        self.tenant.is_demo = False
        self.tenant.save()

        # Account zonder actief rekening-recht: de 403-tak. De cascade haalt on_account dan
        # al weg; de test zet hem terug om het vangnet zelf te raken.
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            is_active=False,
        )

    def _fout(self, methode: str) -> CheckoutValidationError:
        cascade = ["mollie", "on_account", "cod"] if methode == "on_account" else ["mollie", "cod"]
        with (
            self.assertRaises(CheckoutValidationError) as ctx,
            patch(
                "orders.services.checkout_payment_validation.get_effective_payment_methods",
                return_value=cascade,
            ),
        ):
            validate_checkout_payment(
                tenant=self.tenant,
                account=self.account if methode == "on_account" else None,
                payment_method=methode,
                price_category=self.categorie,
                pickup_location=None,
            )
        return ctx.exception

    def test_fouten_in_vier_talen(self) -> None:
        for taal, (onbekend, bezorgen, rekening, online) in VERWACHT.items():
            with self.subTest(taal=taal), translation.override(taal):
                fout = self._fout("bitcoin")
                self.assertEqual((fout.message, fout.status), (onbekend, 400))
                fout = self._fout("on_account")
                self.assertEqual((fout.message, fout.status), (rekening, 403))
                fout = self._fout("mollie")
                self.assertEqual((fout.message, fout.status), (online, 400))
                with self.assertRaises(CheckoutValidationError) as ctx:
                    block_cod_bij_bezorgen({"payment_method": "cod", "fulfilment_type": "delivery"})
                self.assertEqual((ctx.exception.message, ctx.exception.status), (bezorgen, 400))

    def test_methode_blijft_letterlijk(self) -> None:
        """De gevraagde methode komt alleen in de plaatshouder, niet in de catalogus."""
        with translation.override("en"):
            fout = self._fout("%(x)s")
        self.assertEqual(fout.message, "Payment method '%(x)s' is not available.")
