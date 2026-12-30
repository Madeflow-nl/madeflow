"""Signalen voor de winkelpagina's (docs/features/winkelpaginas.md, "IndexNow")."""

from __future__ import annotations

from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver

from products.models import Product, ProductPrice
from shop.services.indexnow import meld

# Velden waarvan een wijziging de pagina niet verandert (voorraad, volgorde, statistiek).
_STIL = frozenset(
    {"houd_voorraad", "webshop_order", "display_order", "rating_score", "rating_count"}
)


@receiver(post_save, sender=Product)
def product_gewijzigd(sender: Any, instance: Product, raw: bool = False, **kwargs: Any) -> None:
    velden = kwargs.get("update_fields")
    if raw or (velden is not None and set(velden) <= _STIL | {"updated_at"}):
        return
    meld(instance)


@receiver(post_save, sender=ProductPrice)
def prijs_gewijzigd(sender: Any, instance: ProductPrice, raw: bool = False, **kwargs: Any) -> None:
    if not raw:
        meld(instance.product)


# Website-stekkerdoos (docs/features/website-stekkerdoos.md, "Cache"): een wijziging aan inhoud
# verhoogt de generatie van de tenant, zodat de volgende bezoeker meteen verse gegevens krijgt.
def _site_ververst(tenant_id: int | None) -> None:
    if tenant_id:
        from shop.services.site import verhoog_generatie

        verhoog_generatie(tenant_id)


def site_via_tenant(sender: Any, instance: Any, raw: bool = False, **kwargs: Any) -> None:
    if not raw:
        _site_ververst(getattr(instance, "tenant_id", None))


def site_via_product(sender: Any, instance: Any, raw: bool = False, **kwargs: Any) -> None:
    if not raw:
        _site_ververst(getattr(instance.product, "tenant_id", None))


def _registreer_site_signalen() -> None:
    # De ontvangers staan bewust op moduleniveau: connect() houdt standaard alleen een zwakke
    # verwijzing vast, dus een geneste functie zou na deze aanroep worden opgeruimd.
    from django.db.models.signals import post_delete

    from branding.models import BrandKit
    from orders.models import PickupLocation
    from pages.models import Page, PageSection, PageSectionItem
    from products.models.category import ProductCategory

    for model in (
        Product,
        ProductCategory,
        BrandKit,
        PickupLocation,
        Page,
        PageSection,
        PageSectionItem,
    ):
        post_save.connect(site_via_tenant, sender=model, dispatch_uid=f"site-{model.__name__}")
        post_delete.connect(
            site_via_tenant, sender=model, dispatch_uid=f"site-del-{model.__name__}"
        )
    post_save.connect(site_via_product, sender=ProductPrice, dispatch_uid="site-ProductPrice")


_registreer_site_signalen()
