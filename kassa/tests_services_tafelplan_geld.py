"""Tafelplan: alles waar geld aan hangt (pin, splitsen, fooi, bon, dagomzet).

De plattegrond zelf, het openen van een tafel en het corrigeren van regels staan
in :pymod:`kassa.tests_services_tafelplan`; deze module leunt op dezelfde
fixture-mixin. De scheiding is de geldgrens: hier staat wat de omzet en de
boekhouding raakt, en dat is precies waar de fouten vandaan kwamen.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.tafelplan import (
    TableError,
    add_tip_to_table,
    edit_table_lines,
    finish_table_after_payment,
    open_table,
    open_tables_overview,
    save_floor_plan,
    settle_table,
    split_pay_table,
    start_pin_for_table,
    table_receipt,
    table_state,
    tenant_heeft_terminal,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from payments.models import Payment


class TafelPinTerminalTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Pin aan tafel loopt over de terminal zodra die er is.

    Handmatig 'pin' boeken terwijl er een terminal hangt is hoe in juni dubbele
    omzet ontstond: de klant pint op het apparaat en de kassa boekt er nog eens
    bovenop. Die deur moet dicht.
    """

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1")
        )

    def _koppel_terminal(self) -> None:
        from orders.models.location import PickupLocation
        from payments.models import MollieTerminal

        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Balie")
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=locatie,
            mollie_terminal_id="term_1",
            label="Tap Terminal",
        )

    def test_zonder_terminal_mag_pin_handmatig(self) -> None:
        """Een bakkerij zonder terminal boekt pin gewoon aan de toonbank af."""
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        order = settle_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="pin"
        )

        self.assertEqual(order.payment_method, "pin")

    def test_met_terminal_weigert_handmatig_pin(self) -> None:
        self._koppel_terminal()
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError) as ctx:
            settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="pin")

        self.assertIn("pinterminal", str(ctx.exception))

    def test_met_terminal_mag_contant_gewoon(self) -> None:
        self._koppel_terminal()
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        order = settle_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
        )

        self.assertEqual(order.payment_method, "contant")

    def test_webhook_geeft_de_tafel_vrij(self) -> None:
        """Het geld komt binnen via de terminal; de tafel hoort dan vrij te zijn."""
        from orders.services.order_creation_flow import finalize_counter_order_after_payment

        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        finalize_counter_order_after_payment(order)

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertFalse(order.at_open_table)
        self.assertEqual(order.status, "completed")

    def test_webhook_op_een_gewone_toonbankverkoop_raakt_geen_tafel(self) -> None:
        """Zonder tafel eraan verandert er niets aan de zaal."""
        from orders.services.counter_order import create_counter_order
        from orders.services.order_creation_flow import finalize_counter_order_after_payment

        # not_paid gaat vanzelf naar processing, net als een tafel-order.
        los = create_counter_order(
            tenant=self.tenant,
            lines=self._lines(),
            idempotency_key=uuid4(),
            payment_method="not_paid",
        )

        finalize_counter_order_after_payment(los)

        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_tenant_heeft_terminal_ziet_de_koppeling(self) -> None:
        self.assertFalse(tenant_heeft_terminal(tenant=self.tenant))

        self._koppel_terminal()

        self.assertTrue(tenant_heeft_terminal(tenant=self.tenant))

    def test_finish_table_after_payment_geeft_de_tafel_vrij(self) -> None:
        """De webhook-hook: geld binnen, dus de tafel is weer vrij."""
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        finish_table_after_payment(order)

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertFalse(order.at_open_table)

    def test_finish_table_after_payment_zonder_tafel_doet_niets(self) -> None:
        from orders.services.counter_order import create_counter_order

        los = create_counter_order(
            tenant=self.tenant,
            lines=self._lines(),
            idempotency_key=uuid4(),
            payment_method="not_paid",
        )

        finish_table_after_payment(los)  # mag niet klappen

        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    @patch("payments.services.MollieClient")
    def test_start_pin_for_table_stuurt_de_terminal_aan(self, mock_cls: MagicMock) -> None:
        from orders.models.location import PickupLocation
        from payments.models import MollieTerminal, Payment

        mollie = MagicMock()
        betaling = MagicMock()
        betaling.id = "tr_tafel_1"
        mollie.payments.create.return_value = betaling
        mock_cls.return_value = mollie
        self.tenant.mollie_api_key = "test_key"  # noqa: S105
        self.tenant.save(update_fields=["mollie_api_key"])

        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Balie")
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=locatie,
            mollie_terminal_id="term_1",
            label="Tap Terminal",
        )
        device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=terminal,
            label="Balie",
        )
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        gestart, bedrag = start_pin_for_table(
            tenant=self.tenant,
            table_id=self.tafel.pk,
            device=device,
            webhook_url="https://kassa.test/api/payments/webhook/",
            idempotency_key=uuid4(),
        )

        self.assertEqual(gestart.pk, order.pk)
        self.assertEqual(bedrag, order.total)
        mollie.payments.create.assert_called_once()
        # De tafel blijft bezet tot de webhook de betaling bevestigt.
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

        # De gast bedenkt zich: pinopdracht afgebroken, een deel contant, rest op
        # de terminal. Die vraagt dan alleen nog wat er openstaat.
        Payment.objects.filter(order=order, status="pending").update(status="canceled")
        tweede = MagicMock()
        tweede.id = "tr_tafel_2"
        mollie.payments.create.return_value = tweede
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("1.00"),
        )
        _, rest = start_pin_for_table(
            tenant=self.tenant,
            table_id=self.tafel.pk,
            device=device,
            webhook_url="https://kassa.test/api/payments/webhook/",
            idempotency_key=uuid4(),
        )
        self.assertEqual(rest, order.total - Decimal("1.00"))

        # Twee keer pinnen: de eerste gast een deel, de tweede een volgend deel.
        for nummer, deel in enumerate((Decimal("1.00"), Decimal("0.50")), start=3):
            Payment.objects.filter(order=order, status="pending").update(status="paid")
            Payment.objects.filter(order=order, amount=rest).update(status="cancelled")
            volgende = MagicMock()
            volgende.id = f"tr_tafel_{nummer}"
            mollie.payments.create.return_value = volgende
            _, gepind = start_pin_for_table(
                tenant=self.tenant,
                table_id=self.tafel.pk,
                device=device,
                webhook_url="https://kassa.test/api/payments/webhook/",
                idempotency_key=uuid4(),
                amount=deel,
            )
            self.assertEqual(gepind, deel)


class TafelSplitsenTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Rekening splitsen: elke gast betaalt zijn deel."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1")
        )

    def _open(self) -> Order:
        return open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=4)
        )

    def test_eerste_deel_laat_de_tafel_staan(self) -> None:
        order = self._open()  # 4 x 3,00 excl -> 13,08 incl

        res = split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(res["klaar"])
        self.assertTrue(self.tafel.is_bezet)
        self.assertEqual(order.amount_paid, Decimal("5.00"))
        self.assertEqual(res["openstaand"], str(order.total - Decimal("5.00")))

    def test_verlagen_onder_het_betaalde_bedrag_weigert(self) -> None:
        """Anders staat er te veel geld op een tafel die niemand meer kwijt kan."""
        order = self._open()  # 4 x 3,00 excl -> 13,08 incl
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("10.00"),
        )
        regel = order.lines.first()
        assert regel is not None

        with self.assertRaises(TableError) as ctx:
            edit_table_lines(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=[{"line_id": regel.pk, "quantity": 1}],
            )

        self.assertIn("al EUR 10.00 betaald", str(ctx.exception))
        order.refresh_from_db()
        # Niets veranderd: de correctie is in dezelfde transactie teruggedraaid.
        self.assertEqual(order.lines.first().quantity, 4)  # type: ignore[union-attr]
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    def test_een_al_voldane_tafel_is_af_te_sluiten(self) -> None:
        """Bleef de tafel na een externe betaling hangen, dan sluit afrekenen hem alsnog.

        De webhook geeft de tafel normaal zelf vrij, maar die stap is fail-safe:
        mislukt hij, dan staat er een betaalde bestelling op een bezette tafel.
        """
        order = self._open()
        Payment.objects.create(
            order=order,
            method="contant",
            amount=order.total,
            status="paid",
            paid_at=timezone.now(),
        )

        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        # Geen tweede betaling erbovenop: er stond niets meer open.
        self.assertEqual(order.amount_paid, order.total)
        self.assertEqual(order.payments.count(), 1)
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_afrekenen_na_een_deel_int_alleen_de_rest(self) -> None:
        """De gast die als laatste betaalt, betaalt niet nog eens de hele rekening."""
        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )

        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")

        order.refresh_from_db()
        # Alles bij elkaar precies de rekening, niet de rekening plus het deel.
        self.assertEqual(order.amount_paid, order.total)
        self.assertEqual(order.outstanding_balance, Decimal("0"))
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "contant")
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_de_tafel_toont_wat_er_nog_openstaat(self) -> None:
        """Na een deelbetaling is het bedrag op de tafel de rest, niet het totaal."""
        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )

        self.tafel.refresh_from_db()
        staat = table_state(self.tafel)

        self.assertEqual(staat["bedrag"], str(order.total - Decimal("5.00")))
        self.assertEqual(staat["totaal"], str(order.total))
        self.assertEqual(staat["al_betaald"], "5.00")

    def test_laatste_deel_rondt_af_en_geeft_de_tafel_vrij(self) -> None:
        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )

        res = split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=order.total - Decimal("5.00"),
        )

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(res["klaar"])
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "contant")
        self.assertEqual(order.outstanding_balance, Decimal("0"))

    def test_tussentijds_leest_de_bestelling_niet_als_betaald(self) -> None:
        """is_paid is methode-leidend, dus de methode gaat pas bij het laatste deel."""
        order = self._open()

        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("1.00"),
        )

        order.refresh_from_db()
        self.assertEqual(order.payment_method, "not_paid")
        self.assertFalse(order.is_paid)

    def test_meer_betalen_dan_het_saldo_weigert(self) -> None:
        order = self._open()

        with self.assertRaises(TableError):
            split_pay_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                method="contant",
                amount=order.total + Decimal("1.00"),
            )

    def test_nul_betalen_weigert(self) -> None:
        self._open()

        with self.assertRaises(TableError):
            split_pay_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                method="contant",
                amount=Decimal("0"),
            )

    def test_gemengd_betalen_boekt_elk_deel_op_zijn_eigen_methode(self) -> None:
        """De dagomzet verdeelt per betaling, dus contant en pin mogen door elkaar."""
        from orders.services.daily_revenue import generate_daily_revenue

        order = self._open()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("2.00"),
        )

        res = split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="pin",
            amount=order.total - Decimal("2.00"),
        )

        self.assertTrue(res["klaar"])
        [dag] = generate_daily_revenue(self.tenant, timezone.localdate())
        per_methode = {r["method"]: Decimal(r["amount"]) for r in dag.payment_breakdown}
        self.assertEqual(
            per_methode, {"contant": Decimal("2.00"), "pin": order.total - Decimal("2.00")}
        )


class TafelFooiTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Fooi hoort op de rekening, niet alleen op de betaling."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1")
        )

    def _fooi_knop(self) -> None:
        from orders.models import FreeLinePreset
        from products.models import VatCategory

        nul, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="geen", defaults={"name": "Geen btw", "rate": Decimal("0.00")}
        )
        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Fooi", vat_category=nul, ledger_category="fooi"
        )

    def test_fooi_knop_met_btw_weigert(self) -> None:
        """Een preset die 'Fooi' heet maar btw draagt, boekt fooi stil als omzet."""
        from orders.models import FreeLinePreset

        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Fooi", vat_category=self.vat_laag, ledger_category="fooi"
        )
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError) as ctx:
            add_tip_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                amount=Decimal("2.00"),
                idempotency_key=uuid4(),
            )

        self.assertIn("btw", str(ctx.exception))

    def test_zonder_fooi_knop_weigert(self) -> None:
        """Zonder vastgelegde rekening zou de fooi stil als omzet landen."""
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            add_tip_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                amount=Decimal("2.00"),
                idempotency_key=uuid4(),
            )

    def test_fooi_komt_op_de_rekening(self) -> None:
        self._fooi_knop()
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        voor = order.total

        add_tip_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            amount=Decimal("2.50"),
            idempotency_key=uuid4(),
        )

        order.refresh_from_db()
        self.assertEqual(order.total, voor + Decimal("2.50"))
        self.assertEqual(order.lines.count(), 2)

    def test_fooi_op_een_vrije_tafel_weigert(self) -> None:
        self._fooi_knop()

        with self.assertRaises(TableError):
            add_tip_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                amount=Decimal("2.50"),
                idempotency_key=uuid4(),
            )

    def test_negatieve_fooi_weigert(self) -> None:
        self._fooi_knop()
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            add_tip_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                amount=Decimal("-1.00"),
                idempotency_key=uuid4(),
            )


class TafelBonEnOverzichtTests(_TafelFixtureMixin, MadeFlowTestCase):
    """De bon aan tafel en het overzicht van wat er nog openstaat."""

    def setUp(self) -> None:
        super().setUp()
        self.tafels = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1", "Tafel 2")
        )
        self.tafel, self.andere = self.tafels

    def test_bon_toont_de_regels_en_het_totaal(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=2)
        )

        bon = table_receipt(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.assertEqual(bon["tafel"], "Tafel 1")
        self.assertEqual(bon["totaal"], str(order.total))
        self.assertEqual(len(bon["regels"]), 1)
        self.assertFalse(bon["gemaild"])

    def test_bon_mailen_legt_het_adres_vast(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        bon = table_receipt(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, email="gast@example.com"
        )

        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        assert order is not None
        self.assertTrue(bon["gemaild"])
        self.assertEqual(order.receipt_email, "gast@example.com")

    def test_bon_van_een_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            table_receipt(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

    def test_overzicht_toont_alleen_wat_openstaat(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        overzicht = open_tables_overview(tenant=self.tenant)

        self.assertEqual(len(overzicht), 1)
        self.assertEqual(overzicht[0]["naam"], "Tafel 1")

    def test_overzicht_toont_wat_er_nog_binnen_moet_komen(self) -> None:
        """Bij de dagafsluiting telt het openstaande bedrag, niet het ordertotaal."""
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=4)
        )
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )

        [rij] = open_tables_overview(tenant=self.tenant)

        self.assertEqual(rij["bedrag"], str(order.total - Decimal("5.00")))

    def test_overzicht_is_leeg_na_afrekenen(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())
        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")

        self.assertEqual(open_tables_overview(tenant=self.tenant), [])


class TafelDagomzetCorrectieTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Het contract van de dagomzet-correctie bij het corrigeren van tafelregels."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1")
        )

    def test_correctie_boekt_het_verschil_en_niet_de_voor_stand(self) -> None:
        """De hook boekt wat je meegeeft er bovenop; dat moeten delta's zijn.

        Een tafel-order hangt normaal niet aan een dagomzet (payment_method
        `not_paid` valt buiten de selectie), maar het contract moet kloppen: geef
        je de voor-stand mee in plaats van het verschil, dan boekt de correctie
        de hele rekening nog een keer.
        """
        from orders.models import DailyRevenue

        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=4)
        )
        regel = order.lines.first()
        assert regel is not None
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=timezone.localdate(),
            total_excl_vat=order.total - (order.total_tax or Decimal("0.00")),
            lines_excl_vat=sum(ln.total_price for ln in order.lines.all()),
            total_vat=order.total_tax or Decimal("0.00"),
            total_incl_vat=order.total,
            order_count=1,
        )
        dr.mark_synced("ext-tafel")
        Order.objects.filter(pk=order.pk).update(daily_revenue=dr)
        order.refresh_from_db()
        stuksprijs_incl = order.total / 4

        edit_table_lines(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=[{"line_id": regel.pk, "quantity": 5}],
        )

        correctie = DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True).first()
        assert correctie is not None
        # Een stuk erbij, niet de hele rekening nog een keer.
        self.assertEqual(correctie.total_incl_vat, stuksprijs_incl)


class TafelWebhookAfrondingTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Wat de webhook doet als het geld over de pinterminal binnenkomt."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1")
        )

    def test_betaling_over_de_terminal_wordt_echte_omzet(self) -> None:
        """De tafel-order staat op not_paid; die methode kent de dagomzet niet.

        Zonder omzetten valt een verkoop die over de pinterminal betaald is
        buiten de dagomzet en de boekhouding: `generate_daily_revenue` selecteert
        op mollie/bitcoin/cod/contant/pin.
        """
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        self.assertEqual(order.payment_method, "not_paid")

        finish_table_after_payment(order)

        order.refresh_from_db()
        # mollie, want een POS-betaling settelt via de Mollie-payout (net als
        # bij een afhaal-order in kassa/services/pin_sale.py).
        self.assertEqual(order.payment_method, "mollie")
        self.assertFalse(order.at_open_table)
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_een_al_geboekte_methode_blijft_staan(self) -> None:
        """Kwam het geld anders binnen, dan overschrijft de tafel dat niet."""
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        Order.objects.filter(pk=order.pk).update(payment_method="contant")
        order.refresh_from_db()

        finish_table_after_payment(order)

        order.refresh_from_db()
        self.assertEqual(order.payment_method, "contant")
