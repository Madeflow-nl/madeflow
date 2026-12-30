"""Settings tab views for bedrijf group: bedrijf, facturatie, juridisch."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext
from django_countries import countries

from branding.models import BrandKit
from core.forms import BedrijfForm, FacturatieForm, JuridischForm, ReviewsVerversenForm
from core.forms_settings_producten import ProductenSettingsForm
from core.services.activity_log import log_activity
from core.services.google_reviews import clear_review_caches
from core.views_settings_base import SettingsTabView
from site_settings.models import BakerySettings


class BedrijfSettingsView(SettingsTabView):
    tab_slug = "bedrijf"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        # Het blok "Platform instellingen" (domein, alleen lezen) is voor MadeFlow zelf,
        # niet voor de bakker (PLAN_BACKOFFICE_OPRUIMEN COMMIT_4).
        tenant = request.tenant  # type: ignore[attr-defined]
        country = BakerySettings.load(tenant).country
        country_choices = list(countries)
        if country and country not in countries.countries:
            country_choices.append((country, country))
        return {
            "toon_platformblok": bool(getattr(request.user, "is_superuser", False)),
            "country": country,
            "country_choices": country_choices,
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]

        if request.POST.get("action") == "ververs_reviews":
            return self._ververs_reviews(request, tenant)

        form = BedrijfForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        d = form.cleaned_data
        old_place_id = tenant.google_place_id

        tenant.name = d["name"]
        tenant.company_name = d["company_name"]
        tenant.company_address = d["company_address"]
        tenant.google_place_id = d["google_place_id"]
        tenant.kvk_number = d["kvk_number"]
        tenant.btw_number = d["btw_number"]
        tenant.iban = d["iban"]
        tenant.notification_email = d["notification_email"]
        tenant.order_prefix = d["order_prefix"]

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"

        with transaction.atomic():
            tenant.save()
            if "country" in form.data:
                gegevens = BakerySettings.load(tenant)
                gegevens.country = d["country"].upper()
                gegevens.save(update_fields=["country", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: bedrijf",
            request=request,
        )

        # Review-caches legen als het place_id wijzigt: zowel het oude (anders
        # blijft die sleutel tot zijn timeout hangen) als het nieuwe, zodat de
        # eerstvolgende paginaweergave verse reviews haalt.
        if tenant.google_place_id != old_place_id:
            clear_review_caches(old_place_id, tenant_id=tenant.pk)
            clear_review_caches(tenant.google_place_id, tenant_id=tenant.pk)

        return None

    def _ververs_reviews(self, request: HttpRequest, tenant: Any) -> str | None:
        """Leeg de review-cache, zodat de eerstvolgende weergave vers ophaalt.

        Zonder deze knop staan de recensies tot zes uur vast: dat is de prijs
        van niet bij elke paginaweergave bij Google langs te gaan. Een bakker
        die net een mooie recensie kreeg wil hem meteen op haar site zien.
        """
        form = ReviewsVerversenForm(request.POST, tenant=tenant)
        if not form.is_valid():
            messages.error(request, gettext("Verversen is niet gelukt."))
            return None

        if not tenant.google_place_id:
            messages.error(request, gettext("Er is nog geen Google-koppeling."))
            return None

        clear_review_caches(tenant.google_place_id, tenant_id=tenant.pk)
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Recensies ververst",
            request=request,
        )
        messages.success(request, gettext("Recensies worden opnieuw opgehaald bij Google."))
        return None


class FacturatieSettingsView(SettingsTabView):
    tab_slug = "facturatie"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from accounts.services import get_invoice_frequency_summary
        from orders.services.no_revenue_reasons import all_reasons

        tenant = request.tenant  # type: ignore[attr-defined]

        day_names = [
            gettext("Maandag"),
            gettext("Dinsdag"),
            gettext("Woensdag"),
            gettext("Donderdag"),
            gettext("Vrijdag"),
            gettext("Zaterdag"),
            gettext("Zondag"),
        ]
        invoice_day_choices = list(enumerate(day_names))
        frequency_summary, frequency_total = get_invoice_frequency_summary(tenant)
        # De frequentienamen zijn Nederlandse bron (model); hier vertalen bij het tonen.
        frequency_summary = [
            {**row, "label": gettext(str(row["label"]))} for row in frequency_summary
        ]

        return {
            "invoice_day_choices": invoice_day_choices,
            "frequency_summary": frequency_summary,
            "frequency_total": frequency_total,
            "no_revenue_reasons": all_reasons(tenant),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = FacturatieForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        brandkit = BrandKit.load(tenant)

        tenant.auto_send_invoices = d["auto_send_invoices"]
        if d["invoice_day_of_week"] is not None:
            tenant.invoice_day_of_week = d["invoice_day_of_week"]
        tenant.invoice_prefix = d["invoice_prefix"]
        tenant.bank_account_name = d["bank_account_name"]
        if d["invoice_payment_terms_days"] is not None:
            brandkit.invoice_payment_terms_days = d["invoice_payment_terms_days"]

        # De schakelaar is in de UI een vinkje, in het model een tijdstempel: dat
        # moment is de grens vanaf welke facturen automatisch herinnerd worden.
        # Aanzetten terwijl hij al aanstond laat de bestaande grens staan, zodat
        # een gewone opslag-actie de lopende ladder niet verschuift.
        if d["payment_reminders_enabled"]:
            if tenant.payment_reminders_enabled_at is None:
                tenant.payment_reminders_enabled_at = timezone.now()
        else:
            tenant.payment_reminders_enabled_at = None
        for field in (
            "reminder_1_days_after_due",
            "reminder_2_days_after_r1",
            "dunning_days_after_r2",
        ):
            if d[field] is not None:
                setattr(tenant, field, d[field])

        try:
            tenant.full_clean()
            brandkit.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        tenant.save()
        brandkit.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: facturatie",
            request=request,
        )
        return None


class JuridischSettingsView(SettingsTabView):
    tab_slug = "juridisch"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        return {}

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = JuridischForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        tenant.legal_terms_title = d["legal_terms_title"]
        tenant.legal_terms_content = d["legal_terms_content"]
        tenant.legal_privacy_title = d["legal_privacy_title"]
        tenant.legal_privacy_content = d["legal_privacy_content"]
        tenant.legal_cookies_title = d["legal_cookies_title"]
        tenant.legal_cookies_content = d["legal_cookies_content"]

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        tenant.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: juridisch",
            request=request,
        )
        return None


class ProductenSettingsView(SettingsTabView):
    """Tenant-defaults voor producten (max-tekens persoonlijke tekst, etc.)."""

    tab_slug = "producten"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        return {}

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = ProductenSettingsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        tenant.default_custom_text_max_chars = d["default_custom_text_max_chars"]

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        tenant.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: producten",
            request=request,
        )
        return None
