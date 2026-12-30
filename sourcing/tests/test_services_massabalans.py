"""Tests voor de massabalans-service (sourcing C8a).

Hoeksteen = de kassa-valkuil: een afgeronde (kassa/completed) order telt mee in
het verbruik. Verbruik draait op REVENUE_STATUSES (productie + completed), niet op
PRODUCTION_STATUSES; deze test bewaakt dat dichtgetraced gat.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from production.models import StockProduction
from production.services._production import get_production_context
from production.services.preparation import compute_product_calculation_bundle
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.bereken import Bestelling, verliesfactor
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.recipe_calc import calculate, resolve_recipe_loss
from sourcing.models import (
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    Voorraadtelling,
)
from sourcing.services.massabalans import (
    DriftStatus,
    MassabalansRegel,
    compute_massabalans,
    geproduceerde_aantallen,
    grammen_per_ingredient,
    massabalans_doelen,
)
from sourcing.services.massabalans_productie import (
    Dagdelen,
    gebakken_per_dag,
    gebakken_per_dag_delen,
    hele_eenheden,
    vertrokken_grondstof,
)

# Periode rond de bevroren "vandaag" (2026-05-06, FrozenTimeMixin).
PERIODE_START = date(2026, 5, 1)
PERIODE_END = date(2026, 5, 31)
IN_PERIODE = date(2026, 5, 6)


class MassabalansTestMixin:
    """Bouwt een bio-ingredient + recept + product zodat verbruik doorrekenbaar is.

    Wordt naast ``MadeFlowTestCase``/``TwoTenantTestCase`` ingemengd; de annotaties
    hieronder spiegelen die base-fixtures zodat de helpers type-checken.
    """

    tenant: Tenant
    customer: Customer
    vat_laag: VatCategory
    bio_ingredient: Ingredient
    recipe: Recipe
    product: Product

    def _maak_bio_product(self) -> None:
        self.bio_ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Bio Tarwebloem T65",
            is_organic=True,
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Bio Desembrood",
            final_weight=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bio_ingredient,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Bio Desembrood",
            sku="BIO001",
            is_active=True,
            weight_grams=1000,
            recipe=self.recipe,
            vat_category=self.vat_laag,
        )

    def _verwacht_verbruik_g(self, qty: int) -> Decimal:
        """Wat de calc-engine voor dit product bij deze hoeveelheid oplevert (per ingredient).

        Verbruik telt het verlies mee: het recept heeft geen eigen instelling, dus
        volgt het de tenant-default-cascade (resolve_recipe_loss), gelijk aan de code.
        """
        production_loss, bake_loss = resolve_recipe_loss(self.recipe)
        result = calculate(
            recipe=self.recipe,
            quantity=qty,
            stuksgewicht=Decimal("1000"),
            production_loss=production_loss,
            bake_loss=bake_loss,
        )
        return sum(
            (ing.grams for comp in result.components for ing in comp.ingredients),
            Decimal("0"),
        )

    def _order(self, qty: int, status: str, production_date: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status=status,
            production_date=production_date,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )
        return order

    def _levering(
        self,
        hoeveelheid: Decimal | None,
        eenheid: str,
        leveringsdatum: date,
        *,
        status: str = LeveringStatus.BEVESTIGD,
        is_organic: bool = True,
        ingredient: Ingredient | None = None,
        netto_gewicht_g: Decimal | None = None,
        inhoud_per_stuk: Decimal | None = None,
    ) -> Levering:
        supplier, _ = Supplier.objects.get_or_create(tenant=self.tenant, name="Bio Molen BV")
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            leveringsdatum=leveringsdatum,
            status=status,
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=ingredient or self.bio_ingredient,
            ruwe_naam="Tarwebloem",
            hoeveelheid=hoeveelheid,
            eenheid=eenheid,
            is_organic=is_organic,
            netto_gewicht_g=netto_gewicht_g,
            inhoud_per_stuk=inhoud_per_stuk,
        )
        return levering

    def _nulpunt(self, ingredient: Ingredient | None = None, gram: str = "0") -> None:
        """Een telling op de dag vóór de periode: het begin waar de massabalans vanaf rekent."""
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=ingredient or self.bio_ingredient,
            teldatum=date(2026, 4, 30),
            getelde_hoeveelheid=Decimal(gram),
        )

    def _regel(self, regels: list[MassabalansRegel], ingredient_id: int) -> MassabalansRegel:
        return next(r for r in regels if r.ingredient_id == ingredient_id)


class ComputeMassabalansTests(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    # ── HOEKSTEEN: kassa-valkuil ──────────────────────────────
    def test_kassa_completed_order_telt_mee_in_verbruik(self) -> None:
        """Een afgeronde (kassa) order telt mee in verbruik (REVENUE_STATUSES, niet PRODUCTION)."""
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertGreater(regel.verbruikt_g, Decimal("0"))
        self.assertEqual(regel.verbruikt_g, self._verwacht_verbruik_g(2))

    def test_geproduceerde_aantallen_telt_revenue_order(self) -> None:
        """De gedeelde produced-query (ook door de trace gebruikt) telt een REVENUE-order."""
        self._order(qty=4, status="completed", production_date=IN_PERIODE)

        aantallen = geproduceerde_aantallen(self.tenant, PERIODE_START, PERIODE_END)

        self.assertEqual(aantallen.get(self.product.id), 4)

    def test_geannuleerde_order_telt_niet_mee(self) -> None:
        """Tegenproef: een geannuleerde order (buiten REVENUE_STATUSES) telt niet mee."""
        self._order(qty=2, status="cancelled", production_date=IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.verbruikt_g, Decimal("0"))

    def test_stockproductie_telt_mee_in_verbruik(self) -> None:
        """Losse winkelvoorraad-productie (StockProduction) telt ook mee in verbruik."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=IN_PERIODE,
            quantity=3,
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.verbruikt_g, self._verwacht_verbruik_g(3))

    def test_verbruik_buiten_periode_telt_niet_mee(self) -> None:
        """Een order op productiedatum buiten de periode telt niet mee."""
        self._order(qty=5, status="completed", production_date=date(2026, 4, 1))

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.verbruikt_g, Decimal("0"))

    # ── Ingekocht ─────────────────────────────────────────────
    def test_ingekocht_som_in_grammen(self) -> None:
        """Een bevestigde levering van 25 kg -> 25000 g ingekocht."""
        self._levering(Decimal("25"), "kg", IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("25000"))
        self.assertTrue(regel.meetbaar)

    def test_concept_levering_telt_niet_mee(self) -> None:
        """Alleen BEVESTIGDE leveringen tellen; een concept telt niet als ingekocht."""
        self._levering(Decimal("25"), "kg", IN_PERIODE, status=LeveringStatus.CONCEPT)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("0"))

    def test_verwacht_is_ingekocht_min_verbruikt(self) -> None:
        """Met een nulpunt-telling vóór de periode: verwacht_g = 0 + ingekocht_g - verbruikt_g."""
        self._nulpunt()
        self._levering(Decimal("25"), "kg", IN_PERIODE)
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        assert regel.verwacht_g is not None
        self.assertEqual(regel.verwacht_g, regel.ingekocht_g - regel.verbruikt_g)

    # ── Drift / telling ───────────────────────────────────────
    def test_drift_is_geteld_min_verwacht(self) -> None:
        """drift_g = geteld_g - verwacht_g (telling is het ijkpunt)."""
        self._nulpunt()
        self._levering(Decimal("25"), "kg", IN_PERIODE)  # 25000 g ingekocht
        self._order(qty=2, status="completed", production_date=IN_PERIODE)
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.bio_ingredient,
            teldatum=IN_PERIODE,
            getelde_hoeveelheid=Decimal("20000"),
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.geteld_g, Decimal("20000"))
        assert regel.verwacht_g is not None and regel.drift_g is not None
        self.assertEqual(regel.drift_g, Decimal("20000") - regel.verwacht_g)

    def test_geen_telling_geeft_geen_drift(self) -> None:
        """Zonder telling in de periode: geteld_g en drift_g zijn None (niets verzonnen)."""
        self._levering(Decimal("25"), "kg", IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertIsNone(regel.geteld_g)
        self.assertIsNone(regel.drift_g)

    def test_laatste_telling_in_periode_wint(self) -> None:
        """Bij meerdere tellingen telt de laatste (op teldatum) als ijkpunt."""
        self._levering(Decimal("25"), "kg", IN_PERIODE)
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.bio_ingredient,
            teldatum=date(2026, 5, 3),
            getelde_hoeveelheid=Decimal("18000"),
        )
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.bio_ingredient,
            teldatum=date(2026, 5, 20),
            getelde_hoeveelheid=Decimal("22000"),
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.geteld_g, Decimal("22000"))

    # ── Niet-massa-eenheid: fail-closed ───────────────────────
    def test_niet_massa_eenheid_is_niet_meetbaar(self) -> None:
        """Een levering in 'stuks' is niet naar grammen te brengen -> meetbaar=False, geen drift."""
        self._levering(Decimal("10"), "stuks", IN_PERIODE)
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertFalse(regel.meetbaar)
        self.assertIsNone(regel.verwacht_g)
        self.assertIsNone(regel.drift_g)

    # ── Netto-gewicht (C3): stuks -> kg via bevestigd netto ────
    def test_bevestigd_netto_op_stuks_telt_mee(self) -> None:
        """HOEKSTEEN: 12 stuks x 25kg met bevestigd netto=300000 g -> 300 kg telt mee."""
        self._levering(Decimal("12"), "stuks", IN_PERIODE, netto_gewicht_g=Decimal("300000"))

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("300000"))
        self.assertTrue(regel.meetbaar)

    def test_stuks_met_onbevestigde_hint_blijft_niet_meetbaar(self) -> None:
        """Een stuks-regel met inhoud-hint maar netto=null telt NIET mee (hint is geen netto)."""
        self._levering(
            Decimal("12"),
            "stuks",
            IN_PERIODE,
            netto_gewicht_g=None,
            inhoud_per_stuk=Decimal("25"),
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("0"))
        self.assertFalse(regel.meetbaar)

    def test_puur_stuks_zonder_netto_is_niet_meetbaar(self) -> None:
        """Puur stuks (geen netto, geen massa-eenheid, geen hint) -> niet-meetbaar, geen getal."""
        self._levering(Decimal("10"), "stuks", IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("0"))
        self.assertFalse(regel.meetbaar)

    def test_kg_regel_zonder_netto_via_to_grams_regressie(self) -> None:
        """Regressie: een kg-regel zonder netto blijft via to_grams converteren (25 kg -> 25000 g)."""
        self._levering(Decimal("25"), "kg", IN_PERIODE, netto_gewicht_g=None)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, self.bio_ingredient.id)
        self.assertEqual(regel.ingekocht_g, Decimal("25000"))
        self.assertTrue(regel.meetbaar)

    # ── Bio-scope ─────────────────────────────────────────────
    def test_niet_bio_ingredient_buiten_scope(self) -> None:
        """Een niet-bio ingredient zonder bio-levering komt niet in de massabalans."""
        gewoon = Ingredient.objects.create(
            tenant=self.tenant, name="Gewone Suiker", is_organic=False
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertNotIn(gewoon.id, [r.ingredient_id for r in regels])

    def test_bio_via_leveringsregel_komt_in_scope(self) -> None:
        """Een niet-organic ingredient dat bio geleverd is (regel.is_organic) komt in scope."""
        gewoon = Ingredient.objects.create(tenant=self.tenant, name="Rogge", is_organic=False)
        self._levering(Decimal("10"), "kg", IN_PERIODE, is_organic=True, ingredient=gewoon)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        regel = self._regel(regels, gewoon.id)
        self.assertEqual(regel.ingekocht_g, Decimal("10000"))

    # ── Fail-closed buitendeur ────────────────────────────────
    def test_start_na_end_faalt(self) -> None:
        """Fail-closed: een omgekeerde periode is een fout, geen stilzwijgend lege lijst."""
        with self.assertRaises(ValueError):
            compute_massabalans(self.tenant, PERIODE_END, PERIODE_START)


class DeelTeltBijIngekochtIngredientTests(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    """Eigeel en eiwit worden verbruikt, hele eieren worden ingekocht: één regel, op het ei."""

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        # Het recept gebruikt het deel; de inkoop staat op het hele ingredient.
        self.eieren = Ingredient.objects.create(
            tenant=self.tenant, name="Hele eieren (test)", is_organic=True
        )
        self.bio_ingredient.name = "Eigeel (test)"
        self.bio_ingredient.telt_in_massabalans_als = self.eieren
        self.bio_ingredient.save()

    def test_verbruik_van_het_deel_staat_op_het_ingekochte_ingredient(self) -> None:
        self._nulpunt(self.eieren)
        self._order(10, "completed", IN_PERIODE)
        self._levering(Decimal("20"), "kg", IN_PERIODE, ingredient=self.eieren)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertNotIn(self.bio_ingredient.id, [r.ingredient_id for r in regels])
        ei = self._regel(regels, self.eieren.id)
        # De naam zegt welk deel erin zit, zodat het deel vindbaar blijft.
        self.assertEqual(ei.naam, "Hele eieren (test) (met eigeel (test))")
        self.assertEqual(ei.ingekocht_g, Decimal("20000"))
        self.assertEqual(ei.verbruikt_g, self._verwacht_verbruik_g(10))
        self.assertEqual(ei.verwacht_g, Decimal("20000") - self._verwacht_verbruik_g(10))

    def test_massabalans_doelen_geeft_alleen_geldige_delen(self) -> None:
        self.assertEqual(massabalans_doelen(self.tenant), {self.bio_ingredient.id: self.eieren.id})
        # Wijst het doel zelf door, dan valt het deel fail-closed uit de lijst.
        ander = Ingredient.objects.create(tenant=self.tenant, name="Ei los (test)")
        Ingredient.objects.filter(pk=self.eieren.pk).update(telt_in_massabalans_als=ander)
        self.assertEqual(massabalans_doelen(self.tenant), {self.eieren.id: ander.id})

    def test_twee_delen_tellen_samen_op(self) -> None:
        eiwit = Ingredient.objects.create(
            tenant=self.tenant,
            name="Eiwit (test)",
            is_organic=True,
            telt_in_massabalans_als=self.eieren,
        )
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=eiwit,
            teldatum=IN_PERIODE,
            getelde_hoeveelheid=Decimal("1500"),
        )
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.eieren,
            teldatum=IN_PERIODE,
            getelde_hoeveelheid=Decimal("4000"),
        )

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertNotIn(eiwit.id, [r.ingredient_id for r in regels])
        self.assertEqual(self._regel(regels, self.eieren.id).geteld_g, Decimal("5500"))

    def test_keten_wordt_genegeerd_en_het_deel_houdt_zijn_eigen_regel(self) -> None:
        # Fail-closed: wijst het doel zelf weer door, dan telt er niets door en blijft het
        # verbruik zichtbaar op het deel in plaats van stil te verdwijnen.
        ei_ander = Ingredient.objects.create(
            tenant=self.tenant, name="Ei oud (test)", is_organic=True
        )
        Ingredient.objects.filter(pk=self.eieren.pk).update(telt_in_massabalans_als=ei_ander)
        self._order(10, "completed", IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertEqual(
            self._regel(regels, self.bio_ingredient.id).verbruikt_g, self._verwacht_verbruik_g(10)
        )

    def test_clean_weigert_zichzelf_keten_en_andere_bakkerij(self) -> None:
        from django.core.exceptions import ValidationError

        self.eieren.telt_in_massabalans_als = self.eieren
        with self.assertRaises(ValidationError):
            self.eieren.clean()
        # Eieren heeft zelf al een deel (eigeel) en kan dus geen deel worden.
        ander = Ingredient.objects.create(
            tenant=self.tenant, name="Ei compleet (test)", is_organic=True
        )
        self.eieren.telt_in_massabalans_als = ander
        with self.assertRaises(ValidationError):
            self.eieren.clean()
        # Een deel als doel kiezen mag ook niet.
        ander.telt_in_massabalans_als = self.bio_ingredient
        with self.assertRaises(ValidationError):
            ander.clean()


class DriftStatusTests(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    """De afgeleide drift-vlag (C8b-1): rode vlag > niet-meetbaar > telling-marge."""

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def _status(self) -> str:
        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        return self._regel(regels, self.bio_ingredient.id).drift_status

    def test_niet_meetbaar(self) -> None:
        """Een niet-massa-eenheid kan niet vergeleken worden -> niet_meetbaar."""
        self._levering(Decimal("10"), "stuks", IN_PERIODE)

        self.assertEqual(self._status(), DriftStatus.NIET_MEETBAAR)

    def test_rode_vlag_meer_verbruikt_dan_ingekocht(self) -> None:
        """Verwacht < 0 vanaf een telling (meer bio verbruikt dan er kon zijn) -> rode vlag."""
        self._nulpunt()
        self._levering(Decimal("1"), "kg", IN_PERIODE)  # 1000 g ingekocht
        self._order(qty=2, status="completed", production_date=IN_PERIODE)  # ~2000 g verbruikt

        self.assertEqual(self._status(), DriftStatus.RODE_VLAG)

    def test_zonder_ooit_een_telling_geen_rode_vlag(self) -> None:
        """Besluit productowner 23 nov 2026: zonder telling geen begin, dus geen rode vlag."""
        self._levering(Decimal("1"), "kg", IN_PERIODE)
        self._order(qty=2, status="completed", production_date=IN_PERIODE)

        self.assertEqual(self._status(), DriftStatus.GEEN_TELLING)

    def test_geen_telling(self) -> None:
        """Ingekocht maar niet geteld -> geen ijkpunt, geen vergelijking."""
        self._levering(Decimal("25"), "kg", IN_PERIODE)

        self.assertEqual(self._status(), DriftStatus.GEEN_TELLING)

    def test_binnen_marge(self) -> None:
        """Telling wijkt < 5% van de doorzet af -> binnen marge (goedaardig)."""
        self._nulpunt()
        self._levering(Decimal("25"), "kg", IN_PERIODE)  # verwacht 25000 g, drempel 1250 g
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.bio_ingredient,
            teldatum=IN_PERIODE,
            getelde_hoeveelheid=Decimal("24500"),  # drift -500, binnen 1250
        )

        self.assertEqual(self._status(), DriftStatus.BINNEN_MARGE)

    def test_buiten_marge(self) -> None:
        """Telling wijkt > 5% van de doorzet af -> buiten marge (uitleg gewenst)."""
        self._nulpunt()
        self._levering(Decimal("25"), "kg", IN_PERIODE)  # verwacht 25000 g, drempel 1250 g
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.bio_ingredient,
            teldatum=IN_PERIODE,
            getelde_hoeveelheid=Decimal("20000"),  # drift -5000, buiten 1250
        )

        self.assertEqual(self._status(), DriftStatus.BUITEN_MARGE)


class MassabalansTenantIsolatieTests(MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def test_andere_tenant_levering_lekt_niet(self) -> None:
        """Een levering/verbruik van een andere tenant lekt niet in de massabalans."""
        # Andere tenant: eigen bio-ingredient + bevestigde levering.
        other_ing = Ingredient.objects.create(
            tenant=self.other_tenant, name="Andere Bio Bloem", is_organic=True
        )
        other_supplier = Supplier.objects.create(tenant=self.other_tenant, name="Andere Molen")
        other_levering = Levering.objects.create(
            tenant=self.other_tenant,
            supplier=other_supplier,
            leveringsdatum=IN_PERIODE,
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=other_levering,
            ingredient=other_ing,
            ruwe_naam="Bloem",
            hoeveelheid=Decimal("99"),
            eenheid="kg",
            is_organic=True,
        )

        # Eigen tenant: een eigen levering zodat er een resultaat is.
        self._levering(Decimal("25"), "kg", IN_PERIODE)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        ids = [r.ingredient_id for r in regels]
        self.assertIn(self.bio_ingredient.id, ids)
        self.assertNotIn(other_ing.id, ids)

    def test_deel_dat_naar_andere_tenant_wijst_telt_niet_door(self) -> None:
        """Een doel van een andere bakkerij wordt genegeerd: geen verbruik over de grens."""
        ander_doel = Ingredient.objects.create(
            tenant=self.other_tenant, name="Eieren andere bakkerij", is_organic=True
        )
        # Langs de validatie heen gezet, zoals een kapotte import of handwerk in de database.
        Ingredient.objects.filter(pk=self.bio_ingredient.pk).update(
            telt_in_massabalans_als=ander_doel
        )
        self._order(10, "completed", IN_PERIODE)

        self.assertEqual(massabalans_doelen(self.tenant), {})
        self.assertEqual(massabalans_doelen(self.other_tenant), {})
        eigen = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        self.assertEqual(
            self._regel(eigen, self.bio_ingredient.id).verbruikt_g, self._verwacht_verbruik_g(10)
        )
        ander = compute_massabalans(self.other_tenant, PERIODE_START, PERIODE_END)
        self.assertEqual(self._regel(ander, ander_doel.id).verbruikt_g, Decimal("0"))

    def test_clean_weigert_een_doel_van_een_andere_tenant(self) -> None:
        from django.core.exceptions import ValidationError

        ander_doel = Ingredient.objects.create(tenant=self.other_tenant, name="Eieren elders")
        self.bio_ingredient.telt_in_massabalans_als = ander_doel
        with self.assertRaises(ValidationError):
            self.bio_ingredient.clean()


class MassabalansReceptVanDeOuderTests(MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase):
    """R8b2: de massabalans rekent zoals het werkvel, via ``bereken``.

    Een variant zonder eigen recept telt via het recept van zijn ouder (tot R8b2: niet, of als
    doorverkoop), en een product in hele batches telt per dag de hele batches (tot R8b2: per stuk).
    """

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Bio Desembrood half",
            sku="BIO001-H",
            is_active=True,
            weight_grams=500,
            parent=self.product,
            variant_name="Half",
            vat_category=self.vat_laag,
        )

    def _bestel(
        self, product: Product, qty: int, dag: date = IN_PERIODE, status: str = "processing"
    ) -> None:
        order = Order.objects.create(
            tenant=product.tenant,
            customer=self.customer if product.tenant_id == self.tenant.id else self.other_customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status=status,
            production_date=dag,
            completed_at=timezone.now(),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )

    def _verbruik(self, ingredient: Ingredient, start: date = PERIODE_START) -> Decimal:
        regels = compute_massabalans(self.tenant, start, PERIODE_END)
        return next(
            (r.verbruikt_g for r in regels if r.ingredient_id == ingredient.id), Decimal("0")
        )

    def _batchproduct(self) -> Product:
        """Een recept per batch van 10 stuks van 100 g (1000 g bloem), zonder verlies."""
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Bio Plaatkoek",
            final_weight=Decimal("100"),
            default_quantity=10,
            batch_invoer=True,
            production_loss=0,
            bake_loss=0,
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bio_ingredient,
            percentage=Decimal("100"),
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Bio Plaatkoek",
            sku="BIOPK",
            is_active=True,
            weight_grams=100,
            recipe=recept,
            vat_category=self.vat_laag,
        )
        kies_hele_batches(product)
        self.assertTrue(product.hele_batches)
        return product

    def test_variant_zonder_eigen_recept_telt_via_het_ouderrecept(self) -> None:
        """Tot R8b2 telde de variant 0 g; nu 3 x 500 g x verliesfactor van het ouderrecept."""
        self._bestel(self.variant, 3)

        verwacht = Decimal(3 * 500) * verliesfactor(self.recipe)
        self.assertGreater(verwacht, 0)
        self.assertEqual(
            grammen_per_ingredient(self.recipe, Bestelling(self.variant, 3)),
            {self.bio_ingredient.id: verwacht.quantize(Decimal("0.01"))},
        )
        self.assertAlmostEqual(self._verbruik(self.bio_ingredient), verwacht, delta=Decimal("0.01"))

    def test_variant_met_ouderrecept_is_geen_doorverkoop(self) -> None:
        """Ook met een (geërfde) grondstofkoppeling telt hij via het recept, niet als zak meel."""
        los = Ingredient.objects.create(tenant=self.tenant, name="Bio Speltbloem", is_organic=True)
        self.product.massabalans_ingredient = los
        self.product.save(update_fields=["massabalans_ingredient"])
        self._bestel(self.variant, 3, status="completed")

        self.assertNotIn(
            self.variant.id, vertrokken_grondstof(self.tenant, PERIODE_START, PERIODE_END)
        )
        self.assertEqual(self._verbruik(los), Decimal("0"))
        self.assertGreater(self._verbruik(self.bio_ingredient), Decimal("0"))

    def test_zak_meel_zonder_recept_blijft_doorverkoop(self) -> None:
        zak = Product.objects.create(
            tenant=self.tenant,
            name="Zak bio bloem",
            sku="ZAK1",
            is_active=True,
            weight_grams=1000,
            massabalans_ingredient=self.bio_ingredient,
            vat_category=self.vat_laag,
        )
        self._bestel(zak, 2, status="completed")

        self.assertEqual(self._verbruik(self.bio_ingredient), Decimal("2000"))

    def test_hele_batches_tellen_per_dag_de_hele_batches(self) -> None:
        """3 en 4 stuks op twee dagen: twee hele batches van 1000 g (tot R8b2: 7 x 100 = 700 g)."""
        product = self._batchproduct()
        self._bestel(product, 3, date(2026, 5, 6))
        self._bestel(product, 4, date(2026, 5, 7))

        self.assertEqual(
            gebakken_per_dag(self.tenant, PERIODE_START, PERIODE_END),
            {(product.id, date(2026, 5, 6)): 3, (product.id, date(2026, 5, 7)): 4},
        )
        self.assertEqual(self._verbruik(self.bio_ingredient), Decimal("2000"))

    def _toonbank(self, product: Product, qty: int, dag: date) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=datetime.combine(dag, time(12), tzinfo=ZoneInfo("Europe/Amsterdam")),
            total=Decimal("5.00") * qty,
            status="completed",
            production_date=dag,
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )

    def test_toonbank_uit_de_plaat_van_maandag_is_geen_nieuwe_plaat(self) -> None:
        """Koude blik dff5e9997 M1: één plaat maandag, vijf dagen aan de toonbank verkocht. Tot
        deze fix was elke toonbankdag een hele plaat (6 platen); het is er één, het werkvel van
        maandag."""
        product = self._batchproduct()
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=date(2026, 5, 4), quantity=10
        )
        for dag in range(5, 10):
            self._toonbank(product, 2, date(2026, 5, dag))

        self.assertEqual(self._verbruik(self.bio_ingredient), Decimal("1000"))
        delen = gebakken_per_dag_delen(self.tenant, PERIODE_START, PERIODE_END)
        self.assertEqual(delen[(product.id, date(2026, 5, 4))], Dagdelen(voorraad=10))
        self.assertEqual(delen[(product.id, date(2026, 5, 5))], Dagdelen(toonbank=2))

    def test_bestelling_van_drie_laat_zeven_voor_de_toonbank(self) -> None:
        """Een plaat voor 3 bestelde stuks: 7 aan de toonbank passen erin, de 8e vraagt een plaat."""
        product = self._batchproduct()
        self._bestel(product, 3, date(2026, 5, 4))
        for dag, stuks in ((5, 4), (6, 3)):
            self._toonbank(product, stuks, date(2026, 5, dag))
        self.assertEqual(self._verbruik(self.bio_ingredient), Decimal("1000"))

        self._toonbank(product, 1, date(2026, 5, 7))
        self.assertEqual(self._verbruik(self.bio_ingredient), Decimal("2000"))

    def test_een_toonbankdag_is_het_werkvel_van_die_dag(self) -> None:
        """Toonbank zonder voorraad op een dag met een bestelling: de dag zelf weegt wat het
        werkvel weegt; de toonbank past in de rest van die plaat."""
        product = self._batchproduct()
        self._bestel(product, 4)
        self._toonbank(product, 5, IN_PERIODE)
        bundel = compute_product_calculation_bundle(
            get_production_context(self.tenant, IN_PERIODE, IN_PERIODE)
        )
        werkvel = sum(
            (
                ing.grams
                for uitkomst in bundel.results.values()
                for comp in uitkomst.components
                for ing in comp.ingredients
                if ing.ingredient_id == self.bio_ingredient.id
            ),
            Decimal("0"),
        )
        self.assertEqual(self._verbruik(self.bio_ingredient, IN_PERIODE), werkvel)

    def test_hele_eenheden(self) -> None:
        self.assertEqual(hele_eenheden([Dagdelen(voorraad=10), Dagdelen(toonbank=10)], 10), [10])
        self.assertEqual(hele_eenheden([Dagdelen(besteld=3), Dagdelen(toonbank=9)], 10), [3, 2])
        self.assertEqual(hele_eenheden([Dagdelen(toonbank=4), Dagdelen(toonbank=4)], 10), [8])
        self.assertEqual(hele_eenheden([Dagdelen(besteld=3), Dagdelen(toonbank=2)], None), [3, 2])

    def test_een_dag_is_de_som_van_het_werkvel(self) -> None:
        """Tripwire "Groene tests meten het werkvel niet": de maat is de echte werkvelbundel."""
        batch = self._batchproduct()
        self._bestel(batch, 13)
        self._bestel(self.variant, 3)
        self._bestel(self.product, 2)

        bundel = compute_product_calculation_bundle(
            get_production_context(self.tenant, IN_PERIODE, IN_PERIODE)
        )
        werkvel = sum(
            (
                ing.grams
                for uitkomst in bundel.results.values()
                for comp in uitkomst.components
                for ing in comp.ingredients
                if ing.ingredient_id == self.bio_ingredient.id
            ),
            Decimal("0"),
        )
        self.assertEqual(set(bundel.results), {batch.id, self.variant.id, self.product.id})
        self.assertEqual(self._verbruik(self.bio_ingredient, IN_PERIODE), werkvel)

    def test_ouder_van_een_andere_bakkerij_telt_niet(self) -> None:
        vreemd_recept = Recipe.objects.create(
            tenant=self.other_tenant, name="Vreemd brood", final_weight=Decimal("1000")
        )
        vreemd_ing = Ingredient.objects.create(
            tenant=self.other_tenant, name="Vreemde bloem", is_organic=True
        )
        RecipeIngredient.objects.create(
            recipe=vreemd_recept,
            ingredient=vreemd_ing,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
        )
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd brood",
            sku="VR1",
            weight_grams=1000,
            recipe=vreemd_recept,
            vat_category=self.other_vat_laag,
        )
        Product.objects.filter(pk=self.variant.pk).update(parent=vreemd)
        self._bestel(self.variant, 3)
        self._bestel(self.product, 1)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)

        self.assertNotIn(vreemd_ing.id, {r.ingredient_id for r in regels})
        self.assertAlmostEqual(
            self._regel(regels, self.bio_ingredient.id).verbruikt_g,
            Decimal(1000) * verliesfactor(self.recipe),
            delta=Decimal("0.01"),
        )
        # En de andere bakkerij ziet niets van deze bestelling.
        andere = compute_massabalans(self.other_tenant, PERIODE_START, PERIODE_END)
        self.assertEqual(self._regel(andere, vreemd_ing.id).verbruikt_g, Decimal("0"))

    def test_kringverwijzing_wordt_overgeslagen_en_de_balans_gaat_door(self) -> None:
        a = Recipe.objects.create(tenant=self.tenant, name="Kring A", final_weight=Decimal("500"))
        b = Recipe.objects.create(tenant=self.tenant, name="Kring B", final_weight=Decimal("500"))
        for ouder, kind in ((a, b), (b, a)):
            RecipeComposition.objects.create(
                parent_recipe=ouder,
                child_recipe=kind,
                role=ComponentRole.VOORBEREIDING,
                percentage=20,
            )
        kring = Product.objects.create(
            tenant=self.tenant,
            name="Kringbrood",
            sku="KR1",
            is_active=True,
            weight_grams=500,
            recipe=a,
            vat_category=self.vat_laag,
        )
        self._bestel(kring, 2)
        self._bestel(self.product, 1)

        self.assertAlmostEqual(
            self._verbruik(self.bio_ingredient),
            Decimal(1000) * verliesfactor(self.recipe),
            delta=Decimal("0.01"),
        )
