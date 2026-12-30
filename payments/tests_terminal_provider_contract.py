"""Het contract dat elke pinterminal-stekker moet halen (ADR-0020).

``TerminalProviderContract`` is een mixin met de eisen; een aanbieder levert alleen de
haken die zijn eigen achterkant nabootsen. Mollie draait hem hieronder. Een volgende
aanbieder (CCV, Adyen) maakt een eigen klasse met dezelfde mixin: slaagt die, dan past de
stekker op alles wat boven de naad staat.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from mollie.api.error import BadRequestError, RequestError, UnprocessableEntityError

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.pin_attempt import Verdict
from payments.terminal_provider_mollie import MollieTerminalProvider
from payments.terminal_providers import (
    Submission,
    TerminalSubmitError,
    provider_for_payment,
    provider_for_terminal,
)


class TerminalProviderContract:
    """De eisen aan een stekker. Combineer met ``MadeFlowTestCase`` en vul de haken in."""

    # --- haken die de aanbieder invult -------------------------------------------------
    provider_key: str
    # Statuswoorden van de aanbieder met de uitspraak die erbij hoort.
    statussen: dict[str, Verdict]

    def maak_stekker(self) -> Any:
        raise NotImplementedError

    def geef_sleutel(self, tenant: Any) -> None:
        raise NotImplementedError

    def haal_sleutel_weg(self, tenant: Any) -> None:
        raise NotImplementedError

    def zet_kenmerk(self, payment: Payment, kenmerk: str) -> None:
        raise NotImplementedError

    def achterkant_antwoordt_status(self, status: str, *, annuleerbaar: bool = False) -> None:
        raise NotImplementedError

    def achterkant_neemt_opdracht_aan(self, kenmerk: str) -> None:
        raise NotImplementedError

    def achterkant_weigert_opdracht(self, *, definitief: bool) -> None:
        raise NotImplementedError

    def achterkant_weigert_intrekken(self) -> None:
        raise NotImplementedError

    def aantal_aanroepen(self) -> int:
        raise NotImplementedError

    # --- gedeelde opzet ----------------------------------------------------------------
    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        self.geef_sleutel(self.tenant)  # type: ignore[attr-defined]
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")  # type: ignore[attr-defined]
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            location=self.location,
            mollie_terminal_id="term_contract",
            provider=self.provider_key,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            customer=self.customer,  # type: ignore[attr-defined]
            pickup_location=self.location,
            pickup_date="2026-09-10",
            order_number="CONTRACT-1",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="pending",
            method="pointofsale",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,  # type: ignore[attr-defined]
            idempotency_key="contract-key",
        )
        self.zet_kenmerk(self.payment, "kenmerk_1")
        self.stekker = self.maak_stekker()

    def _submit(self) -> Submission:
        sessie = self.stekker.open_session(self.tenant)  # type: ignore[attr-defined]
        return self.stekker.submit(  # type: ignore[no-any-return]
            sessie,
            order=self.order,
            terminal=self.terminal,
            payment=self.payment,
            charge=Decimal("12.50"),
            webhook_url="https://kassa.contract.test/api/payments/webhook/",
            key="contract-key",
        )

    # --- het contract ------------------------------------------------------------------
    def test_stekker_is_geregistreerd_onder_zijn_sleutel(self) -> None:
        self.assertEqual(self.stekker.key, self.provider_key)  # type: ignore[attr-defined]
        self.assertIs(type(provider_for_terminal(self.terminal)), type(self.stekker))  # type: ignore[attr-defined]

    def test_kenmerk_staat_in_een_bestaande_kolom_en_wijst_naar_de_stekker(self) -> None:
        self.assertTrue(hasattr(Payment, self.stekker.reference_field))  # type: ignore[attr-defined]
        self.assertEqual(getattr(self.payment, self.stekker.reference_field), "kenmerk_1")  # type: ignore[attr-defined]
        self.assertIs(type(provider_for_payment(self.payment)), type(self.stekker))  # type: ignore[attr-defined]

    def test_idempotentievenster_is_een_positieve_duur(self) -> None:
        self.assertIsInstance(self.stekker.idempotency_window, timedelta)  # type: ignore[attr-defined]
        self.assertGreater(self.stekker.idempotency_window, timedelta(0))  # type: ignore[attr-defined]

    def test_betaalwijze_van_de_stekker_bestaat_op_de_bestelling(self) -> None:
        """Zonder betaalwijze weet de boekhouding niet waar het geld van deze pin landt."""
        keuzes = {waarde for waarde, _label in Order.PAYMENT_METHOD_CHOICES}

        self.assertIn(self.stekker.order_payment_method, keuzes)  # type: ignore[attr-defined]

    def test_stekker_zegt_of_een_wees_lokaal_dicht_mag(self) -> None:
        """Regel 5: zonder dit antwoord weet de opruiming niet of de klant nog kan betalen."""
        self.assertIsInstance(self.stekker.orphan_may_close_locally, bool)  # type: ignore[attr-defined]

    def test_zonder_eigen_sleutel_geen_sessie_en_geen_aanroep(self) -> None:
        """Fail-closed: nooit terugvallen op een sleutel van het platform."""
        self.haal_sleutel_weg(self.tenant)  # type: ignore[attr-defined]

        with self.assertRaises(ImproperlyConfigured):  # type: ignore[attr-defined]
            self.stekker.open_session(self.tenant)  # type: ignore[attr-defined]
        with self.assertRaises(ImproperlyConfigured):  # type: ignore[attr-defined]
            self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]

        self.assertEqual(self.aantal_aanroepen(), 0)  # type: ignore[attr-defined]

    def test_elke_bekende_status_geeft_de_afgesproken_uitspraak(self) -> None:
        for status, uitspraak in self.statussen.items():
            with self.subTest(status=status):  # type: ignore[attr-defined]
                self.achterkant_antwoordt_status(status)

                reading = self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]

                self.assertEqual(reading.verdict, uitspraak)  # type: ignore[attr-defined]

    def test_onbekende_status_telt_als_levend(self) -> None:
        """Regel 2: een poging sterft alleen op positief bewijs."""
        for status in ("", "iets_wat_nog_niet_bestaat"):
            with self.subTest(status=status):  # type: ignore[attr-defined]
                self.achterkant_antwoordt_status(status)

                reading = self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]

                self.assertEqual(reading.verdict, Verdict.OPEN)  # type: ignore[attr-defined]

    def test_lezen_muteert_de_betaling_niet(self) -> None:
        voor = Payment.objects.filter(pk=self.payment.pk).values().get()
        for status in self.statussen:
            self.achterkant_antwoordt_status(status)
            self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]

        self.assertEqual(Payment.objects.filter(pk=self.payment.pk).values().get(), voor)  # type: ignore[attr-defined]

    def test_intrekken_is_alleen_waar_bij_bewezen_intrekking(self) -> None:
        """Regel 5: nooit lokaal intrekken wat bij de aanbieder nog leeft."""
        self.achterkant_antwoordt_status(self._open_status(), annuleerbaar=True)
        reading = self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]
        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), True)  # type: ignore[attr-defined]

        self.achterkant_antwoordt_status(self._open_status(), annuleerbaar=True)
        self.achterkant_weigert_intrekken()
        reading = self.stekker.read(self.tenant, self.payment)  # type: ignore[attr-defined]
        self.assertIs(self.stekker.cancel(self.tenant, self.payment, reading), False)  # type: ignore[attr-defined]

    def test_aangenomen_opdracht_geeft_een_kenmerk(self) -> None:
        self.achterkant_neemt_opdracht_aan("kenmerk_nieuw")

        submission = self._submit()

        self.assertEqual(submission.provider_id, "kenmerk_nieuw")  # type: ignore[attr-defined]
        self.assertIsInstance(submission.verdict, Verdict)  # type: ignore[attr-defined]

    def test_geweigerde_opdracht_zegt_of_dat_definitief_is(self) -> None:
        """Regel 3: definitief of onzeker beslist de stekker, en altijd met dezelfde fout."""
        for definitief in (True, False):
            with self.subTest(definitief=definitief):  # type: ignore[attr-defined]
                self.achterkant_weigert_opdracht(definitief=definitief)

                with self.assertRaises(TerminalSubmitError) as ctx:  # type: ignore[attr-defined]
                    self._submit()

                self.assertIs(ctx.exception.definitive, definitief)  # type: ignore[attr-defined]
                self.assertIsNotNone(ctx.exception.__cause__)  # type: ignore[attr-defined]

    def test_verversen_van_een_lopende_pin_laat_hem_leven(self) -> None:
        self.achterkant_antwoordt_status(self._open_status())

        self.stekker.refresh(self.tenant, self.payment)  # type: ignore[attr-defined]

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")  # type: ignore[attr-defined]

    def test_verversen_laat_een_dode_uitspraak_landen(self) -> None:
        dood = next(s for s, v in self.statussen.items() if v is Verdict.FAILED)
        self.achterkant_antwoordt_status(dood)

        self.stekker.refresh(self.tenant, self.payment)  # type: ignore[attr-defined]

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")  # type: ignore[attr-defined]

    def _open_status(self) -> str:
        return next(s for s, v in self.statussen.items() if v is Verdict.OPEN)


class MollieTerminalProviderContractTests(TerminalProviderContract, MadeFlowTestCase):
    """Mollie haalt het contract."""

    provider_key = "mollie"
    statussen = {
        "open": Verdict.OPEN,
        "pending": Verdict.OPEN,
        "authorized": Verdict.AUTHORIZED,
        "paid": Verdict.PAID,
        "failed": Verdict.FAILED,
        "canceled": Verdict.CANCELLED,
        "expired": Verdict.EXPIRED,
    }

    def setUp(self) -> None:
        self.mollie = MagicMock()
        patcher = patch("payments.services.MollieClient", return_value=self.mollie)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def maak_stekker(self) -> MollieTerminalProvider:
        return MollieTerminalProvider()

    def geef_sleutel(self, tenant: Any) -> None:
        tenant.mollie_api_key = "test_mock_key"
        tenant.save(update_fields=["mollie_api_key"])

    def haal_sleutel_weg(self, tenant: Any) -> None:
        tenant.mollie_api_key = ""
        tenant.save(update_fields=["mollie_api_key"])

    def zet_kenmerk(self, payment: Payment, kenmerk: str) -> None:
        payment.mollie_payment_id = kenmerk
        payment.save(update_fields=["mollie_payment_id"])

    def achterkant_antwoordt_status(self, status: str, *, annuleerbaar: bool = False) -> None:
        self.mollie.payments.delete.side_effect = None
        self.mollie.payments.get.return_value = SimpleNamespace(
            id="kenmerk_1",
            status=status,
            is_cancelable=annuleerbaar,
            method="pointofsale",
            paid_at=None,
            expires_at=None,
        )

    def achterkant_neemt_opdracht_aan(self, kenmerk: str) -> None:
        self.mollie.payments.create.side_effect = None
        self.mollie.payments.create.return_value = SimpleNamespace(
            id=kenmerk, status="open", expires_at=None
        )

    def achterkant_weigert_opdracht(self, *, definitief: bool) -> None:
        self.mollie.payments.create.side_effect = (
            BadRequestError({"detail": "terminal unavailable", "status": 400})  # type: ignore[no-untyped-call]
            if definitief
            else RequestError("response kwijt")
        )

    def achterkant_weigert_intrekken(self) -> None:
        self.mollie.payments.delete.side_effect = UnprocessableEntityError(  # type: ignore[no-untyped-call]
            {"status": 422, "detail": "The payment cannot be cancelled"}
        )

    def aantal_aanroepen(self) -> int:
        return len(self.mollie.payments.mock_calls)
