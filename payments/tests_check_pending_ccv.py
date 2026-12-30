"""De opruimtaak haalt de uitkomst van een hangende CCV-pin op (CCV_5a).

Dossiercases Q1B, T1A en H2A: na een onderbreking (verbinding weg, kassa dicht) wordt de
uitkomst achterhaald zonder dat de kassa openstaat. De pin loopt bij de nagebootste CCV.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.utils import timezone

from payments.ccv_cleanup import refresh_pending_ccv_payments
from payments.ccv_client import CcvClient
from payments.ccv_wire import CcvResponse, CcvTransportError
from payments.models import Payment, PinAttemptEvent, TenantPaymentSettings
from payments.tests_ccv_notification_handling import _SLEUTEL, _TRANSPORT, _PinBijCcv

_MOLLIE = "payments.services.MollieClient"


class _Opruimen(_PinBijCcv):
    def ronde(self, **afwijkend: Any) -> Any:
        velden: dict[str, Any] = {"older_than": timezone.now() + timedelta(minutes=1), "limit": 50}
        velden.update(afwijkend)
        return refresh_pending_ccv_payments(**velden)

    def nog_een_pin(self, bedrag: str) -> Payment:
        """Een tweede hangende pin op een eigen bestelling, bij dezelfde nagebootste CCV."""
        transactie = CcvClient(_SLEUTEL).start_terminal_payment(
            amount=Decimal(bedrag), idempotency_reference=str(uuid4()), terminal_id="T-0001"
        )
        order = type(self.order).objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal(bedrag),
            fulfilment_type="counter",
            payment_method="ccv",
        )
        return Payment.objects.create(
            order=order,
            amount=Decimal(bedrag),
            status="pending",
            method="pointofsale",
            pos_provider="ccv",
            pos_reference=transactie.reference,
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )


class OpruimtaakCcvTests(_Opruimen):
    def test_gelukte_pin_die_lokaal_bleef_hangen_wordt_betaald_en_afgerond(self) -> None:
        """Q1B, T1A, H2A: niemand vroeg de status op; de taak doet het."""
        result = self.ronde()

        self.assertEqual((result.checked, result.landed, result.errors), (1, 1, 0))
        self.assertEqual(self.stand(), ("paid", "completed"))
        self.assertEqual(self.overgangen()[-1], ("on_terminal", "paid", "cleanup", "paid"))

    def test_te_jonge_pin_wordt_niet_aangeraakt(self) -> None:
        result = self.ronde(older_than=timezone.now() - timedelta(minutes=15))

        self.assertEqual(result.checked, 0)
        self.assertEqual(self.stand()[0], "pending")
        self.assertEqual(self.ccv.requests, [])

    def test_ccv_onbereikbaar_laat_de_pin_leven_en_de_ronde_loopt_door(self) -> None:
        andere = self.nog_een_pin("20.00")
        echt = self.ccv

        def eerste_faalt(method: str, url: str, **kwargs: Any) -> CcvResponse:
            if url.endswith(self.payment.pos_reference):
                raise CcvTransportError("ReadTimeout")
            return echt(method, url, **kwargs)

        with patch(_TRANSPORT, eerste_faalt), self.assertLogs("payments", "WARNING"):
            result = self.ronde()

        self.assertEqual((result.checked, result.landed, result.errors), (2, 1, 1))
        self.assertEqual(self.stand()[0], "pending")
        andere.refresh_from_db()
        self.assertEqual(andere.status, "paid")

    def test_bakkerij_zonder_sleutel_en_demo_bakkerij_worden_overgeslagen(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")
        with self.assertNoLogs("payments", "ERROR"):
            self.assertEqual(self.ronde().checked, 0)

        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_SLEUTEL)
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self.assertEqual(self.ronde().checked, 0)

        self.assertEqual(self.stand()[0], "pending")
        self.assertEqual(self.ccv.requests, [])

    def test_pin_van_mollie_online_betaling_en_pin_zonder_kenmerk_blijven_buiten_deze_tak(
        self,
    ) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(pos_provider="", pos_reference="")
        zonder = self.nog_een_pin("20.00")
        Payment.objects.filter(pk=zonder.pk).update(pos_reference="")
        online = self.nog_een_pin("20.00")
        Payment.objects.filter(pk=online.pk).update(method="ideal")
        self.ccv.requests.clear()

        self.assertEqual(self.ronde().checked, 0)
        self.assertEqual(self.ccv.requests, [])

    def test_maximum_per_ronde_en_niet_bevestigd_komt_achteraan(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(pos_needs_human_at=timezone.now())
        vers = self.nog_een_pin("20.00")

        result = self.ronde(limit=1)

        self.assertEqual(result.checked, 1)
        vers.refresh_from_db()
        self.assertEqual(vers.status, "paid")
        self.assertEqual(self.stand()[0], "pending")

    def test_sleutel_van_de_eigen_bakkerij_wordt_gebruikt(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.other_tenant).update(
            ccv_api_key="t_sleutel-van-de-andere-bakkerij"
        )

        result = self.ronde()

        # De nagebootste CCV kent alleen de sleutel van deze bakkerij: een andere geeft 401.
        self.assertEqual((result.landed, result.errors), (1, 0))


class OpruimtaakMisluktTests(_Opruimen):
    bedrag = "5.00"

    def test_mislukt_bij_ccv_wordt_lokaal_mislukt(self) -> None:
        self.ronde()

        self.assertEqual(self.stand()[0], "failed")
        self.assertEqual(self.overgangen()[-1][1:3], ("failed", "cleanup"))


class OpruimtaakPendingTests(_Opruimen):
    bedrag = "9.00"

    def test_nog_pending_bij_ccv_blijft_pending_zonder_logboekregel(self) -> None:
        regels = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count()

        result = self.ronde()

        self.assertEqual((result.checked, result.landed), (1, 0))
        self.assertEqual(self.stand()[0], "pending")
        self.assertEqual(PinAttemptEvent.objects.filter(payment_id=self.payment.pk).count(), regels)


class OpruimtaakOnbekendTests(_Opruimen):
    bedrag = "8.00"

    def test_onbekende_uitkomst_wordt_niet_bevestigd_en_niet_dood(self) -> None:
        self.ronde()

        self.assertEqual(self.stand()[0], "pending")
        self.payment.refresh_from_db()
        self.assertIsNotNone(self.payment.pos_needs_human_at)


class CommandoTests(_Opruimen):
    def draai(self) -> str:
        uit = StringIO()
        with patch(_MOLLIE) as mollie:
            call_command("check_pending_payments", "--minutes", "0", stdout=uit)
            mollie.assert_not_called()
        return uit.getvalue()

    def test_commando_draait_de_ccv_tak_ook_zonder_hangende_mollie_betalingen(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=5)
        )

        uitvoer = self.draai()

        self.assertIn("CCV: 1 checked, 1 updated", uitvoer)
        self.assertEqual(self.stand(), ("paid", "completed"))

    def test_fout_in_de_ccv_tak_houdt_de_rest_van_het_commando_niet_tegen(self) -> None:
        with (
            patch("payments.ccv_cleanup.refresh_pending_ccv_payments", side_effect=RuntimeError),
            self.assertLogs("payments", "ERROR"),
        ):
            uitvoer = self.draai()

        self.assertIn("CCV: ronde mislukt", uitvoer)
        self.assertIn("No pending payments to check", uitvoer)
