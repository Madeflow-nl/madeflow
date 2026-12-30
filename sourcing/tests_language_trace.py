"""Trace (herleidbaarheid) in vier talen (BO16T020 e.v.)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils import translation

from core.models import TenantStaff
from core.test_base import AgendaEnBioAanMixin
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from sourcing.forms import TraceTerugForm, TraceVooruitForm
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier

TRACE = reverse("sourcing:trace_page")

# Terug-resultaat: kop, tabs, formulier, badges en pillen.
TERUG: dict[str, tuple[str, ...]] = {
    "nl": (
        '<h1 class="page-title">Trace - Herleidbaarheid</h1>',
        "Koppel een product of levering aan de biologische leveringsperiode",
        "Trace terug (product → leveringen)",
        "Trace vooruit (levering → producten)",
        ">Bakdag</label>",
        "Traceer terug",
        "</strong> &middot; bakdag ",
        ">SKAL / bio<",
        ">dekkende levering<",
        ">vorige (kan doorlopen)<",
        'Bij een recall: gebruik "Trace vooruit" op de betreffende levering',
        "Recall-document klaar - Bio Volkorenbrood · bakdag ",
        ">PDF exporteren<",
    ),
    "en": (
        '<h1 class="page-title">Traceability</h1>',
        "Link a product or delivery to the organic delivery period",
        "Trace back (product → deliveries)",
        "Trace forward (delivery → products)",
        ">Baking day</label>",
        "Trace back</button>",
        "</strong> &middot; baking day ",
        ">SKAL / organic<",
        ">covering delivery<",
        ">earlier (may carry over)<",
        'In a recall: use "Trace forward" on the relevant delivery',
        "Recall document ready - Bio Volkorenbrood · baking day ",
        ">Export PDF<",
    ),
    "de": (
        '<h1 class="page-title">Rückverfolgung</h1>',
        "Ordne ein Produkt oder einen Wareneingang dem Bio-Lieferzeitraum zu",
        "Rückwärts verfolgen (Produkt → Wareneingänge)",
        "Vorwärts verfolgen (Wareneingang → Produkte)",
        ">Backtag</label>",
        "Rückwärts verfolgen</button>",
        "</strong> &middot; Backtag ",
        ">SKAL / Bio<",
        ">deckender Wareneingang<",
        ">vorheriger (kann weiterlaufen)<",
        "Bei einem Rückruf: Nutze „Vorwärts verfolgen“ beim betreffenden Wareneingang",
        "Rückruf-Dokument fertig - Bio Volkorenbrood · Backtag ",
        ">PDF exportieren<",
    ),
    "fr": (
        '<h1 class="page-title">Traçabilité</h1>',
        "Associez un produit ou une réception à la période de livraison bio",
        "Traçabilité amont (produit → réceptions)",
        "Traçabilité aval (réception → produits)",
        ">Jour de cuisson</label>",
        "Tracer en amont</button>",
        "</strong> &middot; jour de cuisson ",
        ">SKAL / bio<",
        ">réception couvrante<",
        ">précédente (peut se prolonger)<",
        "En cas de rappel : utilisez « Traçabilité aval » sur la réception concernée",
        "Document de rappel prêt - Bio Volkorenbrood · jour de cuisson ",
        ">Exporter en PDF<",
    ),
}
# Vooruit-resultaat (levering zonder productie in het venster).
VOORUIT: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Levering</label>",
        ">Traceer vooruit<",
        'tr-result-kop"> Levering ',
        'tr-venster">venster: ',
        "Geen producten met dit ingredient gemaakt in dit venster.",
        "Recall-document klaar - levering ",
    ),
    "en": (
        ">Incoming delivery</label>",
        ">Trace forward<",
        'tr-result-kop"> Delivery ',
        'tr-venster">window: ',
        "No products made with this ingredient in this window.",
        "Recall document ready - delivery ",
    ),
    "de": (
        ">Wareneingang</label>",
        ">Vorwärts verfolgen<",
        'tr-result-kop"> Wareneingang ',
        'tr-venster">Zeitfenster: ',
        "Keine Produkte mit dieser Zutat in diesem Zeitfenster hergestellt.",
        "Rückruf-Dokument fertig - Wareneingang ",
    ),
    "fr": (
        ">Réception</label>",
        ">Tracer en aval<",
        'tr-result-kop"> Réception ',
        'tr-venster">fenêtre : ',
        "Aucun produit fabriqué avec cet ingrédient dans cette fenêtre.",
        "Document de rappel prêt - réception ",
    ),
}
LEGE_LEVERING: dict[str, str] = {
    "nl": "Deze levering heeft geen gekoppelde bio-ingredienten.",
    "en": "This delivery has no linked organic ingredients.",
    "de": "Dieser Wareneingang hat keine zugeordneten Bio-Zutaten.",
    "fr": "Cette réception n’a aucun ingrédient bio associé.",
}
GEEN_LEVERING: dict[str, str] = {
    "nl": "Geen bevestigde levering van dit ingredient op of vóór de bakdag.",
    "en": "No confirmed delivery of this ingredient on or before the baking day.",
    "de": "Kein bestätigter Wareneingang dieser Zutat am oder vor dem Backtag.",
    "fr": "Aucune réception confirmée de cet ingrédient le jour de cuisson ou avant.",
}
FOUT_VOORUIT: dict[str, str] = {
    "nl": "Kies een bevestigde levering.",
    "en": "Choose a confirmed delivery.",
    "de": "Wähle einen bestätigten Wareneingang.",
    "fr": "Choisissez une réception confirmée.",
}
# Terug zonder geldige keuze.
FOUT: dict[str, str] = {
    "nl": "Kies een product én een bakdag.",
    "en": "Choose a product and a baking day.",
    "de": "Wähle ein Produkt und einen Backtag.",
    "fr": "Choisissez un produit et un jour de cuisson.",
}


# Datums, hoeveelheden en vensters uit de Python van het scherm (terug: bakdag 2026-05-14).
DATUMS: dict[str, tuple[str, ...]] = {
    "nl": (
        "bakdag 14 mei 2026",
        "12 mei 2026",
        "1 mei 2026",
        "1,2 kg/stuk",
        "venster: vanaf 12 mei 2026 (lopend)",
    ),
    "en": (
        "baking day 14 May 2026",
        "12 May 2026",
        "1 May 2026",
        "1.2 kg/piece",
        "window: from 12 May 2026 (ongoing)",
    ),
    "de": (
        "Backtag 14 Mai 2026",
        "12 Mai 2026",
        "1 Mai 2026",
        "1,2 kg/Stück",
        "Zeitfenster: ab 12 Mai 2026 (laufend)",
    ),
    "fr": (
        "jour de cuisson 14 mai 2026",
        "12 mai 2026",
        "1 mai 2026",
        "1,2 kg/pièce",
        "fenêtre : à partir du 12 mai 2026 (en cours)",
    ),
}
FORMFOUTEN: dict[str, tuple[str, str, str]] = {
    "nl": ("Kies een product.", "Ongeldige bakdag.", "Kies een levering."),
    "en": ("Choose a product.", "Invalid baking day.", "Choose a delivery."),
    "de": ("Wähle ein Produkt.", "Ungültiger Backtag.", "Wähle einen Wareneingang."),
    "fr": ("Choisissez un produit.", "Jour de cuisson invalide.", "Choisissez une réception."),
}


class TraceTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Tarwebloem", is_organic=True
        )
        recipe = Recipe.objects.create(
            tenant=self.tenant, name="Bio Volkoren", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Bio Volkorenbrood",
            sku="BIOVK",
            is_active=True,
            weight_grams=1000,
            recipe=recipe,
            vat_category=self.vat_laag,
        )
        supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")
        self.levering = self._levering(date(2026, 5, 1), supplier)
        self.levering2 = self._levering(date(2026, 5, 12), supplier)

    def _levering(self, datum: date, supplier: Supplier) -> Levering:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            leveringsdatum=datum,
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.bloem,
            ruwe_naam="Tarwebloem",
            hoeveelheid=Decimal("25"),
            eenheid="kg",
            is_organic=True,
        )
        return levering

    def _controleer(self, taal: str, html: str, tekst: dict[str, tuple[str, ...]]) -> None:
        for gevraagd in tekst[taal]:
            self.assertIn(gevraagd, html, f"{taal}: {gevraagd}")
        if taal != "nl":
            for nl in tekst["nl"]:
                if nl not in tekst[taal]:
                    self.assertNotIn(nl, html, f"{taal} toont nog NL: {nl}")

    def test_trace_terug_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(
                    taal,
                    f"{TRACE}?product={self.product.pk}&bakdag=2026-05-14",
                    rol=TenantStaff.ROLE_BAKER,
                )
                self._controleer(taal, html, TERUG)

    def test_fout_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(
                    taal, f"{TRACE}?product=999999&bakdag=2026-05-14", rol=TenantStaff.ROLE_BAKER
                )
                self.assertIn(FOUT[taal], html)
                if taal != "nl":
                    self.assertNotIn(FOUT["nl"], html)

    def test_trace_vooruit_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(
                    taal, f"{TRACE}?levering={self.levering.pk}", rol=TenantStaff.ROLE_BAKER
                )
                self._controleer(taal, html, VOORUIT)

    def test_lege_en_ongeldige_stand_in_vier_talen(self) -> None:
        lege = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.levering.supplier,
            leveringsdatum=date(2026, 6, 1),
            status=LeveringStatus.BEVESTIGD,
        )
        for taal in TALEN:
            with self.subTest(taal=taal):
                rol = TenantStaff.ROLE_BAKER
                self.assertIn(
                    LEGE_LEVERING[taal], self.pagina(taal, f"{TRACE}?levering={lege.pk}", rol=rol)
                )
                self.assertIn(
                    GEEN_LEVERING[taal],
                    self.pagina(
                        taal, f"{TRACE}?product={self.product.pk}&bakdag=2026-04-01", rol=rol
                    ),
                )
                self.assertIn(
                    FOUT_VOORUIT[taal], self.pagina(taal, f"{TRACE}?levering=999999", rol=rol)
                )

    def test_datums_en_vensters_volgen_de_taal(self) -> None:
        rol = TenantStaff.ROLE_BAKER
        for taal in TALEN:
            with self.subTest(taal=taal):
                gevraagd = DATUMS[taal]
                terug = self.pagina(
                    taal, f"{TRACE}?product={self.product.pk}&bakdag=2026-05-14", rol=rol
                )
                for tekst in gevraagd[:4]:
                    self.assertIn(tekst, terug, f"{taal}: {tekst}")
                vooruit = self.pagina(taal, f"{TRACE}?levering={self.levering2.pk}", rol=rol)
                self.assertIn(gevraagd[4], vooruit)

    def test_formulierfouten_in_vier_talen(self) -> None:
        for taal in TALEN:
            with translation.override(taal):
                terug = TraceTerugForm({}, tenant=self.tenant)
                terug.is_valid()
                vooruit = TraceVooruitForm({}, tenant=self.tenant)
                vooruit.is_valid()
                ongeldig = TraceTerugForm({"product": "1", "bakdag": "kapot"}, tenant=self.tenant)
                ongeldig.is_valid()
                self.assertEqual(
                    (
                        terug.errors["product"][0],
                        ongeldig.errors["bakdag"][0],
                        vooruit.errors["levering"][0],
                    ),
                    FORMFOUTEN[taal],
                    taal,
                )
