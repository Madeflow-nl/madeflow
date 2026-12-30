"""Settings tab views for orders: bestelproces and locaties."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.models import Tenant

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext, ngettext, pgettext

from branding.models import BrandKit
from core.bedrag_invoer import bedragvelden_context, onthoud_bedragfouten
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from core.services.bestelproces import update_shipping_fee
from core.views_settings_base import SettingsTabView
from orders.models import PickupLocation
from pricing.utils import price_excl_to_incl
from products.models import PriceCategory, ProductCategory, ProductPrice
from products.services.verzendproduct import verzendproduct_voor
from products.utils import ensure_shipping_product
from shop.services.winkel_voorbeeld import winkel_dicht_kaart

from .forms import (
    BEZORGDAG_KEUZES,
    WEBSHOP_OPENING_KEUZES,
    WINKEL_WEERGAVE_KEUZES,
    BestelprocessForm,
    LocatieDeleteForm,
    LocatieForm,
    ShippingFeeForm,
)
from .forms_verzendsoorten import VerzendsoortenForm
from .views_settings_verzendmails import handle_verzendmails_post, verzendmails_context
from .views_settings_verzendsoorten import (
    BEDRAG_SESSIE,
    BEDRAGVELDEN,
    handle_verzendsoorten_post,
    verzendsoorten_bedragen,
)

_VERZEND_VELDEN = ("bezorgdag_kiezen", "verzenddagen", "webshop_dag_vooraf")


def _verzend_stand(tenant: Tenant) -> tuple[Any, ...]:
    """Huidige waarden van de verzend-velden, voor de log-delta."""
    return (tenant.bezorgdag_kiezen, list(tenant.verzenddagen), tenant.webshop_dag_vooraf)


def _verzenden_changes(old: tuple[Any, ...], new: tuple[Any, ...]) -> dict[str, Any]:
    """Log-delta voor de verzend-velden; leeg als niets wijzigde."""
    return {
        veld: {"old": oud, "new": nieuw}
        for veld, oud, nieuw in zip(_VERZEND_VELDEN, old, new, strict=True)
        if oud != nieuw
    }


def _apply_verzenden(tenant: Tenant, d: dict[str, Any]) -> None:
    """Zet de verzend-velden alleen als ze in de POST stonden (oude tab = ongewijzigd)."""
    if d["bezorgdag_kiezen"]:
        tenant.bezorgdag_kiezen = d["bezorgdag_kiezen"] == "kiezen"
    if d["verzenden_kaart"]:
        tenant.verzenddagen = sorted(d["verzenddagen"])
    if d["webshop_opening"]:
        tenant.webshop_dag_vooraf = d["webshop_opening"] == "dag_vooraf"


_WINKEL_VELDEN = (
    "winkel_weergave",
    "winkel_synoniemen",
    "tekst_even_op",
    "winkelpaginas_aan",
    "winkelpaginas_auteur",
)


def _winkel_stand(tenant: Tenant) -> dict[str, Any]:
    """Huidige winkelweergave-velden (docs/features/winkelweergave.md), voor de log-delta."""
    return {veld: getattr(tenant, veld) for veld in _WINKEL_VELDEN}


def _apply_winkel(tenant: Tenant, d: dict[str, Any]) -> None:
    """Zet de winkelweergave alleen als de kaart meepostte; lege even-op-tekst = default."""
    if not d["winkel_kaart"]:
        return
    if d["winkel_weergave"]:
        tenant.winkel_weergave = d["winkel_weergave"]
    tenant.winkel_synoniemen = d["winkel_synoniemen"]
    tenant.tekst_even_op = d["tekst_even_op"].strip() or "Uitverkocht"
    tenant.winkelpaginas_aan = bool(d["winkelpaginas_aan"])
    tenant.winkelpaginas_auteur = d["winkelpaginas_auteur"]


def _bestelproces_changes(
    extra_was: bool,
    herinnering_was: bool,
    verzenden_was: tuple[Any, ...],
    winkel_was: dict[str, Any],
    tenant: Tenant,
) -> dict[str, Any] | None:
    """Samengestelde log-delta van de bestelproces-tab; None als niets gelogd hoeft."""
    winkel_nu = _winkel_stand(tenant)
    changes = {
        **(_extra_vlag_changes(extra_was, tenant.extra_telt_in_limiet) or {}),
        **(
            {"baking_reminder_enabled": {"old": herinnering_was, "new": not herinnering_was}}
            if herinnering_was != tenant.baking_reminder_enabled
            else {}
        ),
        **_verzenden_changes(verzenden_was, _verzend_stand(tenant)),
        **{
            veld: {"old": oud, "new": winkel_nu[veld]}
            for veld, oud in winkel_was.items()
            if oud != winkel_nu[veld]
        },
    }
    return changes or None


def _save_shipping_fee(request: HttpRequest, tenant: Tenant) -> bool:
    """Bezorgen-tarief los opslaan (partial save); ``True`` als er een fout gemeld is."""
    shipping_fee_form = ShippingFeeForm(request.POST, tenant=tenant)
    if not shipping_fee_form.is_valid():
        for _field, errs in shipping_fee_form.errors.items():
            for err in errs:
                messages.error(request, str(err))
        onthoud_bedragfouten(request, BEDRAG_SESSIE, BEDRAGVELDEN, shipping_fee_form)
        return True
    amount = shipping_fee_form.cleaned_data["shipping_fee_amount"]
    if amount is not None:
        update_shipping_fee(tenant, amount)
    return False


def _extra_vlag_changes(old: bool, new: bool) -> dict[str, Any] | None:
    """Log-delta voor ``extra_telt_in_limiet``; None als de schakelaar gelijk bleef."""
    if old == new:
        return None
    return {"extra_telt_in_limiet": {"old": old, "new": new}}


class BestelprocessSettingsView(SettingsTabView):
    tab_slug = "bestelproces"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from core.models import Tenant

        tenant = request.tenant  # type: ignore[attr-defined]

        shipping_product = verzendproduct_voor(tenant, "bezorgen")
        if not shipping_product:
            shipping_product = ensure_shipping_product(tenant)

        shipping_fee_amount: Decimal | None = None
        retail_price = ProductPrice.objects.filter(
            product=shipping_product, category__slug="retail"
        ).first()
        if retail_price:
            # Opgeslagen excl (ADR-0006); de bakker ziet en tikt incl btw.
            vat_rate = (
                shipping_product.vat_category.rate
                if shipping_product.vat_category
                else Decimal("0")
            )
            shipping_fee_amount = price_excl_to_incl(retail_price.price, vat_rate)

        # Gebruikt door de verzendkaart (bezorgdag per klantgroep); de betaalwijzes per
        # klantgroep staan sinds COMMIT_16b op de tab Betalingen.
        price_categories = PriceCategory.objects.for_tenant(tenant).select_related(
            "source_category"
        )

        return {
            # Waarde met komma en, na een geweigerde invoer, de getypte tekst met de fout (NL-14b).
            "bedragvelden": bedragvelden_context(
                request,
                BEDRAG_SESSIE,
                {
                    "shipping_fee_amount": shipping_fee_amount,
                    "free_shipping_threshold": tenant.free_shipping_threshold,
                    "minimum_order_amount": tenant.minimum_order_amount,
                    **verzendsoorten_bedragen(tenant),
                },
            ),
            "has_shipping_product": True,
            "product_categories": ProductCategory.objects.for_tenant(tenant).filter(is_active=True),
            "price_categories": price_categories,
            "fulfilment_choices": [
                (value, gettext(label)) for value, label in Tenant.FULFILMENT_MODE_CHOICES
            ],
            "bezorgdag_keuze": "kiezen" if tenant.bezorgdag_kiezen else "versturen",
            "bezorgdag_keuzes": [(value, gettext(label)) for value, label in BEZORGDAG_KEUZES],
            "webshop_opening": "dag_vooraf" if tenant.webshop_dag_vooraf else "winkel",
            "webshop_opening_keuzes": [
                (value, gettext(label)) for value, label in WEBSHOP_OPENING_KEUZES
            ],
            "verzenddag_keuzes": [
                (1, pgettext("verzenddag", "ma")),
                (2, pgettext("verzenddag", "di")),
                (3, pgettext("verzenddag", "wo")),
                (4, pgettext("verzenddag", "do")),
                (5, pgettext("verzenddag", "vr")),
                (6, pgettext("verzenddag", "za")),
                (7, pgettext("verzenddag", "zo")),
            ],
            "winkel_weergave_keuzes": [
                (value, gettext(label)) for value, label in WINKEL_WEERGAVE_KEUZES
            ],
            **verzendmails_context(tenant, request),
            "selfservice_pickup_url": f"{tenant.get_shop_url()}/ophaalpunt/",
            # Waarschuwing aan de bakker: afrekenen werkt pas met een betaal-key
            # (los van de OAuth-settlements-token). Fail-closed aan de klant-kant.
            "selfservice_pickup_mollie_missing": not tenant.mollie_api_key,
            "winkel_dicht_kaart": winkel_dicht_kaart(tenant),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = BestelprocessForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            # Niets is opgeslagen: toon ook de fouten van de los gevalideerde bedragen.
            onthoud_bedragfouten(
                request,
                BEDRAG_SESSIE,
                BEDRAGVELDEN,
                form,
                ShippingFeeForm(request.POST, tenant=tenant),
                VerzendsoortenForm(request.POST, tenant=tenant),
            )
            return "handled"

        d = form.cleaned_data

        # Shipping fee wordt onafhankelijk gevalideerd zodat een ongeldige
        # waarde de overige bestelproces-velden niet blokkeert (partial save).
        has_errors = _save_shipping_fee(request, tenant)
        has_errors = handle_verzendsoorten_post(request, tenant) or has_errors
        has_errors = handle_verzendmails_post(request, tenant) or has_errors

        if d["fulfilment_mode"]:
            tenant.fulfilment_mode = d["fulfilment_mode"]
        tenant.free_shipping_threshold = d["free_shipping_threshold"]
        tenant.minimum_order_amount = d["minimum_order_amount"]
        tenant.cutoff_time = d["cutoff_time"]
        if d["order_cutoff_days"] is not None:
            tenant.order_cutoff_days = d["order_cutoff_days"]
        if d["production_lead_days"] is not None:
            tenant.production_lead_days = d["production_lead_days"]
        if d["recurring_order_advance_days"] is not None:
            tenant.recurring_order_advance_days = d["recurring_order_advance_days"]
        if d["order_expiry_days"] is not None:
            tenant.order_expiry_days = d["order_expiry_days"]
        if d["featured_product_count"] is not None:
            tenant.featured_product_count = d["featured_product_count"]
        extra_was = tenant.extra_telt_in_limiet
        herinnering_was = tenant.baking_reminder_enabled
        verzenden_was = _verzend_stand(tenant)
        _apply_verzenden(tenant, d)
        winkel_was = _winkel_stand(tenant)
        _apply_winkel(tenant, d)
        tenant.extra_telt_in_limiet = d["extra_telt_in_limiet"]
        tenant.reviews_enabled = d["reviews_enabled"]
        tenant.baking_reminder_enabled = d["baking_reminder_enabled"]
        tenant.selfservice_pickup_enabled = d["selfservice_pickup_enabled"]
        tenant.require_payment_before_processing = d["require_payment_before_processing"]

        # Upsell category lookup
        upsell_cat_id = d["b2b_upsell_category"]
        if upsell_cat_id:
            try:
                tenant.b2b_upsell_category = ProductCategory.objects.for_tenant(tenant).get(
                    pk=upsell_cat_id, is_active=True
                )
            except ProductCategory.DoesNotExist:
                tenant.b2b_upsell_category = None
        else:
            tenant.b2b_upsell_category = None

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"

        tenant.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: bestelproces",
            changes=_bestelproces_changes(
                extra_was, herinnering_was, verzenden_was, winkel_was, tenant
            ),
            request=request,
        )
        if has_errors:
            return "handled"
        return None


class LocatiesSettingsView(SettingsTabView):
    tab_slug = "locaties"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        locations = PickupLocation.objects.for_tenant(tenant).order_by("name")

        enabled_codes: set[str] = set()
        for cat in PriceCategory.objects.for_tenant(tenant):
            enabled_codes.update(cat.allowed_payment_methods)
        tenant_payment_methods = [
            (code, gettext(label))
            for code, label in PriceCategory.PAYMENT_METHOD_CHOICES_WEB
            if code in enabled_codes
        ]

        return {
            "locations": locations,
            "location_type_choices": PickupLocation.LOCATION_TYPE_CHOICES,
            "tenant_payment_methods": tenant_payment_methods,
            "google_places_api_key": getattr(settings, "GOOGLE_PLACES_API_KEY", ""),
            "today": timezone.localdate(),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        if action == "create":
            return self._create(request)
        elif action == "update":
            return self._update(request)
        elif action == "delete":
            return self._delete(request)
        return None

    def _derive_excluded_payments(self, request: HttpRequest, tenant: Tenant) -> list[str]:
        enabled_codes: set[str] = set()
        for cat in PriceCategory.objects.for_tenant(tenant):
            enabled_codes.update(cat.allowed_payment_methods)
        return [
            code
            for code in sorted(enabled_codes)
            if not request.POST.get(f"payment_available_{code}")
        ]

    def _create(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = LocatieForm(request.POST, request.FILES, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        d = form.cleaned_data
        location = PickupLocation(
            tenant=tenant,
            name=d["name"],
            type=d["type"],
            address=d["address"],
            phone=d["phone"],
            opening_schedule=d["opening_schedule"],
            available_from=d["available_from"],
            available_until=d["available_until"],
            extra_open_days=d["extra_open_days"],
            is_active=d["is_active"],
            is_eigen_verkooppunt=d["is_eigen_verkooppunt"],
            excluded_payment_methods=self._derive_excluded_payments(request, tenant),
        )
        try:
            location.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"
        location.save()
        if d["image"]:
            location.image = d["image"]
            location.save()
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="location_created",
            target_type="pickup_location",
            target_id=location.pk,
            target_label=location.name,
            request=request,
        )
        return None

    def _update(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = LocatieForm(request.POST, request.FILES, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        location_id = form.cleaned_data.get("location_id")
        if not location_id:
            return None
        try:
            location = PickupLocation.objects.for_tenant(tenant).get(pk=location_id)
        except PickupLocation.DoesNotExist:
            return None

        d = form.cleaned_data
        location.name = d["name"]
        location.type = d["type"]
        location.address = d["address"]
        location.phone = d["phone"]
        location.opening_schedule = d["opening_schedule"]
        location.available_from = d["available_from"]
        location.available_until = d["available_until"]
        location.extra_open_days = d["extra_open_days"]
        location.is_active = d["is_active"]
        location.is_eigen_verkooppunt = d["is_eigen_verkooppunt"]
        location.excluded_payment_methods = self._derive_excluded_payments(request, tenant)
        if d["image"]:
            location.image = d["image"]
        try:
            location.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"
        location.save()
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="location_updated",
            target_type="pickup_location",
            target_id=location.pk,
            target_label=location.name,
            request=request,
        )
        # Inline (fail-open) Google-sync: zet gewijzigde openingstijden direct door
        # naar het gekoppelde Google-profiel. No-op als de locatie niet gekoppeld is
        # of er geen actieve Google-config is; breekt nooit de save.
        from core.services.google_business_sync import sync_location_inline

        sync_location_inline(tenant, location)
        return None

    def _delete(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        delete_form = LocatieDeleteForm(request.POST, tenant=tenant)
        if not delete_form.is_valid():
            return None
        pk = delete_form.cleaned_data["location_id"]
        try:
            location = PickupLocation.objects.for_tenant(tenant).get(pk=pk)
        except PickupLocation.DoesNotExist:
            return None
        order_count = location.orders.count()
        if order_count:
            location.is_active = False
            location.save(update_fields=["is_active"])
            messages.warning(
                request,
                ngettext(
                    '"%(naam)s" heeft %(aantal)s gekoppelde order en is gedeactiveerd in plaats van verwijderd.',
                    '"%(naam)s" heeft %(aantal)s gekoppelde orders en is gedeactiveerd in plaats van verwijderd.',
                    order_count,
                )
                % {"naam": location.name, "aantal": order_count},
            )
        else:
            name = location.name
            location.delete()
            messages.success(request, gettext('"%(naam)s" is verwijderd.') % {"naam": name})
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="location_deleted",
            target_type="pickup_location",
            target_id=location.pk,
            target_label=location.name,
            request=request,
        )
        return "handled"


def _ophaalpunt_qr_data_uri(url: str) -> str:
    """SVG-QR als data:-URI met hoge error-correctie (H = ~30% herstel), zodat het
    logo in het midden de QR niet onleesbaar maakt. CSP-veilig via img-src data:."""
    import segno

    return str(segno.make(url, error="h").svg_data_uri(scale=8, border=2))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def ophaalpunt_qr_print(request: HttpRequest) -> HttpResponse:
    """Printbare QR-poster voor de bakker (huisstijl + logo in het midden van de QR).

    Backoffice-pagina (owner-only). Fail-closed: 404 als de self-service-vlag uit
    staat. De QR wijst naar de publieke shop-host ``/ophaalpunt/``; het logo komt
    uit de brandkit en wordt in de template over het midden van de QR gelegd.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if not getattr(tenant, "selfservice_pickup_enabled", False):
        raise Http404("Self-service ophaalpunt staat uit.")

    url = f"{tenant.get_shop_url()}/ophaalpunt/"
    brandkit = BrandKit.load(tenant)
    return render(
        request,
        "settings/ophaalpunt_qr_print.html",
        {
            "tenant": tenant,
            "ophaalpunt_url": url,
            "qr_data_uri": _ophaalpunt_qr_data_uri(url),
            "logo_url": brandkit.logo.url if brandkit.logo else "",
        },
    )
