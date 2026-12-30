"""Kassatelling-view (kassa.<tenant>): de la tellen en naast het systeembedrag leggen.

Standalone pagina in de `kpin-card`-familie, net als `views_dagafsluiten`, bereikt
vanuit het profiel-menu. De view doet alleen HTTP: het vertrekpunt uit de ketting
ophalen, het form binden, `sla_telling_op` aanroepen en een PRG-redirect doen. Al
het rekenwerk zit in `kassa/services/kastelling.py`; het scherm rekent alleen
vooruit voor de ogen van de teller.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.forms_kastelling import (
    COUPURE_LABELS_SCHERM,
    KasladeKeuzeForm,
    KastellingForm,
    KastellingLijstForm,
)
from kassa.models import COUPURE_SLEUTELS, KassaSettings, Kastelling
from kassa.models_kaslade import Kaslade, la_voor_toestel, standaard_la
from kassa.rechten import recht_vereist
from kassa.services.device_trust import toestel_van
from kassa.services.kastelling import (
    KastellingKettingError,
    eerdere_tellingen,
    periode_venster,
    sla_telling_op,
    systeem_kasgeld,
    volgende_telling,
)
from kassa.services.kastelling_bedragen import coupures_naar_euro

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import Tenant

# kassa.urls is de host-root-urlconf (geen namespace); literale paden net als in
# views_dagafsluiten.py. login_url verwijst naar de KASSA-login.
_LOGIN_PATH = "/login/"


def _vorige_telling(tenant: Tenant, telling_id: int | None) -> Kastelling | None:
    """De telling waar dit scherm op leunde, tenant-gescoped opgezocht.

    Een onbekende of vreemde id levert `None` op, waarna de service de telling
    weigert zodra er in werkelijkheid wel een voorganger is. Fail-closed dus, en
    nooit stil de ketting van een andere bakkerij.
    """
    if telling_id is None:
        return None
    gevonden: Kastelling | None = (
        Kastelling.objects.for_tenant(tenant).filter(pk=telling_id).first()
    )
    return gevonden


def _gekozen_beginmoment(form: KastellingForm) -> datetime | None:
    """Het beginmoment dat al op het scherm staat, of None bij een verse pagina.

    Alleen zinvol op een gebonden form waarvan de validatie gedraaid heeft; anders
    bestaat `cleaned_data` niet.
    """
    if not form.is_bound or not hasattr(form, "cleaned_data"):
        return None
    return form.cleaned_beginmoment()


def actieve_lades(tenant: Tenant) -> list[Kaslade]:
    """De lades waaruit gekozen kan worden; leeg als er maar één is (dan geen keuze tonen)."""
    lades = list(Kaslade.objects.filter(tenant=tenant, actief=True).order_by("-standaard", "naam"))
    return lades if len(lades) > 1 else []


def gekozen_la(request: HttpRequest, tenant: Tenant) -> Kaslade | None:
    """De la die geteld wordt (PLAN_KASLADES). None als de bakkerij maar één la heeft.

    Volgorde: de keuze op het scherm (``la`` in GET of POST), anders de la van dit
    kassatoestel, anders de standaardla. Een onbekende of vreemde id telt niet.
    """
    lades = actieve_lades(tenant)
    if not lades:
        return None
    keuze = KasladeKeuzeForm(
        request.POST if request.method == "POST" else request.GET, tenant=tenant
    ).gekozen()
    if keuze is not None:
        return keuze
    toestel = toestel_van(request)
    if toestel is not None:
        return la_voor_toestel(toestel)
    return standaard_la(tenant)


def vorige_telling_id(tenant: Tenant, kaslade: Kaslade | None) -> int | None:
    """De laatste telling van deze la (of van de bakkerij als er geen keuze is)."""
    from kassa.services.kastelling import _tellingen

    return _tellingen(tenant, kaslade).order_by("-geteld_op").values_list("pk", flat=True).first()


def scherm_context(
    tenant: Tenant, form: KastellingForm, kaslade: Kaslade | None = None
) -> dict[str, Any]:
    """Alles wat het telscherm nodig heeft om zichzelf te tekenen.

    Publiek, want de backoffice-schil (`views_kastelling_backoffice`) gebruikt
    exact hetzelfde beeld; twee schillen, een bron.

    Het systeembedrag wordt hier live opgehaald: het is het bedrag tot dit moment,
    en dat is precies wat het scherm belooft te tonen. Bij het opslaan rekent de
    service opnieuw en die uitkomst is de waarheid.
    """
    vanaf_moment, startbedrag = volgende_telling(tenant, kaslade)
    nu = timezone.now()
    # Het venster waarover het scherm rekent. Na de eerste telling komt de
    # ondergrens uit de ketting. Bij een eerste telling komt hij uit het
    # beginmoment-veld: staat daar al een ingevulde waarde (een her-render na een
    # fout), dan rekent het scherm daarmee, anders met het voorstel "vanaf nu".
    #
    # Niet `None` doorgeven bij een eerste telling: dan telde het scherm het hele
    # verleden op, bij een bakkerij 3.172,00 euro sinds 9 juni tegen een la met
    # ongeveer 155 euro. Maar ook niet blind `nu`: het venster is dan `(nu, nu]`
    # en dus structureel leeg, waardoor het scherm 0,00 toont terwijl de service
    # bij het opslaan wel met het gekozen moment rekent. Dat zou het scherm laten
    # liegen op precies het moment waarop deze feature voor het eerst gebruikt wordt.
    venster_start = vanaf_moment or _gekozen_beginmoment(form) or nu
    kasgeld = systeem_kasgeld(tenant, venster_start, nu, kaslade)
    meldgrens = KassaSettings.objects.filter(tenant=tenant).first()
    # Dezelfde periode-definitie als de service gebruikt bij het opslaan, uit
    # dezelfde functie: anders kan het scherm een andere periode noemen dan het
    # vastgelegde record.
    periode_start, periode_eind, dagen = periode_venster(tenant, venster_start, nu, kaslade)
    return {
        "form": form,
        "lades": actieve_lades(tenant),
        "gekozen_la": kaslade,
        "coupure_groepen": form.groepen(),
        "is_eerste_telling": vanaf_moment is None,
        "startbedrag": startbedrag,
        "periode_start": periode_start,
        "periode_eind": periode_eind,
        "dagen": dagen,
        "systeem_kasgeld": kasgeld,
        "geen_omzet": kasgeld == Decimal("0.00"),
        # Voorstel voor het beginmoment-veld: nu. Punt-decimaal niet nodig, dit
        # zijn losse date- en time-inputs.
        # Als tekst, niet als date: op een gebonden form geeft `BoundField.value()`
        # de rauwe POST-string terug, en Djangos `date`-filter maakt van een string
        # stil een lege waarde. Het veld raakte daardoor leeg bij elke her-render
        # na een fout, terwijl de tijd en het startbedrag bleven staan.
        "beginmoment_datum": timezone.localdate().isoformat(),
        "beginmoment_tijd": timezone.localtime(nu).strftime("%H:%M"),
        "venster_start": venster_start,
        # Punt-decimaal voor het rekenscript: locale-rendering zou er "134,80" van
        # maken en dat is voor JavaScript geen getal. Zelfde truc als de
        # max_free_amount-waarde in `kassa/views_settings.py`.
        "startbedrag_js": str(startbedrag) if startbedrag is not None else "0",
        "systeem_kasgeld_js": str(kasgeld),
        "meldgrens_js": str(
            meldgrens.kassatelling_meldgrens
            if meldgrens is not None
            else KassaSettings._meta.get_field("kassatelling_meldgrens").get_default()
        ),
    }


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("kastelling")
@require_http_methods(["GET", "POST"])
def kastelling(request: HttpRequest) -> HttpResponse:
    """Toon en verwerk het telscherm van de kassalade.

    GET rendert het formulier met het tijdvak en het startbedrag uit de ketting
    (of, bij de allereerste telling, een leeg startbedrag-veld). POST bindt het
    formulier en laat `sla_telling_op` het werk doen; elke weigering van de
    service komt terug als melding op hetzelfde scherm, nooit als 500.
    """
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return redirect(_LOGIN_PATH)

    kaslade = gekozen_la(request, tenant)
    vorige_id = vorige_telling_id(tenant, kaslade)
    is_eerste = vorige_id is None

    if request.method == "POST":
        form = KastellingForm(request.POST, tenant=tenant, is_eerste_telling=is_eerste)
        if form.is_valid():
            telling, fout = opslaan(request, tenant, user, form, kaslade)
            if telling is not None:
                # Naar de vastgelegde telling, niet terug naar het telscherm: dat
                # opent meteen een nieuwe, lege periode vanaf dit moment en meldde
                # dan "geen contante verkopen", net nadat de la geteld was.
                messages.success(request, gettext("Telling vastgelegd."))
                return redirect("kastelling-detail", telling_id=telling.pk)
            messages.error(request, fout)
    else:
        form = KastellingForm(
            tenant=tenant,
            is_eerste_telling=is_eerste,
            initial={"vorige_telling_id": vorige_id},
        )

    return render(request, "kassa/kastelling.html", scherm_context(tenant, form, kaslade))


def opslaan(
    request: HttpRequest,
    tenant: Tenant,
    user: User,
    form: KastellingForm,
    kaslade: Kaslade | None = None,
) -> tuple[Kastelling | None, str]:
    """Sla de telling op; returnt de telling, of een melding als de service hem weigert.

    Publiek om dezelfde reden als `scherm_context`: beide schillen lopen hierdoor,
    zodat er nooit een tweede opslagpad ontstaat.
    """
    instellingen, _ = KassaSettings.objects.get_or_create(tenant=tenant)
    vorige = _vorige_telling(tenant, form.cleaned_data.get("vorige_telling_id"))
    try:
        telling = sla_telling_op(
            tenant=tenant,
            actor=user,
            geteld_op=timezone.now(),
            coupures=form.cleaned_coupures(),
            bankafdracht=form.cleaned_bankafdracht(),
            reden=form.cleaned_data.get("reden", ""),
            meldgrens=instellingen.kassatelling_meldgrens,
            verwacht_vanaf_moment=vorige.geteld_op if vorige is not None else None,
            startbedrag=form.cleaned_data.get("startbedrag"),
            beginmoment=form.cleaned_beginmoment(),
            request=request,
            kaslade=kaslade,
        )
    except (KastellingKettingError, ValueError) as fout:
        return None, str(fout)
    return telling, ""


PER_PAGINA = 25


def detail_context(telling: Kastelling) -> dict[str, Any]:
    """Wat een opgeslagen telling nodig heeft om zichzelf te tonen.

    `boven_grens` is het echte oordeel, uit de bevroren meldgrens van de telling
    zelf. Niet afleiden uit "is er een reden ingevuld": een reden mag ook onder de
    grens, en dan zou een kloppende telling bij het terugkijken rood staan.
    """
    return {
        "telling": telling,
        "regels": telling_regels(telling),
        "boven_grens": abs(telling.verschil) > telling.meldgrens,
    }


def telling_regels(telling: Kastelling) -> list[dict[str, Any]]:
    """De vijftien coupures van een telling met hun regelbedrag, in telvolgorde.

    Leest uitsluitend het bevroren `coupures`-veld en rekent er alleen de
    vermenigvuldiging bij; er wordt niets opnieuw uit orders afgeleid.
    """
    regels: list[dict[str, Any]] = []
    for sleutel in COUPURE_SLEUTELS:
        aantal = int(telling.coupures.get(sleutel, 0) or 0)
        regels.append(
            {
                "label": COUPURE_LABELS_SCHERM[sleutel],
                "aantal": aantal,
                "bedrag": coupures_naar_euro({sleutel: aantal}),
            }
        )
    return regels


def lijst_context(tenant: Tenant, request: HttpRequest) -> dict[str, Any]:
    """De gepagineerde lijst met eerdere tellingen, gedeeld door beide schillen."""
    paginator = Paginator(eerdere_tellingen(tenant), PER_PAGINA)
    pagina = paginator.get_page(KastellingLijstForm(request.GET).page_number)
    return {"page_obj": pagina, "tellingen": pagina.object_list, "totaal": paginator.count}


def haal_telling(tenant: Tenant, telling_id: int) -> Kastelling:
    """Een telling van deze bakkerij, of 404.

    Een id van een andere tenant geeft dus 404 en geen 403: dat zou verklappen
    dat het record bestaat.
    """
    telling: Kastelling = get_object_or_404(Kastelling.objects.for_tenant(tenant), pk=telling_id)
    return telling


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("kastelling")
@require_http_methods(["GET"])
def kastelling_lijst(request: HttpRequest) -> HttpResponse:
    """Eerdere tellingen op de kassa-host."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect(_LOGIN_PATH)
    return render(request, "kassa/kastelling_lijst.html", lijst_context(tenant, request))


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("kastelling")
@require_http_methods(["GET"])
def kastelling_detail(request: HttpRequest, telling_id: int) -> HttpResponse:
    """Een opgeslagen telling teruglezen op de kassa-host; nooit herberekenen."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect(_LOGIN_PATH)
    telling = haal_telling(tenant, telling_id)
    return render(request, "kassa/kastelling_detail.html", detail_context(telling))


def pdf_respons(telling: Kastelling, tenant: Tenant) -> HttpResponse:
    """De telling als PDF, direct terug en nooit op media opgeslagen."""
    from kassa.pdfs.kastelling import genereer_kastelling_pdf

    bestandsnaam = (
        f"kassatelling-{telling.periode_start.isoformat()}-{telling.periode_eind.isoformat()}.pdf"
    )
    from core.language_policy import resolve_interactive_language

    # Gedeeld bewijsstuk: tenantstandaard, nooit de taal van de medewerker (COMMIT_85).
    taal = resolve_interactive_language(tenant)
    respons = HttpResponse(
        genereer_kastelling_pdf(telling, tenant, language=taal), content_type="application/pdf"
    )
    respons["Content-Disposition"] = f'inline; filename="{bestandsnaam}"'
    return respons


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("kastelling")
@require_http_methods(["GET"])
def kastelling_pdf(request: HttpRequest, telling_id: int) -> HttpResponse:
    """De PDF van een telling, op de kassa-host."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect(_LOGIN_PATH)
    return pdf_respons(haal_telling(tenant, telling_id), tenant)
