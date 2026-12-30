"""Printopdrachten maken: productiebonnen, klantbon en de la (PLAN_BONPRINTERS C4, ADR-0024).

Elke functie maakt ``PrintJob``-rijen met de ESC/POS-bytes erin; een printbrug haalt ze op (C5).
Welke printer, beslist ``bonroute.printers_voor``. Wat niet geprint kan worden omdat er geen
printer voor is, komt terug in ``PrintUitkomst.zonder_printer`` zodat de kassa het meldt
(ADR-0024 Regel 1 en 6); er wordt nooit stil teruggevallen.

Idempotent: elke opdracht heeft een sleutel. Een productieregel onthoudt hoeveel stuks al op een
bon stonden (``productie_verstuurd_aantal``): bijbestellen van hetzelfde product verhoogt de
bestaande regel, en alleen het verschil gaat naar de printer.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.services.activity_log import log_activity
from kassa.models import KassaSettings
from kassa.models_bonprinter import BonPrinter, PrintJob
from kassa.services import escpos
from kassa.services.bonroute import printers_voor
from orders.models import OrderLine
from orders.services.receipt import build_receipt_context
from orders.utils import keuze_tekst

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice, ProductieSoort
    from orders.models import Order

LA = "La"
KLANTBON = "Klantbon"
CADEAUBON = "Cadeaubon"


@dataclass
class PrintUitkomst:
    jobs: list[PrintJob] = field(default_factory=list)
    zonder_printer: list[str] = field(default_factory=list)

    def voeg_toe(self, ander: PrintUitkomst) -> None:
        self.jobs += ander.jobs
        self.zonder_printer += [s for s in ander.zonder_printer if s not in self.zonder_printer]


def _job(
    tenant: Tenant,
    printer: BonPrinter,
    soort: str,
    sleutel: str,
    inhoud: bytes,
    order: Order | None,
) -> PrintJob:
    job, _ = PrintJob.objects.get_or_create(
        tenant=tenant,
        sleutel=sleutel[:120],
        defaults={"printer": printer, "soort": soort, "inhoud": inhoud, "order": order},
    )
    return job


def _nieuw(regel: OrderLine) -> int:
    return regel.quantity - regel.productie_verstuurd_aantal


def _bonregel(regel: OrderLine) -> escpos.BonRegel:
    product = regel.product
    gekozen = [o for o in (regel.selected_options or []) if o.get("name")]
    # Een keuze die met "Zonder" begint, staat in negatief op de productiebon (ADR-0025, K6).
    zonder = [str(o["name"])[6:].strip() for o in gekozen if _is_zonder(o)]
    opties = [keuze_tekst(o) for o in gekozen if not _is_zonder(o)]
    if regel.custom_text:
        opties.append(f'"{regel.custom_text}"')
    return escpos.BonRegel(
        aantal=_nieuw(regel),
        naam=product.name if product else (regel.line_description or ""),
        gang=product.gang if product else 1,
        opties=tuple(opties),
        zonder=tuple(zonder),
    )


def _is_zonder(optie: dict[str, Any]) -> bool:
    return str(optie.get("name", "")).lower().startswith("zonder ")


def _vingerafdruk(regels: list[OrderLine]) -> str:
    """Welke stuks deze bon draagt; dezelfde bijbestelling twee keer geeft dezelfde sleutel."""
    stand = ";".join(f"{r.pk}:{r.productie_verstuurd_aantal}-{r.quantity}" for r in regels)
    return hashlib.sha256(stand.encode()).hexdigest()[:20]


def _per_soort(regels: list[OrderLine]) -> list[tuple[ProductieSoort, list[OrderLine]]]:
    """Regels gegroepeerd per productiesoort, in volgorde van soort-id."""
    groepen: dict[int, tuple[ProductieSoort, list[OrderLine]]] = {}
    for regel in regels:
        soort = regel.product.productie_soort if regel.product else None
        if soort is None:
            continue
        groepen.setdefault(soort.pk, (soort, []))[1].append(regel)
    return [groepen[k] for k in sorted(groepen)]


def productiebonnen(
    *,
    tenant: Tenant,
    order: Order,
    apparaat: KassaTrustedDevice | None = None,
    kop: str = "",
    medewerker: str = "",
) -> PrintUitkomst:
    """Bar- en keukenbonnen voor de regels die nog niet verstuurd zijn, per soort."""
    # audit: geen gebruikersactie - volgt op bijbestellen of afrekenen, die zelf gelogd worden
    uitkomst = PrintUitkomst()
    with transaction.atomic():
        regels = list(
            OrderLine.objects.select_for_update(of=("self",))
            .filter(
                order=order,
                order__tenant=tenant,
                quantity__gt=F("productie_verstuurd_aantal"),
                product__productie_soort__isnull=False,
            )
            .select_related("product__productie_soort")
            .order_by("product__productie_soort_id", "id")
        )
        nu = timezone.now()
        verstuurd: list[int] = []
        for soort, groep_regels in _per_soort(regels):
            printers = printers_voor(tenant, soort, apparaat)
            if not printers:
                uitkomst.zonder_printer.append(soort.naam)
                continue
            bon = escpos.ProductieBon(
                soort=soort.naam,
                kop=kop,
                medewerker=medewerker,
                tijd=timezone.localtime(nu),
                regels=tuple(_bonregel(r) for r in groep_regels),
            )
            ids = _vingerafdruk(groep_regels)
            for printer in printers:
                inhoud = escpos.productiebon(bon, escpos.Profiel.van_printer(printer))
                sleutel = f"prod:{order.pk}:{soort.pk}:{ids}:{printer.pk}"
                uitkomst.jobs.append(_job(tenant, printer, soort.naam, sleutel, inhoud, order))
            verstuurd += [r.pk for r in groep_regels]
        OrderLine.objects.filter(order__tenant=tenant, pk__in=verstuurd).update(
            productie_verstuurd_aantal=F("quantity")
        )
    return uitkomst


def _klantbon_inhoud(order: Order) -> escpos.KlantBon:
    ctx: dict[str, Any] = build_receipt_context(order)
    return escpos.KlantBon(
        zaaknaam=ctx["bakkerij_naam"],
        bonnummer=ctx["order_number"],
        tijd=ctx["order_date"],
        regels=tuple(
            escpos.KlantRegel(
                int(r["quantity"]),
                r["name"],
                r["line_total"],
                tuple((k["tekst"], k["bedrag"]) for k in r.get("keuzes", [])),
            )
            for r in ctx["lines"]
        ),
        subtotaal_excl=ctx["subtotal_excl"],
        btw=ctx["vat"],
        totaal=ctx["total_incl"],
        betaalwijze=ctx["payment_label"],
        korting_label=ctx.get("korting_label", ""),
        korting_bedrag=ctx.get("korting_bedrag", ""),
        bon_saldi=_bon_saldi(order),
    )


def _bon_saldi(order: Order) -> tuple[tuple[str, str], ...]:
    """Per cadeaubon waarmee betaald is: de laatste vier tekens en wat er nog op staat."""
    if not order.tenant.gift_vouchers_enabled:
        return ()
    from vouchers.models import GiftVoucherMutation

    mutaties = (
        GiftVoucherMutation.objects.filter(
            tenant=order.tenant, order=order, kind=GiftVoucherMutation.Kind.REDEEM
        )
        .select_related("voucher")
        .order_by("pk")
    )
    bonnen = {m.voucher_id: m.voucher for m in mutaties}
    return tuple((bon.code_tail, f"{bon.balance:.2f}".replace(".", ",")) for bon in bonnen.values())


def cadeaubonnen(
    *,
    tenant: Tenant,
    order: Order,
    sleutel: str,
    apparaat: KassaTrustedDevice | None = None,
) -> PrintUitkomst:
    """De in deze verkoop verkochte cadeaubonnen, elk als eigen bon met QR, op de klantbon-printer.

    Altijd, ook als de klantbon op "vragen" of "nooit" staat: de cadeaubon is wat de klant koopt.
    ``sleutel`` maakt het idempotent; "opnieuw printen" geeft een nieuwe sleutel mee. De bytes
    bevatten de code: ``meld_resultaat`` wist ze zodra de bon geprint is.
    """
    uitkomst = PrintUitkomst()
    if not tenant.gift_vouchers_enabled or order.tenant_id != tenant.pk:
        return uitkomst
    from vouchers.services.issuance import vouchers_for_order

    bonnen = vouchers_for_order(order)
    if not bonnen:
        return uitkomst
    printers = printers_voor(tenant, None, apparaat)
    if not printers:
        uitkomst.zonder_printer.append(CADEAUBON)
        return uitkomst
    for bon in bonnen:
        inhoud = escpos.Cadeaubon(
            zaaknaam=tenant.name,
            bedrag=f"{bon.initial_amount:.2f}".replace(".", ","),
            code=bon.code,
            uitgegeven=timezone.localdate(bon.created_at),
            geldig_tot=bon.valid_until,
        )
        for printer in printers:
            uitkomst.jobs.append(
                _job(
                    tenant,
                    printer,
                    CADEAUBON,
                    f"cadeaubon:{sleutel}:{bon.pk}:{printer.pk}",
                    escpos.cadeaubon(inhoud, escpos.Profiel.van_printer(printer)),
                    order,
                )
            )
    return uitkomst


def klantbon(
    *,
    tenant: Tenant,
    order: Order,
    sleutel: str,
    apparaat: KassaTrustedDevice | None = None,
    la_open: bool = False,
) -> PrintUitkomst:
    """De klantbon op de klantbon-printer(s); met ``la_open`` gaat de la mee open.

    ``sleutel`` komt van de aanroeper: bij afrekenen de bestelling, bij "Bon printen" een nieuwe
    per druk op de knop. De la gaat op hooguit één printer open, de eerste met een la.
    """
    uitkomst = PrintUitkomst()
    printers = printers_voor(tenant, None, apparaat)
    if not printers:
        uitkomst.zonder_printer.append(KLANTBON)
        if la_open:
            uitkomst.voeg_toe(
                _la_job(tenant=tenant, apparaat=apparaat, sleutel=sleutel, order=order)
            )
        return uitkomst
    bon = _klantbon_inhoud(order)
    la_printer = next((p for p in printers if p.heeft_kassalade), None) if la_open else None
    for printer in printers:
        inhoud = escpos.klantbon(
            bon, escpos.Profiel.van_printer(printer), la_open=printer == la_printer
        )
        uitkomst.jobs.append(
            _job(tenant, printer, KLANTBON, f"klant:{sleutel}:{printer.pk}", inhoud, order)
        )
    if la_open and la_printer is None:
        uitkomst.voeg_toe(_la_job(tenant=tenant, apparaat=apparaat, sleutel=sleutel, order=order))
    return uitkomst


def _la_printer(tenant: Tenant, apparaat: KassaTrustedDevice | None) -> BonPrinter | None:
    """De printer met de la voor dit toestel: eerst die van de klantbon, anders elke actieve."""
    eigen = [p for p in printers_voor(tenant, None, apparaat) if p.heeft_kassalade]
    if eigen:
        return eigen[0]
    printer: BonPrinter | None = (
        BonPrinter.objects.for_tenant(tenant)
        .filter(actief=True, heeft_kassalade=True)
        .order_by("naam")
        .first()
    )
    return printer


def _la_job(
    *, tenant: Tenant, apparaat: KassaTrustedDevice | None, sleutel: str, order: Order | None
) -> PrintUitkomst:
    printer = _la_printer(tenant, apparaat)
    if printer is None:
        return PrintUitkomst(zonder_printer=[LA])
    inhoud = escpos.la_puls(escpos.Profiel.van_printer(printer))
    return PrintUitkomst(jobs=[_job(tenant, printer, LA, f"la:{sleutel}", inhoud, order)])


def la_openen(
    *, tenant: Tenant, actor: User, sleutel: str, apparaat: KassaTrustedDevice | None = None
) -> PrintUitkomst:
    """Knop "La open" op de kassa: alleen de puls, gelogd."""
    uitkomst = _la_job(tenant=tenant, apparaat=apparaat, sleutel=sleutel, order=None)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="kassalade_geopend",
        target_type="kassa_toestel",
        target_id=apparaat.pk if apparaat else None,
        target_label=apparaat.label if apparaat else "",
    )
    return uitkomst


def na_afrekenen(
    *,
    tenant: Tenant,
    order: Order,
    contant: bool,
    apparaat: KassaTrustedDevice | None = None,
    kop: str = "",
    medewerker: str = "",
) -> PrintUitkomst:
    """Alles wat bij afrekenen uit de printer komt, volgens de instellingen van de zaak.

    Productiebonnen voor wat nog niet verstuurd is; de klantbon bij "altijd" (bij "vragen" toont
    de kassa een knop); de la bij contant als de zaak dat wil, ook zonder klantbon.
    """
    instellingen = KassaSettings.objects.filter(tenant=tenant).first()
    klant_altijd = instellingen is not None and instellingen.klantbon_printen == "altijd"
    la = contant and (instellingen is None or instellingen.la_bij_contant)
    uitkomst = productiebonnen(
        tenant=tenant, order=order, apparaat=apparaat, kop=kop, medewerker=medewerker
    )
    sleutel = f"afgerekend:{order.pk}"
    if klant_altijd:
        uitkomst.voeg_toe(
            klantbon(tenant=tenant, order=order, sleutel=sleutel, apparaat=apparaat, la_open=la)
        )
    elif la:
        uitkomst.voeg_toe(_la_job(tenant=tenant, apparaat=apparaat, sleutel=sleutel, order=order))
    uitkomst.voeg_toe(cadeaubonnen(tenant=tenant, order=order, sleutel=sleutel, apparaat=apparaat))
    return uitkomst
