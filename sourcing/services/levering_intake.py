"""Intake-service: een ``PakbonExtractie`` toepassen op een ``Levering``.

Zet de door Claude gelezen regels om in echte ``Leveringsregel``-records en koppelt
(of maakt) de leverancier. Tenant-scoping loopt via de meegegeven ``Levering``.
Idempotent: bestaande regels worden vervangen, zodat de achtergrond-worker kan
herdraaien. De ingredient-koppeling (match) gebeurt later (C5); hier blijft
``ingredient`` leeg. Fail-closed: een onleesbare pakbon levert geen regels - de foto
blijft als bewijs en de ``Levering`` blijft 'concept' voor de controle-wachtrij.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from sourcing.models import LeverdatumBron, Levering, Leveringsregel, PrijsSoort, RegelSoort
from sourcing.services.levering_handmatig import supplier_op_naam
from sourcing.services.pakbon_extract import PakbonExtractie, PakbonRegel
from sourcing.services.pakbon_normalize import normaliseer_regel


def _to_decimal(value: float | None) -> Decimal | None:
    """Een meegelezen getal -> Decimal (via str, geen float-ruis), of None bij afwezig/ongeldig."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


# Een pakbon die ouder is dan dit lezen we niet meer als "de leveringsdatum": dan is
# eerder de datum verkeerd gelezen dan dat de bakker een bon van jaren terug scant.
MAX_TERUGWERKENDE_DAGEN = 400


def gelezen_leveringsdatum(waarde: str | None, *, vandaag: date | None = None) -> date | None:
    """De van de pakbon gelezen datum, of ``None`` als die niet te vertrouwen is.

    Waarheids-contract: alleen een echte ISO-datum (JJJJ-MM-DD) die niet in de toekomst
    ligt en niet absurd oud is. Alles daarbuiten -> ``None``, zodat de levering de
    bestaande default (vandaag) houdt in plaats van een gegokte datum. Zonder deze stap
    kreeg elke pakbon de dag van uploaden, en belandde een bon van vorige maand stil in
    de verkeerde massabalans-periode.
    """
    if not waarde:
        return None
    try:
        gelezen = date.fromisoformat(waarde.strip())
    except ValueError:
        return None
    ijkpunt = vandaag or timezone.localdate()
    if gelezen > ijkpunt:
        return None
    if (ijkpunt - gelezen).days > MAX_TERUGWERKENDE_DAGEN:
        return None
    return gelezen


def _valid_prijs_soort(value: str) -> str:
    """Fail-closed: alleen een bekende prijs-soort overnemen, anders leeg (= onbekend)."""
    return value if value in PrijsSoort.values else ""


def _valid_regel_soort(value: str) -> str:
    """Een onbekende soort wordt ``product``: liever controleren dan stil als kosten wegvallen."""
    return value if value in RegelSoort.values else RegelSoort.PRODUCT


def _build_regel(levering: Levering, regel: PakbonRegel, index: int) -> Leveringsregel:
    """Bouw een (nog niet-opgeslagen) ``Leveringsregel`` uit een gelezen pakbonregel.

    De inhoud-/prijs-velden zijn meegelezen SUGGESTIES (UI-prefill). ``netto_gewicht_g``
    blijft bewust leeg: een AI-gok telt nooit als netto - dat zet de bakker bij bevestigen
    (C4) of een eerder geleerde alias (C5). Fail-closed.
    """
    return Leveringsregel(
        levering=levering,
        ruwe_naam=regel.ruwe_naam,
        hoeveelheid=regel.hoeveelheid,
        eenheid=regel.eenheid,
        is_organic=regel.is_organic,
        inhoud_per_stuk=_to_decimal(regel.inhoud_per_stuk),
        inhoud_eenheid=regel.inhoud_eenheid,
        inkoopprijs=_to_decimal(regel.prijs),
        prijs_soort=_valid_prijs_soort(regel.prijs_soort),
        stuks_per_colli=_to_decimal(regel.stuks_per_colli),
        bedrag=_to_decimal(regel.bedrag),
        regel_soort=_valid_regel_soort(regel.regel_soort),
        display_order=index,
    )


def leverdatum_van_bon(levering: Levering, extractie: PakbonExtractie) -> date | None:
    """De leverdatum volgens de instelling van de leverancier, of ``None`` (dan blijft de oude).

    Een leverancier op ``factuurdatum`` drukt de besteldatum als leverdatum en stuurt de factuur
    bij levering (Graanbroeders, besluit productowner 23 nov 2026): dan geldt de gelezen factuurdatum.
    Ontbreekt die of is hij onbruikbaar, dan valt het terug op de bondatum. Dezelfde grenzen als
    altijd: niet in de toekomst, niet ouder dan ``MAX_TERUGWERKENDE_DAGEN``.
    """
    supplier = levering.supplier
    if supplier is not None and supplier.leverdatum_bron == LeverdatumBron.FACTUURDATUM:
        factuurdatum = gelezen_leveringsdatum(extractie.factuurdatum)
        if factuurdatum is not None:
            return factuurdatum
    return gelezen_leveringsdatum(extractie.leveringsdatum)


def besteldatum_hint(levering: Levering) -> date | None:
    """De factuurdatum als voorstel, zolang de leverdatum van deze bon niet de factuurdatum is.

    Alleen een melding voor de controle: de leverdatum verandert hier niet. De instelling
    ``leverdatum_bron`` beslist (besluit productowner 23 nov 2026, "1a en dus c"). Twee gevallen:
    de lezing zag een besteldatum, of de leverancier staat al op factuurdatum terwijl deze bon nog
    op de bondatum staat (gelezen vóór de omzetting, of de leverancier pas later gekoppeld). In
    beide gevallen blijft de melding staan tot de bon opnieuw gelezen is; anders verdwijnt hij
    terwijl de datum fout blijft (koude blik 23 nov 2026). Een lezing van vóór prompt v3 heeft
    geen factuurdatum en geeft dus geen melding.
    """
    lezing = levering.ai_respons
    if not isinstance(lezing, dict):
        return None
    factuurdatum = gelezen_leveringsdatum(lezing.get("factuurdatum"))
    if factuurdatum is None or factuurdatum == levering.leveringsdatum:
        return None
    supplier = levering.supplier
    op_factuurdatum = (
        supplier is not None and supplier.leverdatum_bron == LeverdatumBron.FACTUURDATUM
    )
    if op_factuurdatum or lezing.get("datum_is_besteldatum"):
        return factuurdatum
    return None


def apply_extractie_to_levering(levering: Levering, extractie: PakbonExtractie) -> int:
    """Schrijf de gelezen regels naar de ``Levering`` en geef het aantal regels terug."""
    # audit: geen gebruikersactie - achtergrond-worker; de bakker-upload zelf logt in de view (C4b).
    # Idempotent: eerder gelezen regels weg (de worker kan herdraaien).
    levering.regels.all().delete()

    leverancier = (extractie.leverancier or "").strip()
    if leverancier and not levering.supplier_id:
        # Hoofdletter-ongevoelig via de gedeelde helper: "BD-TOTAAL" en "BD-Totaal" zijn
        # dezelfde leverancier, en een tweede rij splitst het leergeheugen in twee.
        levering.supplier = supplier_op_naam(levering.tenant, leverancier)
        levering.save(update_fields=["supplier"])

    # De datum op de bon telt, niet de dag van uploaden: anders schuift een pakbon van
    # vorige maand stil naar de huidige massabalans-periode.
    gelezen_datum = leverdatum_van_bon(levering, extractie)
    if gelezen_datum is not None and gelezen_datum != levering.leveringsdatum:
        levering.leveringsdatum = gelezen_datum
        levering.save(update_fields=["leveringsdatum"])

    totaal = _to_decimal(extractie.totaalbedrag)
    if totaal != levering.totaalbedrag:
        levering.totaalbedrag = totaal
        levering.save(update_fields=["totaalbedrag"])

    if not extractie.leesbaar:
        return 0

    # Schoon de AI-output op (aantallen/eenheid uit de naam, bio-kop) vóór opslag.
    genormaliseerd = [
        normaliseer_regel(regel, document_bio=extractie.document_bio) for regel in extractie.regels
    ]
    regels = [
        _build_regel(levering, regel, index)
        for index, regel in enumerate(r for r in genormaliseerd if r.ruwe_naam)
    ]
    Leveringsregel.objects.bulk_create(regels)
    return len(regels)
