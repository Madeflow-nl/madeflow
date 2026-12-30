"""Terugbetaald markeren, opnieuw proberen en de wachtrij van credit-refunds."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from orders.services.credit_refund_service import (
    CreditRefundActionError,
    book_credit_note,
    mark_credit_refunded,
    retry_credit_refund,
    start_next_waiting_credit_refund,
)
from orders.services.credit_refund_text import credit_refund_detail
from payments.models import Payment, Refund
from payments.refund_service import RefundService


def _mollie_client(*, refund_status: str = "pending", error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    mollie_payment = MagicMock()
    mollie_payment.refunds.list.return_value = []
    if error is not None:
        mollie_payment.refunds.create.side_effect = error
    else:
        mollie_refund = MagicMock(spec=["id", "status"])
        mollie_refund.id = "re_actions"
        mollie_refund.status = refund_status
        mollie_payment.refunds.create.return_value = mollie_refund
    client.payments.get.return_value = mollie_payment
    return client


class CreditRefundActionsBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_actions_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        self.original = self._invoice("KRS-2026-0112", is_paid=True)
        self.payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_actions",
            paid_at=timezone.now(),
        )
        self.credit = self._credit("CN-2026-0003", "-4.50")

    def _invoice(self, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": self.tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _credit(self, number: str, total: str) -> Invoice:
        return self._invoice(
            number,
            is_credit_note=True,
            credit_for=self.original,
            total_incl_vat=Decimal(total),
        )

    def _refund(
        self, credit: Invoice | None, status: str, amount: str = "4.50", **kw: Any
    ) -> Refund:
        return Refund.objects.create(
            payment=self.payment, amount=Decimal(amount), credit_note=credit, status=status, **kw
        )

    def _logs(self, action: str) -> int:
        return ActivityLog.objects.filter(
            tenant=self.tenant, target_id=self.credit.pk, action=action
        ).count()


class CreditRefundActionsTest(CreditRefundActionsBase):
    # --- Terugbetaald ---------------------------------------------------

    def test_terugbetaald_zet_refunded_at_en_logt_eenmalig(self) -> None:
        self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))
        self.assertIsNotNone(self.credit.refunded_at)
        self.assertEqual(self.credit.status, "refunded")
        self.assertFalse(mark_credit_refunded(self.credit, actor=self.user))
        self.assertEqual(self._logs("credit_refund_marked_refunded"), 1)

    def test_zelf_overgemaakt_na_mislukte_refund(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED, mollie_refund_id="re_mislukt")
        self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))
        self.assertEqual(self.credit.status, "refunded")

    def test_terugbetaald_geweigerd_als_mollie_nog_loopt(self) -> None:
        self._refund(self.credit, Refund.STATUS_PENDING)
        with self.assertRaises(CreditRefundActionError):
            mark_credit_refunded(self.credit, actor=self.user)
        self.credit.refresh_from_db()
        self.assertIsNone(self.credit.refunded_at)

    def test_terugbetaald_op_gewone_factuur_geweigerd(self) -> None:
        with self.assertRaises(CreditRefundActionError):
            mark_credit_refunded(self.original, actor=self.user)

    # --- Opnieuw proberen -----------------------------------------------

    def test_opnieuw_alleen_na_mislukken(self) -> None:
        with self.assertRaises(CreditRefundActionError):
            retry_credit_refund(self.credit, actor=self.user)  # refund_open
        self._refund(self.credit, Refund.STATUS_PENDING)
        with self.assertRaises(CreditRefundActionError):
            retry_credit_refund(self.credit, actor=self.user)  # refund_running

    def test_opnieuw_start_nieuwe_refund_en_logt(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED)
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            route = retry_credit_refund(self.credit, actor=self.user)
        self.assertTrue(route.is_mollie)
        self.assertEqual(self.credit.status, "refund_running")
        self.assertEqual(Refund.objects.filter(credit_note=self.credit).count(), 2)
        self.assertEqual(self._logs("credit_refund_retried"), 1)

    def test_opnieuw_mislukt_weer_blijft_zichtbaar(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED)
        client = _mollie_client(error=MollieError("Insufficient balance"))
        with patch("payments.refund_service.MollieClient", return_value=client):
            retry_credit_refund(self.credit, actor=self.user)
        self.assertEqual(self.credit.status, "refund_failed")

    # --- Wachtrij -------------------------------------------------------

    def test_wachtende_refund_start_als_de_vorige_klaar_is(self) -> None:
        first_credit = self._credit("CN-2026-0002", "-10.00")
        first = self._refund(first_credit, Refund.STATUS_PENDING, "10.00", mollie_refund_id="re_1")
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            service = RefundService(tenant=self.tenant)
            first.status = Refund.STATUS_REFUNDED
            first.save(update_fields=["status"])
            with self.captureOnCommitCallbacks(execute=True):
                service._apply_status_change(first, Refund.STATUS_PENDING, Refund.STATUS_REFUNDED)
        waiting.refresh_from_db()
        self.assertEqual(waiting.mollie_refund_id, "re_actions")
        self.assertEqual(waiting.status, Refund.STATUS_PENDING)
        self.assertFalse(waiting.metadata["waiting_for_active_refund"])
        create_args = client.payments.get.return_value.refunds.create.call_args[0][0]
        self.assertEqual(create_args["amount"]["value"], "4.50")

    def test_wachtende_refund_wacht_zolang_er_iets_loopt(self) -> None:
        other = self._credit("CN-2026-0002", "-10.00")
        self._refund(other, Refund.STATUS_PROCESSING, "10.00")
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_QUEUED)
        client.payments.get.assert_not_called()

    def test_wachtende_refund_te_groot_voor_restant_mislukt(self) -> None:
        other = self._credit("CN-2026-0002", "-20.00")
        self._refund(other, Refund.STATUS_REFUNDED, "20.00")
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_FAILED)
        self.assertEqual(self.credit.status, "refund_failed")
        client.payments.get.assert_not_called()

    def test_wachtende_refund_zonder_sleutel_nooit_stil_wachten(self) -> None:
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_FAILED)

    def test_wachtrij_van_andere_tenant_niet_gestart(self) -> None:
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        self.other_tenant.mollie_api_key = "other_key"
        self.other_tenant.save(update_fields=["mollie_api_key"])
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            self.assertIsNone(
                start_next_waiting_credit_refund(self.payment, tenant=self.other_tenant)
            )
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_QUEUED)
        client.payments.get.assert_not_called()


class CreditRefundDetailTest(CreditRefundActionsBase):
    """Detailregel per status."""

    def test_regel_per_status(self) -> None:
        detail = credit_refund_detail(self.credit)
        self.assertEqual(detail["actions"], ["terugbetaald"])
        self.assertIn("Maak € 4,50 over naar", detail["line"])

        refund = self._refund(self.credit, Refund.STATUS_PENDING)
        self.assertEqual(credit_refund_detail(self.credit)["actions"], ["verversen"])

        refund.metadata = {"waiting_for_active_refund": True}
        refund.save(update_fields=["metadata"])
        self.assertIn("Wacht op een eerdere", credit_refund_detail(self.credit)["line"])

        refund.status = Refund.STATUS_FAILED
        refund.mollie_refund_id = "re_mislukt"
        refund.metadata = {"mollie_error": "Insufficient balance"}
        refund.save(update_fields=["status", "mollie_refund_id", "metadata"])
        detail = credit_refund_detail(self.credit)
        self.assertEqual(detail["actions"], ["opnieuw", "zelf_overgemaakt"])
        self.assertIn("Insufficient balance", detail["line"])

        mark_credit_refunded(self.credit, actor=self.user)
        detail = credit_refund_detail(self.credit)
        self.assertEqual(detail["actions"], [])
        self.assertIn("(zelf overgemaakt)", detail["line"])


class CreditRefundDoubleTest(CreditRefundActionsBase):
    """Koude blik: nooit twee refunds voor dezelfde creditfactuur."""

    def test_tweede_poging_bij_lopende_refund_zet_niets_in_de_wachtrij(self) -> None:
        from orders.services.credit_refund_service import _submit_mollie_refund

        self._refund(self.credit, Refund.STATUS_PENDING, mollie_refund_id="re_eerste")
        with patch("payments.refund_service.MollieClient", return_value=_mollie_client()):
            _submit_mollie_refund(self.credit, self.payment, Decimal("4.50"))
        self.assertEqual(Refund.objects.filter(credit_note=self.credit).count(), 1)

    def test_wachtende_refund_van_al_terugbetaalde_credit_wordt_geannuleerd(self) -> None:
        other = self._credit("CN-2026-0002", "-10.00")
        first = self._refund(other, Refund.STATUS_REFUNDED, "10.00")
        self._refund(self.credit, Refund.STATUS_REFUNDED, mollie_refund_id="re_al_terug")
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            RefundService(tenant=self.tenant).submit_waiting(waiting)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_CANCELED)
        client.payments.get.assert_not_called()
        self.assertEqual(first.status, Refund.STATUS_REFUNDED)

    def test_opnieuw_zonder_sleutel_meldt_de_echte_reden(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED)
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        self.credit.refresh_from_db()
        with self.assertRaises(CreditRefundActionError) as ctx:
            retry_credit_refund(self.credit, actor=self.user)
        self.assertIn("Opnieuw proberen lukte niet", str(ctx.exception))
        self.assertIn("Mollie-koppeling", str(ctx.exception))


def _client_with_existing(refund_id: str, status: str, value: str) -> MagicMock:
    client = MagicMock()
    existing = MagicMock(spec=["id", "status", "amount"])
    existing.id = refund_id
    existing.status = status
    existing.amount = {"currency": "EUR", "value": value}
    client.payments.get.return_value.refunds.list.return_value = [existing]
    return client


class CreditRefundLostResponseTest(CreditRefundActionsBase):
    """Koude blik 1: een verloren Mollie-antwoord mag nooit dubbel geld kosten."""

    def _lost(self, status: str = Refund.STATUS_FAILED) -> Refund:
        return self._refund(self.credit, status, metadata={"mollie_error": "Read timed out"})

    def test_zelf_overgemaakt_geweigerd_als_mollie_hem_toch_heeft(self) -> None:
        refund = self._lost()
        client = _client_with_existing("re_toch", "pending", "4.50")
        with patch("payments.refund_service.MollieClient", return_value=client):
            with self.assertRaises(CreditRefundActionError) as ctx:
                mark_credit_refunded(self.credit, actor=self.user)
        self.assertIn("toch aangemaakt", str(ctx.exception))
        refund.refresh_from_db()
        self.assertEqual(refund.mollie_refund_id, "re_toch")
        self.assertEqual(self.credit.status, "refund_running")
        self.credit.refresh_from_db()
        self.assertIsNone(self.credit.refunded_at)

    def test_zelf_overgemaakt_mag_als_mollie_niets_heeft(self) -> None:
        self._lost()
        client = MagicMock()
        client.payments.get.return_value.refunds.list.return_value = []
        with patch("payments.refund_service.MollieClient", return_value=client):
            self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))

    def test_mollie_onbereikbaar_dan_geweigerd(self) -> None:
        self._lost()
        client = MagicMock()
        client.payments.get.side_effect = RuntimeError("Mollie down")
        with patch("payments.refund_service.MollieClient", return_value=client):
            with self.assertRaises(CreditRefundActionError) as ctx:
                mark_credit_refunded(self.credit, actor=self.user)
        self.assertIn("niet controleren", str(ctx.exception))

    def test_mislukt_met_mollie_id_is_zeker_en_mag_zelf(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED, mollie_refund_id="re_echt_mislukt")
        with patch("payments.refund_service.MollieClient") as client_class:
            self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))
        client_class.assert_not_called()

    def test_vangnet_neemt_verloren_refund_over(self) -> None:
        from orders.services.credit_refund_sync import reverify_open_credit_refunds

        refund = self._lost()
        client = _client_with_existing("re_toch", "refunded", "4.50")
        with patch("payments.refund_service.MollieClient", return_value=client):
            reverify_open_credit_refunds(self.tenant)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.STATUS_REFUNDED)
        self.credit.refresh_from_db()
        self.assertIsNotNone(self.credit.refunded_at)

    def test_hangende_queued_wordt_na_tien_minuten_mislukt(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from orders.services.credit_refund_sync import refresh_credit_refund

        refund = self._lost(Refund.STATUS_QUEUED)
        client = MagicMock()
        client.payments.get.return_value.refunds.list.return_value = []
        with patch("payments.refund_service.MollieClient", return_value=client):
            refresh_credit_refund(self.credit)
            refund.refresh_from_db()
            self.assertEqual(refund.status, Refund.STATUS_QUEUED)  # te vers
            Refund.objects.filter(pk=refund.pk).update(
                updated_at=timezone.now() - timedelta(minutes=11)
            )
            refresh_credit_refund(self.credit)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.STATUS_FAILED)
        self.assertEqual(self.credit.status, "refund_failed")


class CreditRefundSecondReviewTest(CreditRefundActionsBase):
    """Tweede koude blik: wachtrij, dashboard-refunds en geld dat al terug is."""

    def _waiting(self, credit: Invoice) -> Refund:
        return self._refund(
            credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )

    def test_twee_wachtenden_lopen_een_voor_een_door(self) -> None:
        first_credit = self._credit("CN-2026-0002", "-4.50")
        second_credit = self._credit("CN-2026-0004", "-4.50")
        active = self._refund(first_credit, Refund.STATUS_REFUNDED, mollie_refund_id="re_a")
        w1 = self._waiting(self.credit)
        w2 = self._waiting(second_credit)
        client = _mollie_client()
        created = []
        for refund_id in ("re_w1", "re_w2"):
            mollie_refund = MagicMock(spec=["id", "status"])
            mollie_refund.id = refund_id
            mollie_refund.status = "pending"
            created.append(mollie_refund)
        client.payments.get.return_value.refunds.create.side_effect = created
        with patch("payments.refund_service.MollieClient", return_value=client):
            started = start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
            self.assertEqual(started.pk if started else None, w1.pk)
            w1.refresh_from_db()
            self.assertEqual(w1.status, Refund.STATUS_PENDING)
            # w2 wacht nog, nu achter w1.
            self.assertIsNotNone(start_next_waiting_credit_refund(self.payment, tenant=self.tenant))
            w2.refresh_from_db()
            self.assertEqual(w2.status, Refund.STATUS_QUEUED)
            Refund.objects.filter(pk=w1.pk).update(status=Refund.STATUS_REFUNDED)
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        w2.refresh_from_db()
        self.assertEqual(w2.status, Refund.STATUS_PENDING)
        self.assertEqual(active.status, Refund.STATUS_REFUNDED)

    def test_dashboard_refund_met_ander_bedrag_blokkeert_niet(self) -> None:
        client = _client_with_existing("re_dashboard", "refunded", "3.00")
        mollie_refund = MagicMock(spec=["id", "status"])
        mollie_refund.id = "re_nieuw"
        mollie_refund.status = "pending"
        client.payments.get.return_value.refunds.create.return_value = mollie_refund
        with patch("payments.refund_service.MollieClient", return_value=client):
            refund = RefundService(tenant=self.tenant).initiate(
                self.payment, amount=Decimal("4.50"), credit_note=self.credit
            )
        self.assertEqual(refund.mollie_refund_id, "re_nieuw")

    def test_zelf_overgemaakt_kan_naast_dashboard_refund(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED, metadata={"mollie_error": "x"})
        client = _client_with_existing("re_dashboard", "refunded", "3.00")
        with patch("payments.refund_service.MollieClient", return_value=client):
            self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))

    def test_alles_al_terug_dan_zelf_overmaken(self) -> None:
        from orders.services.credit_refund_route import (
            REASON_REMAINDER,
            preview_credit_refund_route,
            resolve_credit_refund_route,
        )

        Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), status=Refund.STATUS_REFUNDED
        )
        for route in (
            preview_credit_refund_route(self.original, Decimal("4.50")),
            resolve_credit_refund_route(self.original, Decimal("4.50")),
        ):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_REMAINDER)

    def test_opnieuw_zonder_ruimte_wacht_niet(self) -> None:
        Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), status=Refund.STATUS_REFUNDED
        )
        self._refund(self.credit, Refund.STATUS_FAILED, mollie_refund_id="re_mislukt")
        with patch("payments.refund_service.MollieClient", return_value=_mollie_client()):
            with self.assertRaises(CreditRefundActionError):
                retry_credit_refund(self.credit, actor=self.user)
        self.assertFalse(
            Refund.objects.filter(credit_note=self.credit, status=Refund.STATUS_QUEUED).exists()
        )


class CreditRefundCheckFirstTest(CreditRefundActionsBase):
    def test_detail_blijft_gewoon_bij_eerder_geld_terug(self) -> None:
        self._refund(None, Refund.STATUS_REFUNDED, "5.00", mollie_refund_id="re_kassa")
        detail = credit_refund_detail(self.credit)
        self.assertTrue(detail["line"].startswith("Maak € 4,50 over naar"))
        self.assertEqual(detail["actions"], ["terugbetaald"])


class CreditRefundFourthReviewTest(CreditRefundActionsBase):
    """Koude blik ronde 4."""

    def test_opnieuw_zonder_ruimte_meldt_reden(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED, mollie_refund_id="re_mislukt")
        self._refund(None, Refund.STATUS_REFUNDED, "22.00", mollie_refund_id="re_annulering")
        with patch("payments.refund_service.MollieClient", return_value=_mollie_client()):
            with self.assertRaises(CreditRefundActionError) as ctx:
                retry_credit_refund(self.credit, actor=self.user)
        self.assertIn("Opnieuw proberen lukte niet", str(ctx.exception))
        self.assertEqual(
            credit_refund_detail(self.credit)["actions"], ["opnieuw", "zelf_overgemaakt"]
        )

    def test_wachtrij_gaat_door_als_de_eerste_mislukt(self) -> None:
        from mollie.api.error import Error as MollieError

        second_credit = self._credit("CN-2026-0004", "-3.00")
        w1 = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        w2 = self._refund(
            second_credit,
            Refund.STATUS_QUEUED,
            "3.00",
            metadata={"waiting_for_active_refund": True},
        )
        client = _mollie_client()
        ok = MagicMock(spec=["id", "status"])
        ok.id = "re_w2"
        ok.status = "pending"
        client.payments.get.return_value.refunds.create.side_effect = [
            MollieError("Insufficient balance"),
            ok,
        ]
        with patch("payments.refund_service.MollieClient", return_value=client):
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        w1.refresh_from_db()
        w2.refresh_from_db()
        self.assertEqual(w1.status, Refund.STATUS_FAILED)
        self.assertEqual(w2.mollie_refund_id, "re_w2")

    def test_vangnet_start_wachtende_order_refund(self) -> None:
        from orders.services.credit_refund_sync import reverify_open_credit_refunds

        waiting = self._refund(
            None, Refund.STATUS_QUEUED, "17.50", metadata={"waiting_for_active_refund": True}
        )
        with patch("payments.refund_service.MollieClient", return_value=_mollie_client()):
            reverify_open_credit_refunds(self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_PENDING)

    def test_dashboard_refund_buiten_madeflow_stopt_credit_refund(self) -> None:
        from payments.refund_service import RefundOutsideMadeflowError

        client = _mollie_client()
        client.payments.get.return_value.amount_refunded = {"value": "5.00", "currency": "EUR"}
        with patch("payments.refund_service.MollieClient", return_value=client):
            with self.assertRaises(RefundOutsideMadeflowError):
                RefundService(tenant=self.tenant).initiate(
                    self.payment, amount=Decimal("4.50"), credit_note=self.credit
                )
        client.payments.get.return_value.refunds.create.assert_not_called()
        refund = Refund.objects.get(credit_note=self.credit)
        self.assertEqual(refund.status, Refund.STATUS_FAILED)
        self.assertTrue(refund.metadata["refused_outside_madeflow"])
        # Geen verloren antwoord: zelf overmaken vraagt Mollie niet opnieuw na.
        with patch("payments.refund_service.MollieClient") as client_class:
            self.assertTrue(mark_credit_refunded(self.credit, actor=self.user))
        client_class.assert_not_called()

    def test_bekende_refunds_tellen_niet_als_buiten_madeflow(self) -> None:
        self._refund(None, Refund.STATUS_REFUNDED, "5.00", mollie_refund_id="re_bekend")
        client = _mollie_client()
        client.payments.get.return_value.amount_refunded = {"value": "5.00", "currency": "EUR"}
        with patch("payments.refund_service.MollieClient", return_value=client):
            refund = RefundService(tenant=self.tenant).initiate(
                self.payment, amount=Decimal("4.50"), credit_note=self.credit
            )
        self.assertEqual(refund.mollie_refund_id, "re_actions")


class CreditRefundFifthReviewTest(CreditRefundActionsBase):
    """Koude blik ronde 5."""

    def test_mislukte_wachtende_annuleringsrefund_meldt_de_bakker(self) -> None:
        from django.core import mail

        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])
        waiting = self._refund(
            None, Refund.STATUS_QUEUED, "17.50", metadata={"waiting_for_active_refund": True}
        )
        with (
            patch("notifications.refund.send_refund_failed_to_owner") as faalmail,
            patch("payments.refund_service.MollieClient", return_value=_mollie_client()),
        ):
            # restant te laag: er is al 22 terug
            self._refund(None, Refund.STATUS_REFUNDED, "22.00", mollie_refund_id="re_alles")
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_FAILED)
        self.payment.refresh_from_db()
        self.assertIn("last_refund_error", self.payment.metadata)
        # Factuurbetaling zonder order: geen order-mail, wel de foutregel.
        faalmail.assert_not_called()
        self.assertEqual(len(mail.outbox), 0)

    def test_mail_kent_alleen_de_twee_duidelijke_varianten(self) -> None:
        from orders.services.credit_refund_text import credit_refund_mail_context

        self._refund(
            self.credit,
            Refund.STATUS_FAILED,
            metadata={"refused_outside_madeflow": True, "mollie_error": "buiten MadeFlow"},
        )
        ctx = credit_refund_mail_context(self.credit)
        self.assertTrue(ctx["refund_via_mollie"])
        self.assertNotIn("refund_check", ctx)

    def test_gewone_refund_zonder_vlag_telt_als_mollie(self) -> None:
        """Regressie: exclude op een JSON-sleutel sloot rijen zonder die sleutel uit."""
        from orders.services.credit_refund_text import credit_refund_mail_context

        self._refund(self.credit, Refund.STATUS_PENDING, mollie_refund_id="re_gewoon")
        self.assertTrue(credit_refund_mail_context(self.credit)["refund_via_mollie"])

    def test_verloren_poging_zonder_vlag_wordt_overgenomen_bij_opnieuw(self) -> None:
        self._refund(self.credit, Refund.STATUS_FAILED, metadata={"mollie_error": "Read timed out"})
        client = _client_with_existing("re_toch_gelukt", "pending", "4.50")
        with patch("payments.refund_service.MollieClient", return_value=client):
            retry_credit_refund(self.credit, actor=self.user)
        client.payments.get.return_value.refunds.create.assert_not_called()
        self.assertTrue(
            Refund.objects.filter(
                credit_note=self.credit, mollie_refund_id="re_toch_gelukt"
            ).exists()
        )

    def test_queued_zonder_wachtvlag_telt_als_lopend(self) -> None:
        self._refund(None, Refund.STATUS_QUEUED, "5.00")  # initiate is bezig
        waiting = self._refund(
            self.credit, Refund.STATUS_QUEUED, metadata={"waiting_for_active_refund": True}
        )
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            RefundService(tenant=self.tenant).submit_waiting(waiting)
        client.payments.get.assert_not_called()
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_QUEUED)


class CreditRefundAdoptRaceTest(CreditRefundActionsBase):
    """Koude blik ronde 6: overnemen overschrijft nooit een rij die intussen bijgewerkt is."""

    def test_wachtrij_was_sneller_dan_overnemen(self) -> None:
        refund = self._refund(self.credit, Refund.STATUS_QUEUED, metadata={})
        client = MagicMock()
        client.payments.get.return_value.refunds.list.return_value = []

        andere = MagicMock(spec=["id", "status", "amount"])
        andere.id = "re_andere_refund"
        andere.status = "refunded"

        def wachtrij_kreeg_antwoord(*_args: object, **_kwargs: object) -> MagicMock:
            Refund.objects.filter(pk=refund.pk).update(
                status=Refund.STATUS_PENDING, mollie_refund_id="re_via_wachtrij"
            )
            return andere

        with (
            patch("payments.refund_service.MollieClient", return_value=client),
            patch.object(RefundService, "_find_existing", side_effect=wachtrij_kreeg_antwoord),
        ):
            RefundService(tenant=self.tenant).adopt_lost_credit_refund(refund)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.STATUS_PENDING)
        self.assertEqual(refund.mollie_refund_id, "re_via_wachtrij")

    def test_lang_wachtende_maar_net_ingediende_refund_is_niet_verloren(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from orders.services.credit_refund_service import _lost_refunds

        refund = self._refund(self.credit, Refund.STATUS_QUEUED, metadata={})
        Refund.objects.filter(pk=refund.pk).update(created_at=timezone.now() - timedelta(hours=5))
        self.assertEqual(_lost_refunds(self.credit), [])


class BookCreditNoteTests(CreditRefundActionsBase):
    """Een factuur die alleen voor de terugbetaling bestaat, gaat mee naar de boekhouding."""

    def _booked(self) -> list[str]:
        with patch("orders.services.accounting_sync.sync_or_queue_invoice") as sync:
            book_credit_note(self.credit)
        return [call.args[0].invoice_number for call in sync.call_args_list]

    def test_nooit_verstuurde_betaalde_factuur_gaat_eerst(self) -> None:
        self.assertEqual(self.original.accounting_sync_status, "skipped")
        self.assertEqual(self._booked(), ["KRS-2026-0112", "CN-2026-0003"])

    def test_al_geboekte_of_wachtende_factuur_niet_nog_eens(self) -> None:
        for status in ("synced", "pending", "failed"):
            with self.subTest(status=status):
                Invoice.objects.filter(pk=self.original.pk).update(accounting_sync_status=status)
                self.credit.refresh_from_db()
                self.assertEqual(self._booked(), ["CN-2026-0003"])

    def test_onbetaald_concept_blijft_liggen(self) -> None:
        Invoice.objects.filter(pk=self.original.pk).update(is_paid=False, sent_at=None)
        self.credit.refresh_from_db()
        self.assertEqual(self._booked(), ["CN-2026-0003"])
