"""Factuurregels koppelen aan de leveringen die je zelf hebt vastgelegd.

De factuur komt weken later en dekt vaak meerdere leveringen. Koppelen gebeurt op het
ingredient, via hetzelfde alias-geheugen per leverancier dat de pakbonnen gebruiken: wat
Landgoud "consumptiespeltbloem oberkulmer" noemt, is jouw Speltbloem.

Wat niet koppelt is even belangrijk als wat wel koppelt: een factuurregel zonder levering
is een levering die je vergat vast te leggen, en een leveringsregel zonder factuurregel is
iets dat je te veel telde. Beide blijven zichtbaar in plaats van stil te verdwijnen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from sourcing.models import (
    Inkoopfactuur,
    InkoopfactuurRegel,
    LeverdatumBron,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
)
from sourcing.services.match import alias_voor_supplier

# Hoe ver vóór de factuurdatum we leveringen meenemen. Een maandfactuur dekt de hele
# voorgaande maand, plus wat speling voor een factuur die pas later wordt opgemaakt.
VENSTER_DAGEN = 45
# Ligt een leverdatum op de factuur verder van de levering, dan is de prijs een vraag.
NABIJ_DAGEN = 3


@dataclass(frozen=True)
class Afstemming:
    """Wat er van één factuurregel bekend is na het koppelen."""

    factuurregel: InkoopfactuurRegel
    leveringsregel: Leveringsregel | None
    aantal_verschil: Decimal | None


def _venster(factuurdatum: date) -> tuple[date, date]:
    """Het datumbereik waarin leveringen bij deze factuur mogen horen."""
    return factuurdatum - timedelta(days=VENSTER_DAGEN), factuurdatum


def kandidaat_regels(factuur: Inkoopfactuur) -> list[Leveringsregel]:
    """De leveringsregels die bij deze factuur zouden kunnen horen.

    Alleen bevestigde leveringen van dezelfde leverancier binnen het venster, en alleen
    regels die nog aan geen enkele factuur hangen. Zo kan dezelfde levering nooit twee
    keer betaald lijken.

    Ná ``koppel_factuurregels`` levert dezelfde aanroep precies de regels die je wél
    invoerde maar die niet op deze factuur staan: mogelijk te veel geteld.
    """
    if factuur.supplier_id is None:
        return []
    start, eind = _venster(factuur.factuurdatum)
    return list(
        Leveringsregel.objects.filter(
            levering__tenant_id=factuur.tenant_id,
            levering__supplier_id=factuur.supplier_id,
            levering__status=LeveringStatus.BEVESTIGD,
            levering__leveringsdatum__range=(start, eind),
            ingredient__isnull=False,
            factuurregel__isnull=True,
        )
        .select_related("levering", "ingredient")
        .order_by("-levering__leveringsdatum", "display_order")
    )


def _ingredient_id_voor(factuur: Inkoopfactuur, ruwe_naam: str) -> int | None:
    """Welk ingredient bedoelt deze factuurregel, volgens het geleerde alias-geheugen?"""
    alias = alias_voor_supplier(factuur.supplier_id, ruwe_naam)
    if alias is not None:
        return alias.ingredient_id
    return None


def leverdatum_van(regel: InkoopfactuurRegel) -> date | None:
    """De leverdatum op de factuurregel, als die te vertrouwen is.

    Niet bij een leverancier op factuurdatum (``Supplier.leverdatum_bron``): die drukt de
    besteldatum. En alleen binnen het venster van de factuur, dus geen datum van vorig jaar.
    """
    factuur = regel.factuur
    supplier = factuur.supplier
    if regel.leverdatum is None or (
        supplier is not None and supplier.leverdatum_bron == LeverdatumBron.FACTUURDATUM
    ):
        return None
    start, eind = _venster(factuur.factuurdatum)
    return regel.leverdatum if start <= regel.leverdatum <= eind else None


def _beste_kandidaat(
    kandidaten: list[Leveringsregel],
    ingredient_id: int,
    factuurregel: InkoopfactuurRegel,
    datum: date | None,
) -> Leveringsregel | None:
    """De leveringsregel die het dichtst bij deze factuurregel ligt.

    Met een leverdatum de dichtstbijzijnde levering eerst: een levering van twee weken later is
    eerder een andere levering dan een met een ander aantal. Ligt er meer dan ``NABIJ_DAGEN``
    tussen, dan koppelt hij toch (anders telt "levering maken" hem dubbel in de massabalans), maar
    is de prijs een vraag (``onzekere_koppelingen``). Dan op hoeveelheid, en gelijk spel naar de
    meest recente levering.
    """
    passend = [regel for regel in kandidaten if regel.ingredient_id == ingredient_id]

    def afstand(regel: Leveringsregel) -> tuple[int, Decimal, int]:
        dag = regel.levering.leveringsdatum
        aantal = factuurregel.hoeveelheid
        verschil = abs((regel.hoeveelheid or Decimal("0")) - aantal) if aantal else Decimal("0")
        dagen = abs((dag - datum).days) if datum else 0
        return dagen, verschil, -dag.toordinal()

    return min(passend, key=afstand, default=None)


def onzekere_koppelingen(factuur: Inkoopfactuur) -> dict[int, bool]:
    """De leveringsregels waarvan niet vaststaat dat deze factuurprijs erbij hoort.

    Zeker is alleen: de leverdatum op de factuurregel is die van de levering, of er is geen
    andere levering en geen andere prijs van dit ingredient die het ook kan zijn, en de datum ligt
    niet meer dan ``NABIJ_DAGEN`` ernaast. Een levering
    die uit de factuur zelf gemaakt is zonder leverdatum heeft alleen de factuurdatum. De waarde
    is ``True`` als er voor hetzelfde ingredient een andere prijs op de factuur staat: dan is
    zelfs de huidige kostprijs geen bewijs.
    """
    regels = list(factuur.regels.select_related("leveringsregel__levering"))
    ingredient_van = {
        regel.pk: (
            regel.leveringsregel.ingredient_id
            if regel.leveringsregel is not None
            else _ingredient_id_voor(factuur, regel.ruwe_naam)
        )
        for regel in regels
    }
    vrij = {regel.ingredient_id for regel in kandidaat_regels(factuur)}
    uit: dict[int, bool] = {}
    for regel in regels:
        leveringsregel = regel.leveringsregel
        if leveringsregel is None:
            continue
        datum = leverdatum_van(regel)
        dag = leveringsregel.levering.leveringsdatum
        if datum == dag:
            continue
        ver_weg = datum is not None and abs((dag - datum).days) > NABIJ_DAGEN
        ingredient_id = ingredient_van[regel.pk]
        andere_prijs = any(
            ander.pk != regel.pk
            and ingredient_van[ander.pk] == ingredient_id
            and (ander.prijs, ander.prijs_soort) != (regel.prijs, regel.prijs_soort)
            for ander in regels
        )
        uit_factuur = datum is None and leveringsregel.levering.bron == LeveringBron.FACTUUR
        if andere_prijs or uit_factuur or ver_weg or ingredient_id in vrij:
            uit[leveringsregel.pk] = andere_prijs
    return uit


def _verschil(factuurregel: InkoopfactuurRegel, leveringsregel: Leveringsregel) -> Decimal | None:
    """Het aantalverschil tussen factuur en eigen invoer, of ``None`` als het niet telt."""
    if factuurregel.hoeveelheid is None or leveringsregel.hoeveelheid is None:
        return None
    return factuurregel.hoeveelheid - leveringsregel.hoeveelheid


@transaction.atomic
def koppel_factuurregels(factuur: Inkoopfactuur) -> list[Afstemming]:
    """Koppel de regels van deze factuur aan leveringsregels en geef de afstemming terug.

    Waarheids-contract: elke leveringsregel wordt hoogstens één keer gekoppeld, en een
    regel die niet met zekerheid bij een levering hoort blijft ongekoppeld (fail-closed).
    Idempotent: opnieuw draaien geeft dezelfde uitkomst, ook als er al gekoppeld was.
    """
    # audit: geen gebruikersactie - het afstemmen zelf logt in de view.
    kandidaten = kandidaat_regels(factuur)
    resultaat: list[Afstemming] = []
    gebruikt: set[int] = set()

    factuurregels = list(factuur.regels.select_related("leveringsregel").all())
    ingredienten = {r.pk: _ingredient_id_voor(factuur, r.ruwe_naam) for r in factuurregels}
    datums = {r.pk: leverdatum_van(r) for r in factuurregels}
    bestaand = {(k.ingredient_id, k.levering.leveringsdatum) for k in kandidaten}

    def voorrang(regel: InkoopfactuurRegel) -> int:
        """Precies die dag eerst, dan met een datum, dan zonder: anders pakt een regel de
        levering van een ander weg."""
        if datums[regel.pk] is None:
            return 2
        return 0 if (ingredienten[regel.pk], datums[regel.pk]) in bestaand else 1

    # Binnen elke groep van onder naar boven: de laatste regel van een verzamelfactuur is de nieuwste.
    volgorde = factuurregels[::-1]
    volgorde.sort(key=voorrang)
    for factuurregel in volgorde:
        if factuurregel.leveringsregel_id is not None:
            leveringsregel = factuurregel.leveringsregel
            gebruikt.add(factuurregel.leveringsregel_id)
            resultaat.append(
                Afstemming(
                    factuurregel=factuurregel,
                    leveringsregel=leveringsregel,
                    aantal_verschil=(
                        _verschil(factuurregel, leveringsregel)
                        if leveringsregel is not None
                        else None
                    ),
                )
            )
            continue

        ingredient_id = ingredienten[factuurregel.pk]
        keuze: Leveringsregel | None = None
        if ingredient_id is not None:
            beschikbaar = [regel for regel in kandidaten if regel.pk not in gebruikt]
            keuze = _beste_kandidaat(
                beschikbaar, ingredient_id, factuurregel, datums[factuurregel.pk]
            )
        if keuze is not None:
            gebruikt.add(keuze.pk)
            factuurregel.leveringsregel = keuze
            factuurregel.save(update_fields=["leveringsregel"])
        resultaat.append(
            Afstemming(
                factuurregel=factuurregel,
                leveringsregel=keuze,
                aantal_verschil=_verschil(factuurregel, keuze) if keuze is not None else None,
            )
        )
    return sorted(resultaat, key=lambda r: (r.factuurregel.display_order, r.factuurregel.pk))
