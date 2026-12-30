"""Inkoopfacturen en afstemmen (BO16T036 e.v.) in vier talen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import translation

from core.models import TenantStaff
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from recipes.models import Ingredient
from sourcing.forms import FactuurLeverancierForm, FactuurregelLeveringForm
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    Supplier,
)
from sourcing.services.factuur_intake import (
    FactuurregelLeveringError,
    maak_levering_uit_factuurregel,
)
from sourcing.tests_language_hulp import controleer

AFSTEMMEN_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h1>Factuur Meneba</h1>",
        ">Alle facturen</a>",
        ">Factuurnummer F-1</span>",
        "<span>incl. btw</span>",
        ">Leverancier (Meneba)</label>",
        '<option value="">Kies een leverancier</option>',
        ">Opslaan</button>",
        "<th>Op de factuur</th>",
        '<th class="fc-r">Aantal</th>',
        '<th class="fc-r">Bedrag</th>',
        "<th>Jouw invoer</th>",
        '<span class="fc-onbekend">niet te bepalen</span>',
        "<strong>Levering 20 Apr</strong> 25 kg ingevoerd",
        "Geen levering gevonden in deze periode",
        ">levering maken</summary>",
        '<option value="">Kies een ingredient</option>',
        ">Maak levering</button>",
        ">aantal onbekend</span>",
        ">5 verschil</span>",
        ">klopt</span>",
    ),
    "en": (
        "<h1>Invoice Meneba</h1>",
        ">All invoices</a>",
        ">Invoice number F-1</span>",
        "<span>incl. VAT</span>",
        ">Supplier (Meneba)</label>",
        '<option value="">Choose a supplier</option>',
        ">Save</button>",
        "<th>On the invoice</th>",
        '<th class="fc-r">Quantity</th>',
        '<th class="fc-r">Amount</th>',
        "<th>Your entries</th>",
        '<span class="fc-onbekend">cannot be determined</span>',
        "<strong>Incoming delivery 20 Apr</strong> 25 kg entered",
        "No delivery found in this period",
        ">create delivery</summary>",
        '<option value="">Choose an ingredient</option>',
        ">Create delivery</button>",
        ">quantity unknown</span>",
        ">5 difference</span>",
        ">matches</span>",
    ),
    "de": (
        "<h1>Rechnung Meneba</h1>",
        ">Alle Rechnungen</a>",
        ">Rechnungsnummer F-1</span>",
        "<span>inkl. MwSt.</span>",
        ">Lieferant (Meneba)</label>",
        '<option value="">Lieferant wählen</option>',
        ">Speichern</button>",
        "<th>Auf der Rechnung</th>",
        '<th class="fc-r">Anzahl</th>',
        '<th class="fc-r">Betrag</th>',
        "<th>Deine Erfassung</th>",
        '<span class="fc-onbekend">nicht bestimmbar</span>',
        "<strong>Wareneingang 20 Apr</strong> 25 kg erfasst",
        "Kein Wareneingang in diesem Zeitraum gefunden",
        ">Wareneingang anlegen</summary>",
        '<option value="">Zutat wählen</option>',
        ">Wareneingang anlegen</button>",
        ">Menge unbekannt</span>",
        ">5 Differenz</span>",
        ">stimmt</span>",
    ),
    "fr": (
        "<h1>Facture Meneba</h1>",
        ">Toutes les factures</a>",
        ">Numéro de facture F-1</span>",
        "<span>TTC</span>",
        ">Fournisseur (Meneba)</label>",
        '<option value="">Choisir un fournisseur</option>',
        ">Enregistrer</button>",
        "<th>Sur la facture</th>",
        '<th class="fc-r">Quantité</th>',
        '<th class="fc-r">Montant</th>',
        "<th>Votre saisie</th>",
        '<span class="fc-onbekend">indéterminable</span>',
        "<strong>Réception 20 Avr</strong>, saisie : 25 kg",
        "Aucune réception trouvée dans cette période",
        ">créer une réception</summary>",
        '<option value="">Choisir un ingrédient</option>',
        ">Créer la réception</button>",
        ">quantité inconnue</span>",
        ">écart de 5</span>",
        ">concorde</span>",
    ),
}
AFSTEMMEN_VOET: dict[str, tuple[str, ...]] = {
    "nl": (
        "<span>Factuurtotaal</span>",
        "<span>Gekoppeld (excl. btw)</span>",
        "<span>Nog open</span>",
        ">Prijzen overnemen</button>",
        "Let op: het factuurtotaal staat inclusief btw en de regels exclusief btw. Het verschil tussen het totaal en de som hieronder is daardoor grotendeels btw, en niet een gat in je invoer.",
        'regel(s) tellen niet mee in de bedragen: de prijs of de eenheid staat niet vast. Die zie je hierboven als "niet te bepalen".',
        '<h2 class="fc-blok-kop">Wel ingevoerd, niet op deze factuur</h2>',
        "· levering 20 Apr",
        "Staat hier iets dat wel geleverd is? Dan komt het waarschijnlijk op een andere factuur. Staat er iets dat je nooit kreeg, dan heb je te veel geteld.",
    ),
    "en": (
        "<span>Invoice total</span>",
        "<span>Linked (excl. VAT)</span>",
        "<span>Still open</span>",
        ">Copy prices</button>",
        "Note: the invoice total is stated including VAT and the lines are stated excluding VAT. The difference between the total and the sum below is therefore mostly VAT, and not a gap in your entries.",
        'line(s) are not included in the amounts: the price or the unit is not fixed. You see them above as "cannot be determined".',
        '<h2 class="fc-blok-kop">Entered, but not on this invoice</h2>',
        "· delivery 20 Apr",
        "Is something listed here that was delivered? Then it probably belongs on another invoice. Is something listed that you never received? Then you counted too much.",
    ),
    "de": (
        "<span>Rechnungsbetrag</span>",
        "<span>Zugeordnet (ohne MwSt.)</span>",
        "<span>Noch offen</span>",
        ">Preise übernehmen</button>",
        "Achtung: Der Rechnungsbetrag ist inklusive MwSt. angegeben und die Positionen sind exklusive MwSt. angegeben. Die Differenz zwischen dem Gesamtbetrag und der Summe unten besteht daher größtenteils aus MwSt. und ist keine Lücke in deiner Erfassung.",
        "Position(en) zählen nicht in die Beträge: Preis oder Einheit stehen nicht fest. Du siehst sie oben als „nicht bestimmbar“.",
        '<h2 class="fc-blok-kop">Erfasst, aber nicht auf dieser Rechnung</h2>',
        "· Wareneingang 20 Apr",
        "Steht hier etwas, das tatsächlich geliefert wurde? Dann gehört es wahrscheinlich auf eine andere Rechnung. Steht hier etwas, das du nie bekommen hast, dann hast du zu viel gezählt.",
    ),
    "fr": (
        "<span>Total de la facture</span>",
        "<span>Associé (hors TVA)</span>",
        "<span>Reste ouvert</span>",
        ">Reprendre les prix</button>",
        "Attention : le total de la facture est exprimé TVA comprise et les lignes sont exprimées hors TVA. L’écart entre le total et la somme ci-dessous correspond donc en grande partie à la TVA, et non à un trou dans votre saisie.",
        "ligne(s) ne comptent pas dans les montants : le prix ou l’unité n’est pas établi. Vous les voyez ci-dessus comme « indéterminable ».",
        '<h2 class="fc-blok-kop">Saisi, mais pas sur cette facture</h2>',
        "· réception 20 Avr",
        "Y a-t-il ici quelque chose qui a bien été livré ? Alors cela figure probablement sur une autre facture. Y a-t-il quelque chose que vous n’avez jamais reçu ? Alors vous avez compté trop.",
    ),
}
GEEN_REGELS: dict[str, str] = {
    "nl": "Deze factuur heeft nog geen regels.",
    "en": "This invoice has no lines yet.",
    "de": "Diese Rechnung hat noch keine Positionen.",
    "fr": "Cette facture n’a pas encore de lignes.",
}

FACTUREN = reverse("sourcing:facturen_page")
ROL = TenantStaff.ROLE_BAKER

FACTUREN_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h1>Inkoopfacturen</h1>",
        ">Alle leveringen</a>",
        "'Andere factuur kiezen' : 'Factuur kiezen'",
        ">Versturen</span>",
        ">Versturen...</span>",
        "De factuur wordt gelezen en naast je eigen invoer gelegd. Prijzen landen pas als jij ze overneemt.",
        '<span class="po-count">2 regels</span>',
        '<span class="po-count">1 regel</span>',
        ">Afstemmen</a>",
        ">Factuur</a>",
        ">Te controleren</span>",
        ">Verwerkt</span>",
        ">Mislukt</span>",
        ">Onbekende leverancier</span>",
    ),
    "en": (
        "<h1>Purchase invoices</h1>",
        ">All incoming deliveries</a>",
        "'Choose another invoice' : 'Choose invoice'",
        ">Send</span>",
        ">Sending...</span>",
        "The invoice is read and placed next to your own entries. Prices are only applied once you accept them.",
        '<span class="po-count">2 lines</span>',
        '<span class="po-count">1 line</span>',
        ">Reconcile</a>",
        ">Invoice</a>",
        ">To check</span>",
        ">Processed</span>",
        ">Failed</span>",
        ">Unknown supplier</span>",
    ),
    "de": (
        "<h1>Eingangsrechnungen</h1>",
        ">Gesamter Wareneingang</a>",
        "'Andere Rechnung wählen' : 'Rechnung wählen'",
        ">Senden</span>",
        ">Wird gesendet...</span>",
        "Die Rechnung wird gelesen und neben deine eigene Erfassung gelegt. Preise werden erst übernommen, wenn du sie bestätigst.",
        '<span class="po-count">2 Positionen</span>',
        '<span class="po-count">1 Position</span>',
        ">Abgleichen</a>",
        ">Rechnung</a>",
        ">Zu prüfen</span>",
        ">Bearbeitet</span>",
        ">Fehlgeschlagen</span>",
        ">Unbekannter Lieferant</span>",
    ),
    "fr": (
        "<h1>Factures d’achat</h1>",
        ">Toutes les réceptions</a>",
        "'Choisir une autre facture' : 'Choisir une facture'",
        ">Envoyer</span>",
        ">Envoi en cours...</span>",
        "La facture est lue et placée à côté de votre propre saisie. Les prix ne sont appliqués que lorsque vous les reprenez.",
        '<span class="po-count">2 lignes</span>',
        '<span class="po-count">1 ligne</span>',
        ">Rapprocher</a>",
        ">Facture</a>",
        ">À vérifier</span>",
        ">Traité</span>",
        ">Échec</span>",
        ">Fournisseur inconnu</span>",
    ),
}
LEEG: dict[str, str] = {
    "nl": "Nog geen facturen ingelezen.",
    "en": "No invoices read yet.",
    "de": "Noch keine Rechnungen eingelesen.",
    "fr": "Aucune facture lue pour le moment.",
}


class FacturenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")
        self.concept = self._factuur(self.supplier, FactuurStatus.CONCEPT, 2, bestand=True)
        self._factuur(None, FactuurStatus.VERWERKT, 1)
        self._factuur(self.supplier, FactuurStatus.MISLUKT, 0)

    def _factuur(
        self, supplier: Supplier | None, status: str, regels: int, bestand: bool = False
    ) -> Inkoopfactuur:
        factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            status=status,
            factuurdatum=date(2026, 5, 1),
            totaal=Decimal("100"),
        )
        if bestand:
            factuur.bestand = SimpleUploadedFile("f.pdf", b"x", content_type="application/pdf")
            factuur.save()
        for _ in range(regels):
            InkoopfactuurRegel.objects.create(
                factuur=factuur, ruwe_naam="Tarwebloem", hoeveelheid=Decimal("25"), eenheid="kg"
            )
        return factuur

    def test_overzicht_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, FACTUREN, rol=ROL)
                controleer(self, taal, html, FACTUREN_TEKST)

    def test_lege_stand_in_vier_talen(self) -> None:
        Inkoopfactuur.objects.all().delete()
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, FACTUREN, rol=ROL)
                self.assertTrue(LEEG[taal] in html, taal)
                if taal != "nl":
                    self.assertFalse(LEEG["nl"] in html, taal)


class FactuurGegevens(BestellingTaalTestCase):
    """Een factuur met vier regels (klopt, verschil, aantal onbekend, geen levering)."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Zonnebloemmeel")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            factuurnummer="F-1",
            factuurdatum=date(2026, 5, 1),
            totaal=Decimal("100"),
            status=FactuurStatus.CONCEPT,
        )
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=date(2026, 4, 20),
            status=LeveringStatus.BEVESTIGD,
        )
        self.leveringsregels = [
            Leveringsregel.objects.create(
                levering=levering,
                ingredient=self.bloem,
                ruwe_naam="Tarwebloem",
                hoeveelheid=Decimal("25"),
                eenheid="kg",
            )
            for _ in range(4)
        ]
        # klopt (met prijs), verschil, aantal onbekend, geen levering
        self._regel(Decimal("25"), self.leveringsregels[0], prijs=Decimal("40"))
        self._regel(Decimal("30"), self.leveringsregels[1])
        self._regel(None, self.leveringsregels[2])
        self._regel(Decimal("10"), None)

    def _regel(
        self,
        hoeveelheid: Decimal | None,
        leveringsregel: Leveringsregel | None,
        prijs: Decimal | None = None,
    ) -> InkoopfactuurRegel:
        return InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=leveringsregel,
            ruwe_naam="Tarwebloem",
            hoeveelheid=hoeveelheid,
            eenheid="kg",
            prijs=prijs,
            prijs_soort=PrijsSoort.PER_COLLI if prijs else "",
        )


class FactuurAfstemmenTaalTests(FactuurGegevens):
    def test_afstemmen_in_vier_talen(self) -> None:
        url = reverse("sourcing:factuur_afstemmen_page", args=[self.factuur.pk])
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, url, rol=ROL)
                controleer(self, taal, html, AFSTEMMEN_TEKST)
                controleer(self, taal, html, AFSTEMMEN_VOET)

    def test_bedragen_boven_duizend_via_het_filter_bedrag(self) -> None:
        # NL-13c: regelbedrag en totaal gekoppeld (25 x 40) in de notatie van de taal.
        url = reverse("sourcing:factuur_afstemmen_page", args=[self.factuur.pk])
        for taal, tekst in {"nl": "€ 1.000,00", "en": "€1,000.00"}.items():
            with self.subTest(taal=taal):
                html = self.pagina(taal, url, rol=ROL)
                self.assertIn(f"<strong>{tekst}</strong>", html)
                self.assertIn(f'<td class="fc-r"> {tekst} </td>', html)

    def test_factuur_zonder_regels_in_vier_talen(self) -> None:
        self.factuur.regels.all().delete()
        url = reverse("sourcing:factuur_afstemmen_page", args=[self.factuur.pk])
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, url, rol=ROL)
                self.assertTrue(GEEN_REGELS[taal] in html, taal)
                if taal != "nl":
                    self.assertFalse(GEEN_REGELS["nl"] in html, taal)


MELDINGEN: dict[str, dict[str, str]] = {
    "nl": {
        "weg": "Deze factuur bestaat niet meer.",
        "prijzen": "1 prijzen overgenomen uit de factuur.",
        "geen_prijzen": "Er stonden geen gekoppelde regels met een bruikbare prijs op deze factuur.",
        "regel_weg": "Deze factuurregel bestaat niet meer.",
        "kies_ingredient": "Kies een ingredient om de levering van te maken.",
        "aangemaakt": "Levering aangemaakt voor Tarwebloem. Dezelfde naam koppelt voortaan vanzelf.",
        "kies_leverancier": "Kies een leverancier.",
        "gezet": "Leverancier gezet op Meneba.",
        "al_gekoppeld": "Deze regel hangt al aan een levering.",
        "geen_leverancier": "Deze factuur heeft nog geen leverancier.",
        "onbekend_ingredient": "Onbekend ingredient.",
        "geen_aantal": "Deze regel heeft geen bruikbaar aantal.",
        "kies_ingredient_veld": "Kies een ingredient.",
    },
    "en": {
        "weg": "This invoice no longer exists.",
        "prijzen": "1 prices copied from the invoice.",
        "geen_prijzen": "This invoice had no linked lines with a usable price.",
        "regel_weg": "This invoice line no longer exists.",
        "kies_ingredient": "Choose an ingredient to create the delivery for.",
        "aangemaakt": "Delivery created for Tarwebloem. The same name will now link automatically.",
        "kies_leverancier": "Choose a supplier.",
        "gezet": "Supplier set to Meneba.",
        "al_gekoppeld": "This line is already linked to a delivery.",
        "geen_leverancier": "This invoice has no supplier yet.",
        "onbekend_ingredient": "Unknown ingredient.",
        "geen_aantal": "This line has no usable quantity.",
        "kies_ingredient_veld": "Choose an ingredient.",
    },
    "de": {
        "weg": "Diese Rechnung existiert nicht mehr.",
        "prijzen": "1 Preise aus der Rechnung übernommen.",
        "geen_prijzen": "Auf dieser Rechnung standen keine zugeordneten Positionen mit einem brauchbaren Preis.",
        "regel_weg": "Diese Rechnungsposition existiert nicht mehr.",
        "kies_ingredient": "Wähle eine Zutat, für die der Wareneingang angelegt werden soll.",
        "aangemaakt": "Wareneingang für Tarwebloem angelegt. Derselbe Name wird künftig automatisch zugeordnet.",
        "kies_leverancier": "Wähle einen Lieferanten.",
        "gezet": "Lieferant auf Meneba gesetzt.",
        "al_gekoppeld": "Diese Position ist bereits einem Wareneingang zugeordnet.",
        "geen_leverancier": "Diese Rechnung hat noch keinen Lieferanten.",
        "onbekend_ingredient": "Unbekannte Zutat.",
        "geen_aantal": "Diese Position hat keine brauchbare Menge.",
        "kies_ingredient_veld": "Wähle eine Zutat.",
    },
    "fr": {
        "weg": "Cette facture n’existe plus.",
        "prijzen": "1 prix repris de la facture.",
        "geen_prijzen": "Cette facture ne comportait aucune ligne associée avec un prix exploitable.",
        "regel_weg": "Cette ligne de facture n’existe plus.",
        "kies_ingredient": "Choisissez un ingrédient pour créer la réception.",
        "aangemaakt": "Réception créée pour Tarwebloem. Le même nom sera désormais associé automatiquement.",
        "kies_leverancier": "Choisissez un fournisseur.",
        "gezet": "Fournisseur défini sur Meneba.",
        "al_gekoppeld": "Cette ligne est déjà associée à une réception.",
        "geen_leverancier": "Cette facture n’a pas encore de fournisseur.",
        "onbekend_ingredient": "Ingrédient inconnu.",
        "geen_aantal": "Cette ligne n’a pas de quantité exploitable.",
        "kies_ingredient_veld": "Choisissez un ingrédient.",
    },
}


class FactuurMeldingenTaalTests(FactuurGegevens):
    """Meldingen na een actie op een factuur; erft de gegevens van het afstemscherm."""

    def _meldingen(self, taal: str, url: str, gegevens: dict[str, object]) -> list[str]:
        response = self.client_voor(taal, ROL).post(url, gegevens, follow=True)
        return [str(bericht) for bericht in response.context["messages"]]

    def test_acties_in_vier_talen(self) -> None:
        onbekend = reverse("sourcing:factuur_prijzen_overnemen", args=[999999])
        prijzen = reverse("sourcing:factuur_prijzen_overnemen", args=[self.factuur.pk])
        leeg = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.supplier)
        zonder = reverse("sourcing:factuur_prijzen_overnemen", args=[leeg.pk])
        leverancier = reverse("sourcing:factuur_leverancier_zetten", args=[self.factuur.pk])
        weg = reverse("sourcing:factuurregel_levering_maken", args=[self.factuur.pk, 999999])
        for taal in TALEN:
            tekst = MELDINGEN[taal]
            regel = self._regel(Decimal("10"), None)
            regel.ruwe_naam = f"Bloem {taal}"
            regel.save()
            maken = reverse(
                "sourcing:factuurregel_levering_maken", args=[self.factuur.pk, regel.pk]
            )
            with self.subTest(taal=taal):
                self.assertEqual(self._meldingen(taal, onbekend, {}), [tekst["weg"]])
                self.assertEqual(self._meldingen(taal, zonder, {}), [tekst["geen_prijzen"]])
                self.assertEqual(self._meldingen(taal, weg, {}), [tekst["regel_weg"]])
                self.assertEqual(self._meldingen(taal, maken, {}), [tekst["kies_ingredient"]])
                self.assertEqual(
                    self._meldingen(taal, leverancier, {}), [tekst["kies_leverancier"]]
                )
                self.assertEqual(
                    self._meldingen(taal, leverancier, {"supplier": self.supplier.pk}),
                    [tekst["gezet"]],
                )
                self.assertEqual(self._meldingen(taal, prijzen, {}), [tekst["prijzen"]])
                self.assertEqual(
                    self._meldingen(taal, maken, {"ingredient": self.bloem.pk}),
                    [tekst["aangemaakt"].replace("Tarwebloem", regel.ruwe_naam)],
                )

    def test_fouten_van_de_service_en_de_formulieren_in_vier_talen(self) -> None:
        gekoppeld = self.factuur.regels.filter(leveringsregel__isnull=False).first()
        zonder_aantal = self._regel(None, None)
        vrij = self._regel(Decimal("10"), None)
        andere = Ingredient.objects.create(tenant=self.other_tenant, name="Elders")
        for taal in TALEN:
            tekst = MELDINGEN[taal]
            with self.subTest(taal=taal), translation.override(taal):
                assert gekoppeld is not None
                with self.assertRaisesMessage(FactuurregelLeveringError, tekst["al_gekoppeld"]):
                    maak_levering_uit_factuurregel(gekoppeld, self.bloem)
                with self.assertRaisesMessage(
                    FactuurregelLeveringError, tekst["onbekend_ingredient"]
                ):
                    maak_levering_uit_factuurregel(vrij, andere)
                with self.assertRaisesMessage(FactuurregelLeveringError, tekst["geen_aantal"]):
                    maak_levering_uit_factuurregel(zonder_aantal, self.bloem)
                factuur = Inkoopfactuur.objects.create(tenant=self.tenant)
                regel = InkoopfactuurRegel.objects.create(
                    factuur=factuur, ruwe_naam="X", hoeveelheid=Decimal("1")
                )
                with self.assertRaisesMessage(FactuurregelLeveringError, tekst["geen_leverancier"]):
                    maak_levering_uit_factuurregel(regel, self.bloem)
                leverancier = FactuurLeverancierForm({}, tenant=self.tenant)
                leverancier.is_valid()
                self.assertEqual(leverancier.errors["supplier"], [tekst["kies_leverancier"]])
                ingredient = FactuurregelLeveringForm({}, tenant=self.tenant)
                ingredient.is_valid()
                self.assertEqual(ingredient.errors["ingredient"], [tekst["kies_ingredient_veld"]])
