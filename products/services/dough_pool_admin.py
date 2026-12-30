"""Het schrijfpad voor pot-beheer: een plek waar potten ontstaan en wijzigen.

Alles wat een deegpot verandert loopt hierlangs: aanmaken, kilo's en weekschema
bijstellen, uitzetten, en het lidmaatschap van producten. Twee redenen om dat
niet in de views te laten gebeuren.

**Een logregel bij elke wijziging.** De kilo's zijn de knop die de verkoop
open- en dichtzet. Gaat er een dag mis, dan moet te achterhalen zijn wie hem
wanneer heeft omgezet en wat de vorige stand was; hetzelfde als bij de
bestaande dag-instellingen (``capacity_override``).

**Een vangnet achter de buitendeur** (ADR-0002). De serializer weigert een
ongeldig weekschema met een nette melding, maar een management-commando of een
shell-sessie loopt daar niet langs. Daarom valideert deze laag nog een keer,
fail-closed: liever een uitzondering dan een pot die stilletjes de verkeerde
kilo's belooft.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from products.models import DoughPool, DoughPoolMember
from products.models.dough_pool import validate_bake_schedule

if TYPE_CHECKING:
    import datetime

    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from products.models import Product


def log_pool_change(
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    action: str,
    pool: DoughPool,
    changes: dict[str, Any],
    request: HttpRequest | None,
) -> None:
    """Een logregel op de pot; het doel is altijd de pot, ook bij een lid."""
    log_activity(
        tenant=tenant,
        actor=user,
        action=action,
        target_type="dough_pool",
        target_id=pool.pk,
        target_label=pool.name,
        changes=changes,
        request=request,
    )


class _Ongewijzigd:
    """Dit veld is niet meegestuurd en blijft dus zoals het is.

    Nodig omdat None hier een betekenis heeft ("geen recept") en dus niet kan
    dienen als "niet opgegeven". Zonder dit onderscheid wiste elke opslag van
    het weekschema stilletjes de recept-koppeling, want het scherm stuurt die
    niet mee.
    """


ONGEWIJZIGD = _Ongewijzigd()


def _check_recipe(tenant: Tenant, recipe_id: int | None) -> None:
    """Weiger een recept van een andere bakkerij op deze pot.

    Elk ander veld op de pot heeft zijn eigen grens; deze FK kwam als kaal getal
    binnen. Er lekt niets mee (het leden-voorstel scopet zelf op tenant), maar
    een verwijzing over de bakkerij-grens hoort er niet te kunnen staan.
    """
    if recipe_id is None:
        return
    from recipes.models import Recipe

    if not Recipe.objects.for_tenant(tenant).filter(pk=recipe_id).exists():
        raise ValidationError(gettext("Dit recept hoort bij een andere bakkerij."))


def save_pool(
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    *,
    name: str,
    bake_schedule: dict[str, Any],
    is_active: bool = True,
    recipe_id: int | None | _Ongewijzigd = ONGEWIJZIGD,
    pool: DoughPool | None = None,
    request: HttpRequest | None = None,
) -> DoughPool:
    """Maak een pot aan of werk hem bij, met een logregel als er iets verandert.

    Waarheids-contract: het weekschema wordt hier nog een keer gevalideerd, ook
    als de serializer dat al deed; een caller die de buitendeur overslaat komt
    er niet langs. Een wijziging die niets verandert schrijft geen logregel.
    """
    validate_bake_schedule(bake_schedule)
    nieuw_recept = None if isinstance(recipe_id, _Ongewijzigd) else recipe_id
    _check_recipe(tenant, nieuw_recept)

    if pool is None:
        nieuw = DoughPool.objects.create(
            tenant=tenant,
            name=name,
            bake_schedule=bake_schedule,
            is_active=is_active,
            recipe_id=nieuw_recept,
        )
        log_pool_change(
            tenant,
            user,
            "dough_pool_created",
            nieuw,
            {"naam": name, "weekschema": bake_schedule, "actief": is_active},
            request,
        )
        return nieuw

    if pool.tenant_id != tenant.pk:
        # Fail-closed: een pot van een andere bakkerij bewerken is nooit goed,
        # ook niet als de caller de rij ergens vandaan wist te halen.
        raise ValidationError(gettext("Deze deegpot hoort bij een andere bakkerij."))

    verschillen: dict[str, Any] = {}
    velden: list[tuple[str, Any]] = [
        ("name", name),
        ("bake_schedule", bake_schedule),
        ("is_active", is_active),
    ]
    # Alleen aanraken wat de caller noemt: een veld dat niet meekomt hoort niet
    # gewist te worden.
    if not isinstance(recipe_id, _Ongewijzigd):
        velden.append(("recipe_id", recipe_id))
    for veld, nieuwe_waarde in velden:
        oude_waarde = getattr(pool, veld)
        if oude_waarde != nieuwe_waarde:
            verschillen[veld] = {"old": oude_waarde, "new": nieuwe_waarde}
            setattr(pool, veld, nieuwe_waarde)

    if verschillen:
        pool.save(update_fields=[*verschillen, "updated_at"])
        log_pool_change(tenant, user, "dough_pool_updated", pool, verschillen, request)
    return pool


def delete_pool(
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    pool: DoughPool,
    request: HttpRequest | None = None,
) -> None:
    """Verwijder een pot; de leden verdwijnen mee (cascade)."""
    if pool.tenant_id != tenant.pk:
        raise ValidationError(gettext("Deze deegpot hoort bij een andere bakkerij."))
    leden = list(
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(pool=pool)
        .values_list("product__name", flat=True)
    )
    log_pool_change(
        tenant, user, "dough_pool_deleted", pool, {"naam": pool.name, "leden": leden}, request
    )
    pool.delete()


def _grammen_per_root(
    products: list[Product], manual_grams: dict[int, Decimal] | None
) -> dict[int, Decimal]:
    """Handmatige gewichten omgezet naar capacity-root-niveau.

    Het gewicht komt binnen op het INGESTUURDE product, maar het lidmaatschap
    hangt aan de root. Zonder die vertaling verdwijnt het stil zodra iemand een
    variant aanwijst. Wat er niet in staat blijft ongemoeid: een opslag die over
    een ander product ging hoort dit gewicht niet te nullen.
    """
    per_root: dict[int, Decimal] = {}
    for product in products:
        waarde = (manual_grams or {}).get(product.pk)
        if waarde is not None:
            per_root[product.capacity_root.pk] = waarde
    return per_root


def _weiger_dubbele_root(roots: list[Product]) -> None:
    """Twee regels die op dezelfde capacity-root landen zijn tegenstrijdig.

    Dat kan met twee varianten van hetzelfde product; na de-duplicatie zou
    willekeurig een van beide gewichten winnen.
    """
    if len({root.pk for root in roots}) != len(roots):
        raise ValidationError(
            gettext(
                "Twee regels wijzen naar hetzelfde product; "
                "een product hoort er een keer in te staan."
            )
        )


def _weiger_bezet_door_andere_pot(tenant: Tenant, pool: DoughPool, roots: list[Product]) -> None:
    """Een product hoort bij hoogstens een pot; anders telt zijn deeg dubbel."""
    bezet = (
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(product__in=roots)
        .exclude(pool=pool)
        .select_related("product", "pool")
        .first()
    )
    if bezet is not None:
        raise ValidationError(
            gettext(
                "%(product)s zit al in de deegpot '%(pot)s'; "
                "een product kan maar uit een pot komen."
            )
            % {"product": bezet.product.name, "pot": bezet.pool.name}
        )


def set_members(
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    pool: DoughPool,
    products: list[Product],
    *,
    manual_grams: dict[int, Decimal] | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Zet de leden van *pool* op precies *products*.

    Waarheids-contract: producten die er niet meer bij staan verliezen hun
    lidmaatschap, nieuwe komen erbij, en een product dat al in een ANDERE pot
    zit wordt geweigerd; een product hoort bij hoogstens een pot en dat is ook
    in de database vastgelegd. Verandert er niets, dan komt er geen logregel.

    Een handmatig deeggewicht dat niet in *manual_grams* staat blijft staan.
    Anders zou een opslag die over een ander product ging het gewicht van dit
    lid nullen, waarna het als onweegbaar uit de pot valt.
    """
    if pool.tenant_id != tenant.pk:
        raise ValidationError(gettext("Deze deegpot hoort bij een andere bakkerij."))

    roots = [product.capacity_root for product in products]
    grammen = _grammen_per_root(products, manual_grams)
    _weiger_dubbele_root(roots)
    _weiger_bezet_door_andere_pot(tenant, pool, roots)

    huidig = {
        lid.product_id: lid for lid in DoughPoolMember.objects.for_tenant(tenant).filter(pool=pool)
    }
    gewenst = {root.pk: root for root in roots}

    verwijderd = [huidig[pk].product_id for pk in huidig if pk not in gewenst]
    if verwijderd:
        DoughPoolMember.objects.for_tenant(tenant).filter(
            pool=pool, product_id__in=verwijderd
        ).delete()

    toegevoegd: list[int] = []
    for pk, root in gewenst.items():
        lid = huidig.get(pk)
        if lid is None:
            DoughPoolMember.objects.create(
                tenant=tenant, pool=pool, product=root, manual_dough_grams=grammen.get(pk)
            )
            toegevoegd.append(pk)
        elif pk in grammen and lid.manual_dough_grams != grammen[pk]:
            lid.manual_dough_grams = grammen[pk]
            lid.save(update_fields=["manual_dough_grams", "updated_at"])

    if toegevoegd or verwijderd:
        log_pool_change(
            tenant,
            user,
            "dough_pool_members_updated",
            pool,
            {"toegevoegd": toegevoegd, "verwijderd": verwijderd},
            request,
        )


def set_day_kilos(
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    pool: DoughPool,
    bake_date: datetime.date,
    kilos: Decimal | None,
    request: HttpRequest | None = None,
) -> None:
    """Zet of wis de uitzondering op de kilo's van een losse bakdag.

    Waarheids-contract: ``kilos`` None verwijdert de uitzondering (het
    weekschema geldt weer); een getal (ook 0: "vandaag bak ik dit deeg niet")
    schrijft de rij. Elke echte wijziging landt in het logboek met oud en nieuw.
    """
    from products.models import DoughPoolOverride

    if pool.tenant_id != tenant.pk:
        raise ValidationError(gettext("Deze deegpot hoort bij een andere bakkerij."))
    if kilos is not None and kilos < 0:
        raise ValidationError(gettext("Kilo's kunnen niet negatief zijn."))

    oud = (
        DoughPoolOverride.objects.for_tenant(tenant)
        .filter(pool=pool, date=bake_date)
        .values_list("kilos", flat=True)
        .first()
    )
    if kilos is None:
        DoughPoolOverride.objects.for_tenant(tenant).filter(pool=pool, date=bake_date).delete()
    else:
        DoughPoolOverride.objects.update_or_create(
            pool=pool, date=bake_date, tenant=tenant, defaults={"kilos": kilos}
        )

    if oud != kilos:
        log_pool_change(
            tenant,
            user,
            "dough_pool_kilos_updated",
            pool,
            {"datum": bake_date.isoformat(), "kilos": {"old": str(oud), "new": str(kilos)}},
            request,
        )
