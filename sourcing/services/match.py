"""Match-service: een pakbonregel koppelen aan een bestaand ``Ingredient``.

Leert per leverancier via ``SupplierIngredientAlias``: zodra een ruwe naam een keer
gekoppeld is, matcht dezelfde leverancier + naam voortaan automatisch. Eerst de
geleerde alias, dan een naam-exacte val (vangt toevallig gelijke namen). Tenant-
scoping loopt via de ``Supplier`` op de ``Levering``.
"""

from __future__ import annotations

import re
from decimal import Decimal

from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, RegelSoort, SupplierIngredientAlias
from sourcing.services.pakbon_normalize import canonieke_sleutel


def normalize_naam(naam: str) -> str:
    """Conservatieve normalisatie: lowercase + alle whitespace weg (zoals recepten-import)."""
    return re.sub(r"\s+", "", naam.strip().lower())


def _match_by_name(levering: Levering, ruwe_naam: str) -> Ingredient | None:
    """Naam-exacte val binnen de tenant (vangt een toevallig gelijke naam)."""
    return Ingredient.objects.filter(
        tenant=levering.tenant, name__iexact=ruwe_naam.strip(), is_active=True
    ).first()


def alias_voor_supplier(supplier_id: int | None, ruwe_naam: str) -> SupplierIngredientAlias | None:
    """De geleerde alias voor deze leverancier + ruwe naam, op canonieke sleutel.

    Het geheugen van de pakbon-inlezer, en sinds de inkoopfactuur ook dat van de
    factuur-afstemming: "consumptiespeltbloemoberkulmerrotkorn" van Landgoud is
    Speltbloem, of de naam nu van een bon of van een factuur komt.
    """
    if not supplier_id:
        return None
    sleutels = {canonieke_sleutel(ruwe_naam), normalize_naam(ruwe_naam)}
    sleutels.discard("")
    if not sleutels:
        return None
    return (
        SupplierIngredientAlias.objects.filter(supplier_id=supplier_id, ruwe_naam_norm__in=sleutels)
        .select_related("ingredient")
        .first()
    )


def _alias_voor(levering: Levering, ruwe_naam: str) -> SupplierIngredientAlias | None:
    """De geleerde alias voor de leverancier van deze levering."""
    return alias_voor_supplier(levering.supplier_id, ruwe_naam)


def match_regel(regel: Leveringsregel) -> Ingredient | None:
    """STERKE match: alleen een geleerde alias koppelt automatisch.

    Een toevallig gelijke ingredientnaam telt NIET als sterke match - dat is een zwakke
    suggestie (zie ``suggesties_voor_regels``) die de bakker eerst bevestigt. Zo zet het
    systeem nooit stilzwijgend een verkeerd ingredient voor.
    """
    alias = _alias_voor(regel.levering, regel.ruwe_naam)
    return alias.ingredient if alias is not None else None


def apply_matches(levering: Levering) -> int:
    """Koppel nog-niet-gekoppelde regels en zet geleerde inhoud-per-stuk automatisch voor.

    Zelflerende payoff (C5): matcht een regel met een alias die al een inhoud-per-stuk
    kent (eerder door de bakker bevestigd), dan zetten we die inhoud + het berekende
    ``netto_gewicht_g`` meteen voor - via dezelfde reken-bron als de edit-buitendeur
    (``set_regel_inhoud``, 1 bron). De levering blijft concept, dus dit telt pas in de
    massabalans na bevestigen (de gate blijft). Geen geleerde inhoud -> alleen koppelen;
    de AI-hint uit de intake blijft een suggestie zonder netto (fail-closed).

    Geeft het aantal gekoppelde regels terug.
    """
    # audit: geen gebruikersactie - achtergrond-worker matcht; de bakker-correctie logt in de view (C6).
    # Functie-lokale import: ``leveringsregel_edit`` importeert ``normalize_naam`` uit deze
    # module, dus een module-niveau import zou een circulaire import opleveren.
    from sourcing.services.leveringsregel_edit import set_regel_inhoud

    regels = list(levering.regels.filter(ingredient__isnull=True, regel_soort=RegelSoort.PRODUCT))
    if not regels:
        return 0

    # N+1 vermijden: alle aliassen van deze leverancier in 1 query (geen query per regel).
    aliases: dict[str, SupplierIngredientAlias] = {}
    if levering.supplier_id:
        aliases = {
            alias.ruwe_naam_norm: alias
            for alias in SupplierIngredientAlias.objects.filter(
                supplier_id=levering.supplier_id
            ).select_related("ingredient")
        }

    matched = 0
    for regel in regels:
        sleutels = {canonieke_sleutel(regel.ruwe_naam), normalize_naam(regel.ruwe_naam)}
        alias = next((aliases[s] for s in sleutels if s in aliases), None)
        if alias is None:
            # Geen geleerde alias -> niet auto-koppelen. Een toevallig gelijke naam is een
            # zwakke suggestie (read-side, suggesties_voor_regels), geen stille gok.
            continue
        regel.ingredient = alias.ingredient
        update_fields = ["ingredient"]
        # Geleerde bio vooraf zetten (bv. Demeter); een AI-True nooit afzetten.
        if alias.is_organic and not regel.is_organic:
            regel.is_organic = True
            update_fields.append("is_organic")
        regel.save(update_fields=update_fields)
        if alias.inhoud_per_stuk is not None:
            # Geleerde (bakker-bevestigde) inhoud -> zet inhoud + netto voor; prijs van de AI behouden.
            set_regel_inhoud(
                regel,
                inhoud_per_stuk=alias.inhoud_per_stuk,
                inhoud_eenheid=alias.inhoud_eenheid,
                inkoopprijs=regel.inkoopprijs,
                prijs_soort=regel.prijs_soort,
                # Het middelste niveau komt van de BON, niet van de alias (die kent het
                # niet): gewoon doorgeven, anders wordt 10 doos x 6 x 1 l stil 10 liter.
                stuks_per_colli=regel.stuks_per_colli,
                prijs_incl_btw=regel.prijs_incl_btw,
                # De worker controleert de hele bon in één keer na de match; per regel
                # hercontroleren zou dezelfde bon vijftien keer narekenen.
                hercontroleren=False,
            )
        matched += 1
    return matched


def learn_alias(regel: Leveringsregel) -> None:
    """Leg de koppeling van deze regel vast als alias (de bakker bevestigde de match).

    Doet niets als de regel geen ingredient of geen leverancier heeft, en nooit voor een
    kosten- of emballageregel: een bezorgbijdrage is geen product en mag het leergeheugen
    niet vervuilen.
    """
    # audit: geen gebruikersactie - geroepen vanuit de bevestig-view (C6), die zelf logt.
    levering = regel.levering
    if not regel.ingredient_id or not levering.supplier_id:
        return
    if regel.regel_soort != RegelSoort.PRODUCT:
        return
    sleutel = canonieke_sleutel(regel.ruwe_naam)
    if not sleutel:
        return
    SupplierIngredientAlias.objects.update_or_create(
        supplier_id=levering.supplier_id,
        ruwe_naam_norm=sleutel,
        defaults={"ingredient_id": regel.ingredient_id},
    )


# Hoeveel de prijs mag afwijken van de vorige keer voordat de bakker het moet zien. Gekozen
# grens: onder 25% is normale marktbeweging op bloem en boter, daarboven is het meestal een
# leesfout of een andere verpakking. Een waarschuwing blokkeert nooit iets.
PRIJS_AFWIJKING_DREMPEL = Decimal("0.25")


def learn_prijzen(levering: Levering) -> int:
    """Onthoud per gekoppelde productregel de bevestigde prijs op de leverancier-alias.

    Draait bij het bevestigen van een levering: dan heeft de bakker de prijs gezien en is hij
    de waarheid. Waarheids-contract: alleen productregels met een ingredient, een prijs én een
    prijs-soort leren iets (zonder soort is het getal betekenisloos), en een **oudere** bon
    overschrijft een nieuwere nooit: een terugwerkend ingevoerde pakbon van vorige maand mag
    de prijs van vandaag niet terugdraaien. Geeft het aantal geleerde regels terug.
    """
    # audit: geen gebruikersactie - geroepen vanuit de bevestig-view, die zelf logt.
    if not levering.supplier_id:
        return 0
    geleerd = 0
    # Vaste volgorde: twee gelijktijdige bevestigingen vergrendelen de aliassen dan gelijk.
    for regel in sorted(levering.regels.all(), key=lambda r: canonieke_sleutel(r.ruwe_naam)):
        if regel.regel_soort != RegelSoort.PRODUCT or not regel.ingredient_id:
            continue
        if regel.inkoopprijs is None or not regel.prijs_soort:
            continue
        sleutel = canonieke_sleutel(regel.ruwe_naam)
        if not sleutel:
            continue
        alias = SupplierIngredientAlias.objects.filter(
            supplier_id=levering.supplier_id, ruwe_naam_norm=sleutel
        ).first()
        if alias is None:
            continue
        if alias.laatste_prijs_datum and alias.laatste_prijs_datum > levering.leveringsdatum:
            continue
        alias.laatste_prijs = regel.inkoopprijs
        alias.laatste_prijs_soort = regel.prijs_soort
        alias.laatste_prijs_datum = levering.leveringsdatum
        alias.save(update_fields=["laatste_prijs", "laatste_prijs_soort", "laatste_prijs_datum"])
        geleerd += 1
    return geleerd


def prijs_afwijking(
    prijs: Decimal | None, prijs_soort: str, alias: SupplierIngredientAlias | None
) -> Decimal | None:
    """Hoeveel wijkt deze prijs af van de vorige keer, als breuk? ``None`` = niet te zeggen.

    Waarheids-contract: vergelijken mag alleen binnen **dezelfde** prijs-soort (een kiloprijs
    naast een colliprijs zegt niets), er moet een vorige prijs zijn en die moet groter dan nul
    zijn (geen deling door nul, en een vorige prijs van 0,00 is geen ijkpunt). Het teken blijft
    staan: duurder is positief, goedkoper negatief.
    """
    if prijs is None or alias is None or alias.laatste_prijs is None:
        return None
    if alias.laatste_prijs <= 0 or not prijs_soort:
        return None
    if alias.laatste_prijs_soort != prijs_soort:
        return None
    return (prijs - alias.laatste_prijs) / alias.laatste_prijs


def prijs_hints_voor_regels(levering: Levering) -> dict[int, tuple[Decimal, Decimal]]:
    """Per regel-id (afwijking, vorige prijs) voor de regels die de drempel halen.

    Read-side en batch: alle aliassen van deze leverancier in één query, dus geen query per
    regel. Regels binnen de drempel komen er niet in: geen ruis op het scherm.
    """
    if not levering.supplier_id:
        return {}
    aliassen = {
        alias.ruwe_naam_norm: alias
        for alias in SupplierIngredientAlias.objects.filter(
            supplier_id=levering.supplier_id
        ).exclude(laatste_prijs=None)
    }
    if not aliassen:
        return {}
    hints: dict[int, tuple[Decimal, Decimal]] = {}
    for regel in levering.regels.all():
        alias = aliassen.get(canonieke_sleutel(regel.ruwe_naam))
        afwijking = prijs_afwijking(regel.inkoopprijs, regel.prijs_soort, alias)
        if afwijking is None or abs(afwijking) <= PRIJS_AFWIJKING_DREMPEL:
            continue
        if alias is None or alias.laatste_prijs is None:  # pragma: no cover - mypy-vangnet
            continue
        hints[regel.pk] = (afwijking, alias.laatste_prijs)
    return hints


def suggesties_voor_regels(levering: Levering) -> dict[int, Ingredient]:
    """ZWAKKE suggesties: een nog-niet-gekoppelde regel waarvan de naam exact een bestaand
    ingredient is. Read-side (muteert niets) en batch (1 query, geen N+1 per regel) zodat de
    review-UI ze kan tonen zonder zelf te koppelen.
    """
    ongekoppeld = [
        regel
        for regel in levering.regels.all()
        if regel.ingredient_id is None
        and regel.ruwe_naam.strip()
        and regel.regel_soort == RegelSoort.PRODUCT
    ]
    if not ongekoppeld:
        return {}
    op_naam = {
        ingredient.name.strip().lower(): ingredient
        for ingredient in Ingredient.objects.filter(tenant=levering.tenant, is_active=True)
    }
    suggesties: dict[int, Ingredient] = {}
    for regel in ongekoppeld:
        ingredient = op_naam.get(regel.ruwe_naam.strip().lower())
        if ingredient is not None:
            suggesties[regel.pk] = ingredient
    return suggesties
