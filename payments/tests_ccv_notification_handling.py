"""Een gecontroleerde CCV-notificatie verwerken (CCV_4e).

De pin loopt bij de nagebootste CCV; het bedrag kiest het gedrag van de simulator.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.utils import timezone

from payments.ccv_client import CcvClient
from payments.ccv_fake import FakeCcv
from payments.ccv_notifications import (
    OUTCOME_IGNORED,
    OUTCOME_LANDED,
    OUTCOME_MESSAGE,
    find_notification_payment,
    handle_notification,
)
from payments.ccv_wire import CcvError, CcvTransportError
from payments.models import Payment, TenantPaymentSettings
from payments.tests_land_pos_verdict import PinOpNeutraalKenmerk

_SLEUTEL = "t_nepsleutel-voor-de-notificatietest"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"
_TIEN_SECONDEN = timedelta(seconds=10)


class _PinBijCcv(PinOpNeutraalKenmerk):
    bedrag = "20.00"

    def setUp(self) -> None:
        super().setUp()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_SLEUTEL)
        self.ccv = FakeCcv(_SLEUTEL, start=datetime(2026, 11, 23, 9, 0, tzinfo=UTC))
        patcher = patch(_TRANSPORT, self.ccv)
        patcher.start()
        self.addCleanup(patcher.stop)
        transactie = CcvClient(_SLEUTEL).start_terminal_payment(
            amount=Decimal(self.bedrag), idempotency_reference=str(uuid4()), terminal_id="T-0001"
        )
        Payment.objects.filter(pk=self.payment.pk).update(pos_reference=transactie.reference)
        self.payment.refresh_from_db()
        self.ccv.requests.clear()

    def status(self, **velden: Any) -> dict[str, Any]:
        return {"id": self.payment.pos_reference, "eventType": "StatusChanged", **velden}

    def melding(self, tekst: Any, nummer: Any) -> dict[str, Any]:
        return {
            "id": self.payment.pos_reference,
            "eventType": "TerminalMessageUpdate",
            "message": tekst,
            "messageOrderNumber": nummer,
        }

    def bewaard(self) -> tuple[str, int]:
        self.payment.refresh_from_db()
        return self.payment.pos_terminal_message, self.payment.pos_terminal_message_number


class StatuswijzigingTests(_PinBijCcv):
    def test_statuswijziging_leest_zelf_bij_ccv_en_laat_die_uitspraak_landen(self) -> None:
        """De notificatie beweert mislukt; CCV zegt gelukt. CCV wint."""
        uitkomst = handle_notification(self.payment, self.status(newStatus="FAILED"))

        self.assertEqual(uitkomst, OUTCOME_LANDED)
        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertEqual(self.overgangen()[-1], ("on_terminal", "paid", "webhook", "paid"))

    def test_al_afgehandelde_betaling_kost_geen_aanroep_naar_ccv(self) -> None:
        handle_notification(self.payment, self.status())
        self.ccv.requests.clear()

        self.assertEqual(handle_notification(self.payment, self.status()), OUTCOME_IGNORED)

        self.assertEqual(self.ccv.requests, [])

    def test_ccv_onbereikbaar_verandert_niets_en_meldt_dat_het_later_opnieuw_moet(self) -> None:
        with (
            patch(_TRANSPORT, side_effect=CcvTransportError("Timeout")),
            self.assertLogs("payments", "WARNING"),
            self.assertRaises(CcvError),
        ):
            handle_notification(self.payment, self.status())

        self.assertEqual(self.stand()[0], "pending")


class StatuswijzigingTeVroegTests(_PinBijCcv):
    bedrag = "9.00"  # gelukt na tien seconden

    def test_notificatie_die_gelukt_beweert_terwijl_ccv_pending_zegt_verandert_niets(self) -> None:
        uitkomst = handle_notification(self.payment, self.status(newStatus="SUCCESS"))

        self.assertEqual(uitkomst, OUTCOME_IGNORED)
        self.assertEqual(self.stand()[0], "pending")

        self.ccv.advance(_TIEN_SECONDEN)
        self.assertEqual(handle_notification(self.payment, self.status()), OUTCOME_LANDED)
        self.assertEqual(self.stand(), ("paid", "completed"))


class TerminalmeldingTests(_PinBijCcv):
    bedrag = "9.00"

    def test_melding_wordt_bewaard_met_zijn_volgnummer(self) -> None:
        uitkomst = handle_notification(self.payment, self.melding("Bied de kaart aan", 1))

        self.assertEqual(uitkomst, OUTCOME_MESSAGE)
        self.assertEqual(self.bewaard(), ("Bied de kaart aan", 1))
        self.assertEqual(self.ccv.requests, [])

    def test_lager_of_gelijk_volgnummer_overschrijft_niet(self) -> None:
        handle_notification(self.payment, self.melding("Voer de pincode in", 5))

        for nummer in (5, 3):
            with self.subTest(nummer=nummer):
                uitkomst = handle_notification(self.payment, self.melding("Oude melding", nummer))
                self.assertEqual(uitkomst, OUTCOME_IGNORED)

        self.assertEqual(self.bewaard(), ("Voer de pincode in", 5))

    def test_verouderd_object_kan_een_nieuwere_melding_niet_terugzetten(self) -> None:
        """Twee meldingen tegelijk: de database beslist, niet het object in het geheugen."""
        verouderd = Payment.objects.get(pk=self.payment.pk)
        handle_notification(self.payment, self.melding("Voer de pincode in", 5))

        uitkomst = handle_notification(verouderd, self.melding("Bied de kaart aan", 2))

        self.assertEqual(uitkomst, OUTCOME_IGNORED)
        self.assertEqual(self.bewaard(), ("Voer de pincode in", 5))

    def test_melding_op_een_afgehandelde_betaling_wordt_niet_meer_bewaard(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(status="paid")
        self.payment.refresh_from_db()

        self.assertEqual(
            handle_notification(self.payment, self.melding("Te laat", 9)), OUTCOME_IGNORED
        )
        self.assertEqual(self.bewaard(), ("", 0))

    def test_tekst_van_de_terminal_wordt_begrensd_en_ontdaan_van_stuurtekens(self) -> None:
        handle_notification(
            self.payment, self.melding("  Regel\x00 een\nRegel twee  " + "x" * 400, 1)
        )

        tekst, _nummer = self.bewaard()
        self.assertEqual(len(tekst), 255)
        self.assertTrue(tekst.startswith("Regel eenRegel twee"))

    def test_onbruikbare_meldingen_veranderen_niets(self) -> None:
        for tekst, nummer in (
            (None, 1),
            (12, 1),
            ("", 1),
            ("   ", 1),
            ("Tekst", None),
            ("Tekst", "2"),
            ("Tekst", True),
            ("Tekst", 0),
            ("Tekst", -4),
        ):
            with self.subTest(tekst=tekst, nummer=nummer):
                uitkomst = handle_notification(self.payment, self.melding(tekst, nummer))
                self.assertEqual(uitkomst, OUTCOME_IGNORED)
        self.assertEqual(self.bewaard(), ("", 0))

    def test_onbekend_type_of_lege_inhoud_verandert_niets(self) -> None:
        for inhoud in ({}, {"eventType": "PaidOut"}, {"eventType": None}, {"id": "x"}):
            with self.subTest(inhoud=inhoud):
                self.assertEqual(handle_notification(self.payment, inhoud), OUTCOME_IGNORED)
        self.assertEqual(self.stand()[0], "pending")
        self.assertEqual(self.ccv.requests, [])

    def test_vorige_versie_kan_nog_een_betaling_aanmaken(self) -> None:
        nu = timezone.now()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO payments_payment (order_id, status, amount, purpose, method, "
                "metadata, provider_creation_status, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [self.order.pk, "failed", "1.00", "order", "ideal", "{}", "", nu, nu],
            )

        oud = Payment.objects.get(order=self.order, method="ideal")
        self.assertEqual((oud.pos_terminal_message, oud.pos_terminal_message_number), ("", 0))


class BetalingVindenTests(_PinBijCcv):
    def test_betaling_wordt_gevonden_op_ccv_plus_referentie(self) -> None:
        self.assertEqual(find_notification_payment(self.payment.pos_reference), self.payment)

    def test_zelfde_referentie_bij_een_andere_aanbieder_wordt_niet_gevonden(self) -> None:
        referentie = self.payment.pos_reference
        Payment.objects.filter(pk=self.payment.pk).update(pos_provider="andere")

        self.assertIsNone(find_notification_payment(referentie))

    def test_betaling_die_geen_pin_is_wordt_niet_gevonden(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(method="ideal")

        self.assertIsNone(find_notification_payment(self.payment.pos_reference))

    def test_onbekende_lege_of_vreemde_referentie_geeft_niets(self) -> None:
        for referentie in ("BESTAAT-NIET.1", "", None, 12, ["x"], "x" * 101):
            with self.subTest(referentie=referentie):
                self.assertIsNone(find_notification_payment(referentie))

    def test_notificatie_raakt_alleen_de_betaling_van_de_eigen_bakkerij(self) -> None:
        gevonden = find_notification_payment(self.payment.pos_reference)
        assert gevonden is not None

        handle_notification(gevonden, self.status())

        self.assertEqual(gevonden.order.tenant, self.tenant)  # type: ignore[union-attr]
        self.assertFalse(Payment.objects.filter(order__tenant=self.other_tenant).exists())
