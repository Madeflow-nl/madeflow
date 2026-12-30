"""Beheer van keuzelijsten, keuzes en koppelingen (ADR-0025, docs/features/keuzelijsten.md).

De API (``api/views/keuzelijsten.py``) is alleen HTTP; de regels staan hier, fail-closed:
alles hoort bij de zaak van het verzoek, een gekoppelde lijst verwijder je niet, en
``min``/``max`` worden door het model gecontroleerd (``full_clean``). Elke wijziging komt in
het activiteitenlog.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant

    Actor = AbstractBaseUser | AnonymousUser | None

KOPPEL_VELDEN = ("min", "max", "herhaling_mag", "volgorde", "op_klantbon", "niet_aan_balie")
KEUZE_VELDEN = ("name", "price_adjustment", "getal", "kleur", "is_active", "display_order")


def _eigen(tenant: Tenant, *objecten: Any) -> None:
    for obj in objecten:
        if obj.tenant_id != tenant.pk:
            raise ValidationError(_("Dit hoort bij een andere bakkerij."))


def bewaar_lijst(
    *, tenant: Tenant, actor: Actor, naam: str, volgorde: int = 0, lijst: Keuzelijst | None = None
) -> Keuzelijst:
    """Maak een keuzelijst of hernoem hem; de naam is het label in kassa en rapport."""
    naam = naam.strip()
    if not naam:
        raise ValidationError(_("Geef de keuzelijst een naam."))
    nieuw = lijst is None
    if lijst is None:
        lijst = Keuzelijst(tenant=tenant)
    _eigen(tenant, lijst)
    oud = lijst.naam
    lijst.naam, lijst.volgorde = naam, volgorde
    lijst.full_clean()
    lijst.save()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuzelijst_aangemaakt" if nieuw else "keuzelijst_gewijzigd",
        target_type="keuzelijst",
        target_id=lijst.pk,
        target_label=lijst.naam,
        changes={} if nieuw else {"naam": {"old": oud, "new": naam}},
    )
    return lijst


def verwijder_lijst(*, tenant: Tenant, actor: Actor, lijst: Keuzelijst) -> None:
    """Verwijder een lijst met haar keuzes; een lijst die aan een product hangt niet."""
    _eigen(tenant, lijst)
    if lijst.koppelingen.exists():
        raise ValidationError(_("Deze lijst hangt nog aan een product. Haal hem daar eerst weg."))
    label, pk = lijst.naam, lijst.pk
    lijst.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuzelijst_verwijderd",
        target_type="keuzelijst",
        target_id=pk,
        target_label=label,
    )


def bewaar_keuze(
    *,
    tenant: Tenant,
    actor: Actor,
    lijst: Keuzelijst,
    velden: dict[str, Any],
    keuze: ProductOption | None = None,
) -> ProductOption:
    """Maak of wijzig een keuze in een lijst (naam, meerprijs excl. btw, getal, aan/uit)."""
    _eigen(tenant, lijst)
    if keuze is not None and keuze.lijst_id != lijst.pk:
        raise ValidationError(_("Deze keuze hoort bij een andere lijst."))
    nieuw = keuze is None
    if keuze is None:
        keuze = ProductOption(lijst=lijst)
    for veld in KEUZE_VELDEN:
        if veld in velden:
            setattr(keuze, veld, velden[veld])
    if keuze.price_adjustment is None:
        keuze.price_adjustment = Decimal("0")
    keuze.full_clean(exclude=["product"])
    keuze.save()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuze_aangemaakt" if nieuw else "keuze_gewijzigd",
        target_type="keuzelijst",
        target_id=lijst.pk,
        target_label=f"{lijst.naam}: {keuze.name}",
        changes={k: str(v) for k, v in velden.items() if k in KEUZE_VELDEN},
    )
    return keuze


def verwijder_keuze(*, tenant: Tenant, actor: Actor, keuze: ProductOption) -> None:
    """Verwijder een keuze; oude bestellingen houden haar naam en prijs (ADR-0025 Regel 4)."""
    lijst = keuze.lijst
    _eigen(tenant, lijst)
    label = f"{lijst.naam}: {keuze.name}"
    keuze.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuze_verwijderd",
        target_type="keuzelijst",
        target_id=lijst.pk,
        target_label=label,
    )


@transaction.atomic
def bewaar_koppeling(
    *,
    tenant: Tenant,
    actor: Actor,
    product: Product,
    lijst: Keuzelijst,
    velden: dict[str, Any],
    koppeling: ProductKeuzelijst | None = None,
) -> ProductKeuzelijst:
    """Hang een lijst aan een product of wijzig hoeveel keuzes er moeten."""
    _eigen(tenant, product, lijst)
    if product.parent_id:
        raise ValidationError(_("Koppel lijsten aan het hoofdproduct; varianten volgen vanzelf."))
    nieuw = koppeling is None
    if koppeling is None:
        if ProductKeuzelijst.objects.filter(tenant=tenant, product=product, lijst=lijst).exists():
            raise ValidationError(_("Deze lijst hangt al aan dit product."))
        koppeling = ProductKeuzelijst(tenant=tenant, product=product, lijst=lijst)
    elif koppeling.product_id != product.pk:
        raise ValidationError(_("Deze koppeling hoort bij een ander product."))
    for veld in KOPPEL_VELDEN:
        if veld in velden:
            setattr(koppeling, veld, velden[veld])
    koppeling.full_clean()
    koppeling.save()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuzelijst_gekoppeld" if nieuw else "koppeling_gewijzigd",
        target_type="product",
        target_id=product.pk,
        target_label=f"{product.name}: {lijst.naam}",
        changes={k: str(getattr(koppeling, k)) for k in KOPPEL_VELDEN},
    )
    return koppeling


def ontkoppel(*, tenant: Tenant, actor: Actor, koppeling: ProductKeuzelijst) -> None:
    """Haal een lijst van een product; de lijst zelf blijft bestaan."""
    _eigen(tenant, koppeling)
    label = f"{koppeling.product.name}: {koppeling.lijst.naam}"
    product_pk = koppeling.product_id
    koppeling.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="keuzelijst_ontkoppeld",
        target_type="product",
        target_id=product_pk,
        target_label=label,
    )
