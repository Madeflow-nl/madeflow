"""Een proef in gebruik nemen (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B5).

In gebruik nemen schrijft de snapshot van de proef via ``herstel_snapshot`` naar de live
tabellen, in één transactie met het recept vergrendeld: lukt één stap niet, dan blijft alles
zoals het was. Een ingangsdatum in de toekomst maakt de proef "gepland" en raakt de live tabellen
nog niet (de dagelijkse taak in B6 neemt hem op die dag in gebruik).

Vangnet: wijkt het live recept af van de versie in gebruik (gewijzigd buiten het scherm om), dan
legt ``leg_live_vast`` die stand eerst vast als eigen versie. Er gaat nooit een stand verloren, en
``gevolgen_van`` meldt vooraf dat de proef niet meer op de live stand bouwt.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.stand import NietEenduidig, _live_regels, _snapshot_regels
from recipes.services.recept_eenheid import neem_eenheden_over
from recipes.services.recept_proef import ProefVerouderd, _herlaad_proef, ververs_open_proeven
from recipes.services.recept_subrecept import (
    EIGEN,
    actieve_kindproeven,
    alle_gebruikers_van,
    andere_planning,
    bouwt_op_live,
    gebruikers_van,
    herstel_met_kinderen,
)
from recipes.services.recept_versie import (
    NAAM_BUITEN_HET_SCHERM,
    bouw_snapshot,
    gepland_botst_met_live,
    huidige_versie,
    leg_live_vast,
    producten_snapshot,
    productverschillen,
)
from recipes.services.recept_versie_dag import OudeWeg, op_de_oude_weg, versiestand_van
from recipes.services.rekencontrole import _meet_recept

__all__ = ["NAAM_BUITEN_HET_SCHERM", "gevolgen_van", "neem_in_gebruik"]


class NietMeerGepland(ValidationError):
    """De cron vond een versie die onder de lock niet meer gepland staat voor vandaag."""


class GeplandBotstMetLive(ValidationError):
    """Sinds het plannen is een andere stand live gekomen; niet stil overschrijven."""


def gevolgen_van(proef: RecipeVersion) -> dict[str, Any]:
    """Wat verandert er als *proef* in gebruik gaat: allergenen, declaratie, batch (R16g).

    Rekent de proef door op standen in het geheugen (zelfde rekenpad als productie en webshop,
    R14c), ook voor een recept zonder batch. Alleen lezen; voor de melding in het
    datumvenster. Een deeg dat niet eenduidig is (tot R7c) rekent op de oude weg: herstellen in
    een teruggedraaide transactie.
    """
    # audit: geen gebruikersactie - alleen lezen
    recipe = proef.recipe
    live = Recipe.objects.get(pk=recipe.pk, tenant_id=recipe.tenant_id)
    nu = _meet_recept(live, zonder_batch=True)
    standen: Any = None
    try:
        standen = versiestand_van([proef]).standen
    except (NietEenduidig, OudeWeg):
        straks = op_de_oude_weg(
            lambda: herstel_met_kinderen(proef),
            lambda: _meet_recept(
                Recipe.objects.get(pk=recipe.pk, tenant_id=recipe.tenant_id),
                zonder_batch=True,
            ),
        )
    else:
        straks = _meet_recept(live, zonder_batch=True, standen=standen)
    oud_allergenen = set(nu.get("allergenen") or [])
    nieuw_allergenen = set(straks.get("allergenen") or [])
    return {
        "allergenen_erbij": sorted(nieuw_allergenen - oud_allergenen),
        "allergenen_eraf": sorted(oud_allergenen - nieuw_allergenen),
        # Alleen als de bakker het ergens ziet: niet als elk product een eigen tekst heeft
        # (bakkersproef f87a5ff34, 10 dec 2026, oranje 6).
        "declaratie_anders": nu.get("declaratie") != straks.get("declaratie")
        and _declaratie_zichtbaar(recipe),
        "batch": {"oud": nu.get("batch"), "nieuw": straks.get("batch")},
        "fout": straks.get("fout"),
        # Subrecepten die voor alle recepten wijzigen: welke andere recepten rekenen dan mee.
        "raakt_ook": sorted(
            {
                r.name
                for kind in actieve_kindproeven(proef)
                if kind.subrecept_keuze != EIGEN
                for r in gebruikers_van(kind.recipe)
                if r.pk != recipe.pk
            }
        ),
        # Recepten die dit recept gebruiken (variant, brood met dit voordeeg) en er allergenen bij
        # krijgen: het venster noemt ze (bakkersproef 9 dec 2026).
        "gebruikers": _gebruikers_allergenen(recipe, standen) if standen is not None else [],
        # Een eerder geplande versie van dit recept gaat terug naar proef (er is hooguit één
        # geplande versie per recept); het venster zegt het (bakkersproef 9 dec 2026, hertest).
        "terug_naar_proef": [
            {"nummer": v.nummer, "naam": v.naam, "ingangsdatum": v.ingangsdatum.isoformat()}
            for v in recipe.versions.filter(
                status=RecipeVersionStatus.GEPLAND, hoort_bij__isnull=True
            )
            .exclude(pk=proef.pk)
            .order_by("ingangsdatum")
            if v.ingangsdatum is not None
        ],
        # Stuks per batch en gewicht per stuk die met deze versie live gaan (B+C, 6 dec 2026).
        "producten": _productgevolgen(proef),
        # Terugsturen bij in gebruik nemen: zo gaat precies deze stand live.
        "bijgewerkt": proef.bijgewerkt.isoformat(),
        # Bouwt de proef (en elk gewijzigd subrecept) nog op wat er echt in productie staat? Zo
        # niet, dan overschrijft in gebruik nemen een stand die sindsdien live is gekomen.
        "basis_is_huidig": bouwt_op_live(proef),
    }


def _declaratie_zichtbaar(recipe: Recipe) -> bool:
    """Volgt een product van *recipe* zijn declaratie, of heeft het recept geen producten (dan
    is de declaratie van het recept zelf wat er verandert)? Een eigen tekst blijft staan."""
    from products.models import Product
    from recipes.services.sync_products import _declaratie_volgt

    producten = list(
        Product.objects.filter(tenant_id=recipe.tenant_id, recipe=recipe).only(
            "ingredients_text", "recipe_ingredients_text"
        )
    )
    return not producten or any(_declaratie_volgt(p) for p in producten)


def _gebruikers_allergenen(recipe: Recipe, standen: Any) -> list[dict[str, Any]]:
    """Per recept dat *recipe* gebruikt (ook via een tussenrecept): de allergenen die erbij komen
    en of de declaratie van zijn producten verandert.

    ``allergenen_bijwerken`` past de declaratie die MadeFlow schreef ook bij die gebruikers aan
    (water wordt melk in Amandelspijs: de Kerststol-etiketten veranderen mee), dus noemt het
    venster dat ook (poort d21ce270d, laag 3). Alleen als een product van het gebruikende
    recept de tekst volgt: een eigen tekst blijft staan.
    """
    from products.models import Product
    from recipes.services.sync_products import _declaratie_volgt

    uit: list[dict[str, Any]] = []
    for gebruiker in alle_gebruikers_van(recipe):
        nu_stand = _meet_recept(gebruiker, zonder_batch=True)
        straks_stand = _meet_recept(gebruiker, zonder_batch=True, standen=standen)
        nu = set(nu_stand.get("allergenen") or [])
        straks = set(straks_stand.get("allergenen") or [])
        declaratie_anders = nu_stand.get("declaratie") != straks_stand.get("declaratie") and any(
            _declaratie_volgt(p)
            for p in Product.objects.filter(tenant_id=gebruiker.tenant_id, recipe=gebruiker).only(
                "ingredients_text", "recipe_ingredients_text"
            )
        )
        if straks - nu or declaratie_anders:
            uit.append(
                {
                    "naam": gebruiker.name,
                    "allergenen_erbij": sorted(straks - nu),
                    "declaratie_anders": declaratie_anders,
                }
            )
    return uit


def _productgevolgen(proef: RecipeVersion) -> list[dict[str, Any]]:
    """De productgetallen die anders worden dan ze nu zijn (alleen lezen).

    Tegen de versie in gebruik; kent die de producten nog niet (snapshot van vóór 6 dec 2026),
    dan tegen de producten zoals ze nu live staan. Zo gaat geen productgewicht ongezien mee
    (koude blik 6 dec 2026, middel 3).
    """
    huidig = huidige_versie(proef.recipe)
    if huidig is None or huidig.pk == proef.pk:
        return []
    nu = huidig.snapshot
    if "producten" not in nu:
        nu = {"producten": producten_snapshot(proef.recipe)}
    return productverschillen(nu, proef.snapshot)


def _sluit_af(versie: RecipeVersion, nu: Any) -> None:
    versie.status = RecipeVersionStatus.EERDER
    versie.in_gebruik_tot = nu
    versie.save(update_fields=["status", "in_gebruik_tot", "bijgewerkt"])


def _zet_live(proef: RecipeVersion, actor: Any, request: Any) -> list[Recipe]:
    """Hoofdrecept en kindproeven samen live (aanroeper geeft transactie en lock).

    Geeft de subrecepten die voor alle recepten wijzigden (keuze "alle").
    """
    recipe = proef.recipe
    kinderen = actieve_kindproeven(proef)
    gedeeld = [k.recipe for k in kinderen if k.subrecept_keuze != EIGEN]
    vorige_kind = {
        k.pk: leg_live_vast(k.recipe, actor=actor, request=request)
        for k in kinderen
        if k.subrecept_keuze != EIGEN
    }
    huidig = leg_live_vast(recipe, actor=actor, request=request)
    voor = _snapshot_regels(proef.snapshot, _live_regels(recipe))
    kopieen = herstel_met_kinderen(proef, actor=actor, request=request)
    # g of kg van de proef naar het recept (eindproef 9 dec, de productowner "1a"), op de rijen na herstel.
    na = _snapshot_regels(proef.snapshot, _live_regels(recipe))
    neem_eenheden_over(
        proef,
        {str(v.regel_id): str(n.regel_id) for v, n in zip(voor, na, strict=True)},
        actor=actor,
        request=request,
    )
    nu = timezone.now()
    vandaag = timezone.localdate()
    _sluit_af(huidig, nu)
    for kind in kinderen:
        if kind.pk in vorige_kind:
            _sluit_af(vorige_kind[kind.pk], nu)
        else:
            # "eigen": de kindproef wordt v1 van de nieuwe kopie.
            kind.recipe = kopieen[kind.pk]
            kind.nummer = 1
        kind.status = RecipeVersionStatus.IN_GEBRUIK
        kind.in_gebruik_van = nu
        kind.ingangsdatum = vandaag
        kind.snapshot = bouw_snapshot(kind.recipe)
        kind.save()
    proef.status = RecipeVersionStatus.IN_GEBRUIK
    proef.in_gebruik_van = nu
    # Een geplande versie die (te laat) wordt ingehaald, houdt zijn ingangsdatum: de bereiding
    # rekende vanaf die dag al met deze versie.
    if proef.ingangsdatum is None or proef.ingangsdatum > vandaag:
        proef.ingangsdatum = vandaag
    proef.snapshot = bouw_snapshot(recipe)
    proef.save(update_fields=["status", "in_gebruik_van", "ingangsdatum", "snapshot", "bijgewerkt"])
    return gedeeld


def neem_in_gebruik(
    proef: RecipeVersion,
    ingangsdatum: date | None = None,
    *,
    geladen_bijgewerkt: datetime | None = None,
    door_planning: date | None = None,
    actor: Any = None,
    request: Any = None,
) -> RecipeVersion:
    """Neem *proef* in gebruik: vandaag (of zonder datum) direct, een latere dag = gepland.

    ``geladen_bijgewerkt``: de ``bijgewerkt`` van de proef waarvan het scherm de gevolgen toonde.
    Is de proef sindsdien opgeslagen, dan weigert dit (ProefVerouderd): wat live gaat is dan niet
    meer wat de bakker zag (bijvoorbeeld een allergeen erbij).

    ``door_planning`` (de nachtelijke activering, de dag waarvoor hij draait): onder de lock moet
    de versie nog gepland staan voor die dag of eerder (anders NietMeerGepland), en er mag sinds het plannen geen andere stand
    live gekomen zijn (anders GeplandBotstMetLive).

    Er is per recept hooguit één geplande versie: een nieuwe planning zet de vorige terug op
    proef. Lukt het herstel niet, dan draait alles terug en blijft het recept zoals het was.
    """
    vandaag = timezone.localdate()
    if ingangsdatum is not None and ingangsdatum < vandaag:
        raise ValidationError(_("Kies vandaag of een dag in de toekomst."))
    direct = ingangsdatum is None or ingangsdatum == vandaag
    origineel = proef
    with transaction.atomic():
        proef = _herlaad_proef(
            proef,
            (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND),
            _("Alleen een proef kan in gebruik worden genomen."),
        )
        if geladen_bijgewerkt is not None and geladen_bijgewerkt < proef.bijgewerkt:
            raise ProefVerouderd(_("Deze proef is intussen gewijzigd - herlaad de pagina"))
        if door_planning is not None:
            if proef.status != RecipeVersionStatus.GEPLAND or not (
                proef.ingangsdatum and proef.ingangsdatum <= door_planning
            ):
                raise NietMeerGepland("niet meer gepland voor vandaag")
            if gepland_botst_met_live(proef):
                raise GeplandBotstMetLive("na het plannen is een andere stand live gekomen")
        if proef.hoort_bij_id:
            raise ValidationError(_("Een gewijzigd subrecept gaat mee met zijn hoofdrecept."))
        recipe = proef.recipe
        if not direct:
            botsend = andere_planning(proef)
            if botsend is not None:
                raise ValidationError(
                    _(
                        "%(recept)s heeft al een geplande versie (v%(nummer)s). Gooi die weg of "
                        "neem hem eerst in gebruik."
                    )
                    % {"recept": botsend.recipe.name, "nummer": botsend.nummer}
                )
        # Een eerdere planning van ditzelfde hoofdrecept gaat terug naar proef (met zijn
        # kindproeven); weggegooide kindproeven blijven weggegooid.
        terug = recipe.versions.filter(
            status=RecipeVersionStatus.GEPLAND, hoort_bij__isnull=True
        ).exclude(pk=proef.pk)
        RecipeVersion.objects.filter(
            tenant_id=recipe.tenant_id, hoort_bij__in=terug, status=RecipeVersionStatus.GEPLAND
        ).update(status=RecipeVersionStatus.PROEF, ingangsdatum=None, gepland_tegen=None)
        terug.update(status=RecipeVersionStatus.PROEF, ingangsdatum=None, gepland_tegen=None)
        gedeeld: list[Recipe] = []
        if direct:
            gedeeld = _zet_live(proef, actor, request)
            # De andere open proeven vergelijken voortaan met deze versie (productowner "3a"), ook die van
            # een gedeeld subrecept dat mee live ging (L1).
            for r in [recipe, *gedeeld]:
                ververs_open_proeven(r)
        else:
            proef.status = RecipeVersionStatus.GEPLAND
            proef.ingangsdatum = ingangsdatum
            proef.gepland_tegen = leg_live_vast(recipe, actor=actor, request=request)
            proef.save(update_fields=["status", "ingangsdatum", "gepland_tegen", "bijgewerkt"])
            for kind in actieve_kindproeven(proef):
                kind.status = RecipeVersionStatus.GEPLAND
                kind.ingangsdatum = ingangsdatum
                kind.gepland_tegen = leg_live_vast(kind.recipe, actor=actor, request=request)
                kind.save(update_fields=["status", "ingangsdatum", "gepland_tegen", "bijgewerkt"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="recipe_version_activated" if direct else "recipe_version_planned",
            target_type="recipe",
            target_id=recipe.pk,
            target_label=f"{recipe.name}: v{proef.nummer} {proef.naam}"[:200],
            changes={"ingangsdatum": (ingangsdatum or vandaag).isoformat()},
            request=request,
        )
    if direct:
        _meld_verouderde_producten(recipe, gedeeld)
    origineel.refresh_from_db()
    return origineel


def _meld_verouderde_producten(recipe: Recipe, gedeeld: list[Recipe]) -> None:
    """Na in gebruik nemen: een melding voor producten waarvan etiket en webshop achterlopen.

    Ook de producten van recepten die dit recept gebruiken, op elk niveau: hun allergenen en
    declaratie volgen deze versie (bakkersproef 9 dec 2026: de variant kreeg notenmix via de basis).
    En vanaf elk subrecept dat voor alle recepten wijzigde (*gedeeld*): ook zijn andere gebruikers
    krijgen een nieuw allergeen meteen op etiket en webshop (koude blik 7f7b4953d, H2: Amandelspijs
    met hazelnoot via Speculaas, Kerststol bleef zonder).
    """
    from recipes.services.sync_detection import meld_verouderde_producten

    sinds = timezone.now()
    for r in [recipe, *gedeeld]:
        meld_verouderde_producten(r, recipe.tenant, sinds=sinds)


def _meld_botsing(versie: RecipeVersion) -> None:
    """Eén ongelezen melding per recept: de geplande versie wacht op een keuze van de bakker."""
    from alerts.models import Alert
    from alerts.services import AlertService

    recipe = versie.recipe
    if Alert.objects.filter(
        tenant=recipe.tenant,
        alert_type="recipe_version_conflict",
        related_object_type="recipe",
        related_object_id=recipe.pk,
        is_read=False,
    ).exists():
        return
    AlertService.create(
        tenant=recipe.tenant,
        alert_type="recipe_version_conflict",
        title=f"Geplande versie van '{recipe.name}' niet in gebruik genomen",
        message=(
            f"v{versie.nummer} stond gepland, maar het recept is na het plannen gewijzigd. "
            "Bekijk de versie en plan hem opnieuw, of gooi hem weg."
        ),
        link=f"/recipes/{recipe.pk}/",
        related_object_type="recipe",
        related_object_id=recipe.pk,
    )


def activeer_geplande(*, vandaag: date | None = None) -> dict[str, Any]:
    """Neem elke geplande versie in gebruik waarvan de ingangsdatum is bereikt (cron, B6).

    Alleen bakkerijen met de schakelaar aan. Per versie een eigen transactie (via
    ``neem_in_gebruik``): één recept dat niet lukt, houdt de rest niet tegen en blijft gepland,
    zodat de volgende ronde het opnieuw probeert. Is het recept na het plannen gewijzigd, dan
    blijft de versie gepland en krijgt de bakker een melding (nooit stil terugdraaien).
    Idempotent.

    Returns: ``{"in_gebruik": n, "botsing": [versie_id], "mislukt": [(versie_id, fout)]}``.
    """
    import logging

    vandaag = vandaag or timezone.localdate()
    # tenant-unscoped: cron over alle bakkerijen; elke versie draagt zijn eigen tenant
    geplande = (
        RecipeVersion.objects.filter(
            status=RecipeVersionStatus.GEPLAND,
            ingangsdatum__lte=vandaag,
            tenant__receptversies_aan=True,
            hoort_bij__isnull=True,  # kindproeven gaan mee met hun hoofdrecept
        )
        .select_related("recipe", "tenant")
        .order_by("ingangsdatum", "pk")
    )
    aantal, botsing, mislukt = 0, [], []
    for versie in geplande:
        try:
            neem_in_gebruik(versie, door_planning=vandaag)
            aantal += 1
        except NietMeerGepland:
            continue
        except GeplandBotstMetLive:
            botsing.append(versie.pk)
            _meld_botsing(versie)
        except Exception as exc:  # noqa: BLE001 - één recept mag de ronde niet stoppen
            logging.getLogger(__name__).exception("geplande receptversie %s mislukt", versie.pk)
            mislukt.append((versie.pk, str(exc)[:200]))
    return {"in_gebruik": aantal, "botsing": botsing, "mislukt": mislukt}
