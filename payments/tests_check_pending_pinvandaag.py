"""De opruimtaak haalt de uitkomst van een hangende Pin Vandaag-pin op (PV_6b).

Pin Vandaag stuurt zijn callback één keer; gaat die verloren, dan is dit het vangnet. De
pins starten via ``create_pos_payment`` tegen de nagebootste Pin Vandaag. Alles verzonnen.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from core.models import TenantStaff
from payments.models import MollieTerminal, Payment, PinAttemptEvent, TenantPaymentSettings
from payments.pinvandaag_cleanup import refresh_pending_pinvandaag_payments
from payments.pinvandaag_fake import START_TIMEOUT_AANGEKOMEN, START_TIMEOUT_NIET_AANGEKOMEN
from payments.services_pin_unconfirmed import (
    confirm_unconfirmed_pin,
    unconfirmed_pin_payments,
    write_off_unconfirmed_pin,
)
from payments.services_terminal import PosPaymentError
from payments.tests_pinvandaag_recovery import PinVandaagHerstelBasis


@override_settings(PINVANDAAG_LIVE_ALLOWED=True)
class PinVandaagOpruimTests(PinVandaagHerstelBasis):
    def ronde(self, **afwijkend: Any) -> Any:
        velden: dict[str, Any] = {"older_than": timezone.now() + timedelta(minutes=1), "limit": 50}
        velden.update(afwijkend)
        return refresh_pending_pinvandaag_payments(**velden)

    def gestart(self) -> Payment:
        payment = self._call(uuid4())
        self.assertEqual(payment.pos_provider, "pinvandaag")
        return payment

    def test_verloren_callback_wordt_opgehaald_en_landt(self) -> None:
        self.fake.drop_callbacks = True
        payment = self.gestart()
        self.fake.finish(payment.pos_reference, "success")

        result = self.ronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual((result.checked, result.landed), (1, 1))

    def test_lopende_pin_blijft_leven(self) -> None:
        payment = self.gestart()

        self.ronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertIsNone(payment.pos_needs_human_at)

    def test_na_een_kwartier_nog_lopend_is_niet_bevestigd_nooit_dood(self) -> None:
        payment = self.gestart()
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=16)
        )

        self.ronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertIsNotNone(payment.pos_needs_human_at)

    def test_onzeker_gestarte_pin_die_toch_op_de_terminal_staat_wordt_geadopteerd(self) -> None:
        self.fake.next_start = START_TIMEOUT_AANGEKOMEN
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())
        intent = Payment.objects.get(provider_creation_status="ambiguous")
        self.fake.finish(self.fake.transactions[0].transaction_id, "success")

        result = self.ronde()

        intent.refresh_from_db()
        self.assertEqual(intent.pos_provider, "pinvandaag")
        self.assertEqual(intent.status, "paid")
        self.assertEqual(result.adopted, 1)

    def test_onzeker_gestarte_pin_die_er_niet_staat_verandert_niet(self) -> None:
        self.fake.next_start = START_TIMEOUT_NIET_AANGEKOMEN
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())
        intent = Payment.objects.get(provider_creation_status="ambiguous")

        result = self.ronde()

        intent.refresh_from_db()
        self.assertEqual(intent.provider_creation_status, "ambiguous")
        self.assertEqual(intent.status, "pending")
        self.assertEqual(result.adopted, 0)

    def niet_gevonden_onzeker(self, minuten: int) -> Payment:
        self.fake.next_start = START_TIMEOUT_NIET_AANGEKOMEN
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())
        intent = Payment.objects.get(provider_creation_status="ambiguous")
        Payment.objects.filter(pk=intent.pk).update(
            created_at=timezone.now() - timedelta(minutes=minuten)
        )
        return intent

    def test_onzekere_pin_niet_op_de_terminal_na_een_kwartier_is_niet_bevestigd(self) -> None:
        intent = self.niet_gevonden_onzeker(16)

        self.ronde()

        intent.refresh_from_db()
        self.assertEqual(intent.status, "pending")
        self.assertIsNotNone(intent.pos_needs_human_at)
        self.assertIsNotNone(intent.pos_set_aside_at)
        self.assertIn(intent, list(unconfirmed_pin_payments(self.tenant)))
        self.assertFalse(
            PinAttemptEvent.objects.filter(payment_id=intent.pk, unexpected=True).exists()
        )

    def test_onzekere_pin_jonger_dan_een_kwartier_blijft_zoals_hij_is(self) -> None:
        intent = self.niet_gevonden_onzeker(10)

        self.ronde()

        intent.refresh_from_db()
        self.assertIsNone(intent.pos_needs_human_at)

    def test_tweede_ronde_verandert_een_niet_bevestigde_niet_opnieuw(self) -> None:
        intent = self.niet_gevonden_onzeker(16)
        self.ronde()
        eerste = Payment.objects.get(pk=intent.pk).pos_needs_human_at

        result = self.ronde()

        self.assertEqual(Payment.objects.get(pk=intent.pk).pos_needs_human_at, eerste)
        self.assertEqual(result.landed, 0)

    def test_eigenaar_handelt_de_niet_bevestigde_onzekere_pin_af(self) -> None:
        intent = self.niet_gevonden_onzeker(16)
        self.ronde()
        eigenaar = User.objects.create_user("pv-eigenaar")
        TenantStaff.objects.create(user=eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

        write_off_unconfirmed_pin(intent, actor=eigenaar)

        intent.refresh_from_db()
        self.assertEqual(intent.status, "failed")

    def test_eigenaar_bevestigt_dat_het_geld_binnen_is(self) -> None:
        intent = self.niet_gevonden_onzeker(16)
        self.ronde()
        eigenaar = User.objects.create_user("pv-eigenaar")
        TenantStaff.objects.create(user=eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

        confirm_unconfirmed_pin(intent, actor=eigenaar)

        intent.refresh_from_db()
        self.assertEqual(intent.status, "paid")

    def test_niet_bevestigde_onzekere_pin_die_later_toch_op_de_terminal_staat_landt(
        self,
    ) -> None:
        self.fake.next_start = START_TIMEOUT_AANGEKOMEN
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())
        intent = Payment.objects.get(provider_creation_status="ambiguous")
        Payment.objects.filter(pk=intent.pk).update(
            created_at=timezone.now() - timedelta(minutes=16)
        )
        self.fake.last_visible_after = timedelta(hours=1)  # eerst nog niet zichtbaar
        self.ronde()
        intent.refresh_from_db()
        self.assertIsNotNone(intent.pos_needs_human_at)
        self.fake.last_visible_after = timedelta(0)
        self.fake.finish(self.fake.transactions[0].transaction_id, "success")

        self.ronde()

        intent.refresh_from_db()
        self.assertEqual(intent.status, "paid")

    def test_bakkerij_zonder_sleutel_wordt_overgeslagen(self) -> None:
        payment = self.gestart()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(pinvandaag_api_key="")
        aanroepen = len(self.fake.calls)

        result = self.ronde()

        self.assertEqual(result.checked, 0)
        self.assertEqual(len(self.fake.calls), aanroepen)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")

    def test_slot_dicht_slaat_over_zonder_fout(self) -> None:
        self.gestart()
        with override_settings(PINVANDAAG_LIVE_ALLOWED=False):
            result = self.ronde()
        self.assertEqual((result.skipped, result.errors), (1, 0))

    def test_leesfout_verandert_niets_en_de_ronde_loopt_door(self) -> None:
        eerste = self.gestart()
        self.fake.finish(eerste.pos_reference, "success")
        # Tweede pin op een tweede terminal: de eerste houdt de eigen terminal vast.
        self.fake.terminals.add("term_twee")
        self.device.selected_terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_twee",
            provider="pinvandaag",
        )
        self.device.save(update_fields=["selected_terminal"])
        tweede_order = self._order(self.tenant, self.customer, self.location, "POS-IDEM-3")
        tweede = self._call(uuid4(), order=tweede_order)
        self.fake.finish(tweede.pos_reference, "success")
        echte = self.fake.__call__

        def soms_kapot(method: str, url: str, **kw: Any) -> Any:
            body = kw.get("json_body") or {}
            if url.endswith("/status") and body.get("transaction_id") == eerste.pos_reference:
                from payments.pinvandaag_wire import PvTransportError

                raise PvTransportError("ReadTimeout")
            return echte(method, url, **kw)

        with patch("payments.pinvandaag_client.requests_transport", soms_kapot):
            result = self.ronde()

        eerste.refresh_from_db()
        tweede.refresh_from_db()
        self.assertEqual(eerste.status, "pending")
        self.assertEqual(tweede.status, "paid")
        self.assertEqual(result.errors, 1)

    def test_commando_draait_de_pin_vandaag_tak(self) -> None:
        self.fake.drop_callbacks = True
        payment = self.gestart()
        self.fake.finish(payment.pos_reference, "success")
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=10)
        )
        uit = StringIO()

        with patch("payments.services.MollieClient"):
            call_command("check_pending_payments", "--minutes", "1", stdout=uit)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertIn("Pin Vandaag", uit.getvalue())
