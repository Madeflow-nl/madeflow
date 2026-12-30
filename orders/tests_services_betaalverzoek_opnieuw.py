"""Service: betaalverzoek opnieuw sturen (KRS-2026-3221, 11 dec 2026).

Mollie is overal gemockt: deze tests raken nooit een echte betaallink.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services import order_payment_link_opnieuw as opnieuw
from payments.models import Payment

_NIEUWE_LINK = {
    "id": "pl_nieuw",
    "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/nieuw"}},
}
_ENQUEUE = "orders.services._order_confirmation_email.enqueue_order_payment_request"


def _resp(status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    return resp


def _mollie(*, oud_betaald: bool = False, archiveer_status: int = 200) -> MagicMock:
    """Gemockte Mollie-client: oude link (on)betaald, archiveren, nieuwe link."""
    client = MagicMock()
    client.payment_links.get.return_value = (
        {"paidAt": "2026-12-11T10:00:00+00:00", "amount": {"currency": "EUR", "value": "45.00"}}
        if oud_betaald
        else {"paidAt": None}
    )
    client.perform_http_call.return_value = _resp(archiveer_status)
    client.payment_links.create.return_value = _NIEUWE_LINK
    return client


class _Basis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = self._order()

    def _order(self, **kwargs: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "payment_method": "mollie",
            "order_date": timezone.now(),
            "total": Decimal("110.00"),
            "payment_link_url": "https://paymentlink.mollie.com/oud",
            "mollie_payment_link_id": "pl_oud",
        }
        velden.update(kwargs)
        return Order.objects.create(**velden)

    def _log_verstuurd(self, bedrag: str = "45.00", link_id: str = "pl_oud") -> None:
        ActivityLog.objects.create(
            tenant=self.tenant,
            action=opnieuw.ACTIE_VERSTUURD,
            target_type="order",
            target_id=self.order.pk,
            changes={"link_id": link_id, "bedrag": bedrag},
        )

    def _stuur(self, client: MagicMock) -> tuple[opnieuw.Uitkomst, MagicMock]:
        with (
            patch("mollie.api.client.Client", return_value=client),
            patch(_ENQUEUE) as enqueue,
        ):
            uitkomst = opnieuw.stuur_betaalverzoek_opnieuw(self.order, actor=self.user)
        return uitkomst, enqueue


class StuurOpnieuwServiceTests(_Basis):
    def test_archiveert_oude_link_en_stuurt_nieuwe_voor_actueel_totaal(self) -> None:
        client = _mollie()
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.VERSTUURD)
        self.assertEqual(uitkomst.bedrag, Decimal("110.00"))
        client.perform_http_call.assert_called_once_with(
            "PATCH", "payment-links/pl_oud", data={"archived": True}
        )
        create_args = client.payment_links.create.call_args.args[0]
        self.assertEqual(create_args["amount"], {"currency": "EUR", "value": "110.00"})
        self.order.refresh_from_db()
        self.assertEqual(self.order.mollie_payment_link_id, "pl_nieuw")
        self.assertEqual(self.order.payment_link_url, "https://paymentlink.mollie.com/nieuw")
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs, {"link_id": "pl_nieuw"})

        log = ActivityLog.objects.get(action=opnieuw.ACTIE_OPNIEUW, target_id=self.order.pk)
        self.assertEqual(log.actor, self.user)
        self.assertEqual(
            log.changes,
            {"link_id": "pl_nieuw", "bedrag": "110.00", "oude_link_id": "pl_oud", "gelukt": True},
        )

    def test_archiveren_mislukt_laat_alles_staan(self) -> None:
        client = _mollie(archiveer_status=500)
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.ARCHIVEREN_MISLUKT)
        client.payment_links.create.assert_not_called()
        enqueue.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.mollie_payment_link_id, "pl_oud")
        self.assertEqual(self.order.payment_link_url, "https://paymentlink.mollie.com/oud")
        self.assertFalse(ActivityLog.objects.filter(action=opnieuw.ACTIE_OPNIEUW).exists())

    def test_mollie_fout_bij_controle_laat_alles_staan(self) -> None:
        client = _mollie()
        client.payment_links.get.side_effect = RuntimeError("timeout")
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.ARCHIVEREN_MISLUKT)
        client.perform_http_call.assert_not_called()
        enqueue.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.mollie_payment_link_id, "pl_oud")

    def test_oude_link_al_betaald_legt_betaling_vast_en_stuurt_niets(self) -> None:
        client = _mollie(oud_betaald=True)
        with patch("orders.services.order_payment_confirm._finalize_paid_order"):
            uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.AL_BETAALD)
        client.perform_http_call.assert_not_called()
        client.payment_links.create.assert_not_called()
        enqueue.assert_not_called()
        betaling = Payment.objects.get(order=self.order)
        self.assertEqual(betaling.amount, Decimal("45.00"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.mollie_payment_link_id, "pl_oud")

    def test_al_betaalde_order_mag_niet(self) -> None:
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("110.00"), method="mollie"
        )
        client = _mollie()
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.NIET_TOEGESTAAN)
        client.payment_links.get.assert_not_called()
        enqueue.assert_not_called()

    def test_nieuwe_link_mislukt_geeft_eerlijke_staat(self) -> None:
        client = _mollie()
        client.payment_links.create.side_effect = RuntimeError("mollie down")
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.LINK_MISLUKT)
        enqueue.assert_not_called()
        self.order.refresh_from_db()
        # Oude link is ingetrokken: velden leeg, geen halve verwijzing naar een dode link.
        self.assertEqual(self.order.payment_link_url, "")
        self.assertIsNone(self.order.mollie_payment_link_id)
        log = ActivityLog.objects.get(action=opnieuw.ACTIE_OPNIEUW)
        self.assertFalse(log.changes["gelukt"])

    def test_not_paid_zonder_link_maakt_alleen_nieuwe(self) -> None:
        self.order = self._order(
            status="processing",
            payment_method="not_paid",
            payment_link_url="",
            mollie_payment_link_id=None,
        )
        client = _mollie()
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.VERSTUURD)
        client.payment_links.get.assert_not_called()
        client.perform_http_call.assert_not_called()
        enqueue.assert_called_once()


class MogelijkTests(_Basis):
    def test_pending_mollie_met_email(self) -> None:
        self.assertTrue(opnieuw.betaalverzoek_opnieuw_mogelijk(self.order))

    def test_not_paid_met_email(self) -> None:
        order = self._order(status="processing", payment_method="not_paid")
        self.assertTrue(opnieuw.betaalverzoek_opnieuw_mogelijk(order))

    def test_mollie_niet_meer_pending(self) -> None:
        order = self._order(status="processing")
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(order))

    def test_geannuleerd(self) -> None:
        order = self._order(status="cancelled", payment_method="not_paid")
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(order))

    def test_zonder_email(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        order = self._order()
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(order))

    def test_andere_betaalwijze(self) -> None:
        order = self._order(payment_method="on_account")
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(order))


class LinkbedragAfwijkingTests(_Basis):
    def test_afwijkend_bedrag_uit_log(self) -> None:
        self._log_verstuurd("45.00")
        self.assertEqual(opnieuw.linkbedrag_afwijking(self.order), Decimal("45.00"))

    def test_gelijk_bedrag_geen_waarschuwing(self) -> None:
        self._log_verstuurd("110.00")
        self.assertIsNone(opnieuw.linkbedrag_afwijking(self.order))

    def test_log_van_andere_link_telt_niet(self) -> None:
        self._log_verstuurd("45.00", link_id="pl_ander")
        self.assertIsNone(opnieuw.linkbedrag_afwijking(self.order))

    def test_oude_log_zonder_bedrag(self) -> None:
        ActivityLog.objects.create(
            tenant=self.tenant,
            action=opnieuw.ACTIE_VERSTUURD,
            target_type="order",
            target_id=self.order.pk,
        )
        self.assertIsNone(opnieuw.linkbedrag_afwijking(self.order))


class MailKeyTests(_Basis):
    def test_key_met_link_id(self) -> None:
        with (
            patch("orders.services._order_confirmation_email.enqueue_klantmail") as klantmail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            from orders.services._order_confirmation_email import enqueue_order_payment_request

            enqueue_order_payment_request(self.order, link_id="pl_nieuw")
            enqueue_order_payment_request(self.order)
        keys = [c.args[3] for c in klantmail.call_args_list]
        self.assertEqual(
            keys,
            [
                f"order-payment-request:{self.order.pk}:pl_nieuw",
                f"order-payment-request:{self.order.pk}",
            ],
        )


class ContextEnLinkgegevensTests(_Basis):
    def test_linkgegevens(self) -> None:
        self.assertEqual(
            opnieuw.linkgegevens(self.order), {"link_id": "pl_oud", "bedrag": "110.00"}
        )

    def test_context(self) -> None:
        self._log_verstuurd("45.00")
        self.assertEqual(
            opnieuw.betaalverzoek_context(self.order),
            {
                "betaalverzoek_opnieuw_mogelijk": True,
                "betaallink_bedrag_afwijkend": Decimal("45.00"),
            },
        )


class MeldGearchiveerdDirectTests(_Basis):
    def test_meld_betaling_op_gearchiveerde_link(self) -> None:
        ActivityLog.objects.create(
            tenant=self.tenant,
            action=opnieuw.ACTIE_OPNIEUW,
            target_type="order",
            target_id=self.order.pk,
            changes={"link_id": "pl_nieuw", "oude_link_id": "pl_x"},
        )
        with (
            patch("mollie.api.client.Client", return_value=_mollie(oud_betaald=True)),
            self.assertLogs("orders.services.order_payment_link_opnieuw", level="ERROR"),
        ):
            self.assertTrue(opnieuw.meld_betaling_op_gearchiveerde_link("pl_x"))
        self.assertFalse(opnieuw.meld_betaling_op_gearchiveerde_link("pl_onbekend"))
