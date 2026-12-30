"""Instellingen > Bonprinters (PLAN_BONPRINTERS C6, ADR-0024).

Eigenaar-gated via ``SettingsRouterView``. De view leest en valideert; het werk en het
log zit in ``kassa.services.bonprinter_beheer``.
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.translation import gettext as _

from core.views_settings_base import SettingsTabView
from kassa.forms_bonprinter import (
    ActieForm,
    BonPrinterForm,
    BrugForm,
    PrintInstellingenForm,
    RoutesForm,
    SoortForm,
)
from kassa.models import (
    BonPrinter,
    KassaSettings,
    KassaTrustedDevice,
    PrintBrug,
    PrintRoute,
    ProductieSoort,
)
from kassa.services import bonprinter_beheer as beheer
from kassa.services.keuzeblad import zet_balie
from kassa.services.printbrug import maak_printbrug, trek_printbrug_in
from kassa.services.toestel_categorieen import zet_snelle_categorieen
from kassa.services.toestel_orders import zet_orders_tonen
from products.models import ProductCategory


def _keuzes() -> dict[str, Any]:
    return {
        "tekens_keuzes": [
            (32, _("58 mm (32 tekens)")),
            (42, _("80 mm, klein lettertype (42 tekens)")),
            (48, _("80 mm (48 tekens)")),
        ],
        "codepage_keuzes": [
            ("pc858", _("PC858 (met euroteken)")),
            ("pc437", _("PC437 (oude printers, zonder euroteken)")),
            ("wpc1252", "Windows-1252"),
        ],
        "la_pin_keuzes": [(0, _("Pin 2 (standaard)")), (1, _("Pin 5"))],
        "klantbon_keuzes": [
            ("vragen", _("Vragen na het afrekenen")),
            ("altijd", _("Altijd")),
            ("nooit", _("Nooit")),
        ],
    }


def _status_tekst(printer: BonPrinter) -> str:
    return {
        "ok": _("klaar"),
        "papier_op": _("papier op"),
        "deksel_open": _("deksel open"),
        "onbereikbaar": _("onbereikbaar"),
    }.get(printer.laatste_status, _("nog niet gezien"))


class BonprintersSettingsView(SettingsTabView):
    tab_slug = "bonprinters"
    # Alleen gevuld in het antwoord op "brug_maken": de sleutel staat nergens anders.
    nieuwe_brug: dict[str, str] | None = None

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        printers = list(BonPrinter.objects.for_tenant(tenant))
        for printer in printers:
            printer.status_tekst = _status_tekst(printer)
        instellingen, _aangemaakt = KassaSettings.objects.get_or_create(tenant=tenant)
        soorten = list(ProductieSoort.objects.for_tenant(tenant))
        gekozen: dict[int | None, set[int]] = {}
        for route in PrintRoute.objects.for_tenant(tenant):
            gekozen.setdefault(route.productie_soort_id, set()).add(route.printer_id)
        routes = [
            {"sleutel": "klantbon", "naam": _("Klantbon"), "gekozen": gekozen.get(None, set())}
        ]
        routes += [
            {"sleutel": s.pk, "naam": s.naam, "gekozen": gekozen.get(s.pk, set())} for s in soorten
        ]
        return {
            "printers": printers,
            "kassa_settings": instellingen,
            "soorten": soorten,
            "routes": routes,
            "apparaten": KassaTrustedDevice.objects.for_tenant(tenant)
            .filter(revoked_at__isnull=True)
            .select_related("user")
            .order_by("label", "pk"),
            "bruggen": PrintBrug.objects.for_tenant(tenant).filter(revoked_at__isnull=True),
            "categorieen": list(
                ProductCategory.objects.for_tenant(tenant)
                .filter(is_active=True)
                .order_by("display_order", "name")
                .values("slug", "name")
            ),
            "nieuwe_brug": self.nieuwe_brug,
            **_keuzes(),
        }

    def post(self, request: HttpRequest, **kwargs: Any) -> HttpResponse:
        if ActieForm(request.POST).waarde("action") == "brug_maken":
            return self._brug_maken(request)
        return super().post(request, **kwargs)

    def _brug_maken(self, request: HttpRequest) -> HttpResponse:
        """Toon de sleutel één keer, in dit antwoord; niet via een redirect of de sessie."""
        form = BrugForm(request.POST)
        if not form.is_valid():
            self._fouten(request, form)
            return redirect("core:settings_tab", tab=self.tab_slug)
        try:
            uit = maak_printbrug(
                tenant=request.tenant,  # type: ignore[attr-defined]
                naam=form.cleaned_data["naam"],
                actor=self._actor(request),
            )
        except ValueError:
            messages.error(request, _("Er is al een printbrug met deze naam."))
            return redirect("core:settings_tab", tab=self.tab_slug)
        self.nieuwe_brug = {"naam": uit.brug.naam, "sleutel": uit.raw_secret}
        antwoord = self.get(request)
        antwoord["Cache-Control"] = "no-store"
        return antwoord

    @staticmethod
    def _actor(request: HttpRequest) -> Any:
        return request.user if request.user.is_authenticated else None

    def handle_post(self, request: HttpRequest) -> str | None:
        actie = str(ActieForm(request.POST).waarde("action") or "")
        afhandelaar = {
            "printer_opslaan": self._printer_opslaan,
            "printer_verwijderen": self._printer_verwijderen,
            "printinstellingen": self._printinstellingen,
            "soort_opslaan": self._soort_opslaan,
            "soort_verwijderen": self._soort_verwijderen,
            "routes_opslaan": self._routes_opslaan,
            "scherm_printer": self._scherm_printer,
            "brug_intrekken": self._brug_intrekken,
        }.get(actie)
        if afhandelaar is None:
            messages.error(request, _("Onbekende actie."))
            return "handled"
        try:
            afhandelaar(request)
        except ObjectDoesNotExist:
            messages.error(request, _("Niet gevonden. Ververs de pagina en probeer het opnieuw."))
        except ValidationError as fout:
            for tekst in fout.messages:
                messages.error(request, tekst)
        return "handled"

    def _fouten(self, request: HttpRequest, form: Any) -> None:
        for fouten in form.errors.values():
            for fout in fouten:
                messages.error(request, str(fout))

    def _id(self, request: HttpRequest, veld: str) -> int | None:
        waarde = ActieForm(request.POST).waarde(veld)
        return waarde if isinstance(waarde, int) else None

    def _printer_opslaan(self, request: HttpRequest) -> None:
        form = BonPrinterForm(request.POST)
        if not form.is_valid():
            self._fouten(request, form)
            return
        printer = beheer.bewaar_printer(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            gegevens=form.cleaned_data,
            printer_id=self._id(request, "printer_id"),
            request=request,
        )
        messages.success(request, _('Bonprinter "%(naam)s" opgeslagen.') % {"naam": printer.naam})

    def _printer_verwijderen(self, request: HttpRequest) -> None:
        printer_id = self._id(request, "printer_id")
        if printer_id is None:
            raise BonPrinter.DoesNotExist
        naam = beheer.verwijder_printer(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            printer_id=printer_id,
            request=request,
        )
        messages.success(request, _('Bonprinter "%(naam)s" verwijderd.') % {"naam": naam})

    def _printinstellingen(self, request: HttpRequest) -> None:
        form = PrintInstellingenForm(request.POST)
        if not form.is_valid():
            self._fouten(request, form)
            return
        beheer.zet_printinstellingen(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            klantbon_printen=form.cleaned_data["klantbon_printen"],
            la_bij_contant=form.cleaned_data["la_bij_contant"],
            request=request,
        )
        messages.success(request, _("Klantbon en kassalade opgeslagen."))

    def _soort_opslaan(self, request: HttpRequest) -> None:
        form = SoortForm(request.POST)
        if not form.is_valid():
            self._fouten(request, form)
            return
        soort = beheer.bewaar_soort(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            naam=form.cleaned_data["naam"],
            volgorde=form.cleaned_data["volgorde"] or 0,
            soort_id=self._id(request, "soort_id"),
            request=request,
        )
        messages.success(request, _('Soort "%(naam)s" opgeslagen.') % {"naam": soort.naam})

    def _soort_verwijderen(self, request: HttpRequest) -> None:
        soort_id = self._id(request, "soort_id")
        if soort_id is None:
            raise ProductieSoort.DoesNotExist
        naam = beheer.verwijder_soort(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            soort_id=soort_id,
            request=request,
        )
        messages.success(request, _('Soort "%(naam)s" verwijderd.') % {"naam": naam})

    def _routes_opslaan(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = RoutesForm(
            request.POST,
            soort_ids=list(ProductieSoort.objects.for_tenant(tenant).values_list("pk", flat=True)),
            printer_ids=list(BonPrinter.objects.for_tenant(tenant).values_list("pk", flat=True)),
        )
        if not form.is_valid():
            self._fouten(request, form)
            return
        beheer.zet_routes(tenant=tenant, actor=request.user, routes=form.routes(), request=request)
        messages.success(request, _("Routes opgeslagen."))

    def _scherm_printer(self, request: HttpRequest) -> None:
        apparaat_id = self._id(request, "apparaat_id")
        if apparaat_id is None:
            raise KassaTrustedDevice.DoesNotExist
        beheer.zet_schermprinter(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            apparaat_id=apparaat_id,
            printer_id=self._id(request, "printer_id"),
            request=request,
        )
        zet_balie(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            apparaat_id=apparaat_id,
            is_balie=bool(ActieForm(request.POST).waarde("is_balie")),
            request=request,
        )
        zet_orders_tonen(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            apparaat_id=apparaat_id,
            aan=bool(ActieForm(request.POST).waarde("orders_tonen")),
            request=request,
        )
        tekst = str(ActieForm(request.POST).waarde("snelle_categorieen") or "")
        zet_snelle_categorieen(
            tenant=request.tenant,  # type: ignore[attr-defined]
            actor=request.user,
            apparaat_id=apparaat_id,
            slugs=[s.strip() for s in tekst.split(",") if s.strip()],
            request=request,
        )
        messages.success(request, _("Scherm opgeslagen."))

    def _brug_intrekken(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        brug_id = self._id(request, "brug_id")
        brug = PrintBrug.objects.for_tenant(tenant).filter(pk=brug_id).first() if brug_id else None
        if brug is None or not trek_printbrug_in(
            tenant=tenant, brug_id=brug.pk, actor=self._actor(request)
        ):
            raise PrintBrug.DoesNotExist
        messages.success(request, _('Printbrug "%(naam)s" ingetrokken.') % {"naam": brug.naam})
