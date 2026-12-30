"""Instellingen, tabblad Deegpotten in vier talen (BO08T129 e.v.).

Alleen weergavetekst: de potten, de kilo's, de koppelingen met producten en het bewaren via
``/api/dough-pools/`` zijn niet geraakt.
"""

from __future__ import annotations

import re
from decimal import Decimal
from html import unescape

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import DoughPool, DoughPoolMember, Product
from recipes.models import Recipe

SCHEMA = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
SCHEMA["3"] = {"bakes": True, "kilos": "80.000", "serves": [4, 5]}

KOP: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Deegpotten<",
        ">Nieuwe pot<",
        "Je stelt per basisdeeg in hoeveel kilo je ervan maakt op een bakdag, en welke afhaaldagen daaruit bediend worden.",
        "zodat je niet meer per product in stuks hoeft bij te houden.",
        "Nog geen deegpotten. Maak er een aan om te beginnen.",
    ),
    "en": (
        ">Dough pools<",
        ">New pool<",
        "Per base dough you set how many kilos you make of it on a baking day, and which collection days are served from it.",
        "so you no longer have to keep track per product in pieces.",
        "No dough pools yet. Create one to get started.",
    ),
    "de": (
        ">Teigkontingente<",
        ">Neues Kontingent<",
        "Du legst pro Basisteig fest, wie viele Kilo du davon an einem Backtag machst und welche Abholtage daraus bedient werden.",
        "sodass du nicht mehr pro Produkt in Stück mitzählen musst.",
        "Noch keine Teigkontingente. Lege eines an, um zu beginnen.",
    ),
    "fr": (
        ">Réserves de pâte<",
        ">Nouvelle réserve<",
        "Vous indiquez, pour chaque pâte de base, combien de kilos vous en préparez un jour de cuisson et quels jours de retrait en sont servis.",
        "afin que vous n’ayez plus à suivre les quantités par produit en pièces.",
        "Aucune réserve de pâte pour le moment. Créez-en une pour commencer.",
    ),
}

POT: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Aan<",
        ">maandag<",
        ">zondag<",
        "80 kg",
        ">voor do, vr<",
        ">geen bak<",
        ">kg, voor:<",
        "Vink de dagen aan waarop je dit deeg maakt, hoeveel kilo, en welke afhaaldagen daaruit bediend worden.",
        ">Weekschema opslaan<",
        ">Annuleren<",
        ">Weekschema aanpassen<",
        ">Welk deeg is dit<",
        ">geen recept gekoppeld<",
        "Bepaalt welke producten hieronder worden voorgesteld.",
        ">Deze dag anders<",
        'aria-label="Bakdag voor Wit basisdeeg"',
        'aria-label="Kilo\'s voor deze bakdag"',
        ">Opslaan<",
        ">Weer volgens schema<",
        "De datum is de<strong>bakdag</strong>, niet de afhaaldag",
        "'Kilo's op %(naam)s'",
    ),
    "en": (
        ">On<",
        ">Monday<",
        ">Sunday<",
        "80 kg",
        ">for Thu, Fri<",
        ">no bake<",
        ">kg, for:<",
        "Tick the days on which you make this dough, how many kilos, and which collection days are served from it.",
        ">Save weekly schedule<",
        ">Cancel<",
        ">Edit weekly schedule<",
        ">Which dough is this<",
        ">no recipe linked<",
        "Determines which products are suggested below.",
        ">This day differently<",
        'aria-label="Baking day for Wit basisdeeg"',
        'aria-label="Kilos for this baking day"',
        ">Save<",
        ">Back to schedule<",
        "The date is the<strong>baking day</strong>, not the collection day",
        "'Kilos on %(naam)s'",
    ),
    "de": (
        ">Ein<",
        ">Montag<",
        ">Sonntag<",
        "80 kg",
        ">für Do, Fr<",
        ">kein Backgang<",
        ">kg, für:<",
        "Hake die Tage an, an denen du diesen Teig machst, wie viele Kilo, und welche Abholtage daraus bedient werden.",
        ">Wochenplan speichern<",
        ">Abbrechen<",
        ">Wochenplan anpassen<",
        ">Welcher Teig ist das<",
        ">kein Rezept verknüpft<",
        "Bestimmt, welche Produkte unten vorgeschlagen werden.",
        ">Diesen Tag anders<",
        'aria-label="Backtag für Wit basisdeeg"',
        'aria-label="Kilo für diesen Backtag"',
        ">Speichern<",
        ">Wieder nach Plan<",
        "Das Datum ist der<strong>Backtag</strong>, nicht der Abholtag",
        "'Kilo am %(naam)s'",
    ),
    "fr": (
        ">Activé<",
        ">lundi<",
        ">dimanche<",
        "80 kg",
        ">pour jeu, ven<",
        ">pas de fournée<",
        ">kg, pour :<",
        "Cochez les jours où vous préparez cette pâte, combien de kilos, et quels jours de retrait en sont servis.",
        ">Enregistrer le planning hebdomadaire<",
        ">Annuler<",
        ">Modifier le planning hebdomadaire<",
        ">De quelle pâte s’agit-il<",
        ">aucune recette associée<",
        "Détermine quels produits sont proposés ci-dessous.",
        ">Ce jour autrement<",
        'aria-label="Jour de cuisson pour Wit basisdeeg"',
        'aria-label="Kilos pour ce jour de cuisson"',
        ">Enregistrer<",
        ">Revenir au planning<",
        "La date est le<strong>jour de cuisson</strong>, pas le jour de retrait",
        "'Kilos le %(naam)s'",
    ),
}

LEDEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Producten uit deze pot<",
        "914 g deeg per stuk",
        "(handmatig)",
        "kan niet gewogen worden: vul een stuksgewicht of een handmatig deeggewicht in, anders telt dit product niet mee in de pot",
        "1 product(en) tellen nu niet mee in deze pot.",
        ">staat op inactief<",
        ">uit dit deeg<",
        "Producten die al in een andere pot zitten staan er niet bij: een product hoort bij hoogstens een pot.",
        ">Producten opslaan<",
        ">Producten kiezen<",
        ">Pot uitzetten<",
        ">Verwijderen<",
    ),
    "en": (
        ">Products from this pool<",
        "914 g of dough per piece",
        "(manual)",
        "cannot be weighed: enter a piece weight or a manual dough weight, otherwise this product does not count in the pool",
        "1 product(s) do not count in this pool at the moment.",
        ">is set to inactive<",
        ">from this dough<",
        "Products that are already in another pool are not listed: a product belongs to at most one pool.",
        ">Save products<",
        ">Choose products<",
        ">Turn pool off<",
        ">Delete<",
    ),
    "de": (
        ">Produkte aus diesem Kontingent<",
        "914 g Teig pro Stück",
        "(manuell)",
        "kann nicht gewogen werden: Trage ein Stückgewicht oder ein manuelles Teiggewicht ein, sonst zählt dieses Produkt im Kontingent nicht mit",
        "1 Produkt(e) zählen derzeit nicht in diesem Kontingent mit.",
        ">ist auf inaktiv gesetzt<",
        ">aus diesem Teig<",
        "Produkte, die schon in einem anderen Kontingent sind, werden nicht angezeigt: Ein Produkt gehört zu höchstens einem Kontingent.",
        ">Produkte speichern<",
        ">Produkte auswählen<",
        ">Kontingent ausschalten<",
        ">Löschen<",
    ),
    "fr": (
        ">Produits de cette réserve<",
        "914 g de pâte par pièce",
        "(manuel)",
        "ne peut pas être pesé : renseignez un poids à la pièce ou un poids de pâte manuel, sinon ce produit ne compte pas dans la réserve",
        "1 produit(s) ne comptent pas actuellement dans cette réserve.",
        ">est inactif<",
        ">de cette pâte<",
        "Les produits déjà présents dans une autre réserve n’apparaissent pas : un produit appartient à une seule réserve au plus.",
        ">Enregistrer les produits<",
        ">Choisir les produits<",
        ">Désactiver la réserve<",
        ">Supprimer<",
    ),
}

MODALS_EN_SCRIPT: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Nieuwe deegpot<",
        ">Naam van het basisdeeg<",
        ">Aanmaken<",
        ">Deegpot verwijderen<",
        'Weet je zeker dat je de pot "<strong>%(naam)s</strong>" wilt verwijderen? De webshop valt voor deze producten terug op de gewone plafonds.',
        "kilosIn: 'Vul de kilo's in voor %(naam)s.'",
        "mislukt: 'Opslaan mislukt'",
        "datumKilo: 'Vul een datum en een aantal kilo in'",
        "bakdagWissen: 'Vul de bakdag in die je wilt wissen'",
        "afhaalKies: 'Kies voor welke afhaaldagen je op %(naam)s bakt.'",
        '"naam": "maandag"',
        '"kort": "ma"',
    ),
    "en": (
        ">New dough pool<",
        ">Name of the base dough<",
        ">Create<",
        ">Delete dough pool<",
        'Are you sure you want to delete the pool "<strong>%(naam)s</strong>"? For these products the webshop falls back to the regular limits.',
        "kilosIn: 'Enter the kilos for %(naam)s.'",
        "mislukt: 'Saving failed'",
        "datumKilo: 'Enter a date and a number of kilos'",
        "bakdagWissen: 'Enter the baking day you want to clear'",
        "afhaalKies: 'Choose which collection days you bake for on %(naam)s.'",
        '"naam": "Monday"',
        '"kort": "Mon"',
    ),
    "de": (
        ">Neues Teigkontingent<",
        ">Name des Basisteigs<",
        ">Erstellen<",
        ">Teigkontingent löschen<",
        "Möchtest du das Kontingent „<strong>%(naam)s</strong>“ wirklich löschen? Für diese Produkte greift der Webshop wieder auf die normalen Limits zurück.",
        "kilosIn: 'Gib die Kilo für %(naam)s ein.'",
        "mislukt: 'Speichern fehlgeschlagen'",
        "datumKilo: 'Gib ein Datum und eine Kilomenge ein'",
        "bakdagWissen: 'Gib den Backtag ein, den du löschen möchtest'",
        "afhaalKies: 'Wähle, für welche Abholtage du am %(naam)s backst.'",
        '"naam": "Montag"',
        '"kort": "Mo"',
    ),
    "fr": (
        ">Nouvelle réserve de pâte<",
        ">Nom de la pâte de base<",
        ">Créer<",
        ">Supprimer la réserve de pâte<",
        "Voulez-vous vraiment supprimer la réserve « <strong>%(naam)s</strong> » ? Pour ces produits, la boutique en ligne revient aux limites habituelles.",
        "kilosIn: 'Saisissez les kilos pour %(naam)s.'",
        "mislukt: 'L’enregistrement a échoué'",
        "datumKilo: 'Saisissez une date et un nombre de kilos'",
        "bakdagWissen: 'Saisissez le jour de cuisson que vous voulez effacer'",
        "afhaalKies: 'Choisissez pour quels jours de retrait vous cuisez le %(naam)s.'",
        '"naam": "lundi"',
        '"kort": "lun"',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenDeegpottenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "deegpotten"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def _controleer(self, verwacht: dict[str, tuple[str, ...]]) -> None:
        alle_nl = set(verwacht["nl"])
        for taal, teksten in verwacht.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten) - {"80 kg"}:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_kop_zonder_potten(self) -> None:
        self._controleer(KOP)

    def test_pot_met_weekstrip_en_dagvelden(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Wit basisrecept")
        DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=SCHEMA, recipe=recept
        )
        self._controleer(POT)

    def _pot_met_leden(self) -> DoughPool:
        recept = Recipe.objects.create(tenant=self.tenant, name="Wit basisrecept")
        pot = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=SCHEMA, recipe=recept
        )
        weegbaar = Product.objects.create(name="Desembrood", tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=pot,
            product=weegbaar,
            tenant=self.tenant,
            manual_dough_grams=Decimal("913.92"),
        )
        onweegbaar = Product.objects.create(name="Mysterieus", tenant=self.tenant)
        DoughPoolMember.objects.create(pool=pot, product=onweegbaar, tenant=self.tenant)
        return pot

    def test_leden_van_de_pot(self) -> None:
        self._pot_met_leden()
        # De twee inactieve/voorgestelde tips staan in een Alpine-sjabloon en zijn altijd aanwezig.
        self._controleer(LEDEN)

    def test_modals_en_scripttekst(self) -> None:
        self._pot_met_leden()
        self._controleer(MODALS_EN_SCRIPT)
