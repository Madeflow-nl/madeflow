"""Het oproeplog van de agent-ingang leesbaar maken voor de eigenaar (ADR-0018 Regel 6).

Alleen lezen. Elke regel vertaalt een ``AgentCallLog`` naar wat een bakker wil weten: wanneer,
welke sleutel, wat de AI-assistent deed, met welke bestellingen, en of het lukte. Vast aantal
queries per pagina: de bestellingen en voorstellen achter de ids worden per pagina in één keer
opgehaald.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from django.core.paginator import Page, Paginator
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from api.models import AgentCallLog, AgentToken, AgentVoorstel
from orders.models import Order

if TYPE_CHECKING:
    from core.models import Tenant

PER_PAGINA = 50

ACTIES: dict[str, str] = {
    "ping": gettext_noop("Verbinding getest"),
    "bestellingen_zoeken": gettext_noop("Bestellingen gezocht"),
    "bestelling_lezen": gettext_noop("Bestelling bekeken"),
    "producten_zoeken": gettext_noop("Producten gezocht"),
    "voorstel": gettext_noop("Wijziging voorgesteld"),
    "voorstel_uitvoeren": gettext_noop("Wijziging uitgevoerd"),
}
# Tools waarvan de ids voorstel-ids zijn; de rest draagt bestelling-ids.
VOORSTEL_TOOLS = frozenset({"voorstel", "voorstel_uitvoeren"})

UITKOMSTEN: dict[str, str] = {
    "gelukt": gettext_noop("Gelukt"),
    "geweigerd": gettext_noop("Geweigerd"),
    "sleutel": gettext_noop("Sleutel geweigerd"),
    "fout": gettext_noop("Fout"),
}


def uitkomst_van(status_code: int) -> str:
    """Status in bakkerstaal: gelukt, geweigerd (invoer of regel), sleutel geweigerd of fout."""
    if status_code < 300:
        return "gelukt"
    if status_code == 401:
        return "sleutel"
    if status_code < 500:
        return "geweigerd"
    return "fout"


@dataclass(frozen=True)
class Filters:
    sleutel_id: int | None = None
    tool: str = ""
    uitkomst: str = ""
    van: date | None = None
    tot: date | None = None


@dataclass
class Regel:
    tijd: datetime
    sleutel: str
    actie: str
    uitkomst: str
    uitkomst_label: str
    status_code: int
    duur_ms: int
    ip: str
    bestellingen: list[dict[str, Any]] = field(default_factory=list)


def lees_filters(data: Mapping[str, Any], tenant: Tenant) -> Filters:
    """Filters uit de schone formulierdata (``AgentLogFilterForm.bruikbaar``).

    Een sleutel van een andere tenant telt niet; dan zie je alles van de eigen tenant.
    """
    sleutel_id = data.get("sleutel")
    if (
        sleutel_id is not None
        and not AgentToken.objects.for_tenant(tenant).filter(pk=sleutel_id).exists()
    ):
        sleutel_id = None
    return Filters(
        sleutel_id=sleutel_id,
        tool=data.get("actie", ""),
        uitkomst=data.get("uitkomst", ""),
        van=data.get("van"),
        tot=data.get("tot"),
    )


def _queryset(tenant: Tenant, filters: Filters) -> Any:
    qs = AgentCallLog.objects.for_tenant(tenant).select_related("token")
    if filters.sleutel_id is not None:
        qs = qs.filter(token_id=filters.sleutel_id)
    if filters.tool:
        qs = qs.filter(tool=filters.tool)
    if filters.uitkomst == "gelukt":
        qs = qs.filter(status_code__lt=300)
    elif filters.uitkomst == "sleutel":
        qs = qs.filter(status_code=401)
    elif filters.uitkomst == "geweigerd":
        qs = qs.filter(status_code__gte=300, status_code__lt=500).exclude(status_code=401)
    elif filters.uitkomst == "fout":
        qs = qs.filter(status_code__gte=500)
    tz = timezone.get_current_timezone()
    if filters.van is not None:
        qs = qs.filter(tijd__gte=datetime.combine(filters.van, time.min, tzinfo=tz))
    if filters.tot is not None:
        qs = qs.filter(tijd__lte=datetime.combine(filters.tot, time.max, tzinfo=tz))
    return qs.order_by("-tijd", "-pk")


def pagina(tenant: Tenant, filters: Filters, nummer: Any = 1) -> tuple[Page[Any], list[Regel]]:
    """Eén pagina van het oproeplog van ``tenant``, nieuwste eerst."""
    pag = Paginator(_queryset(tenant, filters), PER_PAGINA).get_page(nummer)
    logs = list(pag.object_list)

    voorstel_ids = {i for log in logs if log.tool in VOORSTEL_TOOLS for i in log.ids}
    voorstel_order = dict(
        AgentVoorstel.objects.for_tenant(tenant)
        .filter(pk__in=voorstel_ids)
        .values_list("pk", "order_id")
    )
    order_ids = {
        voorstel_order.get(i) if log.tool in VOORSTEL_TOOLS else i for log in logs for i in log.ids
    } - {None}
    nummers = dict(
        Order.objects.for_tenant(tenant).filter(pk__in=order_ids).values_list("pk", "order_number")
    )

    regels = []
    for log in logs:
        ids = [voorstel_order.get(i) for i in log.ids] if log.tool in VOORSTEL_TOOLS else log.ids
        bestellingen = [
            {"id": oid, "nummer": nummers[oid]} for oid in dict.fromkeys(ids) if oid in nummers
        ]
        uitkomst = uitkomst_van(log.status_code)
        regels.append(
            Regel(
                tijd=log.tijd,
                sleutel=log.token.label if log.token else _("Onbekende sleutel"),
                actie=_(ACTIES[log.tool]) if log.tool in ACTIES else log.tool,
                uitkomst=uitkomst,
                uitkomst_label=_(UITKOMSTEN[uitkomst]),
                status_code=log.status_code,
                duur_ms=log.duur_ms,
                ip=log.ip or "",
                bestellingen=bestellingen,
            )
        )
    return pag, regels


def samenvatting_per_sleutel(tenant: Tenant, sleutel_ids: list[int]) -> dict[int, dict[str, int]]:
    """Per sleutel het aantal aanroepen en geweigerde aanroepen van de laatste 7 dagen (1 query)."""
    sinds = timezone.now() - timedelta(days=7)
    uit: dict[int, dict[str, int]] = {i: {"aanroepen": 0, "geweigerd": 0} for i in sleutel_ids}
    rijen = (
        AgentCallLog.objects.for_tenant(tenant)
        .filter(token_id__in=sleutel_ids, tijd__gte=sinds)
        .values("token_id")
        .annotate(aanroepen=Count("pk"), geweigerd=Count("pk", filter=Q(status_code__gte=300)))
    )
    for rij in rijen:
        uit[rij["token_id"]] = {"aanroepen": rij["aanroepen"], "geweigerd": rij["geweigerd"]}
    return uit
