"""Foutmeldingen van korting en offline afrekenen aan de kassa in vier talen (BO15T003, BO15T004)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

from django.test import SimpleTestCase
from django.utils import timezone
from django.utils.translation import gettext, override

from core.models import Tenant
from kassa.services.afhaal_korting import (
    KORTING_AFHAAL_BETAALD,
    KORTING_AFHAAL_CODE_SOORT,
    KORTING_AFHAAL_FACTUUR,
    KORTING_AFHAAL_GEEN,
)
from kassa.services.kassa_korting import (
    KORTING_PCT_MAX,
    KassaKorting,
    KortingError,
    check_handmatige_korting,
)
from kassa.services.offline_kassa import OfflineVerkoopGeweigerd, controleer_offline_tijdstip

KORTING = {
    "nl": ("Vul een korting groter dan nul in.", "Een korting is hooguit 100%."),
    "en": ("Enter a discount greater than zero.", "A discount is 100% at most."),
    "de": ("Gib einen Rabatt größer als null ein.", "Ein Rabatt beträgt höchstens 100 %."),
    "fr": ("Saisissez une réduction supérieure à zéro.", "Une réduction est de 100 % au maximum."),
}
AFHAAL = {
    "nl": "Deze bestelling is gefactureerd; de inhoud ligt vast.",
    "en": "This order has been invoiced; its contents are fixed.",
    "de": "Diese Bestellung wurde in Rechnung gestellt; der Inhalt steht fest.",
    "fr": "Cette commande a été facturée ; son contenu est figé.",
}
OFFLINE = {
    "nl": "Offline afrekenen staat uit voor deze bakkerij.",
    "en": "Offline checkout is turned off for this bakery.",
    "de": "Offline-Bezahlen ist für diese Bäckerei ausgeschaltet.",
    "fr": "Le paiement hors ligne est désactivé pour cette boulangerie.",
}


class KortingMeldingenTests(SimpleTestCase):
    def test_kortingsmeldingen_in_vier_talen(self) -> None:
        for taal, (nul, maximum) in KORTING.items():
            with self.subTest(taal=taal), override(taal):
                with self.assertRaises(KortingError) as nul_fout:
                    check_handmatige_korting(KassaKorting("eur", Decimal("0")))
                with self.assertRaises(KortingError) as max_fout:
                    check_handmatige_korting(KassaKorting("pct", Decimal("101")))
                self.assertEqual(nul_fout.exception.message, nul)
                self.assertEqual(max_fout.exception.message, maximum)

    def test_afhaalmeldingen_in_vier_talen(self) -> None:
        for taal, tekst in AFHAAL.items():
            with self.subTest(taal=taal), override(taal):
                self.assertEqual(gettext(KORTING_AFHAAL_FACTUUR), tekst)
                for sleutel in (
                    KORTING_AFHAAL_BETAALD,
                    KORTING_AFHAAL_CODE_SOORT,
                    KORTING_AFHAAL_GEEN,
                    KORTING_PCT_MAX,
                ):
                    self.assertEqual(gettext(sleutel) == sleutel, taal == "nl")

    def test_offline_meldingen_in_vier_talen(self) -> None:
        tenant = cast(Tenant, SimpleNamespace(offline_kassa_enabled=False))
        for taal, tekst in OFFLINE.items():
            with self.subTest(taal=taal), override(taal):
                with self.assertRaises(OfflineVerkoopGeweigerd) as fout:
                    controleer_offline_tijdstip(tenant, timezone.now() - timedelta(minutes=1))
                self.assertEqual(str(fout.exception), tekst)
