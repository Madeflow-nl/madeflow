"""Settings tab views for production: print, recepturen en bereiding."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import Form
from django.http import HttpRequest
from django.utils.translation import gettext

from branding.models import BrandKit
from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView
from orders.models import PickupLocation
from orders.services.winkel_open import zet_winkellocatie
from products.models import Product
from recipes.services.batch_yield import herleid_batch_stuksgewichten
from recipes.services.recipe_loss import (
    find_deviating_recipes,
    reset_recipe_loss_to_default,
)

from .forms import (
    BereidingSchakelaarForm,
    BereidingsGroepForm,
    PrintForm,
    RecepturenForm,
    ResetRecipeLossForm,
    VastlegtijdForm,
    VerwijderBereidingsGroepForm,
    WinkelBodemForm,
    WinkellocatieForm,
)
from .models import BereidingsGroep, WinkelBodem
from .services.bereiding_opslaan import sla_groep_op, verwijder_groep, zet_bodem
from .services.bereiding_uit_deegpot import deegpot_schema, volg_deegpotten, zet_vastlegtijd
from .weekdag_namen import weekdag_keuzes, weekdag_naam

if TYPE_CHECKING:
    from core.models import Tenant


class PrintSettingsView(SettingsTabView):
    tab_slug = "pakbon"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from branding.model_choices import (
            PACKBON_SORT_DIRECTION_CHOICES,
            PACKBON_SORT_STRATEGY_CHOICES,
        )

        # De keuzelijsten zelf blijven Nederlands (model en pakbon-PDF); alleen de weergave vertaalt.
        strategie = {"name": gettext("Naam"), "qty": gettext("Aantal besteld")}
        richting = {"asc": gettext("Oplopend"), "desc": gettext("Aflopend")}
        return {
            "sort_strategy_choices": [
                (waarde, strategie.get(waarde, label))
                for waarde, label in PACKBON_SORT_STRATEGY_CHOICES
            ],
            "sort_direction_choices": [
                (waarde, richting.get(waarde, label))
                for waarde, label in PACKBON_SORT_DIRECTION_CHOICES
            ],
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = PrintForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        brandkit = BrandKit.load(tenant)

        brandkit.packbon_footer_text = d["packbon_footer_text"]
        brandkit.packbon_header_text_2 = d["packbon_header_text_2"]
        brandkit.packbon_show_prices = d["packbon_show_prices"]
        brandkit.packbon_paper_size = d["packbon_paper_size"]
        brandkit.packbon_sort_strategy = d["packbon_sort_strategy"]
        brandkit.packbon_sort_direction = d["packbon_sort_direction"]
        brandkit.packbon_show_sort_info = d["packbon_show_sort_info"]

        if d["clear_packbon_logo"]:
            brandkit.packbon_logo = None

        try:
            brandkit.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        brandkit.save()

        # File upload handled separately so a logo error doesn't block other fields
        if "packbon_logo" in request.FILES:
            try:
                brandkit.packbon_logo = request.FILES["packbon_logo"]
                brandkit.save()
            except ValidationError as e:
                msg = "; ".join(e.messages)
                messages.error(request, gettext("Print logo: %(melding)s") % {"melding": msg})

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: pakbon",
            request=request,
        )
        return None


class RecepturenSettingsView(SettingsTabView):
    tab_slug = "recepturen"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        return {
            "deviating_recipes": find_deviating_recipes(tenant),
            "default_production_loss": tenant.default_production_loss,
            "default_bake_loss": tenant.default_bake_loss,
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = RecepturenForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        tenant.default_production_loss = d["default_production_loss"]
        tenant.default_bake_loss = d["default_bake_loss"]
        tenant.default_input_mode = d["default_input_mode"]
        tenant.voorraad_actief = d["voorraad_actief"]

        try:
            tenant.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"

        # R13c: de standaard, de herleiding en de reset in één transactie; een fout in één
        # recept zet alles terug (fail-closed in plaats van half).
        try:
            with transaction.atomic():
                tenant.save()
                log_activity(
                    tenant=tenant,
                    actor=request.user,
                    action="settings_updated",
                    target_type="tenant",
                    target_id=tenant.pk,
                    target_label="Tab: recepturen",
                    request=request,
                )
                _pas_verlies_toe(request, tenant)
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
            return "handled"
        return None


def _pas_verlies_toe(request: HttpRequest, tenant: Tenant) -> None:
    """Batchrecepten die de standaard volgen: het stuk volgt (PLAN_RECEPT_VERSIES A2); daarna
    de reset van de aangevinkte afwijkende recepten (defaults eerst, dan de reset)."""
    herleid_batch_stuksgewichten(tenant, actor=request.user, request=request)
    reset_form = ResetRecipeLossForm(request.POST, tenant=tenant)
    if reset_form.is_valid():
        recipe_ids = [r.id for r in reset_form.cleaned_data["reset_recipe_ids"]]
        reset_recipe_loss_to_default(tenant, recipe_ids, actor=request.user, request=request)
    else:
        # Niet stil inslikken: de standaard is opgeslagen, maar de
        # recept-selectie viel om (bijv. een recept ondertussen gewijzigd).
        messages.warning(
            request,
            gettext(
                "De standaard is opgeslagen, maar de recept-selectie kon niet "
                "worden toegepast. Open de instellingen opnieuw en probeer het nog eens."
            ),
        )


def _sla_schakelaar_op(request: HttpRequest, tenant: Tenant, d: dict[str, Any]) -> None:
    """Bereidingsdagen, het venster 'Vandaag nog te koop' en reserveer direct aan of uit."""
    tenant.bereiding_actief = d["bereiding_actief"]
    tenant.vandaag_te_koop_publiek = d["vandaag_te_koop_publiek"]
    tenant.vandaag_reserveren = d["vandaag_reserveren"]
    if d["reserveer_minuten"]:
        tenant.reserveer_minuten = d["reserveer_minuten"]
    tenant.full_clean(
        exclude=[f.name for f in tenant._meta.fields if f.name != "reserveer_minuten"]
    )
    tenant.save(
        update_fields=[
            "bereiding_actief",
            "vandaag_te_koop_publiek",
            "vandaag_reserveren",
            "reserveer_minuten",
        ]
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label="Tab: bereiding (schakelaar)",
        changes={
            "bereiding_actief": d["bereiding_actief"],
            "vandaag_te_koop_publiek": d["vandaag_te_koop_publiek"],
            "vandaag_reserveren": d["vandaag_reserveren"],
            "reserveer_minuten": tenant.reserveer_minuten,
        },
        request=request,
    )
    if d["bereiding_actief"]:
        volg_deegpotten(tenant)


class BereidingSettingsView(SettingsTabView):
    """Bereidingsdagen en de bodem voor de winkel (winkelpot)."""

    tab_slug = "bereiding"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        rijen: list[dict[str, Any]] = []
        schema = deegpot_schema(tenant)
        groepen = BereidingsGroep.objects.filter(tenant=tenant).prefetch_related("verkoopdagen")
        tijden = {groep.bereidingsweekdag: groep.vastlegtijd for groep in groepen}
        # Buiten de f-string: xgettext 0.21 (Ubuntu, CI-runner) leest geen aanroepen ín een
        # f-string en mist de tekst dan; gettext 1.0 wel.
        en = gettext("en")
        uit_deegpot = [
            {
                "waarde": bakdag,
                "naam": weekdag_naam(bakdag),
                "verkoopdagen": f" {en} ".join(weekdag_naam(dag) for dag in sorted(dagen)),
                "vastlegtijd": tijden[bakdag].strftime("%H:%M") if bakdag in tijden else "06:00",
            }
            for bakdag, dagen in sorted((schema or {}).items())
        ]
        for groep in groepen:
            gekozen = {dag.weekdag for dag in groep.verkoopdagen.all()}
            rijen.append(
                {
                    "groep": groep,
                    "dagnaam": weekdag_naam(groep.bereidingsweekdag),
                    "vastlegtijd": groep.vastlegtijd.strftime("%H:%M"),
                    "actief": groep.actief,
                    "dagen": [
                        {"waarde": waarde, "naam": naam, "gekozen": waarde in gekozen}
                        for waarde, naam in weekdag_keuzes()
                    ],
                }
            )
        rijen.append(
            {
                "groep": None,
                "vastlegtijd": "06:00",
                "actief": True,
                "dagen": [
                    {"waarde": waarde, "naam": naam, "gekozen": False}
                    for waarde, naam in weekdag_keuzes()
                ],
            }
        )
        return {
            "volgt_deegpotten": schema is not None,
            "uit_deegpot": uit_deegpot,
            "groepen": [] if schema is not None else rijen,
            "weekdagen": weekdag_keuzes(),
            "locaties": PickupLocation.objects.filter(tenant=tenant, is_active=True),
            "bodems": WinkelBodem.objects.filter(tenant=tenant).select_related("product"),
            "producten": Product.objects.filter(tenant=tenant, is_active=True)
            .only("id", "name")
            .order_by("name"),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        actie = request.POST.get("action", "")
        form: Form
        if actie == "schakelaar":
            form = BereidingSchakelaarForm(request.POST, tenant=tenant)
        elif actie == "winkellocatie":
            form = WinkellocatieForm(request.POST, tenant=tenant)
        elif actie == "vastlegtijd_opslaan":
            form = VastlegtijdForm(request.POST, tenant=tenant)
        elif actie in ("groep_opslaan", "groep_verwijderen") and deegpot_schema(tenant) is not None:
            messages.error(request, gettext("De dagen komen uit je deegpotten; pas ze daar aan."))
            return "handled"
        elif actie == "groep_opslaan":
            form = BereidingsGroepForm(request.POST, tenant=tenant)
        elif actie == "groep_verwijderen":
            form = VerwijderBereidingsGroepForm(request.POST, tenant=tenant)
        elif actie == "bodem_opslaan":
            form = WinkelBodemForm(request.POST, tenant=tenant)
        else:
            messages.error(request, gettext("Onbekende actie."))
            return "handled"
        if not form.is_valid():
            for errs in form.errors.values():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        d = form.cleaned_data
        if actie == "schakelaar":
            _sla_schakelaar_op(request, tenant, d)
        elif actie == "winkellocatie":
            zet_winkellocatie(tenant, d["locatie"], actor=request.user, request=request)
        elif actie == "vastlegtijd_opslaan":
            try:
                zet_vastlegtijd(
                    tenant,
                    d["bereidingsweekdag"],
                    d["vastlegtijd"],
                    actor=request.user,
                    request=request,
                )
            except ValidationError as fout:
                messages.error(request, "; ".join(fout.messages))
                return "handled"
        elif actie == "groep_opslaan":
            sla_groep_op(
                tenant,
                groep_id=d["groep_id"],
                bereidingsweekdag=d["bereidingsweekdag"],
                vastlegtijd=d["vastlegtijd"],
                verkoopweekdagen=d["verkoopweekdagen"],
                actief=d["actief"],
                actor=request.user,
                request=request,
            )
        elif actie == "groep_verwijderen":
            verwijder_groep(tenant, d["groep_id"], actor=request.user, request=request)
        else:
            zet_bodem(tenant, d["product"], d["minimum"], actor=request.user, request=request)
        return None
