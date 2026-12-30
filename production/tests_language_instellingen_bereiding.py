"""Instellingen, tabblad Bereidingsdagen in vier talen (BO08T019 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Productnamen en locatienamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

import re
from datetime import time

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from production.services.bereiding_opslaan import sla_groep_op
from products.models import DoughPool, Product

TABBLAD = {
    "nl": (
        ">Bereidingsdagen gebruiken<",
        ">De winkel<",
        ">Geen<",
        ">Bodem voor de winkel<",
        ">Bodem zetten<",
        "Deeg op maandag",
        ">Deeg maken op<",
        ">Verkoopdagen uit dit deeg<",
        "> maandag <",
        "> zondag <",
        "Kies een product",
        ">Minstens voor de winkel<",
        "ligt het brood vast",
    ),
    "en": (
        ">Use preparation days<",
        ">The shop<",
        ">None<",
        ">Minimum for the shop<",
        ">Set minimum<",
        "Dough on Monday",
        ">Make dough on<",
        ">Sales days from this dough<",
        "> Monday <",
        "> Sunday <",
        "Choose a product",
        ">At least for the shop<",
        "is the bread held",
    ),
    "de": (
        ">Zubereitungstage verwenden<",
        ">Der Shop<",
        ">Keiner<",
        ">Minimum für den Shop<",
        ">Minimum festlegen<",
        "Teig am Montag",
        ">Teig zubereiten am<",
        ">Verkaufstage aus diesem Teig<",
        "> Montag <",
        "> Sonntag <",
        "Produkt auswählen",
        ">Mindestens für den Shop<",
        "wird das Brot zurückgelegt",
    ),
    "fr": (
        ">Utiliser les jours de préparation<",
        ">La boutique<",
        ">Aucun<",
        ">Minimum pour la boutique<",
        ">Définir le minimum<",
        "Pâte du lundi",
        ">Préparer la pâte le<",
        ">Jours de vente issus de cette pâte<",
        "> lundi <",
        "> dimanche <",
        "Choisir un produit",
        ">Au moins pour la boutique<",
        "pain est-il mis de côté",
    ),
}


MELDINGEN = {
    "nl": {
        "bodem": "De bodem kan niet onder nul liggen.",
        "reserveren": "Reserveren kan alleen als je ook toont wat er vandaag nog te koop is.",
        "minuten": "Het brood ligt minstens 1 minuut vast.",
        "verkoopdag": "Kies minstens een verkoopdag.",
        "actie": "Onbekende actie.",
        "dubbel": "Voor deze bereidingsdag bestaat al een groep.",
        "bezet": "Deze verkoopdag hoort al bij een andere bereidingsdag: dinsdag.",
        "locatie": "Kies een locatie van deze bakkerij.",
        "tijd": "Vul een geldig tijdstip in, bijvoorbeeld 06:00.",
    },
    "en": {
        "bodem": "The minimum cannot be below zero.",
        "reserveren": "Reserving is only possible if you also show what is still for sale today.",
        "minuten": "The bread is held for at least 1 minute.",
        "verkoopdag": "Choose at least one sales day.",
        "actie": "Unknown action.",
        "dubbel": "A group already exists for this preparation day.",
        "bezet": "This sales day already belongs to another preparation day: Tuesday.",
        "locatie": "Choose a location of this bakery.",
        "tijd": "Enter a valid time, for example 06:00.",
    },
    "de": {
        "bodem": "Das Minimum darf nicht unter null liegen.",
        "reserveren": "Reservieren ist nur möglich, wenn du auch anzeigst, was heute noch zu kaufen ist.",
        "minuten": "Das Brot wird mindestens 1 Minute zurückgelegt.",
        "verkoopdag": "Wähle mindestens einen Verkaufstag.",
        "actie": "Unbekannte Aktion.",
        "dubbel": "Für diesen Zubereitungstag gibt es bereits eine Gruppe.",
        "bezet": "Dieser Verkaufstag gehört bereits zu einem anderen Zubereitungstag: Dienstag.",
        "locatie": "Wähle einen Standort dieser Bäckerei.",
        "tijd": "Gib eine gültige Uhrzeit ein, zum Beispiel 06:00.",
    },
    "fr": {
        "bodem": "Le minimum ne peut pas être inférieur à zéro.",
        "reserveren": "La réservation n’est possible que si vous affichez aussi ce qui est encore en vente aujourd’hui.",
        "minuten": "Le pain est mis de côté au moins 1 minute.",
        "verkoopdag": "Choisissez au moins un jour de vente.",
        "actie": "Action inconnue.",
        "dubbel": "Un groupe existe déjà pour ce jour de préparation.",
        "bezet": "Ce jour de vente appartient déjà à un autre jour de préparation : mardi.",
        "locatie": "Choisissez un point de vente de cette boulangerie.",
        "tijd": "Saisissez une heure valide, par exemple 06:00.",
    },
}
UIT_DEEGPOT = {
    "nl": (
        "Wanneer ligt het deeg vast",
        "Deeg op woensdag, voor donderdag en vrijdag: ligt vast om",
    ),
    "en": (
        "When is the dough committed",
        "Dough on Wednesday, for Thursday and Friday: committed at",
    ),
    "de": (
        "Wann ist der Teig fest eingeplant",
        "Teig am Mittwoch, für Donnerstag und Freitag: fest eingeplant um",
    ),
    "fr": (
        "Quand la pâte est-elle engagée",
        "Pâte du mercredi, pour jeudi et vendredi : engagée à",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBereidingTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        sla_groep_op(
            self.tenant,
            groep_id=None,
            bereidingsweekdag=0,
            vastlegtijd=time(6, 0),
            verkoopweekdagen=[1, 2],
            actief=True,
        )
        self.url = reverse("core:settings_tab", kwargs={"tab": "bereiding"})

    def test_tabblad_per_taal(self) -> None:
        for taal, teksten in TABBLAD.items():
            html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in TABBLAD["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_vastlegtijd_uit_deegpotten_per_taal(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "80.000", "serves": [4, 5]}
        DoughPool.objects.create(name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema)
        for taal, teksten in UIT_DEEGPOT.items():
            html = self.pagina(taal, self.url)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))

    @staticmethod
    def _toast(html: str) -> str:
        return html.replace("\\u002D", "-").replace("\\u0027", "'")

    def _post(self, taal: str, **data: str) -> str:
        antwoord = self.client_voor(taal).post(self.url, data, follow=True)
        return self._toast(antwoord.content.decode())

    def test_meldingen_per_taal(self) -> None:
        product = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        for taal, verwacht in MELDINGEN.items():
            html = self._post(taal, action="bodem_opslaan", product=str(product.pk), minimum="-1")
            self.assertIn(verwacht["bodem"], html, taal)
            html = self._post(taal, action="schakelaar", vandaag_reserveren="on")
            self.assertIn(verwacht["reserveren"], html, taal)
            html = self._post(taal, action="schakelaar", reserveer_minuten="0")
            self.assertIn(verwacht["minuten"], html, taal)
            html = self._post(
                taal, action="groep_opslaan", bereidingsweekdag="4", vastlegtijd="06:00"
            )
            self.assertIn(verwacht["verkoopdag"], html, taal)
            html = self._post(taal, action="bestaat-niet")
            self.assertIn(verwacht["actie"], html, taal)
            html = self._post(
                taal,
                action="groep_opslaan",
                bereidingsweekdag="0",
                vastlegtijd="06:00",
                verkoopweekdagen="5",
            )
            self.assertIn(verwacht["dubbel"], html, taal)
            html = self._post(
                taal,
                action="groep_opslaan",
                bereidingsweekdag="3",
                vastlegtijd="06:00",
                verkoopweekdagen="1",
            )
            self.assertIn(verwacht["bezet"], html, taal)
            html = self._post(taal, action="winkellocatie", locatie="999999")
            self.assertIn(verwacht["locatie"], html, taal)
            html = self._post(
                taal,
                action="groep_opslaan",
                bereidingsweekdag="4",
                vastlegtijd="laat",
                verkoopweekdagen="5",
            )
            self.assertIn(verwacht["tijd"], html, taal)
