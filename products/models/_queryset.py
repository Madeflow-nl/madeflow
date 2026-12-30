"""ProductQuerySet — custom queryset met active/archived/availability filters."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from django.db import models
from django.db.models import Q

from core.managers import TenantScopedQuerySetMixin

if TYPE_CHECKING:
    from .product import Product  # noqa: F401  (used in QuerySet["Product"] type-arg)


class ProductQuerySet(TenantScopedQuerySetMixin, models.QuerySet["Product"]):
    """Custom queryset for product filtering."""

    def active(self) -> ProductQuerySet:
        """Active and not archived products."""
        return self.filter(is_archived=False, is_active=True)

    def inactive(self) -> ProductQuerySet:
        """Inactive (but not archived) products."""
        return self.filter(is_archived=False, is_active=False)

    def archived(self) -> ProductQuerySet:
        """Archived products."""
        return self.filter(is_archived=True)

    def parents_only(self) -> ProductQuerySet:
        """Exclude child variants from list views."""
        return self.filter(parent__isnull=True)

    def available_on(self, check_date: datetime.date) -> ProductQuerySet:
        """Filter to products available on the given date.

        Uses date-range exclusions at DB level and a Python-side weekday
        check because JSONField __contains is not supported on SQLite.
        """
        weekday = check_date.isoweekday()
        qs = (
            self.filter(is_active=True, is_archived=False)
            .exclude(available_from__gt=check_date)
            .exclude(available_until__lt=check_date)
        )
        # Exclude products whose available_days is non-empty and does
        # not include the requested weekday.  Done in Python because
        # SQLite lacks __contains on JSONField.
        exclude_ids = [
            pid
            for pid, days in qs.values_list("id", "available_days")
            if days and weekday not in days
        ]
        if exclude_ids:
            qs = qs.exclude(id__in=exclude_ids)
        return qs

    def kassa_only(self) -> ProductQuerySet:
        """Producten die 'alleen aan de kassa' zijn: eigen ``hide_from_webshop``
        OF (een van) hun categorieen met ``hide_products_from_webshop``.

        Dit is dé definitie van de alleen-kassa-regel. Klant-facing leeslijsten
        sluiten deze set uit via ``not_kassa_only``; de kassa-picker negeert de
        vlag bewust. ``distinct`` omdat de categorie-join (M2M) dubbele rijen geeft.
        """
        return self.filter(
            Q(hide_from_webshop=True) | Q(categories__hide_products_from_webshop=True)
        ).distinct()

    def not_kassa_only(self) -> ProductQuerySet:
        """Sluit de ``kassa_only``-producten uit (voor alle klant-facing lijsten).

        Via een subquery op de pk's i.p.v. een directe M2M-exclude, zodat een
        product met meerdere categorieen (waarvan er één gevlagd is) niet alsnog
        lekt door de join-vermenigvuldiging.
        """
        return self.exclude(pk__in=self.kassa_only().values("pk"))

    def not_hidden_from_ophaalpunt(self) -> ProductQuerySet:
        """Sluit producten uit waarvan een categorie ``hide_products_from_ophaalpunt`` heeft.

        Een variant heeft geen eigen categorieen, dus die volgt de categorie van zijn
        hoofdproduct (de ophaalpunt-checkout bestelt per variant). Subquery op de pk's,
        net als ``not_kassa_only``, zodat de M2M-join niets laat lekken.
        """
        verborgen = self.filter(
            Q(categories__hide_products_from_ophaalpunt=True)
            | Q(parent__categories__hide_products_from_ophaalpunt=True)
        ).values("pk")
        return self.exclude(pk__in=verborgen)

    def visible_for_customer(self, date: datetime.date | None = None) -> ProductQuerySet:
        """Filter naar wat de klant mag zien.

        Twee gedeelde regels voor alle klant-facing lijsten (webshop-lijst,
        productpagina, sitemap) zodat niets lekt: (1) geen alleen-kassa-producten
        (``not_kassa_only``) en (2) de 'verberg buiten beschikbare periode'-
        schakelaar. De 'verberg uitverkocht'-schakelaar zit NIET hier: die heeft
        een berekende availability nodig en wordt als post-filter na
        ``get_bulk_availability`` toegepast, alleen waar een datum bekend is.

        - ``date`` gegeven: sluit producten met ``hide_outside_availability`` uit
          die niet ``available_on(date)`` zijn (hergebruikt die methode, dus
          sqlite-veilig voor de weekdag-check).
        - ``date`` is ``None`` (sitemap/crawler, geen datum): sluit producten met
          ``hide_outside_availability`` uit die een periode hebben ingesteld
          (van/tot of bepaalde dagen); zonder periode is er niets te verbergen.
        """
        return self.not_kassa_only()._hide_outside_period(date)

    def visible_on_menukaart(self, date: datetime.date | None = None) -> ProductQuerySet:
        """Filter naar wat op de menukaart van de zaak mag staan (``/kaart/``).

        Gelijk aan ``visible_for_customer``, met één verschil: alleen-kassa telt niet. De kaart
        laat zien wat je in de zaak kunt krijgen, ook wat niet online te bestellen is (een coupe
        aan tafel). De periode-schakelaar telt wel. Nooit gebruiken voor iets wat in een mandje
        kan: daarvoor blijft ``visible_for_customer`` de regel.
        """
        return self._hide_outside_period(date)

    def visible_for_ophaalpunt(self, date: datetime.date | None = None) -> ProductQuerySet:
        """Filter naar wat de klant aan het ophaalpunt mag zien en bestellen.

        Gelijk aan ``visible_for_customer``, met één verschil: de categorie-schakelaar
        Webshop (``hide_products_from_webshop``) telt hier niet; alleen de categorie-
        schakelaar Ophaalpunt (``not_hidden_from_ophaalpunt``). Zo kan een categorie op het
        ophaalpunt staan en niet in de webshop (besluit 1 okt 2026). Het product-vinkje
        "alleen aan de kassa" (``hide_from_webshop``) sluit wel uit, net als in de webshop.
        """
        return (
            self.exclude(hide_from_webshop=True)
            .not_hidden_from_ophaalpunt()
            ._hide_outside_period(date)
        )

    def _hide_outside_period(self, date: datetime.date | None) -> ProductQuerySet:
        """De schakelaar 'verberg buiten beschikbare periode' (zie ``visible_for_customer``)."""
        qs = self
        if date is None:
            has_window = (
                Q(available_from__isnull=False)
                | Q(available_until__isnull=False)
                | ~Q(available_days=[])
            )
            return qs.exclude(Q(hide_outside_availability=True) & has_window)

        flagged_ids = set(qs.filter(hide_outside_availability=True).values_list("id", flat=True))
        if not flagged_ids:
            return qs
        available_ids = set(
            qs.filter(id__in=flagged_ids).available_on(date).values_list("id", flat=True)
        )
        hidden_ids = flagged_ids - available_ids
        return qs.exclude(id__in=hidden_ids) if hidden_ids else qs
