"""List-endpoints voor de publieke shop-catalogus.

Producten, categorieën, pickup-locaties. Allemaal AllowAny — bezoeker hoeft
niet ingelogd te zijn — met de projectstandaard-rem (``@ratelimit`` 30/min/IP,
``block=True``) zoals de andere publieke webshop-read-endpoints. Voor backoffice
product-mgmt zie ``product_mgmt.py``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.utils import get_customer_account
from api.serializers import (
    PickupLocationSerializer,
    ProductCategorySerializer,
    ProductSerializer,
)
from api.serializers.webshop_catalog import familie_uitverkocht
from api.views.webshop_dates import _resolve_cart_query, eigen_holder
from orders.models import PickupLocation
from orders.services.available_dates import locaties_voor_boeking
from pricing.services import get_effective_bezorgdag_kiezen, get_effective_cutoff
from products.models import PriceCategory, Product, ProductCategory, ProductCategoryOrder
from products.services.keuzes import keuzes_voor
from products.services.stock_layer import bulk_stock_availability
from products.services.translated_content import product_texts
from shop.services.winkeloverzicht import winkelpagina_ids

# Recept per mail met een pdf: zichtbaar zonder prijsrij (gratis).
_DIGITAAL_MET_PDF = Q(is_digitaal=True) & ~Q(download_bestand="")


def _postdeur(request: Request) -> bool:
    """Toont dit verzoek de postwinkel (zonder vers brood)?

    De winkel volgt de deur uit de sessie. De productkiezer op de accountpagina's
    (bestelling of vaste bestelling wijzigen) stuurt ``?deur=ophalen`` of
    ``?deur=post`` mee: daar telt hoe die bestelling geleverd wordt, niet de deur
    die de klant eerder in de winkel koos. Een onbekende waarde valt terug op de sessie.
    """
    from shop.services import deur as deur_svc

    gevraagd = request.query_params.get("deur")
    if gevraagd in deur_svc.DEUREN:
        return bool(gevraagd == deur_svc.POST)
    return bool(request.session.get(deur_svc.SESSIE_SLEUTEL) == deur_svc.POST)


@method_decorator(ratelimit(key="ip", rate="30/m", method="GET", block=True), name="dispatch")
class ProductListView(ListAPIView):  # type: ignore[misc]
    serializer_class = ProductSerializer
    permission_classes = [AllowAny]

    def _resolve_request_context(self) -> None:
        """Resolve account + price_category eenmalig en cache ze op de view.

        Voedt zowel de prijs-info (slug/incl_vat) als de cutoff-cascade, zodat
        beide dezelfde account/categorie delen zonder dubbele query.
        """
        if hasattr(self, "_price_info"):
            return
        account = get_customer_account(self.request)
        cat: PriceCategory | None
        if account:
            cat = account.customer.price_category
        else:
            cat = PriceCategory.objects.filter(tenant=self.request.tenant, is_default=True).first()
        self._account = account
        self._price_category = cat
        if cat:
            self._price_info = (cat.slug, cat.display_incl_vat)
        else:
            self._price_info = ("retail", True)

    def _get_price_info(self) -> tuple[str, bool]:
        """Return (category_slug, display_incl_vat) for the current request."""
        self._resolve_request_context()
        return self._price_info

    def _visible(self, qs: Any) -> Any:
        """Klant-zichtbaarheid; het ophaalpunt vervangt dit door ``visible_for_ophaalpunt``."""
        return qs.visible_for_customer(self._parse_date())

    def get_queryset(self) -> QuerySet[Product]:
        slug, _ = self._get_price_info()
        tenant = self.request.tenant
        # Een recept per mail is gratis en heeft dus vaak geen prijsrij; met pdf telt het mee.
        base = Product.objects.for_tenant(tenant).filter(
            Q(prices__category__slug=slug, prices__is_available=True) | _DIGITAAL_MET_PDF,
            is_active=True,
            is_shipping_fee=False,
            parent__isnull=True,
        )
        if _postdeur(self.request):
            # Deur "thuis laten bezorgen": vers brood staat er niet (shop/services/deur.py).
            base = base.exclude(niet_per_post=True)
        return (  # type: ignore[no-any-return]
            # Schakelaar 1: verberg buiten de beschikbare periode (gedeelde regel).
            self._visible(base)
            .select_related("vat_category", "tenant")
            .prefetch_related(
                "categories",
                "variants__prices__category",
                "variants__vat_category",
            )
            .distinct()
            .order_by("webshop_order", "name")
        )

    def _get_availability_map(self) -> dict[int, Any]:
        """Bulk-availability voor de huidige ?date, eenmalig berekend per request.

        Gedeeld door get_serializer_context (badges) en list() (verberg-uitverkocht
        post-filter) zodat get_bulk_availability niet dubbel draait. Zonder ?date
        bij een webshop die geen dag vraagt (post): de voorraadstatus zonder datum
        (docs/features/verzenden-per-post.md).
        """
        if not hasattr(self, "_availability_map_cache"):
            parsed_date = self._parse_date()
            self._varianten_per_product: dict[int, list[int]] = {}
            if parsed_date is None and not self._post_zonder_dag():
                self._availability_map_cache: dict[int, Any] = {}
            elif parsed_date is None:
                producten = Product.objects.for_tenant(self.request.tenant).filter(
                    pk__in=self._product_ids_met_varianten()
                )
                self._availability_map_cache = bulk_stock_availability(
                    list(producten), self.request.tenant
                )
            else:
                from products.services.availability import get_bulk_availability

                product_ids = self._product_ids_met_varianten()
                # De holder erbij: deeg dat deze klant zelf vasthoudt telt niet
                # tegen zijn eigen teller, anders ziet hij zijn eigen mandje als
                # blokkade (beslissing 11). Holds staan onder ``holder_id``,
                # niet onder de Django-sessiesleutel.
                # B2B (wholesale/horeca) ziet de bestelruimte zonder het vak
                # als plafond, dezelfde regel als de checkout hanteert.
                self._resolve_request_context()
                account = self._account
                klant = account.customer if account is not None else None
                from products.services.dough_layer import vak_als_plafond_for

                self._availability_map_cache = get_bulk_availability(
                    product_ids,
                    parsed_date,
                    self.request.tenant,
                    eigen_holder(self.request),
                    vak_als_plafond=vak_als_plafond_for(klant),
                )
        return self._availability_map_cache

    def _post_zonder_dag(self) -> bool:
        """Vraagt deze webshop de klant geen dag (post)? Geen extra query (context gecachet)."""
        self._resolve_request_context()
        return not get_effective_bezorgdag_kiezen(
            self.request.tenant, self._price_category, self._account
        )

    def _product_ids_met_varianten(self) -> list[int]:
        """Product-id's plus actieve varianten, in één query (join).

        Elke variant heeft een eigen voorraad (sinds 28 sep 2026), dus ook zij
        gaan de bulk-aanroep in. Vult ``_varianten_per_product`` voor list().
        """
        rijen = self.get_queryset().values_list(
            "pk", "variants__pk", "variants__is_active", "variants__is_archived"
        )
        for pk, variant_pk, actief, gearchiveerd in rijen:
            varianten = self._varianten_per_product.setdefault(pk, [])
            if variant_pk is not None and actief and not gearchiveerd:
                varianten.append(variant_pk)
        return [pid for pk, vs in self._varianten_per_product.items() for pid in (pk, *vs)]

    def _parse_date(self) -> date | None:
        """Parse optional ?date= query parameter, return None on invalid."""
        date_str = self.request.query_params.get("date")
        if not date_str:
            return None
        try:
            return date.fromisoformat(date_str)
        except ValueError:
            return None

    def _prijs_account(self) -> Any:
        """Account voor de prijzen; met ``?bestelling=<id>`` zoals het wijzigpad rekent.

        Een bestelling die zonder accountkorting is geplaatst (als gast betaald)
        krijgt bij wijzigen geen korting op nieuwe producten; de productkiezer
        van het wijzigscherm toont dan ook de gewone prijs. Alleen een bestelling
        van de eigen klant telt; elke andere waarde laat de prijs ongemoeid.
        """
        account = self._account
        order_id = self.request.query_params.get("bestelling", "")
        if account is None or not (order_id.isascii() and order_id.isdigit()):
            return account
        from orders.models import Order
        from orders.services.customer_line_pricing import account_voor_bestelling

        order = (
            Order.objects.for_tenant(self.request.tenant)
            .filter(pk=int(order_id), customer_id=account.customer_id)
            .select_related("customer__price_category")
            .first()
        )
        return account if order is None else account_voor_bestelling(order, account)

    def get_serializer_context(self) -> dict[str, Any]:
        ctx: dict[str, Any] = super().get_serializer_context()
        self._resolve_request_context()
        slug, includes_vat = self._price_info
        ctx["price_category_slug"] = slug
        ctx["display_incl_vat"] = includes_vat
        # Account voor de persoonlijke klantkorting (al geladen in
        # _resolve_request_context; geen extra query). None = geen korting.
        ctx["account"] = self._prijs_account()
        # Cutoff één keer per request resolven (geen query-per-product); de
        # serializer leest hieruit + product.min_order_cutoff_days voor de floor.
        ctx["cutoff"] = get_effective_cutoff(
            self.request.tenant, self._price_category, self._account
        )
        ctx["now"] = timezone.localtime()
        # Resolved categorie meegeven zodat per-variant get_price niet per object
        # de categorie hoeft op te zoeken (N+1). Fallback in de serializer als None.
        ctx["price_category"] = self._price_category
        # Per-categorie volgorde eenmalig materialiseren (tenant-scoped, 1 query):
        # {product_id: {str(category_id): order}}. De serializer leest hieruit per
        # product, zodat er geen lazy product.category_orders.all() N+1 ontstaat.
        orders_map: dict[int, dict[str, int]] = {}
        for product_id, category_id, order in ProductCategoryOrder.objects.for_tenant(
            self.request.tenant
        ).values_list("product_id", "category_id", "order"):
            orders_map.setdefault(product_id, {})[str(category_id)] = order
        ctx["category_orders_map"] = orders_map
        ctx["date"] = self._parse_date()
        ctx["availability_map"] = self._get_availability_map()
        ctx["texts"] = getattr(self, "_texts", None)
        # Keuzes per product uit de centrale bron (ADR-0025), eenmalig in list().
        ctx["keuzes"] = getattr(self, "_keuzes", None)
        ctx["winkelpagina_ids"] = winkelpagina_ids(self.request.tenant)
        return ctx

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Lijst met schakelaar 2 (verberg uitverkocht) als post-filter.

        Schakelaar 1 (verberg buiten periode) zit al in get_queryset. Hier
        verwijderen we producten met ``hide_when_sold_out`` die op de gekozen
        ?date effectief uitverkocht zijn. Zonder ?date kan dat niet bepaald
        worden, dus tonen we ze gewoon (geen verberging). Een boeking verdwijnt
        nooit: een volle dag toont de afrekenkalender, niet het assortiment.
        """
        queryset = self.filter_queryset(self.get_queryset())
        avail_map = self._get_availability_map()
        if avail_map:
            # Een product met varianten is uitverkocht als alle varianten op zijn.
            sold_out_hidden = {
                pk
                for pk in queryset.filter(hide_when_sold_out=True)
                .exclude(is_boeking=True)
                .values_list("pk", flat=True)
                if ((info := avail_map.get(pk)) is not None and info.is_sold_out)
                or familie_uitverkocht(self._varianten_per_product.get(pk, []), avail_map)
            }
            if sold_out_hidden:
                queryset = queryset.exclude(pk__in=sold_out_hidden)
        products = list(queryset)
        self._keuzes = keuzes_voor(products, self._price_category)
        # Vertaalde teksten vooraf, hoogstens één query per modelsoort (COMMIT_42).
        self._texts = product_texts(
            tenant=request.tenant,
            language=getattr(request, "LANGUAGE_CODE", "nl"),
            products=products,
            categories=list({c.pk: c for p in products for c in p.categories.all()}.values()),
            options=[
                k.optie
                for lijsten in self._keuzes.values()
                for lijst in lijsten
                for k in lijst.keuzes
            ],
        )
        serializer = self.get_serializer(products, many=True)
        return Response(serializer.data)


@method_decorator(ratelimit(key="ip", rate="30/m", method="GET", block=True), name="dispatch")
class CategoryListView(ListAPIView):  # type: ignore[misc]
    """List categories that have at least one product visible to the visitor."""

    serializer_class = ProductCategorySerializer
    permission_classes = [AllowAny]

    def _resolve_price_category_slug(self) -> str:
        """Prijscategorie-slug van de bezoeker, zoals ``ProductListView`` die bepaalt.

        Ingelogd account -> diens categorie; anders de tenant-default; anders
        ``"retail"`` als laatste vangnet. Bepaalt welke producten (en dus welke
        categorieen) de bezoeker daadwerkelijk te zien krijgt.
        """
        account = get_customer_account(self.request)
        if account:
            return str(account.customer.price_category.slug)
        default = PriceCategory.objects.filter(tenant=self.request.tenant, is_default=True).first()
        return default.slug if default else "retail"

    def get_queryset(self) -> Any:
        tenant = self.request.tenant
        slug = self._resolve_price_category_slug()
        # Toon een categorie alleen als die minstens 1 product heeft dat de bezoeker
        # ook echt in het rooster ziet: actief, top-level, geen verzendkosten, met een
        # beschikbare prijs in de prijscategorie van de bezoeker. Zo verschijnt er geen
        # leeg tabblad (bv. een b2b-categorie zonder retail-prijzen voor een retail-bezoeker).
        # Alleen-kassa-producten tellen niet mee: exclusie via de pk-subquery (NIET via
        # ~Q(products__categories__...), dat lekt door de M2M-join-vermenigvuldiging).
        kassa_only_ids = Product.objects.for_tenant(tenant).kassa_only().values("pk")
        visible_products = (
            Q(
                products__is_active=True,
                products__is_shipping_fee=False,
                products__parent__isnull=True,
            )
            & (
                Q(products__prices__category__slug=slug, products__prices__is_available=True)
                | (Q(products__is_digitaal=True) & ~Q(products__download_bestand=""))
            )
            & ~Q(products__pk__in=kassa_only_ids)
        )
        if _postdeur(self.request):
            # Deur "thuis laten bezorgen": geen lege broodcategorie (shop/services/deur.py).
            visible_products &= Q(products__niet_per_post=False)
        return (
            ProductCategory.objects.for_tenant(tenant)
            .filter(is_active=True, show_in_webshop=True)
            .annotate(
                visible_product_count=Count("products", filter=visible_products, distinct=True)
            )
            .filter(visible_product_count__gt=0)
            .order_by("display_order", "name")
        )

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Envelope ``{"categories": [...], "alles_order": N}``.

        ``alles_order`` is de positie van de Alles-tab op de gedeelde
        volgorde-schaal (default 0 = eerst). Komt uit de al in geheugen geladen
        ``request.tenant`` (geen extra query, geen ``annotate``); de frontend
        voegt de Alles-tab daarmee op zijn plek tussen de categorie-tabs in.
        """
        categories = list(self.get_queryset())
        texts = product_texts(
            tenant=request.tenant,
            language=getattr(request, "LANGUAGE_CODE", "nl"),
            categories=categories,
        )
        serializer = self.get_serializer(
            categories, many=True, context={**self.get_serializer_context(), "texts": texts}
        )
        return Response(
            {"categories": serializer.data, "alles_order": request.tenant.webshop_alles_order}
        )


@method_decorator(ratelimit(key="ip", rate="30/m", method="GET", block=True), name="dispatch")
class PickupLocationListView(ListAPIView):  # type: ignore[misc]
    serializer_class = PickupLocationSerializer
    permission_classes = [AllowAny]

    def get_queryset(self) -> Any:
        """Return bookable pickup locations (active, period not over) for the current tenant."""
        tenant = self.request.tenant
        return PickupLocation.objects.for_tenant(tenant).bookable_on(timezone.localdate())

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Locaties, in boekmodus (``products=`` met alleen boekingen) gefilterd.

        Zonder ``products`` of met een gewoon mandje exact de oude lijst.
        """
        from shop.services.translated_content import openingstijden

        cart_products, _ = _resolve_cart_query(request, request.tenant)
        locations = locaties_voor_boeking(list(self.get_queryset()), cart_products)
        texts = openingstijden(
            tenant=request.tenant, language=request.LANGUAGE_CODE, locations=locations
        )
        context = {**self.get_serializer_context(), "opening_hours": texts}
        return Response(self.get_serializer(locations, many=True, context=context).data)
