"""Onzekere Pin Vandaag-start: andere bestelling, leeftijd en exacte sleutel (PV_5b-bis).

Vervolg op ``payments/tests_pinvandaag_recovery.py``; zelfde opzet. Alles verzonnen.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from django.test import override_settings
from django.utils import timezone

from payments.models import Payment
from payments.pinvandaag_fake import START_TIMEOUT_AANGEKOMEN, START_TIMEOUT_NIET_AANGEKOMEN
from payments.services_terminal import PosPaymentError
from payments.tests_pinvandaag_recovery import PinVandaagHerstelBasis


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagHerstelAndereBestellingTests(PinVandaagHerstelBasis):

    # --- een andere bestelling op dezelfde terminal -------------------------------------

    def test_onzekere_pin_van_een_vorige_klant_die_toch_betaald_is_landt_als_betaald(
        self,
    ) -> None:
        intent, _ = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        self.fake.finish(self.fake.transactions[0].transaction_id, "success")
        volgende = self._order(self.tenant, self.customer, self.location, "POS-IDEM-2")

        payment = self._call(uuid4(), order=volgende)

        intent.refresh_from_db()
        self.assertEqual(intent.status, "paid")
        self.assertEqual(payment.order_id, volgende.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")

    def test_onzekere_pin_van_een_vorige_klant_die_nog_loopt_maakt_de_terminal_bezet(
        self,
    ) -> None:
        intent, _ = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        volgende = self._order(self.tenant, self.customer, self.location, "POS-IDEM-2")

        with self.assertRaises(PosPaymentError):
            self._call(uuid4(), order=volgende)

        intent.refresh_from_db()
        self.assertEqual(intent.provider_creation_status, "submitted")
        self.assertEqual(self.starts(), 1)

    def test_niet_gevonden_pin_van_een_vorige_klant_gaat_opzij_en_de_nieuwe_start(self) -> None:
        intent, _ = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)
        volgende = self._order(self.tenant, self.customer, self.location, "POS-IDEM-2")

        payment = self._call(uuid4(), order=volgende)

        intent.refresh_from_db()
        self.assertIsNotNone(intent.pos_set_aside_at)
        self.assertEqual(intent.status, "pending")
        self.assertEqual(payment.order_id, volgende.pk)

    # --- geen afwijzing op leeftijd, geen wachten ------------------------------------------

    def test_een_onzekere_poging_van_twee_uur_oud_wordt_niet_op_leeftijd_afgewezen(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_AANGEKOMEN)
        Payment.objects.filter(pk=intent.pk).update(created_at=timezone.now() - timedelta(hours=2))

        payment = self._call(key)

        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")

    def test_een_referentie_die_er_alleen_op_lijkt_wordt_niet_geadopteerd(self) -> None:
        intent, key = self.onzeker(START_TIMEOUT_NIET_AANGEKOMEN)
        self.fake.local_pin("term_idempotent")
        self.fake.transactions[-1].own_reference = str(key)[:-1]

        payment = self._call(key)

        # Niet geadopteerd: de vreemde transactie blijft van niemand, er komt een eigen start.
        self.assertEqual(self.fake.transactions[-1].own_reference, str(key))
        self.assertNotEqual(payment.pos_reference, self.fake.transactions[-2].transaction_id)
