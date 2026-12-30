"""Het productgewicht volgt een recept per batch (PLAN_RECEPT_STUK_OF_BATCH, besluit 2a, 5 dec 2026).

Bij een recept per batch volgt het stuksgewicht uit het deeg: één keer het recept gedeeld door
de stuks van het product. Matrix, etiketten, webshop en voeding lezen ``Product.weight_grams``;
dat veld volgt daarom een opslag die het afgeleide stuksgewicht verandert, afgerond op hele
grammen (het veld is een geheel getal).

Alleen een echte wijziging trekt het product mee (koude blik 6 dec 2026, middel 3): verandert
het afgeleide gewicht van het product door deze opslag niet (zelfde deeg, zelfde aantal), dan
blijft een productgewicht dat ernaast staat zoals het is (product 800 g bij een recept van
812 g blijft 800 g). Geen opgeslagen klantgetal verandert zonder dat de bakker iets wijzigt.
Activeren, de nachtrun en Zet terug leiden hier niets af: daar gelden alleen de productgetallen
van de snapshot (``recept_versie._herstel_producten``).

Alleen een product dat in hele batches rekent (``Product.hele_batches``: een eigen
``stuks_per_batch``, of het enige product van het recept toen het gekoppeld werd; COMMIT_R14a)
krijgt het afgeleide gewicht. Een product zonder eigen getal naast andere producten houdt zijn
gewicht: anders kregen Kokosmakroon 12, 51 en 102 g bij de eerstvolgende opslag allemaal
hetzelfde gewicht (besluit sessie-manager 5 dec 2026). "Het bovenste product" was daarvoor te
ruim: bovenaan staat op naam "Kleine kokosmakroontjes" (12 g), gemeten op customers 5 dec.

Per stuk verandert hier niets: daar is het productgewicht juist de invoer, ook bij koppelen. Een
product zonder gewicht krijgt geen afgeleid gewicht; het koppelen vraagt erom (besluit productowner
9 dec, 1a; 5a vervalt). Het aantal stuks volgt uit het product: deeg / (gewicht x verlies).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.services.batch_yield import (
    gebakken_per_batch,
    plant_hele_batches,
    regel_hele_batches,
    stuk_uit_gebakken,
)
from recipes.services.rekenblad_producten import gekoppelde_producten

if TYPE_CHECKING:
    from recipes.models import Recipe


def afleidstand(recipe: Recipe, *, stuk: Decimal | None = None) -> Any:
    """De getallen waar het afgeleide stuksgewicht uit volgt, zoals ze nu op *recipe* staan.

    Neem dit vóór een opslag en geef het als ``vorig`` aan ``zet_productgewichten``: zo volgt het
    productgewicht alleen een echte wijziging. Sinds R16f het gebakken gewicht van één batch
    (``batch_g`` / verliesfactor), niet het stuksgewicht van het recept. *stuk*: het vorige
    stuksgewicht als het verlies al veranderd is (``herleid_batch_stuksgewichten``).
    """
    opbrengst = recipe.default_quantity or 0
    if stuk is not None:
        gebakken = Decimal(stuk) * opbrengst if stuk > 0 and opbrengst else None
    else:
        gebakken = gebakken_per_batch(recipe) if recipe.batch_invoer else None
    return SimpleNamespace(
        batch_invoer=recipe.batch_invoer, gebakken=gebakken, default_quantity=opbrengst
    )


def _afgeleid_gram(stand: Any, stuks: int | None) -> int | None:
    """Het afgeleide stuksgewicht in hele grammen bij *stand* (een ``afleidstand``), of None als
    er niets af te leiden is."""
    if not stand.batch_invoer or not stand.gebakken:
        return None
    try:
        stuk = stuk_uit_gebakken(stand.gebakken, stand.default_quantity, stuks)
    except ValueError:
        return None
    gram = int(stuk.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return gram if gram >= 1 else None


def rekent_per_stuk(recipe: Recipe, product: Any) -> bool:
    """Rekent *product* met zijn eigen gewicht (en niet in hele batches van het recept)?

    Zelfde regel als het werkvel en het blok (``plant_hele_batches``): het veld van het product.
    """
    return not plant_hele_batches(recipe, product)


def kies_hele_batches(
    product: Any, recipe: Recipe | None = None, *, actor: Any = None, request: Any = None
) -> bool:
    """Leg één keer vast of *product* in hele batches van zijn recept rekent (COMMIT_R14a).

    De enige schrijver van ``Product.hele_batches`` (slot 2). Aangeroepen bij koppelen (product
    aan een recept of onder een ouder met recept), bij het zetten van ``stuks_per_batch`` en bij
    per batch zetten van het recept; de regel staat in ``batch_yield.regel_hele_batches``. Andere
    producten van hetzelfde recept blijven zoals ze zijn: een tweede product koppelen, archiveren
    of kopiëren wisselt ze niet meer stil. Een wijziging komt in het activiteitenlog.

    *recipe*: het recept van het product (standaard het eigen, of dat van de ouder).

    Returns:
        De nieuwe waarde.

    Raises:
        ValueError: *recipe* hoort bij een andere bakkerij dan het product.
    """
    recept = recipe if recipe is not None else _recept_van(product)
    if recept is not None and recept.tenant_id != product.tenant_id:
        raise ValueError("kies_hele_batches: recept en product van verschillende bakkerijen")
    if recept is None:
        nieuw = False
    else:
        andere = sum(1 for p in gekoppelde_producten(recept) if p.pk != product.pk)
        nieuw = regel_hele_batches(recept, product, andere=andere)
    oud = product.hele_batches
    if nieuw != oud:
        product.hele_batches = nieuw
        product.save(update_fields=["hele_batches", "updated_at"])
        log_activity(
            tenant=product.tenant,
            actor=actor,
            action="product_hele_batches",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes={"hele_batches": [oud, nieuw], "recept_id": getattr(recept, "pk", None)},
            request=request,
        )
    return nieuw


def bij_koppelen(
    product: Any, recipe: Recipe | None = None, *, actor: Any = None, request: Any = None
) -> None:
    """*product* is net aan een recept (of onder een ouder) gekoppeld of ervan los: de keuze hele
    batches één keer (``kies_hele_batches``). Geen afgeleid gewicht meer: per stuk hoort het
    gewicht bij het product en vraagt het koppelen erom (besluit productowner 9 dec, 1a)."""
    kies_hele_batches(product, recipe, actor=actor, request=request)


def vraag_bij_koppelen(product: Any, attrs: dict[str, Any]) -> str | None:
    """Welk veld het koppelen van *product* (None = nieuw) aan ``attrs["recipe"]`` nog vraagt.

    Een product zonder gewicht krijgt geen afgeleid gewicht (besluit productowner 9 dec, 1a; 5a
    vervalt). Per stuk vraagt het koppelen het gewicht (``weight_grams``): het aantal stuks volgt
    uit het product, deeg / (gewicht x verlies). Per batch vraagt het de stuks uit één batch
    (``stuks_per_batch``); het gewicht volgt daaruit via V-batch (``zet_productgetallen``), niet
    stil uit het aantal van het recept ("1 st. van 1905 g", klikproef 9 dec; de productowner "1a"). Alleen
    bij een nieuwe koppeling: een product dat al aan het recept hing, al een gewicht heeft of
    varianten heeft (die wegen per variant), gaat zoals het ging. None = niets te vragen.
    """
    # audit: geen gebruikersactie - alleen lezen
    recept = attrs.get("recipe")
    if recept is None:
        return None
    if product is not None and (product.recipe_id == recept.pk or product.variants.exists()):
        return None
    if attrs.get("weight_grams", getattr(product, "weight_grams", None)):
        return None
    if not recept.batch_invoer:
        return "weight_grams"
    if attrs.get("stuks_per_batch", getattr(product, "stuks_per_batch", None)):
        return None
    return "stuks_per_batch"


def kies_bij_per_batch(recipe: Recipe, *, actor: Any = None, request: Any = None) -> None:
    """Het recept is net per batch gezet: de regel één keer voor elk gekoppeld product."""
    for product in gekoppelde_producten(recipe):
        kies_hele_batches(product, recipe, actor=actor, request=request)


def zet_productgewichten(
    recipe: Recipe,
    *,
    vorig: Any,
    actor: Any = None,
    request: Any = None,
    getypt: int | None = None,
) -> list[int]:
    """Laat het productgewicht het afgeleide stuksgewicht volgen, als dat net veranderd is.

    Alleen bij ``batch_invoer`` met een batch, en alleen voor een product met een eigen
    ``stuks_per_batch`` of het enige product van het recept. *vorig*: de ``afleidstand`` van
    vóór de opslag; een product waarvan het afgeleide gewicht daarmee gelijk bleef, blijft
    onaangeraakt (ook als zijn gewicht ernaast staat). *getypt*: het product waarvan de bakker
    net de stuks typte (ook leeg) volgt altijd. Elke wijziging komt in het activiteitenlog.
    Geeft de ids van de gewijzigde producten terug.
    """
    gewijzigd: list[int] = []
    for product, gram in gevolgde_gewichten(
        recipe, gekoppelde_producten(recipe), vorig=vorig, getypt=getypt
    ):
        oud = product.weight_grams
        product.weight_grams = gram
        product.save(update_fields=["weight_grams", "updated_at"])
        gewijzigd.append(product.pk)
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="product_gewicht_uit_recept",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes={"weight_grams": [oud, gram], "recept_id": recipe.pk},
            request=request,
        )
    return gewijzigd


def gevolgde_gewichten(
    recipe: Recipe, producten: list[Any], *, vorig: Any, getypt: int | None = None
) -> list[tuple[Any, int]]:
    """Welke van *producten* hun gewicht volgen en naar welk gewicht, zonder te schrijven (de
    regel van ``zet_productgewichten``; het voorbeeld past hem in het geheugen toe, R14d)."""
    nu = afleidstand(recipe)
    if not nu.gebakken:
        return []
    uit: list[tuple[Any, int]] = []
    for product in producten:
        if rekent_per_stuk(recipe, product) and product.pk != getypt:
            continue  # rekent met zijn eigen gewicht: dat is klantdata, niet afgeleid
        gram = _afgeleid_gram(nu, product.stuks_per_batch)
        if gram is None or product.weight_grams == gram:
            continue
        if product.weight_grams:
            # Een ingevuld gewicht verandert nooit stil (besluit productowner 10 dec 2026, "1a dan is het
            # namelijk een keuze"): geeft de batch een ander gewicht, dan kiest de bakker
            # (``gewicht_keuzes``). Alleen een leeg gewicht wordt gevuld.
            continue
        if product.pk != getypt and _afgeleid_gram(vorig, product.stuks_per_batch) == gram:
            continue  # het recept veranderde dit gewicht niet: het product blijft zoals het is
        uit.append((product, gram))
    return uit


def gewicht_keuzes(recipe: Recipe, producten: list[Any] | None = None) -> list[dict[str, Any]]:
    """Producten waarvan het gewicht niet is wat de batch per stuk geeft: de bakker kiest.

    Een product in hele batches met een ingevuld gewicht dat afwijkt van het afgeleide stuks-
    gewicht (batch x verlies / stuks). Elke rij: ``product_id``, ``naam``, ``gewicht`` (nu),
    ``batch_gewicht`` (wat de batch geeft), ``stuks`` (nu) en ``stuks_voorstel`` (de stuks uit de
    batch bij het huidige gewicht, naar beneden afgerond; None als er geen heel stuk uit gaat).
    Alleen lezen; keuze a = gewicht gelijk aan ``batch_gewicht``, keuze b = stuks gelijk aan
    ``stuks_voorstel``.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.rekenblad_producten import stuks_uit_batch

    if not recipe.batch_invoer:
        return []
    nu = afleidstand(recipe)
    if not nu.gebakken:
        return []
    uit: list[dict[str, Any]] = []
    for product in producten if producten is not None else gekoppelde_producten(recipe):
        if rekent_per_stuk(recipe, product) or not product.weight_grams:
            continue
        gram = _afgeleid_gram(nu, product.stuks_per_batch)
        if gram is None or product.weight_grams == gram:
            continue
        uit.append(
            {
                "product_id": product.pk,
                "naam": product.name,
                "gewicht": product.weight_grams,
                "batch_gewicht": gram,
                "stuks": product.stuks_per_batch or recipe.default_quantity,
                "stuks_voorstel": stuks_uit_batch(recipe, product),
            }
        )
    return uit


def zet_stuks_per_batch(
    recipe: Recipe,
    product_id: int,
    stuks: int | None,
    *,
    actor: Any = None,
    request: Any = None,
) -> Any:
    """Zet hoeveel stuks een product uit één keer dit recept haalt (in een proefstand).

    Alleen voor een product van dit recept (of een variant die het van zijn ouder leent) en
    alleen bij een recept per batch. *stuks* leeg = het aantal van het recept. Het
    productgewicht volgt daarna (besluit 2a). Sinds 6 dec 2026 alleen via
    ``zet_producten_in_proef``: het getal gaat mee met de receptversie.

    Raises:
        ValueError: recept niet per batch, of product hoort niet bij dit recept.
    """
    if not recipe.batch_invoer:
        raise ValueError(_("Stuks per keer horen bij een recept per batch."))
    product = next((p for p in gekoppelde_producten(recipe) if p.pk == product_id), None)
    if product is None:
        raise ValueError(_("Dit product hoort niet bij dit recept."))
    oud = product.stuks_per_batch
    if oud != stuks:
        product.stuks_per_batch = stuks
        product.save(update_fields=["stuks_per_batch", "updated_at"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="product_stuks_per_batch",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes={"stuks_per_batch": [oud, stuks], "recept_id": recipe.pk},
            request=request,
        )
        kies_hele_batches(product, recipe, actor=actor, request=request)
    zet_productgewichten(
        recipe, vorig=afleidstand(recipe), actor=actor, request=request, getypt=product.pk
    )
    return product


def volgt_receptversie(product: Any, tenant: Any = None) -> bool:
    """Volgen stuks per batch en gewicht per stuk van *product* de receptversie?

    Ja bij een bakkerij met receptversies aan en een actief product met een recept (eigen, of
    dat van zijn actieve ouder bij een variant zonder eigen recept). Dan wijzigt de bakker ze in
    een proef en gaan ze in met de versie (besluit productowner 6 dec 2026); productscherm, product-API
    en import houden ze alleen-lezen (besluit sessie-manager 6 dec 2026). Alleen lezen.

    Zelfde afbakening als ``gekoppelde_producten``: een product dat niet in het blok van het
    recept staat (zelf niet actief, of een variant van een inactieve ouder) heeft geen proef
    om het in te wijzigen en blijft dus op het productscherm open (koude blik 6 dec 2026).

    *tenant*: de bakkerij van het verzoek, zodat een lijst geen query per product kost.
    """
    if tenant is None:
        tenant = getattr(product, "tenant", None)
    if not getattr(tenant, "receptversies_aan", False):
        return False
    if not product.is_active:
        return False
    if product.recipe_id is not None:
        return True
    ouder = product.parent if product.parent_id else None
    return ouder is not None and ouder.recipe_id is not None and ouder.is_active


def volgt_recept_melding() -> str:
    """De melding als iemand ze toch buiten een proef wil wijzigen."""
    return _("Volgt het recept: wijzig dit in een proef van het recept.")


def zet_producten_in_proef(recipe: Recipe, producten: list[dict[str, Any]]) -> None:
    """Zet in een proefstand de getypte stuks per batch en gewichten per stuk op de producten.

    Alleen binnen de teruggedraaide proefopslag of het voorbeeld van een proef (``proefstand``):
    de snapshot die daaruit komt draagt de getallen, en ze worden pas live bij in gebruik nemen
    (besluit productowner 6 dec 2026). Een rij heeft ``product_id`` en ``stuks_per_batch`` en/of
    ``weight_grams``; een getal dat al zo staat, blijft onaangeroerd (dus geen weigering voor een
    vak van de andere stand). Het gewicht volgt de stuks zoals bij opslaan (besluit 2a).

    Raises:
        ValidationError: een gewijzigd getal past niet bij het recept of het product.
    """
    huidig = {p.pk: p for p in gekoppelde_producten(recipe)}
    try:
        for rij in producten:
            product = huidig.get(rij["product_id"])
            if product is None:
                raise ValueError(_("Dit product hoort niet bij dit recept."))
            if "stuks_per_batch" in rij and rij["stuks_per_batch"] != product.stuks_per_batch:
                zet_stuks_per_batch(recipe, product.pk, rij["stuks_per_batch"])
            if "weight_grams" in rij and rij["weight_grams"] != product.weight_grams:
                zet_productgewicht(recipe, product.pk, rij["weight_grams"])
            if rij.get("gewicht_keuze"):
                kies_gewicht(recipe, product.pk, rij["gewicht_keuze"])
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def gewicht_keuze_bij_opslaan(
    product: Any, recipe: Recipe, gewicht: int | None, stuks: int | None
) -> dict[str, int | None] | None:
    """De keuze die het productscherm voorlegt als het opgeslagen gewicht en de stuks niet bij de
    batch passen (besluit productowner 10 dec 2026, "1a dan is het namelijk een keuze").

    *product*: het bestaande product, of None bij een nieuw product. Alleen voor een product dat
    in hele batches van *recipe* rekent (een eigen aantal, of het enige product van het recept) en
    een gewicht heeft dat afwijkt van wat de batch per stuk geeft. Geeft ``gewicht``,
    ``batch_gewicht`` en ``stuks_voorstel`` (zoals ``gewicht_keuzes``), of None. Alleen lezen.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.rekenblad_producten import stuks_uit_batch

    if not recipe.batch_invoer or not gewicht:
        return None
    if (
        product is not None
        and product.recipe_id == recipe.pk
        and stuks == product.stuks_per_batch
        and not product.hele_batches
    ):
        # Het product rekent per stuk (keuze b, of geen eigen aantal naast andere producten): zijn
        # gewicht is de invoer, de batch alleen informatie. De vraag komt pas terug als de stuks
        # of het recept veranderen (klikproef 10 dec 2026).
        return None
    eigen_pk = getattr(product, "pk", None)
    if not stuks and any(p.pk != eigen_pk for p in gekoppelde_producten(recipe)):
        return None  # een product zonder eigen aantal naast andere rekent per stuk
    gram = _afgeleid_gram(afleidstand(recipe), stuks)
    if gram is None or gram == gewicht:
        return None
    voorstel = stuks_uit_batch(recipe, SimpleNamespace(weight_grams=gewicht))
    return {"gewicht": gewicht, "batch_gewicht": gram, "stuks_voorstel": voorstel}


def gewicht_keuze_vraag(
    product: Any, recipe: Recipe | None, gewicht: int | None, stuks: int | None
) -> dict[str, int | None] | None:
    """Moet het productscherm nu de keuze tussen batchgewicht en productgewicht vragen?

    Eén regel voor de controle bij opslaan (``GewichtKeuzeMixin``) en de vraag die het formulier
    al toont zodra recept, gewicht of stuks veranderen (klikproef 10 dec 2026: de vraag kwam pas
    na een geweigerde opslag). *product*: het bestaande product of None (nieuw). Alleen als recept,
    gewicht of stuks anders zijn dan opgeslagen (een ongewijzigd product dat al afwijkt blokkeert
    niet), niet voor een variant. Geeft de getallen van ``gewicht_keuze_bij_opslaan`` of None.
    Alleen lezen.
    """
    # audit: geen gebruikersactie - alleen lezen
    if recipe is None or (product is not None and product.parent_id):
        return None
    if product is not None and (
        recipe.pk == product.recipe_id
        and gewicht == product.weight_grams
        and stuks == product.stuks_per_batch
    ):
        return None
    return gewicht_keuze_bij_opslaan(product, recipe, gewicht, stuks)


def kies_gewicht(
    recipe: Recipe,
    product_id: int,
    keuze: str,
    *,
    actor: Any = None,
    request: Any = None,
) -> Any:
    """De keuze van de bakker als de batch een ander gewicht per stuk geeft dan het product heeft
    (besluit productowner 10 dec 2026, "1a dan is het namelijk een keuze"; ``gewicht_keuzes``).

    ``"batch"``: het productgewicht wordt wat de batch per stuk geeft. ``"stuk"``: het product
    houdt zijn eigen gewicht en rekent per stuk (niet in hele batches); een getypt aantal per
    batch blijft staan, en wat een batch aan stuks geeft staat ter informatie op het scherm
    (``stuks_uit_batch``). Zet iemand daarna de stuks opnieuw, dan geldt weer de regel van
    ``kies_hele_batches`` en komt de vraag terug. Op het receptscherm in een proefstand (via
    ``zet_producten_in_proef``), op het productscherm bij opslaan.

    Raises:
        ValueError: onbekende keuze, product hoort niet bij dit recept, of er is niets af te leiden.
    """
    product = next((p for p in gekoppelde_producten(recipe) if p.pk == product_id), None)
    if product is None:
        raise ValueError(_("Dit product hoort niet bij dit recept."))
    if keuze == "batch":
        gram = _afgeleid_gram(afleidstand(recipe), product.stuks_per_batch)
        if gram is None:
            raise ValueError(_("Er is geen gewicht per stuk uit de batch af te leiden."))
        oud = product.weight_grams
        if oud != gram:
            product.weight_grams = gram
            product.save(update_fields=["weight_grams", "updated_at"])
            log_activity(
                tenant=recipe.tenant,
                actor=actor,
                action="product_gewicht_vanaf_recept",
                target_type="product",
                target_id=product.pk,
                target_label=product.name,
                changes={"weight_grams": [oud, gram], "recept_id": recipe.pk},
                request=request,
            )
    elif keuze == "stuk":
        # Het getypte aantal blijft staan (klikproef 10 dec 2026: 90 werd stil 99); alleen de
        # productie rekent nu per stuk met het eigen gewicht.
        if product.hele_batches:
            product.hele_batches = False
            product.save(update_fields=["hele_batches", "updated_at"])
            log_activity(
                tenant=recipe.tenant,
                actor=actor,
                action="product_gewicht_per_stuk_gekozen",
                target_type="product",
                target_id=product.pk,
                target_label=product.name,
                changes={"hele_batches": [True, False], "recept_id": recipe.pk},
                request=request,
            )
    else:
        raise ValueError(_("Onbekende keuze."))
    return product


def zet_productgewicht(
    recipe: Recipe,
    product_id: int,
    gram: int,
    *,
    actor: Any = None,
    request: Any = None,
) -> Any:
    """Zet het gewicht per stuk van een product van dit recept (in een proefstand).

    Voor een product dat met zijn eigen gewicht rekent: elk product van een recept per stuk, en
    onder een recept per batch het product zonder eigen aantal naast andere producten of de
    variant zonder eigen aantal (``rekent_per_stuk``; koude blik 6 dec 2026, middel 1: anders zat
    dat gewicht op slot). Rekent het product in hele batches, dan volgt het gewicht uit het deeg.
    Alleen voor een product van dit recept of een variant die het van zijn ouder leent. Alleen
    wat de bakker typt: het recept-eindgewicht trekt niets gelijk en volgt ook zelf niet (besluit
    sessie-manager 5 dec 2026, 3a). Sinds 6 dec 2026 alleen via ``zet_producten_in_proef``.

    Raises:
        ValueError: product rekent in hele batches, hoort niet bij dit recept, of gewicht kleiner
            dan 1.
    """
    if gram < 1:
        raise ValueError(_("Het gewicht per stuk moet minimaal 1 g zijn."))
    producten = gekoppelde_producten(recipe)
    product = next((p for p in producten if p.pk == product_id), None)
    if product is None:
        raise ValueError(_("Dit product hoort niet bij dit recept."))
    if not rekent_per_stuk(recipe, product):
        raise ValueError(_("Bij een recept per batch volgt het gewicht per stuk uit het deeg."))
    oud = product.weight_grams
    if oud != gram:
        product.weight_grams = gram
        product.save(update_fields=["weight_grams", "updated_at"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="product_gewicht_vanaf_recept",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes={"weight_grams": [oud, gram], "recept_id": recipe.pk},
            request=request,
        )
    return product


ONGEZET: Any = object()
"""Teken voor ``zet_productgetallen``: dit getal niet aanraken (``None`` betekent leeg)."""


def _recept_van(product: Any) -> Recipe | None:
    """Het recept waar *product* uit komt: het eigen, of dat van zijn ouder bij een variant."""
    if product.recipe_id is not None:
        return product.recipe  # type: ignore[no-any-return]
    if product.parent_id is not None and product.parent.recipe_id is not None:
        return product.parent.recipe  # type: ignore[no-any-return]
    return None


def zet_productgetallen(
    product: Any,
    *,
    weight_grams: Any = ONGEZET,
    stuks_per_batch: Any = ONGEZET,
    actor: Any = None,
    request: Any = None,
) -> list[str]:
    """De enige deur voor ``Product.weight_grams`` en ``Product.stuks_per_batch`` buiten een proef.

    Productscherm (ook varianten), productkopie en catalogusimport schrijven deze twee getallen
    hier (COMMIT_R11d, slot 2). Een getal dat al zo staat, blijft onaangeroerd. Eerst het gewicht
    zoals getypt; wijzigen de stuks per batch, dan volgt V-batch: de batch van het recept blijft
    en het productgewicht volgt het afgeleide stuksgewicht (``zet_productgewichten`` met dit
    product als getypt). Per stuk raakt een gewicht het recept niet: het werkvel weegt naar rato
    af. Weigeren buiten een proef (``volgt_receptversie``) doet de aanroeper, zoals voorheen.

    Returns:
        De gewijzigde velden.

    Raises:
        ValueError: stuks per batch kleiner dan 1 (het scherm weigert dat al).
    """
    if stuks_per_batch is not ONGEZET and stuks_per_batch is not None and stuks_per_batch < 1:
        # Vangnet: het productscherm weigert dit al (MinValueValidator); nooit schermtekst.
        raise ValueError("stuks_per_batch < 1")
    gewijzigd: list[str] = []
    if weight_grams is not ONGEZET and weight_grams != product.weight_grams:
        product.weight_grams = weight_grams
        product.save(update_fields=["weight_grams", "updated_at"])
        gewijzigd.append("weight_grams")
    if stuks_per_batch is ONGEZET or stuks_per_batch == product.stuks_per_batch:
        return gewijzigd
    oud = product.stuks_per_batch
    product.stuks_per_batch = stuks_per_batch
    product.save(update_fields=["stuks_per_batch", "updated_at"])
    gewijzigd.append("stuks_per_batch")
    log_activity(
        tenant=product.tenant,
        actor=actor,
        action="product_stuks_per_batch",
        target_type="product",
        target_id=product.pk,
        target_label=product.name,
        changes={"stuks_per_batch": [oud, stuks_per_batch]},
        request=request,
    )
    recept = _recept_van(product)
    if recept is not None:
        kies_hele_batches(product, recept, actor=actor, request=request)
        vorig = afleidstand(recept)
        if product.pk in zet_productgewichten(
            recept, vorig=vorig, actor=actor, request=request, getypt=product.pk
        ):
            product.refresh_from_db(fields=["weight_grams", "updated_at"])
            if "weight_grams" not in gewijzigd:
                gewijzigd.append("weight_grams")
    return gewijzigd
