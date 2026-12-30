"""Tests voor QR en Bitcoin op een lopende tafel.

Twee dingen staan hier centraal. Ten eerste: er wordt afgerekend op het
OPENSTAANDE saldo, niet op het ordertotaal; anders betaalt een gast na een
splitsing te veel. Ten tweede de val die dit pad van het afhaal-pad scheidt: een
tafel-order mag nooit de marker ``kassa_settle_on_payment`` krijgen, want dan
rondt de webhook hem af als "afgehaald" en blijft de tafel bezet met methode
``not_paid``, buiten de dagomzet.

Alle Mollie- en node-calls zijn gemockt (determinisme-guardrail).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.tafel_betalen import (
    BITCOIN,
    PIN,
    QR,
    _lopende_betaling,
    cancel_bitcoin_for_table,
    cancel_pin_for_table,
    cancel_qr_for_table,
    deelbedrag,
    lopende_betaling_naam,
    start_bitcoin_for_table,
    start_qr_for_table,
    weiger_bij_andere_betaling,
)
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    add_tip_to_table,
    edit_table_lines,
    open_table,
    save_floor_plan,
    settle_table,
    split_pay_table,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from payments.models import Payment, TenantPaymentSettings

_MOLLIE = "payments.services.MollieClient"
_BTC_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_BTC_LINK = "payments.services_btcpay.BtcpayService.lightning_payment_details"
_LINK = "lightning:lnbc18020n1p4g2mlu"


def _mollie_client() -> MagicMock:
    betaling = MagicMock()
    betaling.id = "tr_tafel_qr"
    betaling.checkout_url = "https://checkout.mollie.test/tafel"
    client = MagicMock()
    client.payments.create.return_value = betaling
    return client


@override_settings(ALLOWED_HOSTS=["*"])
class _TafelBetalenBase(_TafelFixtureMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.bitcoin_enabled = True
        self.tenant.mollie_api_key = "test_mock_key"  # noqa: S105
        self.tenant.save(update_fields=["bitcoin_enabled", "mollie_api_key"])
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.btcpay_server_url = "https://btcpay.example.nl"
        instellingen.btcpay_store_id = "store123"
        instellingen.btcpay_api_key = "token_abc"  # noqa: S105
        instellingen.btcpay_webhook_secret = "whsec_xyz"  # noqa: S105
        instellingen.save()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Terras 3")
        )

    def _open(self, qty: int = 4) -> Order:
        return open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=qty)
        )

    def _fake_invoice(self, order: Order, **kwargs: Any) -> tuple[Payment, str]:
        """Doet wat BtcpayService.create_invoice doet, met het meegegeven bedrag."""
        bedrag = kwargs.get("amount") or order.total
        payment = Payment.objects.create(
            order=order,
            amount=bedrag,
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=f"BTC-TAFEL-{order.pk}",
        )
        return payment, "https://btcpay.example.nl/i/x"

    def _start_qr(self, mock_cls: MagicMock) -> dict[str, Any]:
        mock_cls.return_value = _mollie_client()
        return start_qr_for_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
        )

    def _start_btc(self) -> dict[str, Any]:
        return start_bitcoin_for_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            redirect_url="https://kassa.test/betaald/",
        )


class TafelDeelbedragTests(_TafelBetalenBase):
    """Een deel via QR of bitcoin: precies dat bedrag, nooit meer dan er openstaat."""

    def _qr(self, bedrag: Decimal) -> dict[str, Any]:
        return start_qr_for_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            amount=bedrag,
        )

    def test_deelbedrag_grenzen(self) -> None:
        self.assertEqual(deelbedrag(Decimal("5"), None), Decimal("5"))
        self.assertEqual(deelbedrag(Decimal("5"), Decimal("2")), Decimal("2"))
        for fout in (Decimal("0"), Decimal("-1"), Decimal("5.01")):
            with self.subTest(bedrag=fout), self.assertRaises(TableError):
                deelbedrag(Decimal("5"), fout)

    @patch(_MOLLIE)
    def test_qr_voor_een_deel_en_ander_bedrag_weigert(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = _mollie_client()
        order = self._open()

        self.assertEqual(self._qr(Decimal("1.00"))["bedrag"], "1.00")
        self.assertEqual(order.payments.get().amount, Decimal("1.00"))
        with self.assertRaises(TableError):
            self._qr(Decimal("2.00"))

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    def test_bitcoin_voor_een_deel(self, _link: MagicMock) -> None:
        order = self._open()
        with patch(_BTC_CREATE, side_effect=self._fake_invoice):
            res = start_bitcoin_for_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                redirect_url="https://kassa.test/betaald/",
                amount=Decimal("1.00"),
            )
        self.assertEqual(res["bedrag"], "1.00")
        self.assertEqual(order.payments.get().amount, Decimal("1.00"))

    def test_poll_zegt_deel_betaald_zolang_er_een_rest_is(self) -> None:
        from kassa.services.checkout import qr_sale_state

        order = self._open()
        Payment.objects.create(order=order, method="ideal", amount=Decimal("1"), status="paid")
        order.refresh_from_db()

        self.assertEqual(qr_sale_state(order), "part_paid")


class TafelQrTests(_TafelBetalenBase):
    @patch(_MOLLIE)
    def test_qr_rekent_over_het_openstaande_saldo(self, mock_cls: MagicMock) -> None:
        """Na een deelbetaling is de QR voor de rest, niet voor het hele bedrag."""
        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )
        order.refresh_from_db()
        openstaand = order.outstanding_balance

        res = self._start_qr(mock_cls)

        self.assertEqual(res["bedrag"], str(openstaand))
        self.assertNotEqual(openstaand, order.total)
        betaling = order.payments.filter(mollie_payment_id__isnull=False).get()
        self.assertEqual(betaling.amount, openstaand)
        self.assertEqual(betaling.status, "pending")

    @patch(_MOLLIE)
    def test_qr_zet_de_afhaal_marker_nooit(self, mock_cls: MagicMock) -> None:
        """Met die marker zou de webhook de tafel als afgehaald afsluiten."""
        order = self._open()

        self._start_qr(mock_cls)

        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)

    @patch(_MOLLIE)
    def test_de_tafel_blijft_bezet_tot_de_webhook(self, mock_cls: MagicMock) -> None:
        order = self._open()

        self._start_qr(mock_cls)

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertEqual(order.payment_method, "not_paid")

    @patch(_MOLLIE)
    def test_dubbel_starten_hergebruikt_dezelfde_betaling(self, mock_cls: MagicMock) -> None:
        order = self._open()

        eerst = self._start_qr(mock_cls)
        opnieuw = self._start_qr(mock_cls)

        self.assertEqual(eerst["checkout_url"], opnieuw["checkout_url"])
        self.assertEqual(order.payments.filter(mollie_payment_id__isnull=False).count(), 1)

    @patch(_MOLLIE)
    def test_qr_op_een_vrije_tafel_weigert(self, mock_cls: MagicMock) -> None:
        with self.assertRaises(TableError):
            self._start_qr(mock_cls)

    @patch(_MOLLIE)
    def test_qr_naast_een_lopende_pin_weigert(self, mock_cls: MagicMock) -> None:
        """Een tafel betaalt met een ding tegelijk."""
        order = self._open()
        # Zoals create_pos_payment hem maakt: de intentie is gereserveerd en er
        # is een Mollie-id. Een kale Payment zonder een van beide is een wees en
        # blokkeert per definitie niets.
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id="tr_pos_lopend",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

        with self.assertRaises(TableError):
            self._start_qr(mock_cls)

    @patch(_MOLLIE)
    def test_afbreken_laat_de_tafel_staan(self, mock_cls: MagicMock) -> None:
        order = self._open()
        self._start_qr(mock_cls)

        cancel_qr_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertEqual(order.payment_method, "not_paid")
        betaling = order.payments.get(mollie_payment_id__isnull=False)
        self.assertEqual(betaling.status, "cancelled")
        self.assertIn(betaling.status, dict(Payment.STATUS_CHOICES))

    @patch(_MOLLIE)
    def test_starten_schrijft_een_auditregel(self, mock_cls: MagicMock) -> None:
        self._open()

        self._start_qr(mock_cls)

        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="tafel_qr_gestart").exists()
        )


class TafelBitcoinTests(_TafelBetalenBase):
    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_bitcoin_rekent_over_het_openstaande_saldo(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )
        order.refresh_from_db()
        openstaand = order.outstanding_balance

        res = self._start_btc()

        self.assertEqual(res["bedrag"], str(openstaand))
        self.assertEqual(res["link"], _LINK)
        self.assertEqual(order.payments.get(btcpay_invoice_id__isnull=False).amount, openstaand)

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_bitcoin_zet_de_afhaal_marker_nooit(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()

        self._start_btc()

        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_afbreken_laat_de_tafel_staan(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()
        self._start_btc()

        cancel_bitcoin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        betaling = order.payments.get(btcpay_invoice_id__isnull=False)
        self.assertEqual(betaling.status, "cancelled")
        self.assertIn(betaling.status, dict(Payment.STATUS_CHOICES))


class TafelWebhookAfrondingTests(_TafelBetalenBase):
    """Het pad dat de val dichthoudt: de webhook rondt af als counter, niet als afhaal."""

    def _rond_af(self, order: Order, methode: str) -> None:
        """Doe wat de webhook doet nadat de betaling op 'paid' staat."""
        from orders.services.order_creation_flow import finalize_counter_order_after_payment
        from orders.services.order_status import OrderStatusService

        order.payments.filter(status="pending").update(status="paid")
        order.refresh_from_db()
        if order.status == "pending":
            OrderStatusService().transition(order, "processing", via="webhook")
        finalize_counter_order_after_payment(order)

    def _betaal_deel(self, order: Order, methode: str, bedrag: Decimal) -> None:
        """Een betaling die via de webhook binnenkomt, met een eigen bedrag."""
        from orders.services.order_creation_flow import finalize_counter_order_after_payment

        Payment.objects.create(order=order, method=methode, amount=bedrag, status="paid")
        order.refresh_from_db()
        finalize_counter_order_after_payment(order)

    def test_deelbetaling_via_webhook_laat_de_tafel_open(self) -> None:
        """Half betaald is niet betaald: de rekening blijft staan voor de rest."""
        order = self._open()

        self._betaal_deel(order, "ideal", Decimal("1.00"))

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertTrue(order.at_open_table)
        self.assertEqual(order.status, "processing")
        self.assertEqual(order.payment_method, "not_paid")
        self.assertEqual(order.outstanding_balance, order.total - Decimal("1.00"))

    def test_laatste_deelbetaling_via_webhook_sluit_de_tafel(self) -> None:
        order = self._open()
        self._betaal_deel(order, "ideal", Decimal("1.00"))

        self._betaal_deel(order, "ideal", order.total - Decimal("1.00"))

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "mollie")

    @patch(_MOLLIE)
    def test_qr_webhook_geeft_de_tafel_vrij_met_methode_mollie(self, mock_cls: MagicMock) -> None:
        order = self._open()
        self._start_qr(mock_cls)

        self._rond_af(order, "mollie")

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "mollie")
        self.assertFalse(order.at_open_table)

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_bitcoin_webhook_geeft_de_tafel_vrij_met_methode_bitcoin(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()
        self._start_btc()

        self._rond_af(order, "bitcoin")

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(order.payment_method, "bitcoin")


class TafelBetalenIsolatieTests(_TafelFixtureMixin, TwoTenantTestCase):
    @patch(_MOLLIE)
    def test_qr_op_een_tafel_van_een_andere_bakkerij_weigert(self, mock_cls: MagicMock) -> None:
        vreemd = save_floor_plan(
            tenant=self.other_tenant, actor=self.other_user, tafels=self._plan("Tafel A")
        )[0]

        with self.assertRaises(TableError):
            start_qr_for_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=vreemd.pk,
                redirect_url="https://kassa.test/betaald/",
                webhook_url="https://kassa.test/api/payments/webhook/",
            )


class EenBetalingTegelijkTests(_TafelBetalenBase):
    """Een tafel betaalt met een ding tegelijk, in alle zes de richtingen.

    Twee live betaalwegen op hetzelfde openstaande saldo betekent dat de gast
    twee keer kan betalen voordat de eerste webhook binnen is. De frontend zet
    de knoppen uit, maar dat is staat per tablet en verdwijnt bij een refresh;
    de server moet het weigeren.
    """

    def _pending(self, order: Order, *, soort: str) -> Payment:
        velden: dict[str, Any] = {"order": order, "amount": order.total, "status": "pending"}
        if soort == "pin":
            velden.update(
                method="pointofsale",
                mollie_payment_id="tr_pin",
                provider_creation_status="submitted",
                intent_tenant_id=self.tenant.pk,
                idempotency_key=str(uuid4()),
            )
        elif soort == "qr":
            velden.update(method="ideal", mollie_payment_id="tr_qr")
        else:
            velden.update(method="bitcoin", btcpay_invoice_id="BTC-1")
        return Payment.objects.create(**velden)

    @patch(_MOLLIE)
    def test_qr_naast_een_lopende_bitcoin_weigert(self, mock_cls: MagicMock) -> None:
        order = self._open()
        self._pending(order, soort="bitcoin")

        with self.assertRaises(TableError):
            self._start_qr(mock_cls)

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_bitcoin_naast_een_lopende_qr_weigert(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()
        self._pending(order, soort="qr")

        with self.assertRaises(TableError):
            self._start_btc()

    @patch(_BTC_LINK, return_value=(_LINK, Decimal("55514.1")))
    @patch(_BTC_CREATE)
    def test_bitcoin_naast_een_lopende_pin_weigert(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._open()
        self._pending(order, soort="pin")

        with self.assertRaises(TableError):
            self._start_btc()

    def test_pin_naast_een_lopende_qr_weigert(self) -> None:
        from kassa.models import KassaTrustedDevice
        from kassa.services.tafelplan import start_pin_for_table

        order = self._open()
        self._pending(order, soort="qr")
        device = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="hash"
        )

        with self.assertRaises(TableError):
            start_pin_for_table(
                tenant=self.tenant,
                table_id=self.tafel.pk,
                device=device,
                webhook_url="https://kassa.test/api/payments/webhook/",
                idempotency_key=uuid4(),
            )

    def test_een_pinbetaling_geldt_niet_als_lopende_qr(self) -> None:
        """Een pinbetaling draagt ook een mollie_payment_id, maar geen QR-code.

        Rechtstreeks op _lopende_betaling getoetst en niet via start_qr_for_table:
        daar slaat de weg-grendel altijd eerder toe, dus langs die route zou deze
        misclassificatie nooit aan het licht komen. Kwam hij terug, dan gaf het
        scherm een lege code en wachtte het op een betaling die niet bestaat.
        """
        order = self._open()
        self._pending(order, soort="pin")

        self.assertIsNone(_lopende_betaling(order=order, weg=QR))
        self.assertIsNotNone(_lopende_betaling(order=order, weg=PIN))


class BetaalwegHelpersTests(_TafelBetalenBase):
    """De twee helpers die alle betaalpaden delen, direct aangesproken."""

    def _pending(self, order: Order, *, method: str, invoice: str = "") -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method=method,
            btcpay_invoice_id=invoice or None,
            mollie_payment_id="tr_x" if not invoice else None,
        )

    def test_weiger_bij_andere_betaling_laat_dezelfde_weg_door(self) -> None:
        order = self._open()
        self._pending(order, method="ideal")

        # Dezelfde weg is geen bezwaar: die betaling wordt hergebruikt.
        weiger_bij_andere_betaling(table=self.tafel, order=order, weg=QR)

    def test_weiger_bij_andere_betaling_noemt_de_weg_die_al_loopt(self) -> None:
        order = self._open()
        self._pending(order, method="pointofsale")

        with self.assertRaises(TableError) as ctx:
            weiger_bij_andere_betaling(table=self.tafel, order=order, weg=BITCOIN)

        self.assertIn("pinbetaling", str(ctx.exception))

    def test_weiger_bij_andere_betaling_zwijgt_zonder_betaling(self) -> None:
        order = self._open()

        weiger_bij_andere_betaling(table=self.tafel, order=order, weg=QR)

    def test_lopende_betaling_naam_geeft_de_weg_of_none(self) -> None:
        order = self._open()

        self.assertIsNone(lopende_betaling_naam(order))

        self._pending(order, method="bitcoin", invoice="BTC-9")
        self.assertEqual(lopende_betaling_naam(order), "bitcoin-betaling")

    def test_lopende_betaling_naam_negeert_een_afgebroken_poging(self) -> None:
        order = self._open()
        betaling = self._pending(order, method="ideal")
        betaling.status = "cancelled"
        betaling.save(update_fields=["status"])

        self.assertIsNone(lopende_betaling_naam(order))


class RekeningBevriestTijdensEenBetalingTests(_TafelBetalenBase):
    """De rekening mag niet wijzigen zolang er geld onderweg is.

    De webhook rondt een tafel af zodra de betaling binnen is, zonder te kijken
    of het bedrag nog klopt. Verandert de rekening tussen het starten en het
    binnenkomen, dan wordt een onderbetaling als volledig geboekt: de tafel gaat
    vrij, de dagomzet telt het hele bedrag, en het verschil verdwijnt zonder
    spoor.
    """

    def _pending_qr(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order, amount=order.total, status="pending", mollie_payment_id="tr_open"
        )

    def test_bijbestellen_tijdens_een_lopende_betaling_weigert(self) -> None:
        order = self._open()
        self._pending_qr(order)
        voor = order.total

        with self.assertRaises(TableError):
            add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=self._lines(qty=1),
                idempotency_key=uuid4(),
            )

        order.refresh_from_db()
        self.assertEqual(order.total, voor)

    def test_corrigeren_tijdens_een_lopende_betaling_weigert(self) -> None:
        order = self._open()
        regel = order.lines.get()
        self._pending_qr(order)

        with self.assertRaises(TableError):
            edit_table_lines(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=[{"line_id": regel.pk, "quantity": 1}],
            )

    def test_contant_afrekenen_tijdens_een_lopende_betaling_weigert(self) -> None:
        order = self._open()
        self._pending_qr(order)

        with self.assertRaises(TableError):
            settle_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
            )

        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    def test_na_afbreken_mag_het_weer(self) -> None:
        order = self._open()
        betaling = self._pending_qr(order)
        betaling.status = "cancelled"
        betaling.save(update_fields=["status"])
        voor = order.total

        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=self._lines(qty=1),
            idempotency_key=uuid4(),
        )

        order.refresh_from_db()
        self.assertGreater(order.total, voor)


@patch("kassa.services.pin_sale._stop_pos_payment_at_mollie")
class TafelPinAfbrekenTests(_TafelBetalenBase):
    """Afbreken van een pin aan tafel laat de rekening staan.

    De Mollie-lezing is hier gemockt (determinisme-guardrail). Zonder die mock
    deed deze klasse echte HTTP-calls naar Mollie, die in het vangnet van
    cancel_pin_for_table verdwenen; de tests toetsten dan alleen de fout-tak en
    de suite hing aan een externe host.

    /api/pin/cancel/ (cancel_pin_sale) zet de hele ORDER op cancelled. Dat klopt
    voor een losse toonbankverkoop, maar aan een tafel is de order de rekening:
    de kassier die op Afbreken drukt omdat de terminal hapert, zou daarmee alles
    wat het gezelschap gegeten heeft uit de omzet gooien en een tafel achterlaten
    die niet meer af te rekenen is. Afhaal werkt daar al omheen
    (cancel_pin_for_pickup); een tafel hoort hetzelfde te doen.
    """

    def _pos_payment(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id="tr_pos",
            # De intentie-velden horen bij elkaar (CheckConstraint
            # payment_intent_has_tenant_and_key), net als bij een echte
            # POS-betaling uit create_pos_payment.
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

    def test_afbreken_laat_de_order_en_de_tafel_staan(self, mock_stop: MagicMock) -> None:
        order = self._open()
        self._pos_payment(order)

        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertNotEqual(order.status, "cancelled")
        self.assertEqual(order.lines.count(), 1)

    def test_de_betaling_blijft_pending_maar_blokkeert_niet_meer(
        self, mock_stop: MagicMock
    ) -> None:
        """Een POS-opdracht is bij Mollie niet in te trekken.

        De betaling blijft daarom pending, zodat een webhook die tegen de
        verwachting in toch geld meldt niet stil genegeerd wordt. Wel gaat hij
        opzij, anders kan de kassier daarna geen contant of QR meer boeken.
        """
        order = self._open()
        betaling = self._pos_payment(order)

        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        betaling.refresh_from_db()
        self.assertEqual(betaling.status, "pending")
        self.assertIsNotNone(betaling.pos_set_aside_at)
        self.assertIsNone(lopende_betaling_naam(order))

    def test_na_afbreken_kan_de_tafel_contant_afgerekend_worden(self, mock_stop: MagicMock) -> None:
        order = self._open()
        self._pos_payment(order)
        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(order.payment_method, "contant")

    def test_afbreken_weigert_als_het_geld_al_binnen_is(self, mock_stop: MagicMock) -> None:
        order = self._open()
        betaling = self._pos_payment(order)
        betaling.status = "paid"
        betaling.save(update_fields=["status"])

        with self.assertRaises(TableError):
            cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

    def test_afbreken_op_een_vrije_tafel_weigert(self, mock_stop: MagicMock) -> None:
        with self.assertRaises(TableError):
            cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)


class BetalingZonderProviderTests(_TafelBetalenBase):
    """Een betaling die de provider nooit bereikte blokkeert niets.

    PaymentService.create_payment maakt de Payment VOOR de Mollie-call, dus een
    mislukte call laat een wees achter: pending, zonder methode en zonder
    mollie_payment_id. Daar kan nooit geld op binnenkomen, want geen enkele
    webhook verwijst ernaar, en check_pending_payments ruimt hem niet op (die
    filtert op mollie_payment_id__isnull=False). Telt zo'n wees mee als lopende
    betaling, dan zit de hele tafel klem: contant, bijbestellen, corrigeren en
    elke andere betaalweg worden geweigerd, en een nieuwe QR-poging geeft de
    wees terug met een lege code.
    """

    def _wees(self, order: Order) -> Payment:
        return Payment.objects.create(order=order, amount=order.total, status="pending")

    def test_een_gereserveerde_pin_zonder_mollie_id_telt_wel_mee(self) -> None:
        """Tussen reserveren en het antwoord van Mollie is de terminal al bezet.

        reserve_payment_intent (payments/payment_intent.py) maakt de Payment met
        provider_creation_status RESERVED en NOG ZONDER mollie_payment_id, voor de
        call; bij een timeout blijft hij daar staan. Telt die niet als lopende
        betaling, dan kan de kassier er een QR naast starten of contant
        afrekenen, en komt de pin daarna alsnog binnen: twee keer geind.
        """
        order = self._open()
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            provider_creation_status="reserved",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

        self.assertEqual(lopende_betaling_naam(order), "pinbetaling")

    def test_een_wees_telt_niet_als_lopende_betaling(self) -> None:
        order = self._open()
        self._wees(order)

        self.assertIsNone(lopende_betaling_naam(order))

    def test_een_wees_blokkeert_contant_afrekenen_niet(self) -> None:
        order = self._open()
        self._wees(order)

        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")

        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_een_wees_blokkeert_bijbestellen_niet(self) -> None:
        order = self._open()
        self._wees(order)
        voor = order.total

        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=self._lines(qty=1),
            idempotency_key=uuid4(),
        )

        order.refresh_from_db()
        self.assertGreater(order.total, voor)

    @patch(_MOLLIE)
    def test_een_wees_wordt_niet_als_lopende_qr_hergebruikt(self, mock_cls: MagicMock) -> None:
        order = self._open()
        self._wees(order)

        res = self._start_qr(mock_cls)

        self.assertNotEqual(res["checkout_url"], "")


class SplitsenEnFooiTijdensEenBetalingTests(_TafelBetalenBase):
    """Splitsen en fooi zitten op hetzelfde scherm en raken hetzelfde geld."""

    def _pending_qr(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order, amount=order.total, status="pending", mollie_payment_id="tr_open"
        )

    def test_splitsen_tijdens_een_lopende_betaling_weigert(self) -> None:
        order = self._open()
        self._pending_qr(order)

        with self.assertRaises(TableError):
            split_pay_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                method="contant",
                amount=Decimal("2.00"),
            )

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertEqual(order.amount_paid, Decimal("0"))

    def _fooi_knop(self) -> None:
        """Zonder preset weigert add_tip_to_table al eerder, op een andere grond.

        Dan slaagt een assertRaises(TableError) op de verkeerde fout en raakt de
        betaalgrendel nooit aan bod. Gevonden met een mutatietest: de grendel
        weghalen maakte deze test niet rood.
        """
        from orders.models import FreeLinePreset
        from products.models import VatCategory

        nul, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="geen",
            defaults={"name": "Geen btw", "rate": Decimal("0.00")},
        )
        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Fooi", vat_category=nul, ledger_category="fooi"
        )

    def test_fooi_zonder_lopende_betaling_lukt_gewoon(self) -> None:
        """Het tegenbewijs: zonder betaling komt de fooi er wel op."""
        self._fooi_knop()
        order = self._open()
        voor = order.total

        add_tip_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            amount=Decimal("2.00"),
            idempotency_key=uuid4(),
        )

        order.refresh_from_db()
        self.assertEqual(order.total, voor + Decimal("2.00"))

    def test_fooi_tijdens_een_lopende_betaling_weigert(self) -> None:
        self._fooi_knop()
        order = self._open()
        self._pending_qr(order)
        voor = order.total

        with self.assertRaises(TableError):
            add_tip_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                amount=Decimal("2.00"),
                idempotency_key=uuid4(),
            )

        order.refresh_from_db()
        self.assertEqual(order.total, voor)


class TafelPinAfbrekenMollieCheckTests(_TafelBetalenBase):
    """Afbreken kijkt eerst of de kaart al belast is.

    Zonder die lezing kan de kassier afbreken, contant aannemen, en komt de
    pinbetaling daarna alsnog binnen op een tafel die net is afgesloten. Dat is
    dubbel geld; er komt wel een payment_without_activation-alert, maar pas
    achteraf. Het afhaal-pad slaat de lezing over omdat de order daar blijft
    staan; een tafel wordt na het afbreken juist meestal afgerekend.
    """

    _STOP = "kassa.services.pin_sale._stop_pos_payment_at_mollie"

    def _pos_payment(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id="tr_pos",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

    @patch(_STOP)
    def test_mollie_zegt_open_en_niet_annuleerbaar(self, mock_stop: MagicMock) -> None:
        """De normale uitkomst: Mollie leeft nog, de poging gaat opzij.

        Zonder deze test dekten de andere alleen de fout-tak, want een
        onbereikbare Mollie valt in hetzelfde vangnet als een geslaagde lezing.
        """
        order = self._open()
        betaling = self._pos_payment(order)

        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        mock_stop.assert_called_once()
        betaling.refresh_from_db()
        self.assertIsNotNone(betaling.pos_set_aside_at)
        self.assertEqual(betaling.status, "pending")

    @patch(_STOP)
    def test_afbreken_leest_eerst_de_mollie_status(self, mock_stop: MagicMock) -> None:
        order = self._open()
        self._pos_payment(order)

        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        mock_stop.assert_called_once()

    @patch(_STOP)
    def test_al_betaald_bij_mollie_weigert_het_afbreken(self, mock_stop: MagicMock) -> None:
        from kassa.services.pin_sale import PinSaleError

        order = self._open()
        betaling = self._pos_payment(order)
        mock_stop.side_effect = PinSaleError("Deze pinbetaling is al voldaan.")

        with self.assertRaises(TableError):
            cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        betaling.refresh_from_db()
        self.assertIsNone(betaling.pos_set_aside_at)

    @patch(_STOP, side_effect=OSError("Mollie onbereikbaar"))
    def test_een_onbereikbare_mollie_blokkeert_het_afbreken_niet(
        self, mock_stop: MagicMock
    ) -> None:
        """Een kassier met een hangende terminal moet altijd verder kunnen."""
        order = self._open()
        betaling = self._pos_payment(order)

        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        betaling.refresh_from_db()
        self.assertIsNotNone(betaling.pos_set_aside_at)
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
