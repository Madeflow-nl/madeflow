"""Tests voor de voorraad-laag: wat is er nog vrij, en voor wie geldt de muur.

De matrix telt "wat ligt er nu"; deze laag telt "wat is er nog vrij". Dat
verschil zit in twee knoppen op dezelfde telkern: de horizon loopt door tot in de
toekomst en wacht-op-betaling telt mee. Die twee, plus de vraag wie uberhaupt een
muur krijgt, zijn hier vastgelegd.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import CorrectieRichting, StockCorrection, StockProduction
from production.services.stock_estimate import boek_voorraad_correctie, bulk_nu_stand
from products.models import Product
from products.services.stock_layer import (
    Voorraadtekort,
    aantallen_per_pot,
    bulk_stock_layers,
    houdt_voorraad_muur,
    stock_layer,
    voorraad_delen,
    voorraad_tekorten,
)
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class _VoorraadLaagBase(FrozenTimeMixin, MadeFlowTestCase):
    """Een broodmes zonder recept, met de bakkerij-vlag aan en vijf stuks ingelegd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = self._artikel("Broodmes")

    def _artikel(
        self,
        naam: str,
        *,
        houd_voorraad: bool = True,
        parent: Product | None = None,
    ) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"SKU-{naam}",
            vat_category=self.vat_laag,
            houd_voorraad=houd_voorraad,
            parent=parent,
            is_active=True,
        )

    def _inleg(self, aantal: int, *, product: Product | None = None) -> None:
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product or self.mes,
            production_date=VANDAAG,
            quantity=aantal,
        )

    def _order(
        self,
        aantal: int,
        *,
        product: Product | None = None,
        status: str = "processing",
        production_date: date = VANDAAG,
        fulfilment_type: str = "pickup",
        besteld_op: datetime | None = None,
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=besteld_op or timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=production_date,
            fulfilment_type=fulfilment_type,
            pickup_date=production_date if fulfilment_type == "pickup" else None,
        )
        OrderLine.objects.create(
            order=order,
            product=product or self.mes,
            quantity=aantal,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * aantal)),
            total_tax=Decimal("0.18"),
        )
        return order

    def _vrij(self, product: Product | None = None) -> int:
        """Wat de laag als beschikbaar oplevert (capaciteit min geclaimd)."""
        laag = stock_layer(product or self.mes, self.tenant)
        assert laag is not None
        _kind, capaciteit, geclaimd, _start, _eind = laag
        return capaciteit - geclaimd


class VoorraadLaagPoortTests(_VoorraadLaagBase):
    """Wie krijgt een muur: bakkerij-vlag EN product-opt-in, allebei."""

    def test_artikel_met_opt_in_krijgt_een_laag(self) -> None:
        self._inleg(5)
        self.assertEqual(self._vrij(), 5)

    def test_houdt_voorraad_muur_eist_beide_schakelaars(self) -> None:
        self.assertTrue(houdt_voorraad_muur(self.mes, self.tenant))
        self.assertFalse(
            houdt_voorraad_muur(self._artikel("Snijplank", houd_voorraad=False), self.tenant)
        )
        self.tenant.voorraad_actief = False
        self.assertFalse(houdt_voorraad_muur(self.mes, self.tenant))

    def test_voorraad_delen_antwoordt_ook_zonder_muur(self) -> None:
        # "Hoeveel ligt er" blijft beantwoordbaar als er geen muur is; alleen de
        # LAAG verdwijnt dan. Schrijfpaden leunen op dat onderscheid.
        self._inleg(5)
        self.tenant.voorraad_actief = False
        self.assertIsNone(stock_layer(self.mes, self.tenant))
        delen = voorraad_delen(self.mes, self.tenant)
        self.assertEqual(delen.beschikbaar_gemaakt, 5)
        self.assertEqual(delen.geclaimd, 0)

    def test_zonder_product_opt_in_geen_laag(self) -> None:
        zonder = self._artikel("Snijplank", houd_voorraad=False)
        self.assertIsNone(stock_layer(zonder, self.tenant))

    def test_bakkerij_vlag_uit_zet_de_muur_uit(self) -> None:
        self._inleg(5)
        self.tenant.voorraad_actief = False
        self.tenant.save(update_fields=["voorraad_actief"])
        self.assertIsNone(stock_layer(self.mes, self.tenant))

    def test_recept_opt_in_alleen_geeft_geen_muur(self) -> None:
        # Tripwire "stille gedragsverandering": een bestaand maak-artikel houdt
        # voorraad bij voor het INZICHT, maar krijgt daar geen verkoopblokkade bij.
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Recept Stokbrood",
            houd_voorraad=True,
            uitgang=Uitgang.VERKOOP,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        brood = Product.objects.create(
            tenant=self.tenant,
            name="Stokbrood",
            sku="SKU-STOK",
            vat_category=self.vat_laag,
            recipe=recept,
            is_active=True,
        )
        self.assertIsNone(stock_layer(brood, self.tenant))


class VoorraadLaagTellingTests(_VoorraadLaagBase):
    """De twee verschillen met de matrix-telling, en wat er weer terugkomt."""

    def test_kassaverkoop_telt_mee(self) -> None:
        # De kern van dit plan: een counter-order heeft geen afhaaldatum en telt
        # dus niet tegen de cap-lagen, maar wel van de voorraad af.
        self._inleg(5)
        self._order(1, fulfilment_type="counter")
        self.assertEqual(self._vrij(), 4)

    def test_toekomstige_bestelling_claimt_nu_al(self) -> None:
        # Het verschil met de matrix: die telt tot vandaag en zou hier 5 zeggen.
        self._inleg(5)
        self._order(2, production_date=VANDAAG + timedelta(days=7))
        self.assertEqual(self._vrij(), 3)

    def test_wacht_op_betaling_telt_mee(self) -> None:
        self._inleg(5)
        self._order(2, status="pending")
        self.assertEqual(self._vrij(), 3)

    def test_geannuleerde_bestelling_geeft_het_artikel_terug(self) -> None:
        self._inleg(5)
        order = self._order(2)
        self.assertEqual(self._vrij(), 3)
        order.status = "cancelled"
        order.save(update_fields=["status"])
        self.assertEqual(self._vrij(), 5)

    def test_telling_ankert_op_het_ijkpunt(self) -> None:
        # Na de telling is de getelde stand de waarheid: de inleg van voor het
        # ijkpunt telt niet nog een keer mee.
        self._inleg(5)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=3,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 3)

    def test_openstaande_bestelling_van_de_teldag_blijft_geclaimd(self) -> None:
        # De bakker telt 3 op de plank; er staat nog een afhaalorder van 2 open
        # voor vandaag. Die twee liggen er nog (dus ze zijn meegeteld) maar zijn
        # niet meer vrij: er komt iemand ze halen.
        self._inleg(5)
        self._order(2)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=3,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 1)

    def test_verkoop_na_de_telling_telt_op_de_teldag_zelf_al_af(self) -> None:
        # De bug die dit blootlegde: de bakker zet 's ochtends 5 en verkoopt er
        # die dag 5 aan de balie. Telde de teldag niet mee, dan bood de webshop
        # tot middernacht nog steeds 5 aan en werd hetzelfde mes twee keer
        # verkocht. Het TIJDSTIP van de telling beslist, niet de dag.
        self._inleg(5)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        self._order(
            5,
            fulfilment_type="counter",
            status="completed",
            besteld_op=timezone.now() + timedelta(hours=3),
        )
        self.assertEqual(self._vrij(), 0)

    def test_afhalen_na_de_telling_geeft_het_artikel_niet_terug(self) -> None:
        # Een pre-order voor vandaag, geplaatst voor de telling, lag er nog toen de
        # bakker telde. Wordt hij daarna opgehaald, dan is het mes weg en mag de
        # teller niet omhoog. Zonder de updated_at-term viel zo'n order door alle
        # mazen (order_date te oud, status niet meer open) en sprong vrij van 4
        # naar 5: hetzelfde mes werd opnieuw aangeboden.
        order = self._order(1, besteld_op=timezone.now() - timedelta(hours=2))
        self._inleg(5)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 4)

        # auto_now laat zich niet via save() zetten; in productie loopt de klok wel.
        Order.objects.filter(pk=order.pk).update(
            status="completed", updated_at=timezone.now() + timedelta(hours=1)
        )
        self.assertEqual(self._vrij(), 4)

    def test_afhalen_voor_de_telling_telt_niet_dubbel(self) -> None:
        # Andersom: was het mes al opgehaald toen de bakker telde, dan zit het niet
        # meer in de getelde 5 en mag het er niet nog een keer af.
        order = self._order(1, besteld_op=timezone.now() - timedelta(hours=2))
        self._inleg(5)
        Order.objects.filter(pk=order.pk).update(
            status="completed", updated_at=timezone.now() - timedelta(hours=1)
        )
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 5)

    def test_afgeronde_verkoop_van_voor_de_telling_telt_niet_dubbel(self) -> None:
        # Andersom: wat al weg was toen de bakker telde, zit niet meer op de
        # plank en mag er niet nog een keer af.
        self._order(
            4,
            fulfilment_type="counter",
            status="completed",
            besteld_op=timezone.now() - timedelta(hours=3),
        )
        self._inleg(5)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG,
            gecorrigeerde_stand=1,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 1)

    def test_ijkpunt_van_morgen_bepaalt_de_stand_van_nu_niet(self) -> None:
        self._inleg(5)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.mes,
            correction_date=VANDAAG + timedelta(days=1),
            gecorrigeerde_stand=99,
            actor=self.user,
        )
        self.assertEqual(self._vrij(), 5)

    def test_doorverkoop_aan_de_balie_levert_een_negatieve_stand(self) -> None:
        # De backoffice moet -2 eerlijk kunnen tonen; de webshop kapt zelf af op nul.
        self._inleg(5)
        self._order(7, fulfilment_type="counter")
        self.assertEqual(self._vrij(), -2)


class VoorraadLaagVariantTests(_VoorraadLaagBase):
    """Elke variant is zijn eigen pot (sinds 28 sep 2026; daarvoor deelde de familie er een).

    Een kilozak en een zakje van 250 g zijn fysiek andere dingen. Een gedeelde pot
    zonder weging telde vier kilozakken plus tien zakjes als 14, en verkocht dan
    een vijfde kilozak.
    """

    def setUp(self) -> None:
        super().setUp()
        self.koffie = self._artikel("Colombia", houd_voorraad=False)
        self.kilo = self._artikel("Colombia 1 kg", parent=self.koffie)
        self.zakje = self._artikel("Colombia 250 g", parent=self.koffie)

    def test_verkoop_van_variant_a_raakt_de_pot_van_b_niet(self) -> None:
        self._inleg(4, product=self.kilo)
        self._inleg(10, product=self.zakje)
        self._order(1, product=self.kilo)
        self.assertEqual(self._vrij(self.kilo), 3)
        self.assertEqual(self._vrij(self.zakje), 10)

    def test_vijf_kilozakken_passen_niet_in_een_pot_van_vier(self) -> None:
        # Het oude gedrag: 4 + 10 = 14 in een pot, dus 5 kilozakken leken te passen.
        self._inleg(4, product=self.kilo)
        self._inleg(10, product=self.zakje)
        self._order(5, product=self.kilo)
        self.assertEqual(self._vrij(self.kilo), -1)
        self.assertEqual(self._vrij(self.zakje), 10)

    def test_inleg_op_een_variant_vult_alleen_die_variant(self) -> None:
        self._inleg(3, product=self.kilo)
        self.assertEqual(self._vrij(self.kilo), 3)
        self.assertEqual(self._vrij(self.zakje), 0)

    def test_variant_met_eigen_telling_sleept_geen_jaar_verkoop_mee(self) -> None:
        # Het ijkpunt van de variant zelf ankert zijn pot; zijn oude verkoop van
        # voor de telling telt niet meer af.
        self._order(40, product=self.kilo, production_date=VANDAAG - timedelta(days=200))
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.kilo,
            correction_date=VANDAAG,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        self.assertEqual(self._vrij(self.kilo), 5)

    def test_telling_op_de_ene_variant_ankert_de_andere_niet(self) -> None:
        self._inleg(10, product=self.zakje)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.kilo,
            correction_date=VANDAAG,
            gecorrigeerde_stand=4,
            actor=self.user,
        )
        self.assertEqual(self._vrij(self.kilo), 4)
        self.assertEqual(self._vrij(self.zakje), 10)

    def test_pot_van_het_hoofdproduct_telt_de_varianten_niet_mee(self) -> None:
        # De kern van de omkering: geen familie meer. Ook als het hoofdproduct
        # (ten onrechte) een eigen opt-in heeft, zakt zijn pot niet door verkoop
        # of inleg van een variant. De voordeur weigert die opt-in (COMMIT_5).
        self.koffie.houd_voorraad = True
        self.koffie.save(update_fields=["houd_voorraad"])
        self._inleg(5, product=self.koffie)
        self._inleg(3, product=self.kilo)
        self._order(2, product=self.kilo)
        self.assertEqual(self._vrij(self.koffie), 5)
        self.assertEqual(self._vrij(self.kilo), 1)

    def test_hoofdproduct_zonder_opt_in_heeft_geen_muur(self) -> None:
        self.assertIsNone(stock_layer(self.koffie, self.tenant))

    def test_bulk_geeft_per_variant_een_eigen_laag(self) -> None:
        self._inleg(4, product=self.kilo)
        self._inleg(10, product=self.zakje)
        self._order(1, product=self.zakje)
        lagen = bulk_stock_layers([self.koffie, self.kilo, self.zakje], self.tenant)
        self.assertEqual(lagen, {self.kilo.pk: ("stock", 4, 0), self.zakje.pk: ("stock", 10, 1)})

    def test_matrix_en_correctie_rekenen_per_variant(self) -> None:
        # bulk_nu_stand (de matrix) en de correctie zien de variant als eigen
        # artikel: de verkoop van de kilozak landt niet ongezien op de root.
        self._inleg(4, product=self.kilo)
        self._order(1, product=self.kilo, status="completed")
        stand = bulk_nu_stand(self.tenant, VANDAAG)
        self.assertEqual(stand[self.kilo.pk], 3)
        self.assertNotIn(self.koffie.pk, stand)

        correctie = boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.kilo,
            correction_date=VANDAAG,
            gecorrigeerde_stand=2,
            actor=self.user,
        )
        self.assertEqual(correctie.geschatte_stand, 3)
        self.assertEqual(correctie.verschil, -1)


class PotHelperTests(_VoorraadLaagBase):
    """De gedeelde helpers voor de bestelpaden: optellen en toetsen per pot."""

    def setUp(self) -> None:
        super().setUp()
        self.koffie = self._artikel("Colombia", houd_voorraad=False)
        self.kilo = Product.objects.create(
            tenant=self.tenant,
            name="Colombia",
            variant_name="1 kg",
            sku="SKU-kilo",
            vat_category=self.vat_laag,
            houd_voorraad=True,
            parent=self.koffie,
            is_active=True,
        )
        self.zakje = self._artikel("Colombia 250 g", parent=self.koffie)
        self._inleg(4, product=self.kilo)
        self._inleg(10, product=self.zakje)

    def test_aantallen_per_pot_telt_per_product_niet_per_root(self) -> None:
        per_pot = aantallen_per_pot([(self.kilo, 3), (self.zakje, 2), (self.kilo, 1)])
        self.assertEqual(per_pot, {self.kilo.pk: (self.kilo, 4), self.zakje.pk: (self.zakje, 2)})

    def test_tekort_noemt_de_variant_met_zijn_naam(self) -> None:
        tekorten = voorraad_tekorten(aantallen_per_pot([(self.kilo, 5)]), self.tenant)
        self.assertEqual(tekorten, [Voorraadtekort(self.kilo, "Colombia 1 kg", 5, 4)])

    def test_past_het_dan_geen_tekort(self) -> None:
        per_pot = aantallen_per_pot([(self.kilo, 4), (self.zakje, 10)])
        self.assertEqual(voorraad_tekorten(per_pot, self.tenant), [])

    def test_eigen_bijdrage_komt_terug(self) -> None:
        self._order(3, product=self.kilo)
        per_pot = aantallen_per_pot([(self.kilo, 4)])
        self.assertEqual(len(voorraad_tekorten(per_pot, self.tenant)), 1)
        self.assertEqual(voorraad_tekorten(per_pot, self.tenant, eigen={self.kilo.pk: 3}), [])

    def test_een_root_alleen_met_ook_roots(self) -> None:
        # Voor een root toetst de engine de voorraad al; standaard dus niet nog eens.
        per_pot = aantallen_per_pot([(self.mes, 6)])
        self._inleg(5)
        self.assertEqual(voorraad_tekorten(per_pot, self.tenant), [])
        [tekort] = voorraad_tekorten(per_pot, self.tenant, ook_roots=True)
        self.assertEqual((tekort.naam, tekort.gevraagd, tekort.beschikbaar), ("Broodmes", 6, 5))


class VoorraadLaagTenantTests(_VoorraadLaagBase, TwoTenantTestCase):
    """Een ijkpunt van een andere bakkerij telt nooit mee, ook niet op een variant."""

    def test_ijkpunt_onder_een_andere_tenant_wordt_genegeerd(self) -> None:
        koffie = self._artikel("Colombia", houd_voorraad=False)
        kilo = self._artikel("Colombia 1 kg", parent=koffie)
        self._inleg(4, product=kilo)
        StockCorrection.objects.create(
            tenant=self.other_tenant,
            product=kilo,
            correction_date=VANDAAG,
            geschatte_stand=0,
            gecorrigeerde_stand=99,
            verschil=99,
            richting=CorrectieRichting.BIJGEMAAKT,
        )
        self.assertEqual(self._vrij(kilo), 4)


class VoorraadLaagBulkTests(_VoorraadLaagBase):
    """Het bulk-pad geeft dezelfde laag, zonder een query per product."""

    def test_bulk_geeft_dezelfde_laag_als_het_losse_pad(self) -> None:
        tweede = self._artikel("Deegschraper")
        self._inleg(5)
        self._inleg(4, product=tweede)
        self._order(2)

        lagen = bulk_stock_layers([self.mes, tweede], self.tenant)
        self.assertEqual(lagen[self.mes.pk], ("stock", 5, 2))
        self.assertEqual(lagen[tweede.pk], ("stock", 4, 0))

    def test_artikel_zonder_muur_ontbreekt_in_de_bulk(self) -> None:
        zonder = self._artikel("Snijplank", houd_voorraad=False)
        lagen = bulk_stock_layers([self.mes, zonder], self.tenant)
        self.assertIn(self.mes.pk, lagen)
        self.assertNotIn(zonder.pk, lagen)

    def test_query_budget_schaalt_niet_met_het_aantal_producten(self) -> None:
        # Tripwire query-budget: het publieke catalogus-endpoint mag geen N+1
        # krijgen. Twintig artikelen kosten evenveel queries als twee.
        weinig = [self.mes, self._artikel("Deegschraper")]
        veel = weinig + [self._artikel(f"Artikel {i}") for i in range(18)]
        for product in veel:
            self._inleg(3, product=product)

        # 3 queries: ijkpunten, inleg, claims. Voor beide lijsten. (Tot 28 sep 2026
        # waren het er 4: de varianten-query viel weg met de pot per product.)
        with self.assertNumQueries(3):
            bulk_stock_layers(weinig, self.tenant)
        with self.assertNumQueries(3):
            bulk_stock_layers(veel, self.tenant)

    def test_query_budget_schaalt_ook_niet_met_het_aantal_teldatums(self) -> None:
        # De eerste versie van deze laag groepeerde per teldatum en deed twee
        # queries per groep. Omdat de bakker zijn artikelen op verschillende dagen
        # telt, werd dat in de praktijk een query-paar per artikel: een N+1 in
        # vermomming op het publieke catalogus-endpoint (gemeten: 22 queries voor
        # 10 artikelen). De vensters gaan nu als OR-condities in dezelfde query.
        artikelen = [self.mes] + [self._artikel(f"Artikel {i}") for i in range(9)]
        for n, product in enumerate(artikelen):
            self._inleg(5, product=product)
            boek_voorraad_correctie(
                tenant=self.tenant,
                product=product,
                correction_date=VANDAAG - timedelta(days=n),
                gecorrigeerde_stand=5,
                actor=self.user,
            )
        with self.assertNumQueries(3):
            bulk_stock_layers(artikelen[:2], self.tenant)
        with self.assertNumQueries(3):
            bulk_stock_layers(artikelen, self.tenant)
