"""Backoffice settings-tab voor de kassa: vergrendel-instellingen + apparaat-beheer.

Eigenaar-gated via `SettingsRouterView` (alle settings-tabs draaien op
`ROLE_OWNER`); deze tab-view voegt zelf geen auth-mixins toe. Patroon:
`payments/views_settings.py`.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.models import User
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.bedrag_invoer import bedragvelden_context, onthoud_bedragfouten
from core.services.activity_log import build_changes, log_activity
from core.views_settings_base import SettingsTabView
from kassa.forms import (
    FreeLinePresetActionForm,
    FreeLinePresetForm,
    KassaSettingsForm,
    RevokeDeviceForm,
)
from kassa.forms_uitstraling import UitstralingForm
from kassa.models import KassaSettings, KassaTrustedDevice
from kassa.services.device_trust import revoke_device
from kassa.services.uitstraling import zet_uitstraling
from orders.models import FreeLinePreset
from products.models import VatCategory

# De twee geldvelden van de tab; een geweigerde invoer gaat via deze sessiesleutel terug.
BEDRAGVELDEN = ("max_free_amount", "kassatelling_meldgrens")
BEDRAG_SESSIE = "kassa_bedragen"


def _actor(request: HttpRequest) -> User | None:
    """De ingelogde eigenaar als echte User (None bij een anonieme rand)."""
    return request.user if isinstance(request.user, User) else None


class KassaSettingsView(SettingsTabView):
    tab_slug = "kassa"

    def _get_settings(self, request: HttpRequest) -> KassaSettings:
        tenant = request.tenant  # type: ignore[attr-defined]
        settings, _aangemaakt = KassaSettings.objects.get_or_create(tenant=tenant)
        return settings

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        settings = self._get_settings(request)
        devices = (
            KassaTrustedDevice.objects.for_tenant(tenant)
            .filter(revoked_at__isnull=True)
            .select_related("user")
            .order_by("-last_seen_at", "-created_at")
        )
        return {
            "kassa_settings": settings,
            # Genormaliseerd voor de <select> (null = "Uit" = 0).
            "auto_lock_value": settings.auto_lock_after_minutes or 0,
            # Waarde met komma en, na een geweigerde invoer, de getypte tekst met de fout (NL-14c).
            "bedragvelden": bedragvelden_context(
                request,
                BEDRAG_SESSIE,
                {
                    "max_free_amount": settings.max_free_amount,
                    "kassatelling_meldgrens": settings.kassatelling_meldgrens,
                },
            ),
            "trusted_devices": devices,
            **self._kaslades_context(tenant, list(devices)),
            # Vrije-verkoop presets (Diversen-knoppen) + de tenant-BTW-categorieen
            # voor de tarief-<select> (de FreeLinePresetForm valideert de POST).
            "free_line_presets": list(
                FreeLinePreset.objects.for_tenant(tenant).select_related("vat_category")
            ),
            "vat_categories": [
                {"id": v.pk, "name": v.name, "pct": int(v.rate * 100)}
                for v in VatCategory.objects.for_tenant(tenant).order_by("rate")
            ],
            # De grootboek-codes die de tenant al gebruikt voor productcategorieen
            # ("standaard regels" uit de boekhoudkoppeling): een Diversen-knop kiest
            # er een, zodat hij op een AL gemapte grootboek boekt (fail-closed veilig).
            # Leeg (geen koppeling/mapping) -> de template valt terug op een tekstveld.
            "ledger_choices": self._ledger_choices(tenant),
            "kleurset_keuzes": [
                ("huisstijl", _("Huisstijl van de zaak")),
                ("korenbruin", _("Korenbruin")),
                ("kers", _("Kers")),
                ("pistache", _("Pistache")),
                ("zee", _("Zee")),
            ],
        }

    @staticmethod
    def _kaslades_context(tenant: Any, devices: list[KassaTrustedDevice]) -> dict[str, Any]:
        """Het blok Kaslades (PLAN_KASLADES, mockup): lades met hun toestellen en locaties."""
        from kassa.models_kaslade import Kaslade, KasladeLocatie
        from kassa.services.kastelling import eerdere_tellingen
        from orders.models import PickupLocation

        lades = list(
            Kaslade.objects.filter(tenant=tenant, actief=True).order_by("-standaard", "naam")
        )
        locaties = list(PickupLocation.objects.for_tenant(tenant).order_by("name"))
        keuze_locatie = {
            k.location_id: k.kaslade_id for k in KasladeLocatie.objects.filter(tenant=tenant)
        }
        kaarten = []
        for la in lades:
            laatste = eerdere_tellingen(tenant, la).first()
            kaarten.append(
                {
                    "la": la,
                    "toestellen": [
                        d.label
                        for d in devices
                        if d.kaslade_id == la.pk or (la.standaard and not d.kaslade_id)
                    ],
                    "locaties": [
                        loc.name
                        for loc in locaties
                        if keuze_locatie.get(loc.pk) == la.pk
                        or (la.standaard and loc.pk not in keuze_locatie)
                    ],
                    "laatste": laatste,
                }
            )
        return {
            "kaslade_kaarten": kaarten,
            "kaslade_keuzes": [la for la in lades if not la.standaard],
            "kaslade_toestellen": devices,
            "kaslade_locaties": [(loc, keuze_locatie.get(loc.pk)) for loc in locaties],
        }

    @staticmethod
    def _ledger_choices(tenant: Any) -> list[dict[str, str]]:
        """Distinct grootboek-codes van de tenant-productcategorieen, met voorbeelden."""
        from products.models import ProductCategory

        by_code: dict[str, list[str]] = {}
        cats = (
            ProductCategory.objects.for_tenant(tenant)
            .exclude(ledger_category="")
            .order_by("display_order", "name")
        )
        for cat in cats:
            by_code.setdefault(cat.ledger_category, []).append(cat.name)
        return [
            {"code": code, "label": f"{code} ({', '.join(names[:3])})"}
            for code, names in by_code.items()
        ]

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        if action == "revoke_device":
            return self._handle_revoke(request)
        if action == "preset_create":
            return self._handle_preset_create(request)
        if action == "preset_update":
            return self._handle_preset_update(request)
        if action == "preset_delete":
            return self._handle_preset_delete(request)
        if action == "uitstraling":
            return self._handle_uitstraling(request)
        if action in ("kaslade_nieuw", "kaslade_koppel", "kaslade_uit"):
            return self._handle_kaslade(request, action)
        return self._handle_save_settings(request)

    def _surface_form_errors(self, request: HttpRequest, form: Any) -> None:
        for _field, errs in form.errors.items():
            for err in errs:
                messages.error(request, str(err))

    def _get_preset(self, request: HttpRequest) -> FreeLinePreset | None:
        """Tenant-gescoped preset uit een gevalideerde action-form, of None + melding."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = FreeLinePresetActionForm(request.POST, tenant=tenant)
        if not form.is_valid():
            return None
        try:
            preset: FreeLinePreset = FreeLinePreset.objects.for_tenant(tenant).get(
                pk=form.cleaned_data["preset_id"]
            )
            return preset
        except FreeLinePreset.DoesNotExist:
            messages.error(request, _("Knop niet gevonden."))
            return None

    def _log_preset(self, request: HttpRequest, action: str, preset: FreeLinePreset) -> None:
        log_activity(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            action=action,
            target_type="free_line_preset",
            target_id=preset.pk,
            target_label=preset.name,
            request=request,
        )

    def _handle_preset_create(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = FreeLinePresetForm(request.POST, tenant=tenant)
        if not form.is_valid():
            self._surface_form_errors(request, form)
            return "handled"
        preset = form.save(commit=False)
        preset.tenant = tenant
        preset.full_clean()  # model clean(): fail-closed op een vreemde-tenant VatCategory
        preset.save()
        self._log_preset(request, "free_line_preset_created", preset)
        messages.success(request, _('Knop "%(naam)s" toegevoegd.') % {"naam": preset.name})
        return "handled"

    def _handle_preset_update(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        preset = self._get_preset(request)
        if preset is None:
            return "handled"
        form = FreeLinePresetForm(request.POST, instance=preset, tenant=tenant)
        if not form.is_valid():
            self._surface_form_errors(request, form)
            return "handled"
        updated = form.save(commit=False)
        updated.full_clean()
        updated.save()
        self._log_preset(request, "free_line_preset_updated", updated)
        messages.success(request, _('Knop "%(naam)s" bijgewerkt.') % {"naam": updated.name})
        return "handled"

    def _handle_preset_delete(self, request: HttpRequest) -> str | None:
        preset = self._get_preset(request)
        if preset is None:
            return "handled"
        name = preset.name
        self._log_preset(request, "free_line_preset_deleted", preset)
        preset.delete()
        messages.success(request, _('Knop "%(naam)s" verwijderd.') % {"naam": name})
        return "handled"

    def _handle_uitstraling(self, request: HttpRequest) -> str | None:
        form = UitstralingForm(request.POST)
        if not form.is_valid():
            self._surface_form_errors(request, form)
            return "handled"
        zet_uitstraling(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=_actor(request),
            request=request,
            **form.cleaned_data,
        )
        messages.success(request, _("Uitstraling van de kassa opgeslagen."))
        return "handled"

    def _handle_save_settings(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = KassaSettingsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            onthoud_bedragfouten(request, BEDRAG_SESSIE, BEDRAGVELDEN, form)
            return "handled"

        settings = self._get_settings(request)
        old = {
            "auto_lock_after_minutes": settings.auto_lock_after_minutes,
            "lock_after_each_sale": settings.lock_after_each_sale,
            "max_free_amount": settings.max_free_amount,
            "kassatelling_meldgrens": settings.kassatelling_meldgrens,
        }
        settings.auto_lock_after_minutes = form.cleaned_data["auto_lock_after_minutes"]
        settings.lock_after_each_sale = form.cleaned_data["lock_after_each_sale"]
        settings.max_free_amount = form.cleaned_data["max_free_amount"]
        settings.kassatelling_meldgrens = form.cleaned_meldgrens()
        settings.save(
            update_fields=[
                "auto_lock_after_minutes",
                "lock_after_each_sale",
                "max_free_amount",
                "kassatelling_meldgrens",
                "updated_at",
            ]
        )
        new = {
            "auto_lock_after_minutes": settings.auto_lock_after_minutes,
            "lock_after_each_sale": settings.lock_after_each_sale,
            "max_free_amount": settings.max_free_amount,
            "kassatelling_meldgrens": settings.kassatelling_meldgrens,
        }
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="kassa_settings_updated",
            target_type="kassa_settings",
            target_id=settings.pk,
            target_label="Kassa-instellingen",
            changes=build_changes(old, new),
            request=request,
        )
        messages.success(request, _("Kassa-instellingen opgeslagen."))
        return None

    def _handle_kaslade(self, request: HttpRequest, action: str) -> str | None:
        """Lades toevoegen, koppelen of uitzetten (PLAN_KASLADES); fouten als melding."""
        from kassa.forms_kaslades import KasladeKoppelForm, KasladeNieuwForm, KasladeUitForm
        from kassa.models_kaslade import Kaslade
        from kassa.services import kaslades_beheer as beheer
        from orders.models import PickupLocation

        tenant = request.tenant  # type: ignore[attr-defined]
        actor = _actor(request)
        try:
            if action == "kaslade_nieuw":
                form = KasladeNieuwForm(request.POST, tenant=tenant)
                if not form.is_valid():
                    self._surface_form_errors(request, form)
                    return "handled"
                la = beheer.maak_la(tenant, form.cleaned_data["naam"], actor)
                messages.success(request, _("Kassalade %(naam)s toegevoegd.") % {"naam": la.naam})
            elif action == "kaslade_uit":
                uit_form = KasladeUitForm(request.POST, tenant=tenant)
                weg = (
                    Kaslade.objects.filter(tenant=tenant, pk=uit_form.cleaned_data["la_id"]).first()
                    if uit_form.is_valid()
                    else None
                )
                if weg is None:
                    messages.error(request, _("Die kassalade bestaat niet (meer)."))
                    return "handled"
                beheer.zet_uit(weg, actor)
                messages.success(request, _("Kassalade %(naam)s staat uit.") % {"naam": weg.naam})
            else:
                koppel_form = KasladeKoppelForm(
                    request.POST,
                    tenant=tenant,
                    toestellen=list(
                        KassaTrustedDevice.objects.for_tenant(tenant).filter(
                            revoked_at__isnull=True
                        )
                    ),
                    locaties=list(PickupLocation.objects.for_tenant(tenant)),
                    lades=list(Kaslade.objects.filter(tenant=tenant, actief=True)),
                )
                if not koppel_form.is_valid():
                    self._surface_form_errors(request, koppel_form)
                    return "handled"
                beheer.koppel(tenant, koppel_form.toestellen(), koppel_form.locaties(), actor)
                messages.success(request, _("Kassalades opgeslagen."))
        except beheer.KasladeFout as fout:
            messages.error(request, str(fout))
            return "handled"
        return None

    def _handle_revoke(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = RevokeDeviceForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"
        revoke_device(form.device, actor=_actor(request), request=request)
        messages.success(
            request,
            _(
                "Apparaat ingetrokken. Bestaande apparaatsessies stoppen bij hun volgende verzoek; de pincode werkt er niet meer."
            ),
        )
        return None
