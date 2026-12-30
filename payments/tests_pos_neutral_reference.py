"""Het neutrale aanbiederkenmerk op de betaling (ADR-0020 regel 6, CCV_1a).

Mollie houdt ``mollie_payment_id``. Elke volgende aanbieder gebruikt het paar
``pos_provider`` + ``pos_reference``; de stekkerdoos kiest eerst daarop.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.models import Payment
from payments.services_terminal_intent import PosIntentConflict, store_pos_submission
from payments.terminal_provider_mollie import MollieTerminalProvider
from payments.terminal_providers import PROVIDERS, provider_for_payment, reference_of

# Een tweede aanbieder die het neutrale paar gebruikt, zoals CCV straks.
_NEP = SimpleNamespace(key="nep", reference_field="pos_reference")
_NEP_TWEE = SimpleNamespace(key="nep2", reference_field="pos_reference")


class _MetBetalingen(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._volgnummer = 0

    def maak_order(self, tenant: Any = None, customer: Any = None) -> Order:
        self._volgnummer += 1
        return Order.objects.create(
            tenant=tenant or self.tenant,
            customer=customer or self.customer,
            order_number=f"NEUTRAAL-{self._volgnummer}",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def maak_betaling(self, **velden: Any) -> Payment:
        order = velden.pop("order", None) or self.maak_order()
        return Payment.objects.create(
            order=order, amount=Decimal("12.50"), status="pending", method="pointofsale", **velden
        )

    def maak_intentie(self) -> Payment:
        self._volgnummer += 1
        return self.maak_betaling(
            provider_creation_status=Payment.PROVIDER_CREATION_RESERVED,
            intent_tenant_id=self.tenant.pk,
            idempotency_key=f"sleutel-{self._volgnummer}",
        )


class NeutraalKenmerkVeldenTests(_MetBetalingen):
    def test_betaling_zonder_opgave_heeft_geen_aanbieder_en_geen_kenmerk(self) -> None:
        payment = self.maak_betaling()

        payment.refresh_from_db()

        self.assertEqual(payment.pos_provider, "")
        self.assertEqual(payment.pos_reference, "")

    def test_vorige_versie_kan_nog_een_betaling_aanmaken(self) -> None:
        """Terugdraaien zonder datastap: een INSERT die de kolommen niet noemt krijgt leeg."""
        order = self.maak_order()
        nu = timezone.now()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO payments_payment (order_id, status, amount, purpose, method, "
                "metadata, provider_creation_status, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [order.pk, "pending", "12.50", "order", "ideal", "{}", "", nu, nu],
            )

        payment = Payment.objects.get(order=order)

        self.assertEqual((payment.pos_provider, payment.pos_reference), ("", ""))

    def test_hetzelfde_paar_aanbieder_en_kenmerk_kan_niet_twee_keer(self) -> None:
        self.maak_betaling(pos_provider="nep", pos_reference="REF-1")

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_betaling(pos_provider="nep", pos_reference="REF-1")

    def test_hetzelfde_paar_kan_ook_niet_bij_een_andere_bakkerij(self) -> None:
        """Een kenmerk is van één betaling, over alle bakkerijen heen."""
        self.maak_betaling(pos_provider="nep", pos_reference="REF-1")
        order = self.maak_order(tenant=self.other_tenant, customer=self.other_customer)

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_betaling(order=order, pos_provider="nep", pos_reference="REF-1")

    def test_hetzelfde_kenmerk_mag_bij_een_andere_aanbieder(self) -> None:
        self.maak_betaling(pos_provider="nep", pos_reference="REF-1")

        andere = self.maak_betaling(pos_provider="nep2", pos_reference="REF-1")

        self.assertEqual(andere.pos_reference, "REF-1")

    def test_veel_betalingen_zonder_kenmerk_mogen_naast_elkaar(self) -> None:
        self.maak_betaling()
        self.maak_betaling()
        self.maak_betaling(pos_provider="nep")

        self.assertEqual(Payment.objects.filter(pos_reference="").count(), 3)

    def test_kenmerk_zonder_aanbieder_weigert_de_database(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_betaling(pos_reference="REF-ZONDER-AANBIEDER")


class StekkerKiezenOpNeutraalKenmerkTests(_MetBetalingen):
    def setUp(self) -> None:
        super().setUp()
        patcher = patch.dict(PROVIDERS, {"nep": _NEP, "nep2": _NEP_TWEE})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_aanbieder_op_de_betaling_kiest_zijn_stekker(self) -> None:
        payment = self.maak_betaling(pos_provider="nep2", pos_reference="REF-2")

        self.assertIs(provider_for_payment(payment), _NEP_TWEE)
        self.assertEqual(reference_of(payment), "REF-2")

    def test_aanbieder_op_de_betaling_wint_van_het_mollie_kenmerk(self) -> None:
        payment = self.maak_betaling(
            pos_provider="nep", pos_reference="REF-3", mollie_payment_id="tr_oud"
        )

        self.assertIs(provider_for_payment(payment), _NEP)
        self.assertEqual(reference_of(payment), "REF-3")

    def test_onbekende_aanbieder_valt_nooit_terug_op_mollie(self) -> None:
        payment = self.maak_betaling(
            pos_provider="bestaat_niet", pos_reference="REF-4", mollie_payment_id="tr_wel"
        )

        with self.assertRaises(ImproperlyConfigured):
            provider_for_payment(payment)
        with self.assertRaises(ImproperlyConfigured):
            reference_of(payment)

    def test_aanbieder_zonder_kenmerk_is_nog_geen_stekker(self) -> None:
        """Gereserveerd of onzeker verstuurd: het startpad handelt dat af."""
        payment = self.maak_betaling(pos_provider="nep")

        self.assertIsNone(provider_for_payment(payment))
        self.assertEqual(reference_of(payment), "")

    def test_betaling_zonder_enig_kenmerk_heeft_geen_stekker(self) -> None:
        payment = self.maak_betaling()

        self.assertIsNone(provider_for_payment(payment))
        self.assertEqual(reference_of(payment), "")

    def test_mollie_betaling_kiest_mollie_zoals_voorheen(self) -> None:
        payment = self.maak_betaling(mollie_payment_id="tr_mollie")

        self.assertIsInstance(provider_for_payment(payment), MollieTerminalProvider)
        self.assertEqual(reference_of(payment), "tr_mollie")

    def test_los_kenmerk_in_het_geheugen_wordt_aan_geen_stekker_toegewezen(self) -> None:
        """Zonder aanbieder is niet te zeggen van wie het kenmerk is: dan geen stekker."""
        payment = Payment(amount=Decimal("1.00"), pos_reference="REF-LOS")

        self.assertIsNone(provider_for_payment(payment))


class KenmerkVastleggenTests(_MetBetalingen):
    def test_neutraal_kenmerk_wordt_samen_met_de_aanbieder_vastgelegd(self) -> None:
        intentie = self.maak_intentie()

        stored = store_pos_submission(intentie, "REF-5", field="pos_reference", provider_key="nep")

        stored.refresh_from_db()
        self.assertEqual((stored.pos_provider, stored.pos_reference), ("nep", "REF-5"))
        self.assertEqual(stored.provider_creation_status, Payment.PROVIDER_CREATION_SUBMITTED)
        self.assertIsNone(stored.mollie_payment_id)

    def test_mollie_kenmerk_laat_de_aanbieder_leeg(self) -> None:
        intentie = self.maak_intentie()

        stored = store_pos_submission(
            intentie, "tr_nieuw", field="mollie_payment_id", provider_key="mollie"
        )

        stored.refresh_from_db()
        self.assertEqual(stored.mollie_payment_id, "tr_nieuw")
        self.assertEqual((stored.pos_provider, stored.pos_reference), ("", ""))

    def test_neutraal_kenmerk_zonder_aanbieder_wordt_geweigerd(self) -> None:
        intentie = self.maak_intentie()

        with self.assertRaises(PosIntentConflict):
            store_pos_submission(intentie, "REF-6", field="pos_reference")

        intentie.refresh_from_db()
        self.assertEqual(intentie.pos_reference, "")
        self.assertEqual(intentie.provider_creation_status, Payment.PROVIDER_CREATION_RESERVED)

    def test_tweede_aanbieder_op_dezelfde_poging_wordt_geweigerd(self) -> None:
        intentie = self.maak_intentie()
        store_pos_submission(intentie, "REF-7", field="pos_reference", provider_key="nep")

        with self.assertRaises(PosIntentConflict):
            store_pos_submission(intentie, "REF-7", field="pos_reference", provider_key="nep2")

        intentie.refresh_from_db()
        self.assertEqual(intentie.pos_provider, "nep")

    def test_hetzelfde_kenmerk_nogmaals_vastleggen_is_geen_fout(self) -> None:
        intentie = self.maak_intentie()
        store_pos_submission(intentie, "REF-8", field="pos_reference", provider_key="nep")

        stored = store_pos_submission(intentie, "REF-8", field="pos_reference", provider_key="nep")

        self.assertEqual((stored.pos_provider, stored.pos_reference), ("nep", "REF-8"))
