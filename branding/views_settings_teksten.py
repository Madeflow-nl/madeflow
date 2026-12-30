"""Settings tab view for branding: teksten (texts + showcase cards)."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext as _

from accounts.services.welkom_teksten import standaard_teksten
from branding.models import BrandKit, ShowcaseCard
from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView
from shop.services.verkooppunten import VERKOOP_INTRO

from .forms import ShowcaseCardForm, ShowcaseDeleteForm, ShowcaseReorderForm, TextenForm


class TekstenSettingsView(SettingsTabView):
    tab_slug = "teksten"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        return {
            "showcase_cards": ShowcaseCard.objects.filter(tenant=tenant),
            "showcase_max": ShowcaseCard.MAX_ACTIVE_CARDS,
            "welkom_standaard": standaard_teksten(tenant),
            "verkoop_intro_standaard": VERKOOP_INTRO,
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "save_texts")

        if action == "add_showcase":
            self._add_showcase(request)
        elif action == "edit_showcase":
            self._edit_showcase(request)
        elif action == "delete_showcase":
            self._delete_showcase(request)
        elif action == "reorder_showcase":
            self._reorder_showcase(request)
        else:
            self._save_texts(request)
        return None

    def _save_texts(self, request: HttpRequest) -> None:
        """Save BrandKit text fields and tenant text fields."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = TextenForm(request.POST, request.FILES, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return

        d = form.cleaned_data
        brandkit = BrandKit.load(tenant)

        brandkit.hero_title = d["hero_title"]
        brandkit.app_title = d["app_title"]
        brandkit.tagline = d["tagline"]
        brandkit.about_text = d["about_text"]
        brandkit.about_photo_caption = d["about_photo_caption"]
        brandkit.about_heading = d["about_heading"]
        brandkit.about_link_url = d["about_link_url"]
        brandkit.about_link_text = d["about_link_text"]
        brandkit.order_welcome_line1 = d["order_welcome_line1"]
        brandkit.order_welcome_line2 = d["order_welcome_line2"]
        brandkit.order_welcome_line3 = d["order_welcome_line3"]
        brandkit.bakker_naam = d["bakker_naam"].strip()
        brandkit.tip_aan = d["tip_aan"]
        brandkit.tip_kop = d["tip_kop"].strip() or "Tip van de bakker"
        brandkit.welkom_intro = d["welkom_intro"].strip()
        brandkit.welkom_bestel_uitleg = d["welkom_bestel_uitleg"].strip()
        brandkit.maandbericht_tekst = d["maandbericht_tekst"].strip()
        brandkit.verkooppunten_intro = d["verkooppunten_intro"].strip()

        try:
            brandkit.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return

        brandkit.save()

        # File uploads handled separately so errors don't block text saves
        if d["clear_about_image"]:
            brandkit.about_image = None
            brandkit.save()
        if "about_image" in request.FILES:
            try:
                brandkit.about_image = request.FILES["about_image"]
                brandkit.save()
            except ValidationError as e:
                msg = "; ".join(e.messages)
                messages.error(request, _("Over ons foto: %(fout)s") % {"fout": msg})

        if d["clear_welcome_image"]:
            brandkit.welcome_image = None
            brandkit.save()
        if "welcome_image" in request.FILES:
            try:
                brandkit.welcome_image = request.FILES["welcome_image"]
                brandkit.save()
            except ValidationError as e:
                msg = "; ".join(e.messages)
                messages.error(request, _("Welkomstfoto: %(fout)s") % {"fout": msg})

        # Portret via de form (ImageField + grootte), vierkant bijgesneden in BrandKit.save.
        if d["clear_bakker_portret"]:
            brandkit.bakker_portret = None
            brandkit.save()
        if d["bakker_portret"]:
            try:
                brandkit.bakker_portret = d["bakker_portret"]
                brandkit.save()
            except ValidationError as e:
                messages.error(request, _("Portret: %(fout)s") % {"fout": "; ".join(e.messages)})

        tenant.cancellation_message = d["cancellation_message"]
        tenant.save(update_fields=["cancellation_message", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: teksten",
            request=request,
        )

    def _add_showcase(self, request: HttpRequest) -> None:
        """Add a new showcase card."""
        tenant = request.tenant  # type: ignore[attr-defined]
        active_count = ShowcaseCard.objects.filter(tenant=tenant, is_active=True).count()
        if active_count >= ShowcaseCard.MAX_ACTIVE_CARDS:
            messages.error(
                request,
                _("Maximaal %(max)s showcase kaarten toegestaan.")
                % {"max": ShowcaseCard.MAX_ACTIVE_CARDS},
            )
            return

        form = ShowcaseCardForm(request.POST, tenant=tenant)
        image = request.FILES.get("showcase_image")
        if not image:
            messages.error(request, _("Afbeelding is verplicht."))
            return
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return

        d = form.cleaned_data
        card = ShowcaseCard(
            tenant=tenant,
            image=image,
            quote=d["showcase_quote"].strip(),
            caption=d["showcase_caption"].strip(),
            signature=d["showcase_signature"].strip(),
            sort_order=ShowcaseCard.objects.filter(tenant=tenant).count(),
        )

        try:
            card.save()
        except ValidationError as e:
            msg = "; ".join(e.messages) if hasattr(e, "messages") else str(e)
            messages.error(request, _("Fout: %(fout)s") % {"fout": msg})

    def _edit_showcase(self, request: HttpRequest) -> None:
        """Update an existing showcase card."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = ShowcaseCardForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return

        d = form.cleaned_data
        pk = int(d.get("showcase_id") or 0)
        try:
            card = ShowcaseCard.objects.get(pk=pk, tenant=tenant)
        except ShowcaseCard.DoesNotExist:
            messages.error(request, _("Kaart niet gevonden."))
            return

        card.quote = d["showcase_quote"].strip()
        card.caption = d["showcase_caption"].strip()
        card.signature = d["showcase_signature"].strip()
        card.is_active = d["showcase_active"]

        if "showcase_image" in request.FILES:
            card.image = request.FILES["showcase_image"]

        try:
            card.save()
        except ValidationError as e:
            msg = "; ".join(e.messages) if hasattr(e, "messages") else str(e)
            messages.error(request, _("Fout: %(fout)s") % {"fout": msg})

    def _delete_showcase(self, request: HttpRequest) -> None:
        """Delete a showcase card."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = ShowcaseDeleteForm(request.POST, tenant=tenant)
        if not form.is_valid():
            messages.error(request, _("Kaart niet gevonden."))
            return
        try:
            card = ShowcaseCard.objects.get(pk=form.cleaned_data["showcase_id"], tenant=tenant)
            card.delete()
        except ShowcaseCard.DoesNotExist:
            messages.error(request, _("Kaart niet gevonden."))

    def _reorder_showcase(self, request: HttpRequest) -> None:
        """Change sort_order of a showcase card (move up/down)."""
        tenant = request.tenant  # type: ignore[attr-defined]
        form = ShowcaseReorderForm(request.POST, tenant=tenant)
        if not form.is_valid():
            messages.error(request, _("Kaart niet gevonden."))
            return

        d = form.cleaned_data
        try:
            card = ShowcaseCard.objects.get(pk=d["showcase_id"], tenant=tenant)
        except ShowcaseCard.DoesNotExist:
            messages.error(request, _("Kaart niet gevonden."))
            return

        cards = list(ShowcaseCard.objects.filter(tenant=tenant))
        idx = next((i for i, c in enumerate(cards) if c.pk == card.pk), None)
        if idx is None:
            return

        if d["direction"] == "up" and idx > 0:
            cards[idx], cards[idx - 1] = cards[idx - 1], cards[idx]
        elif d["direction"] == "down" and idx < len(cards) - 1:
            cards[idx], cards[idx + 1] = cards[idx + 1], cards[idx]

        for i, c in enumerate(cards):
            if c.sort_order != i:
                ShowcaseCard.objects.filter(pk=c.pk, tenant=tenant).update(sort_order=i)
