"""Tests voor de tafelplan-service (horeca-prototype).

Dekt het tekenen van de zaal en het bestellen eraan: een tafel openen als echte
order die nog geen omzet is, bijbestellen zonder dat de tafel verdwijnt, en
afrekenen dat de tafel weer vrijgeeft.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.utils import timezone

from core.constants import REVENUE_PAYMENT_METHODS
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from kassa.models import FLOOR_WIDTH, TABLE_SIZE_DEFAULT, Table
from kassa.services.tafel_standaardrij import ensure_default_tables
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    edit_table_lines,
    list_tables,
    move_table,
    open_table,
    release_table,
    save_floor_plan,
    settle_table,
    table_state,
)
from orders.models import Order
from products.models import Product, ProductPrice


class _TafelFixtureMixin:
    """Eén product van EUR 3,00 en een getekende zaal met twee tafels."""

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        self.product = Product.objects.create(
            tenant=self.tenant,  # type: ignore[attr-defined]
            name="Coupe Stracciatella",
            is_active=True,
            vat_category=self.vat_laag,  # type: ignore[attr-defined]
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,  # type: ignore[attr-defined]
            price=Decimal("3.00"),
        )

    def _plan(self, *namen: str) -> list[dict[str, Any]]:
        return [
            {
                "naam": naam,
                "pos_x": 100 + i * 200,
                "pos_y": 300,
                "shape": "rond",
                "seats": 2,
                "size_x": 110,
                "size_y": 110,
            }
            for i, naam in enumerate(namen)
        ]

    def _lines(self, qty: int = 2) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": qty}]


class FloorPlanTests(_TafelFixtureMixin, MadeFlowTestCase):
    def test_zaal_tekenen_maakt_tafels(self) -> None:
        tafels = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1", "Terras 1")
        )

        self.assertEqual(len(tafels), 2)
        self.assertEqual(
            sorted(t.naam for t in list_tables(tenant=self.tenant)), ["Tafel 1", "Terras 1"]
        )

    def test_tafel_verplaatsen_bewaart_dezelfde_tafel(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1"))

        verplaatst = save_floor_plan(
            tenant=self.tenant,
            actor=self.user,
            tafels=[
                {
                    "id": tafel.pk,
                    "naam": "Tafel 1",
                    "pos_x": 80,
                    "pos_y": 90,
                    "shape": "vierkant",
                    "seats": 4,
                    "size_x": 160,
                    "size_y": 90,
                }
            ],
        )

        self.assertEqual(verplaatst[0].pk, tafel.pk)
        self.assertEqual((verplaatst[0].size_x, verplaatst[0].size_y), (160, 90))
        self.assertEqual((verplaatst[0].pos_x, verplaatst[0].pos_y), (80, 90))
        self.assertEqual(Table.objects.for_tenant(self.tenant).count(), 1)

    def test_weggelaten_tafel_verdwijnt(self) -> None:
        save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1", "Tafel 2")
        )

        save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1"))

        self.assertEqual([t.naam for t in list_tables(tenant=self.tenant)], ["Tafel 1"])

    def test_staat_van_een_vrije_tafel(self) -> None:
        save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Terras 2"))

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(staat["naam"], "Terras 2")
        self.assertFalse(staat["bezet"])
        self.assertEqual(staat["bedrag"], "0.00")
        self.assertEqual(staat["regels"], 0)

    def test_bezette_tafel_verwijderen_weigert(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1"))
        open_table(tenant=self.tenant, actor=self.user, table_id=tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            save_floor_plan(tenant=self.tenant, actor=self.user, tafels=[])

        self.assertEqual(Table.objects.for_tenant(self.tenant).count(), 1)


class TafelBestellenTests(_TafelFixtureMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 3")
        )

    def test_openen_maakt_echte_order_zonder_omzet(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        self.tafel.refresh_from_db()
        self.assertEqual(self.tafel.current_order_id, order.pk)
        # 2 x EUR 3,00 excl. + 9 procent btw; de engine is leidend voor het bedrag.
        self.assertEqual(order.total, Decimal("6.54"))
        # Een lopende tafel mag nooit als omzet meetellen: de betaalmethode
        # staat bewust buiten de dagomzet-selectie.
        self.assertEqual(order.payment_method, "not_paid")
        self.assertNotIn(order.payment_method, REVENUE_PAYMENT_METHODS)

    def test_tweede_keer_openen_weigert(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            open_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
            )

    def test_bijbestellen_verhoogt_totaal_en_tafel_blijft_bezet(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=self._lines(qty=1),
            idempotency_key=uuid4(),
        )

        order.refresh_from_db()
        self.tafel.refresh_from_db()
        self.assertEqual(order.total, Decimal("9.81"))
        self.assertEqual(self.tafel.current_order_id, order.pk)

    def test_bijbestellen_op_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=self._lines(),
                idempotency_key=uuid4(),
            )

    def test_afrekenen_maakt_tafel_vrij_en_boekt_omzet(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        order = settle_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
        )

        self.tafel.refresh_from_db()
        self.assertIsNone(self.tafel.current_order_id)
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "contant")
        self.assertEqual(order.amount_paid, Decimal("6.54"))
        self.assertIn(order.payment_method, REVENUE_PAYMENT_METHODS)

    def test_afrekenen_van_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            settle_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
            )

    def test_stil_minuten_loopt_op_met_de_tijd(self) -> None:
        """Een tafel waar een uur niets besteld is staat op 60 minuten."""
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())
        Table.objects.filter(pk=self.tafel.pk).update(
            last_order_at=timezone.now() - timedelta(hours=1)
        )
        self.tafel.refresh_from_db()

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(staat["stil_minuten"], 60)

    def test_staat_toont_bedrag_en_bezet(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertTrue(staat["bezet"])
        self.assertEqual(staat["bedrag"], "6.54")
        self.assertEqual(staat["regels"], 1)
        # Net geopend: de ring staat nog op nul.
        self.assertEqual(staat["stil_minuten"], 0)

    def test_afrekenen_van_een_geannuleerde_bestelling_weigert(self) -> None:
        """Buiten de kassa om geannuleerd: afrekenen kan niet meer, vrijgeven wel."""
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        Order.objects.filter(pk=order.pk).update(status="cancelled")

        with self.assertRaises(TableError):
            settle_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
            )

    def test_vrijgeven_maakt_een_vastgelopen_tafel_weer_bruikbaar(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        Order.objects.filter(pk=order.pk).update(status="cancelled")

        vrij = release_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.assertIsNone(vrij.current_order_id)
        self.assertFalse(vrij.is_bezet)

    def test_vrijgeven_van_een_lopende_tafel_weigert(self) -> None:
        """Anders zou je geld uit beeld laten verdwijnen."""
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            release_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

    def test_vrijgeven_van_een_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            release_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

    def test_stiltijd_komt_van_de_tafel_niet_van_de_order(self) -> None:
        """Een statuswissel op de order mag de wachttijd niet terugzetten."""
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())
        self.tafel.refresh_from_db()
        Table.objects.filter(pk=self.tafel.pk).update(
            last_order_at=timezone.now() - timedelta(minutes=25)
        )
        order_id = self.tafel.current_order_id
        assert order_id is not None
        Order.objects.filter(pk=order_id).update(updated_at=timezone.now())

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(staat["stil_minuten"], 25)

    def test_staat_zegt_of_een_tafel_afrekenbaar_is(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertTrue(staat["afrekenbaar"])

    def test_lopende_tafel_blijft_uit_de_bakkerslijst_en_productie(self) -> None:
        """Een tafel die nog loopt is geen bakwerk en geen af te geven bestelling."""
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        order.refresh_from_db()

        self.assertTrue(order.at_open_table)

    def test_afrekenen_haalt_de_tafel_vlag_weg(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        order = settle_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
        )

        order.refresh_from_db()
        self.assertFalse(order.at_open_table)

    def test_vrijgeven_haalt_de_tafel_vlag_ook_weg(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )
        Order.objects.filter(pk=order.pk).update(status="cancelled")

        release_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        order.refresh_from_db()
        self.assertFalse(order.at_open_table)


class TafelCorrectieTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Fouten aan tafel corrigeren en gezelschappen verhuizen."""

    def setUp(self) -> None:
        super().setUp()
        self.tafels = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 1", "Tafel 2")
        )
        self.tafel, self.andere = self.tafels

    def test_aantal_verlagen_verlaagt_het_totaal(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=3)
        )
        regel = order.lines.first()
        assert regel is not None

        res = edit_table_lines(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=[{"line_id": regel.pk, "quantity": 1}],
        )

        order.refresh_from_db()
        self.assertEqual(res["regels"], 1)
        self.assertEqual(order.lines.first().quantity, 1)  # type: ignore[union-attr]
        self.assertLess(order.total, Decimal("9.81"))

    def test_alle_regels_weghalen_weigert(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        with self.assertRaises(TableError):
            edit_table_lines(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=[])

    def test_regel_van_een_andere_tafel_weigert(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())
        vreemd = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.andere.pk, lines=self._lines()
        )
        vreemde_regel = vreemd.lines.first()
        assert vreemde_regel is not None

        with self.assertRaises(TableError):
            edit_table_lines(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=[{"line_id": vreemde_regel.pk, "quantity": 1}],
            )

    def test_gezelschap_verhuizen_naar_een_vrije_tafel(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines()
        )

        naar = move_table(
            tenant=self.tenant, actor=self.user, van_id=self.tafel.pk, naar_id=self.andere.pk
        )

        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertEqual(naar.current_order_id, order.pk)

    def test_verhuizen_naar_een_bezette_tafel_weigert(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.andere.pk, lines=self._lines()
        )

        with self.assertRaises(TableError):
            move_table(
                tenant=self.tenant, actor=self.user, van_id=self.tafel.pk, naar_id=self.andere.pk
            )

    def test_verhuizen_van_een_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            move_table(
                tenant=self.tenant, actor=self.user, van_id=self.tafel.pk, naar_id=self.andere.pk
            )


class StandaardrijTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Een bakkerij zonder getekende zaal krijgt zes tafels om mee te beginnen."""

    def test_lege_zaal_krijgt_zes_tafels(self) -> None:
        tafels = ensure_default_tables(tenant=self.tenant)

        self.assertEqual([t.naam for t in tafels], [f"Tafel {n}" for n in range(1, 7)])
        self.assertTrue(all(t.shape == "vierkant" and t.seats == 4 for t in tafels))
        self.assertTrue(all(not t.is_bezet for t in tafels))

    def test_de_tafels_liggen_op_een_rij_binnen_de_vloer(self) -> None:
        tafels = ensure_default_tables(tenant=self.tenant)

        ys = {t.pos_y for t in tafels}
        xs = sorted(t.pos_x for t in tafels)
        self.assertEqual(len(ys), 1, "een rij, dus allemaal dezelfde hoogte")
        self.assertEqual(len(set(xs)), 6, "geen twee tafels op dezelfde plek")
        halve = TABLE_SIZE_DEFAULT // 2
        for tafel in tafels:
            self.assertGreaterEqual(tafel.pos_x, halve)
            self.assertLessEqual(tafel.pos_x, FLOOR_WIDTH - halve)

    def test_tweede_aanroep_maakt_niets(self) -> None:
        eerst = ensure_default_tables(tenant=self.tenant)
        opnieuw = ensure_default_tables(tenant=self.tenant)

        self.assertEqual([t.pk for t in eerst], [t.pk for t in opnieuw])
        self.assertEqual(Table.objects.for_tenant(self.tenant).count(), 6)

    def test_een_getekende_zaal_blijft_zoals_hij_is(self) -> None:
        save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Terras 1"))

        tafels = ensure_default_tables(tenant=self.tenant)

        self.assertEqual([t.naam for t in tafels], ["Terras 1"])

    def test_aanmaken_schrijft_een_auditregel_en_de_tweede_keer_niet(self) -> None:
        ensure_default_tables(tenant=self.tenant)
        ensure_default_tables(tenant=self.tenant)

        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="standaardrij_aangemaakt"
            ).count(),
            1,
        )


class TafelLijstPayloadTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Wat de kolom "Open tafels" en de plattegrond per tafel te zien krijgen."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Terras 3")
        )

    def _extra(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("2.00")
        )
        return product

    def test_regels_kort_toont_aantal_en_naam(self) -> None:
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines())

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(staat["regels_kort"], ["2x Coupe Stracciatella"])
        self.assertEqual(staat["regels"], 1)

    def test_regels_kort_kapt_af_met_hoeveel_er_nog_onder_zit(self) -> None:
        lines = [{"product_id": self.product.pk, "quantity": 1}]
        lines += [{"product_id": self._extra(f"Extra {n}").pk, "quantity": 1} for n in range(5)]
        open_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=lines)

        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(len(staat["regels_kort"]), 5)
        self.assertEqual(staat["regels_kort"][-1], "+2 meer")
        self.assertEqual(staat["regels"], 6)

    def test_een_vrije_tafel_heeft_geen_regels(self) -> None:
        [staat] = [table_state(t) for t in list_tables(tenant=self.tenant)]

        self.assertEqual(staat["regels_kort"], [])
        self.assertEqual(staat["regels"], 0)

    def test_de_lijst_kost_een_vast_aantal_queries(self) -> None:
        """Geen N+1: de kolom ververst elke 30 seconden, ook met tien tafels."""
        tafels = save_floor_plan(
            tenant=self.tenant,
            actor=self.user,
            tafels=self._plan(*[f"Tafel {n}" for n in range(1, 11)]),
        )
        for tafel in tafels[:6]:
            open_table(tenant=self.tenant, actor=self.user, table_id=tafel.pk, lines=self._lines())

        # Tafels, hun regels (met product) en hun betalingen: drie queries,
        # ongeacht hoeveel tafels er open staan.
        with self.assertNumQueries(3):
            [table_state(t) for t in list_tables(tenant=self.tenant)]
