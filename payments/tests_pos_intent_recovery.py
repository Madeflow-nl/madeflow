"""Ambigue POS-intentie zonder providerid: Mollie-gestuurd herstel (BTR-2026-0006)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from django.utils import timezone
from mollie.api.error import RequestError

from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.services_terminal import PosPaymentError
from payments.services_terminal_intent import (
    MOLLIE_IDEMPOTENCY_WINDOW,
    adopt_lost_pos_response,
)
from payments.tests_pos_payment_idempotency import _CLIENT, PosIdempotencyFixture


class PosIntentRecoveryTests(FrozenTimeMixin, PosIdempotencyFixture):
    def _ambiguous(self, key: UUID, *, order: Any = None) -> tuple[Payment, dict[str, Any]]:
        """Laat een poging op transport stranden; geeft de intentie en de gestuurde body."""
        client = MagicMock()
        client.payments.create.side_effect = RequestError("response kwijt")
        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(key, order=order)
        intent = Payment.objects.get(idempotency_key=str(key))
        self.assertEqual(intent.provider_creation_status, "ambiguous")
        self.assertIsNone(intent.mollie_payment_id)
        body: dict[str, Any] = client.payments.create.call_args.args[0]
        return intent, body

    def _client(self, provider_id: str, *, status: str = "open") -> MagicMock:
        client = MagicMock()
        client.payments.create.return_value = MagicMock(
            id=provider_id, status=status, expires_at=None
        )
        return client

    def test_zelfde_order_replayt_met_de_oude_key_en_dezelfde_body(self) -> None:
        oude_key = uuid4()
        intent, eerste_body = self._ambiguous(oude_key)

        client = self._client("tr_replay")
        with patch(_CLIENT, return_value=client):
            payment = self._call(uuid4())

        self.assertEqual(client.payments.create.call_count, 1)
        call = client.payments.create.call_args
        self.assertEqual(call.kwargs["idempotency_key"], str(oude_key))
        self.assertEqual(call.args[0], eerste_body)
        self.assertEqual(call.args[0]["amount"]["value"], "12.50")
        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(payment.mollie_payment_id, "tr_replay")
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_replay_naar_andere_terminal_zet_opzij_en_start_op_de_gekozen_terminal(self) -> None:
        """Koos de kassier na de storing een andere terminal, dan mag de oude opdracht
        niet via de replay alsnog op het dode apparaat verschijnen."""
        intent, _ = self._ambiguous(uuid4())
        terminal_b = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_b"
        )
        self.device.selected_terminal = terminal_b
        self.device.save(update_fields=["selected_terminal"])
        nieuwe_key = uuid4()

        client = self._client("tr_b")
        with patch(_CLIENT, return_value=client):
            payment = self._call(nieuwe_key)

        self.assertEqual(client.payments.create.call_count, 1)
        call = client.payments.create.call_args
        self.assertEqual(call.kwargs["idempotency_key"], str(nieuwe_key))
        self.assertEqual(call.args[0]["terminalId"], "term_b")
        self.assertNotEqual(payment.pk, intent.pk)
        intent.refresh_from_db()
        self.assertIsNotNone(intent.pos_set_aside_at)
        self.assertIsNone(intent.mollie_payment_id)

    def test_replay_bij_gewijzigd_bedrag_zet_opzij_en_pint_het_nieuwe_bedrag(self) -> None:
        intent, _ = self._ambiguous(uuid4())
        self.order.total = Decimal("99.00")
        self.order.save(update_fields=["total"])

        client = self._client("tr_nieuw")
        with patch(_CLIENT, return_value=client):
            payment = self._call(uuid4())

        self.assertEqual(client.payments.create.call_count, 1)
        self.assertEqual(client.payments.create.call_args.args[0]["amount"]["value"], "99.00")
        self.assertNotEqual(payment.pk, intent.pk)
        self.assertEqual(payment.amount, Decimal("99.00"))
        intent.refresh_from_db()
        self.assertIsNotNone(intent.pos_set_aside_at)
        self.assertEqual(intent.amount, Decimal("12.50"))

    def test_replay_van_bij_mollie_verlopen_opdracht_start_een_verse_pin(self) -> None:
        """Tussen 15 en 60 minuten geeft Mollie de oude, al verlopen opdracht terug."""
        oude_key = uuid4()
        intent, _ = self._ambiguous(oude_key)
        nieuwe_key = uuid4()

        client = MagicMock()
        client.payments.create.side_effect = [
            MagicMock(id="tr_oud", status="expired", expires_at=None),
            MagicMock(id="tr_vers", status="open", expires_at=None),
        ]
        with patch(_CLIENT, return_value=client):
            payment = self._call(nieuwe_key)

        keys = [c.kwargs["idempotency_key"] for c in client.payments.create.call_args_list]
        self.assertEqual(keys, [str(oude_key), str(nieuwe_key)])
        self.assertNotEqual(payment.pk, intent.pk)
        self.assertEqual(payment.mollie_payment_id, "tr_vers")
        intent.refresh_from_db()
        self.assertEqual(intent.mollie_payment_id, "tr_oud")
        self.assertEqual(intent.provider_creation_status, "submitted")
        self.assertEqual(intent.status, "expired")

    def test_replay_van_open_maar_voorbij_vervaltijd_telt_als_dood(self) -> None:
        intent, _ = self._ambiguous(uuid4())
        client = MagicMock()
        client.payments.create.side_effect = [
            MagicMock(id="tr_zombie", status="open", expires_at="2026-05-06T09:00:00+00:00"),
            MagicMock(id="tr_vers", status="open", expires_at=None),
        ]
        with patch(_CLIENT, return_value=client):
            payment = self._call(uuid4())

        self.assertEqual(client.payments.create.call_count, 2)
        self.assertEqual(payment.mollie_payment_id, "tr_vers")
        intent.refresh_from_db()
        self.assertEqual(intent.status, "expired")

    def test_replay_van_al_betaalde_opdracht_geeft_die_terug(self) -> None:
        """De klant tikte al tijdens de storing: geen tweede pin, de poll ziet betaald."""
        intent, _ = self._ambiguous(uuid4())
        client = self._client("tr_betaald", status="paid")
        with patch(_CLIENT, return_value=client):
            payment = self._call(uuid4())

        self.assertEqual(client.payments.create.call_count, 1)
        self.assertEqual(payment.pk, intent.pk)
        self.assertEqual(payment.mollie_payment_id, "tr_betaald")
        self.assertEqual(payment.status, "pending")

    def test_andere_order_op_terminal_zet_ambigue_poging_opzij_en_start(self) -> None:
        intent, _ = self._ambiguous(uuid4())
        andere = self._order(self.tenant, self.customer, self.location, "POS-IDEM-B")
        nieuwe_key = uuid4()

        client = self._client("tr_b")
        with patch(_CLIENT, return_value=client):
            payment = self._call(nieuwe_key, order=andere)

        self.assertEqual(client.payments.create.call_count, 1)
        self.assertEqual(
            client.payments.create.call_args.kwargs["idempotency_key"], str(nieuwe_key)
        )
        self.assertEqual(payment.order_id, andere.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        intent.refresh_from_db()
        self.assertIsNotNone(intent.pos_set_aside_at)
        self.assertEqual(intent.provider_creation_status, "ambiguous")
        self.assertIsNone(intent.mollie_payment_id)

    def test_ambigue_poging_ouder_dan_mollie_venster_wordt_afgewezen(self) -> None:
        intent, _ = self._ambiguous(uuid4())
        Payment.objects.filter(pk=intent.pk).update(
            created_at=timezone.now() - MOLLIE_IDEMPOTENCY_WINDOW - timedelta(seconds=1)
        )
        nieuwe_key = uuid4()

        client = self._client("tr_nieuw")
        with patch(_CLIENT, return_value=client):
            payment = self._call(nieuwe_key)

        self.assertEqual(client.payments.create.call_count, 1)
        self.assertEqual(
            client.payments.create.call_args.kwargs["idempotency_key"], str(nieuwe_key)
        )
        self.assertNotEqual(payment.pk, intent.pk)
        self.assertEqual(payment.provider_creation_status, "submitted")
        intent.refresh_from_db()
        self.assertEqual(intent.provider_creation_status, "rejected")
        self.assertEqual(intent.status, "failed")

    def test_ambigue_poging_binnen_venster_maar_op_andere_terminal_blijft_staan(self) -> None:
        """Alleen de eigen order of de eigen terminal wordt aangeraakt."""
        intent, _ = self._ambiguous(uuid4())
        Payment.objects.filter(pk=intent.pk).update(metadata={"terminal_id": "term_elders"})
        andere = self._order(self.tenant, self.customer, self.location, "POS-IDEM-B")

        client = self._client("tr_b")
        with patch(_CLIENT, return_value=client):
            self._call(uuid4(), order=andere)

        intent.refresh_from_db()
        self.assertIsNone(intent.pos_set_aside_at)
        self.assertEqual(intent.provider_creation_status, "ambiguous")

    def test_ambigue_poging_van_andere_tenant_wordt_niet_aangeraakt(self) -> None:
        other = self._tenant("andere-pos", "andere-pos.test")
        other_order = self._order(
            other,
            Customer.objects.create(tenant=other, name="A", email="a@example.com"),
            PickupLocation.objects.create(tenant=other, name="Elders"),
            "POS-IDEM-X",
        )
        vreemd = Payment.objects.create(
            intent_tenant_id=other.pk,
            order=other_order,
            amount=Decimal("12.50"),
            method="pointofsale",
            status="pending",
            idempotency_key="vreemde-key",
            provider_creation_status="ambiguous",
            metadata={"terminal_id": self.terminal.mollie_terminal_id},
        )

        client = self._client("tr_eigen")
        with patch(_CLIENT, return_value=client):
            self._call(uuid4())

        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.pos_set_aside_at)
        self.assertEqual(vreemd.provider_creation_status, "ambiguous")
        self.assertEqual(client.payments.create.call_count, 1)

    def test_late_webhook_adopteert_opzijgezette_en_afgewezen_intentie(self) -> None:
        opzij, _ = self._ambiguous(uuid4())
        Payment.objects.filter(pk=opzij.pk).update(pos_set_aside_at=timezone.now())
        andere = self._order(self.tenant, self.customer, self.location, "POS-IDEM-B")
        afgewezen, _ = self._ambiguous(uuid4(), order=andere)
        Payment.objects.filter(pk=afgewezen.pk).update(
            provider_creation_status="rejected", status="failed"
        )

        def webhook(intent: Payment, provider_id: str) -> MagicMock:
            return MagicMock(
                id=provider_id,
                metadata={
                    "payment_intent_id": intent.pk,
                    "payment_intent_key": intent.idempotency_key,
                },
            )

        geadopteerd = adopt_lost_pos_response(self.tenant, webhook(opzij, "tr_laat_1"))
        assert geadopteerd is not None
        self.assertEqual(geadopteerd.pk, opzij.pk)
        self.assertEqual(geadopteerd.mollie_payment_id, "tr_laat_1")
        self.assertEqual(geadopteerd.provider_creation_status, "submitted")
        self.assertEqual(geadopteerd.status, "pending")

        herleefd = adopt_lost_pos_response(self.tenant, webhook(afgewezen, "tr_laat_2"))
        assert herleefd is not None
        self.assertEqual(herleefd.pk, afgewezen.pk)
        self.assertEqual(herleefd.status, "pending")
        self.assertIsNotNone(herleefd.pos_set_aside_at)
        self.assertEqual(herleefd.provider_creation_status, "submitted")

        other = self._tenant("andere-pos", "andere-pos.test")
        self.assertIsNone(adopt_lost_pos_response(other, webhook(opzij, "tr_vreemd")))
        verkeerde_key = webhook(opzij, "tr_laat_3")
        verkeerde_key.metadata["payment_intent_key"] = "niet-de-sleutel"
        self.assertIsNone(adopt_lost_pos_response(self.tenant, verkeerde_key))
