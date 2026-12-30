"""Het limietenvenster (partial) in vier talen (BO03T016 en verder)."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

TEKSTEN = {
    "nl": (
        'aria-label="Vorige dag"',
        ">Dit gaat boven je planning<",
        "<span>Je limieten</span><span>restant</span>",
        ">deze bepaalt het nu<",
        'placeholder="weekschema"',
        "Deze dag maximaal verkopen",
        ">Alle instellingen<",
        "Stuks: leeg is geen limiet, 0 is uitverkocht.",
        ">Wissen<",
        ">Sluiten<",
        ">Opslaan<",
        "'Deegpot %(naam)s'",
    ),
    "en": (
        'aria-label="Previous day"',
        ">This goes above your plan<",
        "<span>Your limits</span><span>remaining</span>",
        ">this one decides now<",
        'placeholder="weekly schedule"',
        "Maximum to sell on this day",
        ">All settings<",
        "Pieces: empty means no limit, 0 means sold out.",
        ">Clear<",
        ">Close<",
        ">Save<",
        "Dough pool %(naam)s",
    ),
    "de": (
        'aria-label="Vorheriger Tag"',
        ">Das geht über deine Planung hinaus<",
        "<span>Deine Limits</span><span>Rest</span>",
        ">dieses entscheidet jetzt<",
        'placeholder="Wochenplan"',
        "Maximal verkaufen an diesem Tag",
        ">Alle Einstellungen<",
        "Stück: leer bedeutet kein Limit",
        ">Zurücksetzen<",
        ">Schließen<",
        ">Speichern<",
        "Teigkontingent %(naam)s",
    ),
    "fr": (
        'aria-label="Jour précédent"',
        ">Cela dépasse votre planification<",
        "<span>Vos limites</span><span>restant</span>",
        ">c’est celle-ci qui décide<",
        'placeholder="planning hebdomadaire"',
        "Vente maximale pour ce jour",
        ">Tous les réglages<",
        "Pièces : vide signifie aucune limite",
        ">Effacer<",
        ">Fermer<",
        ">Enregistrer<",
        "Réserve de pâte %(naam)s",
    ),
}
ALLEEN_NL = ("Dit gaat boven je planning", "Je limieten", "Alle instellingen", "Deze dag maximaal")


class LimietenVensterTaalTests(SimpleTestCase):
    def test_partial_per_taal(self) -> None:
        for taal, regels in TEKSTEN.items():
            with translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "backoffice/includes/_limits_modal.html", {"csrf_token": "x"}
                    ).split()
                )
            self.assertEqual([r for r in regels if r not in html], [], taal)
            if taal != "nl":
                self.assertEqual([t for t in ALLEEN_NL if t in html], [], taal)


UITLEG = {
    "nl": (
        "Je bakt 42 en je daglimiet is 40: 2 boven je limiet. De webshop verkoopt niets meer.",
        "Vol: je weeklimiet van 200 is bereikt. De webshop verkoopt niets meer.",
        "De webshop kan nog 5 verkopen; dat komt uit je periodelimiet.",
        "Je deegpot is op: 3 meer dan erin past. De webshop verkoopt niets meer.",
    ),
    "en": (
        "You are baking 42 and your daily limit is 40: 2 over your limit.",
        "Full: your weekly limit of 200 has been reached.",
        "The webshop can still sell 5; this comes from your period limit.",
        "Your dough pool is used up: 3 more than fits.",
    ),
    "de": (
        "Du bäckst 42 und dein Tageslimit beträgt 40: 2 über deinem Limit.",
        "Voll: dein Wochenlimit von 200 ist erreicht.",
        "Der Webshop kann noch 5 verkaufen; das kommt aus deinem Zeitraumlimit.",
        "Dein Teigkontingent ist aufgebraucht: 3 mehr, als hineinpasst.",
    ),
    "fr": (
        "Vous cuisez 42 et votre limite journalière est de 40 : 2 au-dessus de votre limite.",
        "Complet : vous avez atteint votre limite hebdomadaire de 200.",
        "La boutique en ligne peut encore vendre 5 ; cela provient de votre limite de période.",
        "Il n’y a plus de place dans votre réserve de pâte : 3 de plus que ce qui rentre.",
    ),
}


class RuimteUitlegTaalTests(SimpleTestCase):
    def test_uitleg_per_taal(self) -> None:
        from production.services.ruimte import ruimte_uitleg
        from products.services.availability import AvailabilityInfo

        def info(kind: str, capacity: int, ordered: int) -> AvailabilityInfo:
            available = max(0, capacity - ordered)
            return AvailabilityInfo(
                capacity=capacity,
                ordered=ordered,
                available=available,
                low_stock=False,
                is_sold_out=available == 0,
                binding_kind=kind,
            )

        for taal, zinnen in UITLEG.items():
            with translation.override(taal):
                uit = [
                    ruimte_uitleg(info("day", 40, 42))[1],
                    ruimte_uitleg(info("week", 200, 200))[1],
                    ruimte_uitleg(info("period", 10, 5))[1],
                    ruimte_uitleg(info("pool", 10, 13))[1],
                ]
            for verwacht, kreeg in zip(zinnen, uit, strict=True):
                self.assertIn(verwacht, kreeg or "", taal)


DEEG_VAST_UITLEG = {
    "nl": "Je kunt ze wel alvast zetten voor volgende week.",
    "en": "You can already set them for next week.",
    "de": "Du kannst sie aber schon für nächste Woche einstellen.",
    "fr": "Vous pouvez déjà les régler pour la semaine prochaine.",
}


class DeegVastVeldenOpenTests(SimpleTestCase):
    """Ligt het deeg vast, dan tellen de limieten niet, maar de velden blijven open.

    Mockup verkooppunten-klik (akkoord productowner 13 dec): de bakker zet ze alvast voor
    volgende week. Eerder zette de partial ze op disabled terwijl "Wissen" actief
    bleef: een halve grendel.
    """

    def test_geen_veld_dicht_op_deeg_vast(self) -> None:
        html = render_to_string("backoffice/includes/_limits_modal.html", {"csrf_token": "x"})
        self.assertNotIn(':disabled="$store.limitsModal.deegVast"', html)

    def test_uitleg_zegt_dat_je_ze_alvast_kunt_zetten(self) -> None:
        for taal, zin in DEEG_VAST_UITLEG.items():
            with translation.override(taal):
                html = render_to_string(
                    "backoffice/includes/_limits_modal.html", {"csrf_token": "x"}
                )
            self.assertIn(zin, html, taal)
