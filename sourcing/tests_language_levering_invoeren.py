"""Levering invoeren (BO16T026 e.v.) in vier talen."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone, translation

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from recipes.models import Ingredient
from sourcing.models import Supplier
from sourcing.services.levering_handmatig import (
    HandmatigeLeveringError,
    HandmatigeRegel,
    bepaal_supplier,
    maak_handmatige_levering,
)
from sourcing.views import _first_error

INVOEREN = reverse("sourcing:levering_invoeren_page")

STAP_WIE: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h1>Levering invoeren</h1>",
        ">Alle leveringen</a>",
        ">Leverancier</span>",
        ">+ Andere</button>",
        'placeholder="Naam van de leverancier"',
        ">Wanneer geleverd</span>",
        "'Vandaag, %(datum)s'.split",
        ">Gisteren</button>",
        ">Andere dag</button>",
        "De dag hoeft niet exact te kloppen voor de massabalans, zolang hij maar in de juiste periode valt.",
        ">Verder</button>",
    ),
    "en": (
        "<h1>Enter delivery</h1>",
        ">All incoming deliveries</a>",
        ">Supplier</span>",
        ">+ Other</button>",
        'placeholder="Name of the supplier"',
        ">When delivered</span>",
        "'Today, %(datum)s'.split",
        ">Yesterday</button>",
        ">Other day</button>",
        "The day does not have to be exact for the mass balance, as long as it falls within the right period.",
        ">Continue</button>",
    ),
    "de": (
        "<h1>Wareneingang erfassen</h1>",
        ">Gesamter Wareneingang</a>",
        ">Lieferant</span>",
        ">+ Anderer</button>",
        'placeholder="Name des Lieferanten"',
        ">Wann geliefert</span>",
        "'Heute, %(datum)s'.split",
        ">Gestern</button>",
        ">Anderer Tag</button>",
        "Der Tag muss für die Mengenbilanz nicht exakt stimmen, solange er im richtigen Zeitraum liegt.",
        ">Weiter</button>",
    ),
    "fr": (
        "<h1>Saisir une réception</h1>",
        ">Toutes les réceptions</a>",
        ">Fournisseur</span>",
        ">+ Autre</button>",
        'placeholder="Nom du fournisseur"',
        ">Date de réception</span>",
        "'Aujourd’hui, %(datum)s'.split",
        ">Hier</button>",
        ">Autre jour</button>",
        "Le jour n’a pas besoin d’être exact pour le bilan matière, tant qu’il tombe dans la bonne période.",
        ">Continuer</button>",
    ),
}
STAP_WAT: dict[str, tuple[str, ...]] = {
    "nl": (
        "<strong>Zelfde als vorige keer</strong>",
        "'%(datum)s, %(aantal)s regel overnemen'",
        "'%(datum)s, %(aantal)s regels overnemen'",
        '<option value="zak">zak</option>',
        '<option value="stuks">stuks</option>',
        '<option value="doos">doos</option>',
        '<option value="krat">krat</option>',
        'placeholder="per stuk"',
        'aria-label="Regel weghalen"',
    ),
    "en": (
        "<strong>Same as last time</strong>",
        "'%(datum)s, copy %(aantal)s line'",
        "'%(datum)s, copy %(aantal)s lines'",
        '<option value="zak">bag</option>',
        '<option value="stuks">pieces</option>',
        '<option value="doos">box</option>',
        '<option value="krat">crate</option>',
        'placeholder="per item"',
        'aria-label="Remove line"',
    ),
    "de": (
        "<strong>Wie beim letzten Mal</strong>",
        "'%(datum)s, %(aantal)s Position übernehmen'",
        "'%(datum)s, %(aantal)s Positionen übernehmen'",
        '<option value="zak">Sack</option>',
        '<option value="stuks">Stück</option>',
        '<option value="doos">Karton</option>',
        '<option value="krat">Kiste</option>',
        'placeholder="pro Stück"',
        'aria-label="Position entfernen"',
    ),
    "fr": (
        "<strong>Comme la dernière fois</strong>",
        "'%(datum)s, reprendre %(aantal)s ligne'",
        "'%(datum)s, reprendre %(aantal)s lignes'",
        '<option value="zak">sac</option>',
        '<option value="stuks">pièces</option>',
        '<option value="doos">carton</option>',
        '<option value="krat">caisse</option>',
        'placeholder="par pièce"',
        'aria-label="Retirer la ligne"',
    ),
}


STAP_KLAAR: dict[str, tuple[str, ...]] = {
    "nl": (
        ">+ Regel toevoegen</button>",
        'placeholder="Zoek een ingredient"',
        "Geen ingredient gevonden. Maak het eerst aan bij Ingredienten.",
        ">Sluiten</button>",
        ">Levering opslaan</span>",
        ">Opslaan...</span>",
        ">Terug</button>",
        "Prijs hoeft nu niet. Die vult zich later bij als je de factuur aanhangt.",
        "'%(leverancier)s opgeslagen'.split",
        "'%(aantal)s regel. Staat meteen in de massabalans en in het spoor terug.'",
        "'%(aantal)s regels. Staat meteen in de massabalans en in het spoor terug.'",
        ": 'Opgeslagen'",
        ">Nog een levering invoeren</button>",
        ">Naar het overzicht</button>",
    ),
    "en": (
        ">+ Add line</button>",
        'placeholder="Search for an ingredient"',
        "No ingredient found. Create it first under Ingredients.",
        ">Close</button>",
        ">Save delivery</span>",
        ">Saving...</span>",
        ">Back</button>",
        "No price needed now. It is filled in later when you attach the invoice.",
        "'Delivery from %(leverancier)s saved'.split",
        "'%(aantal)s line. It appears straight away in the mass balance and in the trace back.'",
        "'%(aantal)s lines. They appear straight away in the mass balance and in the trace back.'",
        ": 'Saved'",
        ">Enter another delivery</button>",
        ">Go to the overview</button>",
    ),
    "de": (
        ">+ Position hinzufügen</button>",
        'placeholder="Zutat suchen"',
        "Keine Zutat gefunden. Lege sie zuerst unter Zutaten an.",
        ">Schließen</button>",
        ">Wareneingang speichern</span>",
        ">Speichern...</span>",
        ">Zurück</button>",
        "Der Preis ist jetzt nicht nötig. Er wird später ergänzt, wenn du die Rechnung anhängst.",
        "'Wareneingang von %(leverancier)s gespeichert'.split",
        "'%(aantal)s Position. Erscheint sofort in der Mengenbilanz und in der Rückwärtsverfolgung.'",
        "'%(aantal)s Positionen. Erscheinen sofort in der Mengenbilanz und in der Rückwärtsverfolgung.'",
        ": 'Gespeichert'",
        ">Weiteren Wareneingang erfassen</button>",
        ">Zur Übersicht</button>",
    ),
    "fr": (
        ">+ Ajouter une ligne</button>",
        'placeholder="Rechercher un ingrédient"',
        "Aucun ingrédient trouvé. Créez-le d’abord dans Ingrédients.",
        ">Fermer</button>",
        ">Enregistrer la réception</span>",
        ">Enregistrement...</span>",
        ">Retour</button>",
        "Le prix n’est pas nécessaire maintenant. Il sera complété plus tard quand vous joindrez la facture.",
        "'Réception de %(leverancier)s enregistrée'.split",
        "'%(aantal)s ligne. Apparaît aussitôt dans le bilan matière et dans la traçabilité amont.'",
        "'%(aantal)s lignes. Apparaissent aussitôt dans le bilan matière et dans la traçabilité amont.'",
        ": 'Enregistré'",
        ">Saisir une autre réception</button>",
        ">Aller à l’aperçu</button>",
    ),
}


def _strak(tekst: str) -> str:
    """Haal spaties rond tags weg, zodat de test niet afhangt van de opmaak van het sjabloon."""
    return re.sub(r"\s*([<>])\s*", r"\1", tekst)


class LeveringInvoerenTaalTests(BestellingTaalTestCase):
    def _controleer(self, taal: str, html: str, tekst: dict[str, tuple[str, ...]]) -> None:
        html = _strak(html)
        for gevraagd in tekst[taal]:
            self.assertTrue(_strak(gevraagd) in html, f"{taal}: {gevraagd}")
        if taal != "nl":
            for nl in tekst["nl"]:
                if nl not in tekst[taal]:
                    self.assertFalse(_strak(nl) in html, f"{taal} toont nog NL: {nl}")

    def test_invoerscherm_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, INVOEREN, rol=TenantStaff.ROLE_BAKER)
                self._controleer(taal, html, STAP_WIE)
                self._controleer(taal, html, STAP_WAT)
                self._controleer(taal, html, STAP_KLAAR)


# Meldingen van de API en de service achter Levering invoeren (BO16T029).
GEEN_LEVERANCIER: dict[str, str] = {
    "nl": "Kies een leverancier of vul een naam in.",
    "en": "Choose a supplier or enter a name.",
    "de": "Wähle einen Lieferanten oder gib einen Namen ein.",
    "fr": "Choisissez un fournisseur ou saisissez un nom.",
}
BEIDE: dict[str, str] = {
    "nl": "Kies een bestaande leverancier óf vul een nieuwe naam in.",
    "en": "Choose either an existing supplier or enter a new name.",
    "de": "Wähle entweder einen bestehenden Lieferanten oder gib einen neuen Namen ein.",
    "fr": "Choisissez soit un fournisseur existant, soit un nouveau nom.",
}
TOEKOMST: dict[str, str] = {
    "nl": "De leveringsdatum ligt in de toekomst.",
    "en": "The delivery date is in the future.",
    "de": "Das Datum des Wareneingangs liegt in der Zukunft.",
    "fr": "La date de réception est dans le futur.",
}
ONBEKEND: dict[str, str] = {
    "nl": "Onbekende leverancier.",
    "en": "Unknown supplier.",
    "de": "Unbekannter Lieferant.",
    "fr": "Fournisseur inconnu.",
}
GEEN_REGEL: dict[str, str] = {
    "nl": "Voeg minstens één regel toe.",
    "en": "Add at least one line.",
    "de": "Füge mindestens eine Position hinzu.",
    "fr": "Ajoutez au moins une ligne.",
}
INGREDIENT_WEG: dict[str, str] = {
    "nl": "Eén van de gekozen ingredienten bestaat niet meer.",
    "en": "One of the chosen ingredients no longer exists.",
    "de": "Eine der gewählten Zutaten existiert nicht mehr.",
    "fr": "L’un des ingrédients choisis n’existe plus.",
}
HOEVEELHEID: dict[str, str] = {
    "nl": "Vul bij elke regel een hoeveelheid groter dan nul in.",
    "en": "Enter a quantity greater than zero on every line.",
    "de": "Gib bei jeder Position eine Menge größer als null ein.",
    "fr": "Saisissez sur chaque ligne une quantité supérieure à zéro.",
}
FACTUUR_BESTAND: dict[str, str] = {
    "nl": "Gebruik een foto (jpg/png) of een PDF van de factuur.",
    "en": "Use a photo (jpg/png) or a PDF of the invoice.",
    "de": "Verwende ein Foto (jpg/png) oder ein PDF der Rechnung.",
    "fr": "Utilisez une photo (jpg/png) ou un PDF de la facture.",
}
ONGELDIG: dict[str, str] = {
    "nl": "Ongeldige invoer",
    "en": "Invalid input",
    "de": "Ungültige Eingabe",
    "fr": "Saisie invalide",
}


class LeveringInvoerenMeldingenTests(FrozenTimeMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Zonnebloemmeel")

    def _post(self, taal: str, body: dict[str, object]) -> str:
        response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(
            reverse("sourcing:levering_handmatig_aanmaken"),
            data=json.dumps(body),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        return str(response.json()["error"])

    def test_api_meldingen_in_vier_talen(self) -> None:
        vandaag = timezone.localdate()
        regel = {"ingredient_id": self.bloem.pk, "hoeveelheid": "1", "eenheid": "kg"}
        for taal in TALEN:
            with self.subTest(taal=taal):
                leeg = self._post(taal, {"leveringsdatum": vandaag.isoformat(), "regels": [regel]})
                self.assertEqual(leeg, GEEN_LEVERANCIER[taal])
                beide = self._post(
                    taal,
                    {
                        "supplier_id": self.supplier.pk,
                        "supplier_naam": "Landgoud",
                        "leveringsdatum": vandaag.isoformat(),
                        "regels": [regel],
                    },
                )
                self.assertEqual(beide, BEIDE[taal])
                toekomst = self._post(
                    taal,
                    {
                        "supplier_id": self.supplier.pk,
                        "leveringsdatum": (vandaag + timedelta(days=3)).isoformat(),
                        "regels": [regel],
                    },
                )
                self.assertEqual(toekomst, TOEKOMST[taal])
                vreemd = self._post(
                    taal,
                    {
                        "supplier_id": 999999,
                        "leveringsdatum": vandaag.isoformat(),
                        "regels": [regel],
                    },
                )
                self.assertEqual(vreemd, ONBEKEND[taal])

    def test_onbekende_leverancier_bij_vorige_levering(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                response = self.client_voor(taal, TenantStaff.ROLE_BAKER).get(
                    reverse("sourcing:levering_handmatig_vorige", args=[999999])
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["error"], ONBEKEND[taal])

    def test_service_meldingen_in_vier_talen(self) -> None:
        vandaag = timezone.localdate()
        for taal in TALEN:
            with self.subTest(taal=taal), translation.override(taal):
                with self.assertRaisesMessage(HandmatigeLeveringError, GEEN_LEVERANCIER[taal]):
                    bepaal_supplier(self.tenant, supplier_id=None, naam=" ")
                with self.assertRaisesMessage(HandmatigeLeveringError, ONBEKEND[taal]):
                    bepaal_supplier(self.tenant, supplier_id=999999, naam="")
                with self.assertRaisesMessage(HandmatigeLeveringError, GEEN_REGEL[taal]):
                    maak_handmatige_levering(
                        tenant=self.tenant,
                        supplier=self.supplier,
                        leveringsdatum=vandaag,
                        regels=[],
                    )
                weg = HandmatigeRegel(ingredient_id=999999, hoeveelheid=Decimal("1"))
                with self.assertRaisesMessage(HandmatigeLeveringError, INGREDIENT_WEG[taal]):
                    maak_handmatige_levering(
                        tenant=self.tenant,
                        supplier=self.supplier,
                        leveringsdatum=vandaag,
                        regels=[weg],
                    )
                nul = HandmatigeRegel(ingredient_id=self.bloem.pk, hoeveelheid=Decimal("0"))
                with self.assertRaisesMessage(HandmatigeLeveringError, HOEVEELHEID[taal]):
                    maak_handmatige_levering(
                        tenant=self.tenant,
                        supplier=self.supplier,
                        leveringsdatum=vandaag,
                        regels=[nul],
                    )

    def test_factuur_upload_en_terugval_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(
                    reverse("sourcing:factuur_upload"),
                    {"bestand": SimpleUploadedFile("factuur.txt", b"geen factuur")},
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], FACTUUR_BESTAND[taal])
                with translation.override(taal):
                    self.assertEqual(_first_error({}), ONGELDIG[taal])
