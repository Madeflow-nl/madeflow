"""Tests voor de pool-laag: het vak als volgorde, lenen, en de vlag als grendel."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import DoughPool, DoughPoolMember, Product
from products.services.availability import get_availability
from products.services.dough_hold import hold_dough
from products.services.dough_layer import (
    EigenBijdrage,
    dough_pool_layer,
    pool_state_for,
    vak_als_plafond_for,
)
from recipes.models import Recipe

DONDERDAG = date(2026, 9, 3)
VRIJDAG = date(2026, 9, 4)
ZATERDAG = date(2026, 9, 5)


def _dicht() -> dict[str, object]:
    return {"bakes": False, "kilos": "0", "serves": []}


def _schema(kilos: str, serves: list[int] | None = None) -> dict[str, object]:
    """Woensdag bakt voor donderdag en vrijdag."""
    schema: dict[str, object] = {str(i): _dicht() for i in range(1, 8)}
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": serves or [4, 5]}
    return schema


class _PoolLayerBase(MadeFlowTestCase):
    """Pot van 10 kg met twee broden van elk 1000 gram deeg (handmatig gewicht)."""

    KILOS = "10.000"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema(self.KILOS)
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")

    def _lid(self, naam: str, grams: str = "1000.00") -> Product:
        """Lid met een handmatig deeggewicht, zodat de som rond blijft."""
        product = Product.objects.create(name=naam, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal(grams),
        )
        return product

    def _verkoop(self, product: Product, aantal: int, dag: date) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=dag,
            fulfilment_type="pickup",
            status="completed",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )

    def _historie(self, product: Product, aantal: int, weken: int = 1) -> None:
        """Verkoop in het historie-venster, die de verdeling stuurt."""
        self._verkoop(product, aantal, DONDERDAG - timedelta(weeks=weken))

    def _laag(self, product: Product) -> tuple[str, int, int, date, date] | None:
        return dough_pool_layer(product, DONDERDAG, self.tenant)

    def _beschikbaar(self, product: Product) -> int:
        laag = self._laag(product)
        assert laag is not None
        _kind, cap, ordered, _start, _eind = laag
        return cap - ordered


class VakIsVolgordeTests(_PoolLayerBase):
    """Het vak begrenst niet: elk lid ziet de vrije pot (productowner, 10 dec 2026).

    Tot 10 dec gold "zachte schotten": binnen het eigen vak was het vak het
    plafond. Zie ``products/tests/test_services_dough_vak_volgorde.py`` voor het
    Kerststol-scenario dat dat ontwerp liet vallen.
    """

    def setUp(self) -> None:
        super().setUp()
        # Gelijke historie: een vak van 5 broden elk. Dat vak telt niet meer.
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)

    def test_ieder_ziet_de_hele_vrije_pot(self) -> None:
        self.assertEqual(self._beschikbaar(self.brood), 10)
        self.assertEqual(self._beschikbaar(self.pistolet), 10)

    def test_binnen_het_vak_telt_toch_de_pot(self) -> None:
        """Twee verkocht van een vak van vijf: nog acht, niet drie."""
        self._verkoop(self.brood, 2, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 8)
        self.assertEqual(self._beschikbaar(self.pistolet), 8)

    def test_geen_sprong_meer_bij_een_leeg_vak(self) -> None:
        """Vroeger "nog 1" en daarna "nog 5"; nu loopt de teller gewoon af."""
        self._verkoop(self.brood, 4, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 6)
        self._verkoop(self.brood, 1, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 5)

    def test_hele_pot_op_geeft_nul_en_niet_negatief(self) -> None:
        self._verkoop(self.brood, 10, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 0)
        self.assertEqual(self._beschikbaar(self.pistolet), 0)

    def test_meer_dan_de_pot_geeft_nog_steeds_nul(self) -> None:
        """Kan alleen via een gat elders; de laag mag nooit negatief worden."""
        self._verkoop(self.brood, 14, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 0)
        self.assertEqual(self._beschikbaar(self.pistolet), 0)

    def test_lenen_van_de_ander_verkleint_wat_die_ander_nog_kan(self) -> None:
        """De pot is fysiek: wie leent, neemt het van een ander weg."""
        self._verkoop(self.brood, 8, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 2)
        self.assertEqual(self._beschikbaar(self.pistolet), 2)

    def test_eigen_ruimte_wint_het_nooit_van_een_lege_pot(self) -> None:
        self._verkoop(self.pistolet, 10, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 0)

    def test_de_hele_afhaalreeks_telt_mee(self) -> None:
        """Donderdag en vrijdag komen uit dezelfde bak en delen de kilo's."""
        self._verkoop(self.brood, 4, VRIJDAG)
        self.assertEqual(self._beschikbaar(self.brood), 6)

    def test_verkoop_buiten_het_venster_telt_niet_mee(self) -> None:
        self._verkoop(self.brood, 4, ZATERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 10)


class RetailEnB2BGelijkTests(_PoolLayerBase):
    """Sinds het vak een volgorde is, zien retail en B2B hetzelfde getal."""

    def setUp(self) -> None:
        super().setUp()
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)

    def _b2b_beschikbaar(self, product: Product) -> int:
        laag = dough_pool_layer(product, DONDERDAG, self.tenant, vak_als_plafond=False)
        assert laag is not None
        _kind, cap, ordered, _start, _eind = laag
        return cap - ordered

    def test_b2b_ziet_de_vrije_bak(self) -> None:
        self.assertEqual(self._b2b_beschikbaar(self.brood), 10)
        self.assertEqual(self._beschikbaar(self.brood), 10)

    def test_b2b_plafond_zakt_mee_met_verbruik(self) -> None:
        """Wat er al besteld is (door wie dan ook) gaat ook van het B2B-plafond af."""
        self._verkoop(self.pistolet, 4, DONDERDAG)
        self.assertEqual(self._b2b_beschikbaar(self.brood), 6)
        self.assertEqual(self._beschikbaar(self.brood), 6)


class VakAlsPlafondVoorTests(_PoolLayerBase):
    """De klant-regel blijft bestaan, al begrenst het vak sinds 10 dec niets meer."""

    def test_regels(self) -> None:
        class _Cat:
            def __init__(self, slug: str) -> None:
                self.slug = slug

        class _Klant:
            def __init__(self, cat: _Cat | None) -> None:
                self.price_category = cat

        self.assertTrue(vak_als_plafond_for(None))
        self.assertTrue(vak_als_plafond_for(_Klant(None)))
        self.assertTrue(vak_als_plafond_for(_Klant(_Cat("retail"))))
        self.assertFalse(vak_als_plafond_for(_Klant(_Cat("wholesale"))))
        self.assertFalse(vak_als_plafond_for(_Klant(_Cat("horeca"))))


class ZonderHistorieTests(_PoolLayerBase):
    """Een deel van nul mag nooit onverkoopbaar betekenen."""

    def test_lid_zonder_historie_kan_meteen_lenen(self) -> None:
        """Zijn eigen vak is per definitie leeg, dus de vrije pot is voor hem."""
        self._historie(self.brood, 10)
        self.assertEqual(self._beschikbaar(self.pistolet), 10)

    def test_niemand_historie_laat_iedereen_de_hele_pot_zien(self) -> None:
        self.assertEqual(self._beschikbaar(self.brood), 10)
        self.assertEqual(self._beschikbaar(self.pistolet), 10)

    def test_nieuw_product_blijft_bestelbaar_naast_een_drukke_buur(self) -> None:
        self._historie(self.brood, 100)
        self._verkoop(self.brood, 3, DONDERDAG)
        self.assertGreater(self._beschikbaar(self.pistolet), 0)


class GeenLaagTests(_PoolLayerBase):
    """Elke reden om niet mee te doen geeft None, nooit een plafond van nul."""

    def test_vlag_uit_geeft_geen_laag(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertIsNone(self._laag(self.brood))

    def test_product_zonder_lidmaatschap_krijgt_geen_laag(self) -> None:
        los = Product.objects.create(name="Taart", tenant=self.tenant, weight_grams=500)
        self.assertIsNone(dough_pool_layer(los, DONDERDAG, self.tenant))

    def test_inactieve_pot_geeft_geen_laag(self) -> None:
        self.pool.is_active = False
        self.pool.save(update_fields=["is_active"])
        self.assertIsNone(self._laag(self.brood))

    def test_dag_zonder_bak_geeft_geen_laag(self) -> None:
        self.assertIsNone(dough_pool_layer(self.brood, ZATERDAG, self.tenant))

    def test_onweegbaar_product_geeft_geen_laag(self) -> None:
        """Geen gewicht is een inrichtingsfout, geen stille nul."""
        naamloos = Product.objects.create(name="Taart", tenant=self.tenant)
        DoughPoolMember.objects.create(pool=self.pool, product=naamloos, tenant=self.tenant)
        self.assertIsNone(dough_pool_layer(naamloos, DONDERDAG, self.tenant))


class LaagContractTests(_PoolLayerBase):
    """De laag past in het bestaande tuple-contract van de engine."""

    def test_vorm_en_venster(self) -> None:
        self._historie(self.brood, 10)
        laag = self._laag(self.brood)
        assert laag is not None
        kind, cap, ordered, start, eind = laag
        self.assertEqual(kind, "pool")
        self.assertEqual((start, eind), (DONDERDAG, VRIJDAG))
        self.assertEqual(ordered, 0)
        self.assertEqual(cap, 10)

    def test_besteld_staat_los_van_de_capaciteit(self) -> None:
        """Het edit-pad mag ``besteld`` verlagen, dus het staat apart in het tuple."""
        self._historie(self.brood, 10)
        self._verkoop(self.brood, 3, DONDERDAG)
        laag = self._laag(self.brood)
        assert laag is not None
        _kind, cap, ordered, _start, _eind = laag
        self.assertEqual(ordered, 3)
        self.assertEqual(cap - ordered, 7)


class EngineIntegratieTests(_PoolLayerBase):
    """De laag doet mee in get_availability, en de strengste laag wint."""

    def test_pot_begrenst_de_beschikbaarheid(self) -> None:
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)
        self.assertEqual(get_availability(self.brood, DONDERDAG, self.tenant), 10)

    def test_strenger_productplafond_wint_van_de_pot(self) -> None:
        """De kilo's zijn het dak; een plafond eronder mag strenger zijn."""
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)
        self.brood.daily_capacity = 4
        self.brood.save(update_fields=["daily_capacity"])
        self.assertEqual(get_availability(self.brood, DONDERDAG, self.tenant), 4)

    def test_ruimer_productplafond_wint_niet_van_de_pot(self) -> None:
        """Beslissing 3: een plafond kan alleen strenger zijn, nooit ruimer."""
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)
        self.brood.daily_capacity = 999
        self.brood.save(update_fields=["daily_capacity"])
        self.assertEqual(get_availability(self.brood, DONDERDAG, self.tenant), 10)


class VlagUitRegressieTests(MadeFlowTestCase):
    """Met de vlag uit gedragen de bestaande lagen zich exact als voorheen."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Deeg")
        self.product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, weight_grams=800, recipe=self.recipe
        )

    def test_zonder_pot_geen_plafond(self) -> None:
        self.assertIsNone(get_availability(self.product, DONDERDAG, self.tenant))

    def test_dagplafond_blijft_leidend(self) -> None:
        self.product.daily_capacity = 12
        self.product.save(update_fields=["daily_capacity"])
        self.assertEqual(get_availability(self.product, DONDERDAG, self.tenant), 12)

    def test_pot_met_vlag_uit_verandert_niets(self) -> None:
        """De pot staat er, maar de vlag uit betekent: gedraag je als vroeger."""
        pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("1.000")
        )
        DoughPoolMember.objects.create(pool=pool, product=self.product, tenant=self.tenant)
        self.product.daily_capacity = 12
        self.product.save(update_fields=["daily_capacity"])

        self.assertFalse(self.tenant.dough_pool_enabled)
        self.assertEqual(get_availability(self.product, DONDERDAG, self.tenant), 12)

    def test_zelfde_pot_met_vlag_aan_grijpt_wel_in(self) -> None:
        """Bewijst dat de vorige test niet groen is omdat de pot niets doet."""
        pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("1.000")
        )
        DoughPoolMember.objects.create(pool=pool, product=self.product, tenant=self.tenant)
        self.product.daily_capacity = 12
        self.product.save(update_fields=["daily_capacity"])
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])

        # 1 kg pot, 913,92 g per brood: er past er maar een.
        self.assertEqual(get_availability(self.product, DONDERDAG, self.tenant), 1)


class PoolStateTests(_PoolLayerBase):
    """De vrije ruimte in de pot: de kilo's min wat alle leden samen bestelden.

    Bewust zonder de zachte schotten: die verdelen alleen wie waar eerst recht
    op heeft. Voor de vraag "past deze hele bestelling nog in de bak" telt de
    fysieke ruimte, en die is voor alle leden dezelfde.
    """

    def test_lege_pot_geeft_alle_kilos_vrij(self) -> None:
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.pool_name, "Wit basisdeeg")
        self.assertEqual(staat.remaining_grams, Decimal("10000.000"))
        self.assertEqual(staat.grams_per_piece[self.brood.pk], Decimal("1000.00"))

    def test_verbruik_van_alle_leden_gaat_eraf(self) -> None:
        self._verkoop(self.brood, 6, DONDERDAG)
        self._verkoop(self.pistolet, 2, DONDERDAG)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal("2000.000"))

    def test_overvolle_pot_zakt_niet_onder_nul(self) -> None:
        """Een handmatig verlaagde bak mag geen negatieve ruimte opleveren."""
        self._verkoop(self.brood, 12, DONDERDAG)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal(0))

    def test_dag_zonder_bak_geeft_geen_staat(self) -> None:
        """Geen venster is geen plafond, geen plafond van nul."""
        self.assertIsNone(pool_state_for(self.pool, ZATERDAG, self.tenant))

    def test_vlag_uit_geeft_geen_staat(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertIsNone(pool_state_for(self.pool, DONDERDAG, self.tenant))


class EigenDeegKomtTerugInDeJuisteBakTest(_PoolLayerBase):
    """Bij het bewerken van een order komt haar deeg vrij, maar niet overal.

    Woensdag bakt 10 kg voor donderdag en vrijdag; donderdag komt er nog 4 kg
    bij, alleen voor donderdag. Een order die op donderdag staat geeft dus
    donderdagdeeg terug, en dat kan de vrijdag niet bedienen.
    """

    def setUp(self) -> None:
        super().setUp()
        schema = _schema(self.KILOS)
        schema["4"] = {"bakes": True, "kilos": "4.000", "serves": [4]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])

    def test_donderdagdeeg_komt_niet_vrij_voor_vrijdag(self) -> None:
        self._verkoop(self.brood, 4, DONDERDAG)  # 4 kg uit de donderdagbijbak
        self._verkoop(self.brood, 10, VRIJDAG)  # 10 kg: de woensdagbak is vol

        vrij = pool_state_for(self.pool, VRIJDAG, self.tenant)
        assert vrij is not None
        self.assertEqual(vrij.remaining_grams, Decimal(0))

        eigen = EigenBijdrage(date=DONDERDAG, qty_per_root={self.brood.pk: 4})
        met_aftrek = pool_state_for(self.pool, VRIJDAG, self.tenant, eigen=eigen)
        assert met_aftrek is not None
        self.assertEqual(met_aftrek.remaining_grams, Decimal(0))

    def test_eigen_deeg_op_dezelfde_dag_komt_wel_vrij(self) -> None:
        self._verkoop(self.brood, 10, VRIJDAG)

        eigen = EigenBijdrage(date=VRIJDAG, qty_per_root={self.brood.pk: 10})
        met_aftrek = pool_state_for(self.pool, VRIJDAG, self.tenant, eigen=eigen)
        assert met_aftrek is not None
        self.assertEqual(met_aftrek.remaining_grams, Decimal(10000))


class PotBlijftBinnenDeDagTest(_PoolLayerBase):
    """Een afhaaldag ziet alleen de bakken die hem bedienen.

    Woensdag bakt 10 kg voor donderdag en vrijdag; donderdag komt er 4 kg bij,
    alleen voor donderdag. De vrijdag mag die bijbak dus niet beloven.
    """

    def setUp(self) -> None:
        super().setUp()
        schema = _schema(self.KILOS)
        schema["4"] = {"bakes": True, "kilos": "4.000", "serves": [4]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])
        self._historie(self.brood, 10)
        self._historie(self.pistolet, 10)

    def test_vrijdag_ziet_alleen_de_woensdagbak(self) -> None:
        for product in (self.brood, self.pistolet):
            laag = dough_pool_layer(product, VRIJDAG, self.tenant)
            assert laag is not None
            self.assertEqual(laag[1], 10)

    def test_donderdag_ziet_de_bijbak_er_wel_bij(self) -> None:
        for product in (self.brood, self.pistolet):
            laag = dough_pool_layer(product, DONDERDAG, self.tenant)
            assert laag is not None
            self.assertEqual(laag[1], 14)


class HoldRaaktAlleenZijnEigenDagTest(_PoolLayerBase):
    """Een hold hangt aan de afhaaldag, dus aan de bak die die dag draagt.

    Woensdag bakt 10 kg voor donderdag en vrijdag; donderdag komt er 4 kg bij,
    alleen voor donderdag. Wie donderdagdeeg vasthoudt, raakt de vrijdag niet:
    dat deeg komt uit de donderdagbijbak, en die bedient vrijdag niet.
    """

    def setUp(self) -> None:
        super().setUp()
        schema = _schema(self.KILOS)
        schema["4"] = {"bakes": True, "kilos": "4.000", "serves": [4]}
        self.pool.bake_schedule = schema
        self.pool.save(update_fields=["bake_schedule"])

    def test_een_hold_op_donderdag_laat_de_vrijdagteller_staan(self) -> None:
        vooraf = dough_pool_layer(self.brood, VRIJDAG, self.tenant)
        assert vooraf is not None

        hold_dough(self.tenant, self.pool.pk, DONDERDAG, "iemand-anders", Decimal("4000"))

        erna = dough_pool_layer(self.brood, VRIJDAG, self.tenant)
        assert erna is not None
        self.assertEqual(erna[1], vooraf[1])

    def test_een_hold_op_donderdag_verlaagt_de_donderdagteller_wel(self) -> None:
        vooraf = dough_pool_layer(self.brood, DONDERDAG, self.tenant)
        assert vooraf is not None

        hold_dough(self.tenant, self.pool.pk, DONDERDAG, "iemand-anders", Decimal("4000"))

        erna = dough_pool_layer(self.brood, DONDERDAG, self.tenant)
        assert erna is not None
        self.assertEqual(erna[1], vooraf[1] - 4)


class SplitParentTests(_PoolLayerBase):
    """Een gesplitste bestelling trekt een keer deeg uit de pot, niet twee keer.

    De parent houdt zijn regels als audit-spoor; alleen de kinderen zijn echte
    bestellingen (docs/reference/ORDER_SPLIT_INVARIANTS.md).
    """

    def _gesplitste_verkoop(self, product: Product, aantal: int, dag: date) -> None:
        self._verkoop(product, aantal, dag)
        parent = Order.objects.filter(tenant=self.tenant).latest("pk")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        self._verkoop(product, aantal, dag)
        kind = Order.objects.filter(tenant=self.tenant).latest("pk")
        kind.split_parent = parent
        kind.save(update_fields=["split_parent"])

    def test_split_parent_telt_niet_mee_alleen_zijn_kinderen(self) -> None:
        self._historie(self.brood, 10)
        self._gesplitste_verkoop(self.brood, 3, DONDERDAG)
        laag = self._laag(self.brood)
        assert laag is not None
        _kind, cap, ordered, _start, _eind = laag
        self.assertEqual(ordered, 3)
        self.assertEqual(cap - ordered, 7)

    def test_de_muur_bij_het_afrekenen_telt_de_parent_ook_niet(self) -> None:
        self._gesplitste_verkoop(self.brood, 3, DONDERDAG)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal("7000.000"))


class ExtraRijTests(_PoolLayerBase):
    """De extra-rij uit de matrix (winkelvoorraad) is deeg uit dezelfde pot.

    De bakker bakt de extra bovenop de bestellingen; telt de pot hem niet, dan
    belooft de webshop broden die er niet meer zijn.
    """

    def _extra(self, product: Product, aantal: int, dag: date) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=dag, quantity=aantal
        )

    def test_extra_rij_verlaagt_de_teller(self) -> None:
        self._historie(self.brood, 10)
        self._extra(self.brood, 4, DONDERDAG)
        laag = self._laag(self.brood)
        assert laag is not None
        _kind, cap, ordered, _start, _eind = laag
        self.assertEqual(ordered, 4)
        self.assertEqual(cap - ordered, 6)

    def test_extra_rij_telt_in_de_muur_bij_afrekenen(self) -> None:
        self._extra(self.brood, 4, DONDERDAG)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal("6000.000"))

    def test_extra_op_dag_buiten_venster_telt_niet(self) -> None:
        """Zaterdag komt uit geen enkele bak van deze pot: die extra hoort hier niet."""
        self._historie(self.brood, 10)
        self._extra(self.brood, 4, ZATERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 10)

    def test_extra_van_een_variant_telt_op_het_lid(self) -> None:
        variant = Product.objects.create(
            name="Desembrood groot", tenant=self.tenant, parent=self.brood
        )
        self._extra(variant, 4, DONDERDAG)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal("6000.000"))

    def test_weekend_extra_duwt_de_pot_over_het_randje(self) -> None:
        """Regressie-anker: pot 95 kg, 81 kg besteld, 20,5 kg extra, teller 0.

        Naar rato in de testpot van 10 kg: 8 besteld plus 3 extra is 11 kg op
        een pot van 10. Vóór deze fix toonde de webshop hier nog 2 broden.
        """
        self._historie(self.brood, 10)
        self._verkoop(self.brood, 8, DONDERDAG)
        self._extra(self.brood, 3, DONDERDAG)
        self.assertEqual(self._beschikbaar(self.brood), 0)
        staat = pool_state_for(self.pool, DONDERDAG, self.tenant)
        assert staat is not None
        self.assertEqual(staat.remaining_grams, Decimal(0))
