"""De rekencontrole op een echte ``Levering`` draaien en de uitkomst opslaan.

Apart van ``pakbon_controle.py``: die belooft pure functies zonder ORM, zodat de rekenweg
in een test zonder database te toetsen is en het eval-command dezelfde som gebruikt. Hier
staat de ene laag die wél de database kent: regels inlezen, de pure controle roepen, de
uitkomst terugschrijven.

Waarom opslaan en niet per request rekenen: het controlescherm moet een bon met vijftien
regels zonder extra query per regel kunnen tonen, en de foutmaat over de tijd moet
opvraagbaar zijn zonder de hele geschiedenis opnieuw te rekenen. De velden zijn afgeleid en
altijd herberekenbaar: ``controleer_levering`` is idempotent.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelControleStatus,
)
from sourcing.services.pakbon_controle import (
    BonControle,
    RegelInvoer,
    controleer_bon,
)

# Alleen een concept-levering wordt (her)gecontroleerd: een bevestigde bon is door de bakker
# goedgekeurd en een geannuleerde doet niet meer mee. Anders zou een latere codewijziging
# stil de uitkomst van een al afgehandelde bon veranderen.
TE_CONTROLEREN_STATUSSEN = frozenset({LeveringStatus.CONCEPT})


def naar_invoer(regel: Leveringsregel) -> RegelInvoer:
    """Eén ``Leveringsregel`` als invoer voor de pure rekencontrole."""
    return RegelInvoer(
        ruwe_naam=regel.ruwe_naam,
        hoeveelheid=regel.hoeveelheid,
        eenheid=regel.eenheid,
        stuks_per_colli=regel.stuks_per_colli,
        inhoud_per_stuk=regel.inhoud_per_stuk,
        inhoud_eenheid=regel.inhoud_eenheid,
        prijs=regel.inkoopprijs,
        prijs_soort=regel.prijs_soort,
        bedrag=regel.bedrag,
        regel_soort=regel.regel_soort,
    )


def _leeg_resultaat() -> BonControle:
    return BonControle(status=BonControleStatus.ONBEKEND, som=Decimal("0"))


def controleer_levering(levering: Levering) -> BonControle | None:
    """Reken de bon na en sla de uitkomst op; ``None`` als deze bon niet gecontroleerd wordt.

    Waarheids-contract:
    - alleen een **concept**-levering wordt gecontroleerd; bij elke andere status blijft
      alles staan en is het antwoord ``None``;
    - per regel komt de status en, bij een gewogen partij, ``netto_suggestie_g``; is er
      precies één passende prijs-lezing, dan wordt ``prijs_soort`` gecorrigeerd, en klopt de
      gelezen soort aantoonbaar niet terwijl er meerdere andere passen, dan wordt hij gewist
      (de correctie-views nemen beide automatisch mee in hun voor/na-log, want prijs_soort
      staat in hun veldlijst);
    - ``netto_gewicht_g`` wordt hier **nooit** aangeraakt: een berekende suggestie telt niet
      mee in de massabalans, dat blijft wat de bakker bevestigt;
    - een bon zonder regels is ``ONBEKEND``, niet "rond": er is niets gecontroleerd;
    - idempotent: twee keer draaien geeft hetzelfde resultaat.
    """
    # audit: geen gebruikersactie - afgeleide status; de worker en de views loggen zelf.
    if levering.status not in TE_CONTROLEREN_STATUSSEN:
        return None
    regels = list(levering.regels.all())
    if not regels:
        _sla_bon_op(levering, _leeg_resultaat())
        return _leeg_resultaat()

    uitslag = controleer_bon([naar_invoer(regel) for regel in regels], levering.totaalbedrag)
    with transaction.atomic():
        for regel, controle in zip(regels, uitslag.regels, strict=True):
            regel.controle_status = controle.status
            regel.netto_suggestie_g = controle.netto_suggestie_g
            if controle.toelichting in ("soort_gecorrigeerd", "gewogen") and controle.prijs_soort:
                regel.prijs_soort = controle.prijs_soort
            elif controle.toelichting == "soort_onzeker":
                # Aantoonbaar fout label: wissen. Laten staan zou het prijsgeheugen
                # vergiftigen en de afwijkingswaarschuwing stil uitzetten.
                regel.prijs_soort = ""
        Leveringsregel.objects.bulk_update(
            regels, ["controle_status", "netto_suggestie_g", "prijs_soort"]
        )
        _sla_bon_op(levering, uitslag)
    return uitslag


def _sla_bon_op(levering: Levering, uitslag: BonControle) -> None:
    """De bon-uitkomst als velden op de ``Levering`` (geen rekenwerk per request)."""
    groen = sum(1 for regel in uitslag.regels if regel.status == RegelControleStatus.GROEN)
    levering.controle_status = uitslag.status
    levering.controle_groen = groen
    levering.controle_rood = uitslag.aantal_rood
    levering.controle_verschil = uitslag.verschil
    levering.save(
        update_fields=[
            "controle_status",
            "controle_groen",
            "controle_rood",
            "controle_verschil",
        ]
    )


def hercontroleer(regel: Leveringsregel) -> BonControle | None:
    """Draai de controle van de bon opnieuw na een wijziging aan één regel.

    De bakker corrigeert één regel, maar de som van de bon verandert mee: zonder deze stap
    zou het scherm een verouderde status tonen. De meegegeven regel wordt daarna ververst,
    want de controle kan zijn ``prijs_soort`` en status hebben bijgewerkt en de caller
    (de view) werkt verder met dit object voor zijn antwoord en zijn voor/na-log.
    """
    # audit: geen gebruikersactie - afgeleide status na een correctie die zelf gelogd is.
    uitslag = controleer_levering(regel.levering)
    if uitslag is not None:
        regel.refresh_from_db()
    return uitslag
