"""Tafelplan-service: de zaal tekenen en aan een tafel bestellen (horeca-prototype).

Anders dan ``held_cart`` (een los kladje zonder omzet) hangt aan een tafel een
echte ``Order``. Daardoor lopen bijbestellen, het openstaande saldo en het
afrekenen over het bestaande order-pad in plaats van over een tweede,
parallelle boekhouding.

Waarheids-contract:

- ``save_floor_plan`` is de enige weg waarlangs tafels ontstaan, verschuiven of
  verdwijnen. Een **bezette** tafel wordt nooit verwijderd (fail-closed): eerst
  afrekenen, dan pas van het plan halen.
- ``open_table`` maakt de tafel-order met ``payment_method="not_paid"``. Dat is
  bewust: die methode staat niet in ``REVENUE_PAYMENT_METHODS``, dus een lopende
  tafel telt nooit mee in de dagomzet of de boekhouding. Pas het afrekenen zet
  de echte methode (contant of pin) en de omzet.
- ``settle_table`` rekent af wat er nog **openstaat**. Normaal is dat het hele
  ordertotaal; heeft een gast al gesplitst betaald, dan alleen de rest. Het
  bedrag op de tafel (``table_state``) is om dezelfde reden het openstaand
  saldo, niet het ordertotaal.
- Elke tafel-actie is een gebruikersactie en schrijft ``log_activity``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.translation import gettext, pgettext

from core.models.audit_log import ActorType
from core.services.activity_log import log_activity
from kassa.models import KassaSettings, KassaTrustedDevice, Table
from kassa.services import kassaprint
from kassa.services.betaalde_delen import betaalde_delen
from kassa.services.checkout import effective_free_amount_cap
from kassa.services.kaslade_betaling import leg_la_vast
from kassa.services.tafel_opslaan import upsert_table
from kassa.services.tafel_voldaan import bonnen_na_voldaan
from kassa.services.verkoper import markeer_verkoper
from orders.models import Order, OrderLine
from orders.services.counter_order import create_counter_order
from orders.services.order_status import OrderStatusService

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant

_TARGET_TYPE = "table"
# Statussen waarin een bestelling niet meer af te rekenen valt; de tafel moet dan
# vrijgegeven worden.
NIET_AFREKENBAAR = frozenset({"completed", "cancelled", "refunded"})
# Hoeveel regels een tegel in de kolom "Open tafels" laat zien voor "+N meer".
REGELS_KORT_MAX = 4
Toestel = KassaTrustedDevice | None  # het kassatoestel bepaalt de vaste printer


class TableError(Exception):
    """Deze tafel-actie mag niet (fail-closed; wordt een nette 400/409)."""


def list_tables(*, tenant: Tenant) -> list[Table]:
    """Alle tafels van de tenant, met de lopende bestelling erbij geladen.

    Vast aantal queries, ongeacht hoeveel tafels er open staan: de kolom "Open
    tafels" en de plattegrond lezen deze lijst elke 30 seconden, en per tafel de
    regels en de betalingen ophalen zou dat een N+1 maken. De regels dragen hun
    product mee voor ``regels_kort``; de betalingen voor ``amount_paid``.
    """
    return list(
        Table.objects.for_tenant(tenant)
        .filter(is_balie=False)
        .select_related("current_order")
        .prefetch_related(
            Prefetch(
                "current_order__lines",
                queryset=OrderLine.objects.select_related("product"),
            ),
            "current_order__payments",
        )
    )


def table_state(table: Table) -> dict[str, Any]:
    """De weergave-staat van een tafel: plek, vorm en wat er open staat.

    ``stil_minuten`` is hoelang er niets meer aan de tafel gebeurd is, gemeten
    vanaf de laatste wijziging van de bestelling (openen of bijbestellen). De
    kassa tekent daar de ring omheen mee: hoe langer stil, hoe voller.
    """
    order = table.current_order
    return {
        "id": table.pk,
        "naam": table.naam,
        "pos_x": table.pos_x,
        "pos_y": table.pos_y,
        "shape": table.shape,
        "seats": table.seats,
        "color": table.color,
        "size_x": table.size_x,
        "size_y": table.size_y,
        "ruimte": table.ruimte,
        "bezet": order is not None,
        "order_id": order.pk if order is not None else None,
        # Wat er nog moet komen, niet wat de rekening ooit was: na een
        # deelbetaling is het openstaand saldo het bedrag dat je afrekent.
        "bedrag": str(order.outstanding_balance) if order is not None else "0.00",
        "totaal": str(order.total) if order is not None else "0.00",
        "al_betaald": str(order.amount_paid) if order is not None else "0.00",
        "betalingen": betaalde_delen(order),
        "is_balie": table.is_balie,
        "regels": len(order.lines.all()) if order is not None else 0,
        "regels_kort": _regels_kort(order),
        "stil_minuten": _stil_minuten(table),
        "afrekenbaar": _is_afrekenbaar(order),
    }


def _regels_kort(order: Order | None) -> list[str]:
    """De eerste regels van een tafel als korte tekst, voor de tegel in de kolom.

    Vier regels passen op een tegel; wat er meer is wordt "+N meer", zodat de
    bediening ziet dat er nog iets onder zit zonder de tafel te openen.
    ``order.lines.all()`` benut de prefetch uit :pyfunc:`list_tables`.
    """
    if order is None:
        return []
    lijst = list(order.lines.all())
    kort = [
        f"{line.quantity}x {line.product.name if line.product else (line.line_description or 'vrij bedrag')}"
        for line in lijst[:REGELS_KORT_MAX]
    ]
    if len(lijst) > REGELS_KORT_MAX:
        kort.append(f"+{len(lijst) - REGELS_KORT_MAX} meer")
    return kort


def _stil_minuten(table: Table) -> int:
    """Hele minuten sinds er voor het laatst aan deze tafel besteld is.

    Leest het eigen veld op de tafel en niet de order-tijd: die verspringt ook
    bij een statuswissel of een boekhoud-reparatie, en dan zou de ring liegen.
    """
    if table.current_order_id is None:
        return 0
    sinds = table.last_order_at or (table.current_order.updated_at if table.current_order else None)
    if sinds is None:
        return 0
    return max(0, int((timezone.now() - sinds).total_seconds() // 60))


def _status_in_zin(order: Order) -> str:
    """De status van een niet meer afrekenbare bestelling, als woord in een zin."""
    if order.status == "completed":
        return pgettext("bestelstatus in zin", "afgerond")
    if order.status == "cancelled":
        return pgettext("bestelstatus in zin", "geannuleerd")
    if order.status == "refunded":
        return pgettext("bestelstatus in zin", "terugbetaald")
    if order.status == "failed":
        return pgettext("bestelstatus in zin", "betaling mislukt")
    return str(order.get_status_display()).lower()


def _is_afrekenbaar(order: Order | None) -> bool:
    """Of deze bestelling nog afgerekend kan worden.

    Een order die buiten de kassa om is afgerond, geannuleerd of terugbetaald,
    kan dat niet meer; de tafel moet dan vrijgegeven worden in plaats van
    afgerekend.
    """
    return order is not None and order.status not in NIET_AFREKENBAAR


def save_floor_plan(*, tenant: Tenant, actor: User, tafels: list[dict[str, Any]]) -> list[Table]:
    """Sla de getekende zaal op: toevoegen, verplaatsen, hernoemen, verwijderen.

    De lijst is de volledige plattegrond: wat er niet in staat wordt verwijderd.
    Een bezette tafel weghalen weigert de service (``TableError``).
    """
    with transaction.atomic():
        # Een balierekening staat niet op het plan en mag er dus ook niet van verdwijnen.
        tekenbaar = Table.objects.for_tenant(tenant).filter(is_balie=False)
        bestaand = {t.pk: t for t in tekenbaar.select_for_update()}
        # Eerst opruimen, dan pas plaatsen: zo botst een hernoemde tafel niet met
        # de naam van een tafel die in dezelfde beweging van het plan verdwijnt.
        _verwijder_weggelaten(bestaand=bestaand, gezien=_gehouden_ids(tafels, bestaand))

        bewaard = [upsert_table(tenant=tenant, rij=rij, bestaand=bestaand) for rij in tafels]

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafelplan_opgeslagen",
            target_type=_TARGET_TYPE,
            target_id=0,
            target_label=f"{len(bewaard)} tafel(s)",
        )
    return bewaard


def _gehouden_ids(tafels: list[dict[str, Any]], bestaand: dict[int, Table]) -> set[int]:
    """Welke bestaande tafels het plan behoudt: op meegestuurd id of op naam."""
    ids = {int(rij["id"]) for rij in tafels if rij.get("id") is not None}
    namen = {str(rij["naam"]).lower() for rij in tafels}
    return ids | {pk for pk, table in bestaand.items() if table.naam.lower() in namen}


def _verwijder_weggelaten(*, bestaand: dict[int, Table], gezien: set[int]) -> None:
    """Verwijder de tafels die niet meer op het plan staan; bezet weigert."""
    for pk in list(bestaand):
        if pk in gezien:
            continue
        table = bestaand[pk]
        if table.is_bezet:
            raise TableError(
                gettext("%(naam)s heeft een lopende bestelling; reken eerst af.")
                % {"naam": table.naam}
            )
        table.delete()
        del bestaand[pk]


def _lock_table(*, tenant: Tenant, table_id: int) -> Table:
    """Haal een tafel tenant-gescoopt op met rij-lock, of ``TableError``."""
    table: Table | None = (
        Table.objects.select_for_update().for_tenant(tenant).filter(pk=table_id).first()
    )
    if table is None:
        raise TableError(gettext("Onbekende tafel."))
    return table


def open_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    lines: list[dict[str, Any]],
    idempotency_key: UUID | None = None,
    toestel: Toestel = None,
) -> Order:
    """Open een tafel: maak de eerste bestelling en zet de tafel op bezet.

    Een tafel die al bezet is weigert (``TableError``); bijbestellen loopt via
    :pyfunc:`add_lines_to_table`.
    """
    if not lines:
        raise TableError(gettext("Geen regels om aan de tafel te zetten."))

    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        if table.is_bezet:
            raise TableError(gettext("%(naam)s is al bezet.") % {"naam": table.naam})

        order = create_counter_order(
            tenant=tenant,
            lines=lines,
            idempotency_key=idempotency_key or uuid4(),
            payment_method="not_paid",
            free_amount_cap=cap,
        )
        # Zolang de tafel loopt hoort deze bestelling niet in de bakkerslijst of
        # het productie-overzicht; het afrekenen zet de vlag weer uit.
        # tenant-unscoped: eigen order, net binnen deze tenant aangemaakt
        Order.objects.filter(pk=order.pk).update(at_open_table=True)
        order.at_open_table = True
        table.current_order = order
        table.last_order_at = timezone.now()
        table.save(update_fields=["current_order", "last_order_at", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_geopend",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number})",
        )
    kassaprint.na_bestellen(
        tenant=tenant, order=order, kop=table.naam, actor=actor, apparaat=toestel
    )
    return order


def _weiger_bij_geld_onderweg(*, table: Table, order: Order) -> None:
    """De rekening bevriest zolang er een betaling loopt.

    Verandert de rekening tussen het starten en het binnenkomen van een betaling,
    dan klopt het bedrag op het apparaat niet meer met wat er openstaat. Contant
    afrekenen naast een lopende QR zou dubbel innen.

    Lazy import: tafel_betalen leunt op deze module, dus andersom kan alleen
    binnen de functie.
    """
    from kassa.services.tafel_betalen import lopende_betaling_naam

    naam = lopende_betaling_naam(order)
    if naam is not None:
        raise TableError(
            gettext("Er loopt een %(betaling)s op %(naam)s; wacht die af of breek hem af.")
            % {"betaling": naam, "naam": table.naam}
        )


def add_lines_to_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    toestel: Toestel = None,
) -> dict[str, Any]:
    """Bestel bij op een lopende tafel. Hergebruikt de kassa-upsell.

    De tafel blijft de hele tijd bestaan en bezet: anders dan bij een kladje
    hoeft er niets teruggeladen of opnieuw opgeslagen te worden.
    """
    from kassa.services.upsell import add_upsell_lines

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    lopend = table.current_order
    if lopend is None:
        raise TableError(gettext("%(naam)s is vrij; open de tafel eerst.") % {"naam": table.naam})
    _weiger_bij_geld_onderweg(table=table, order=lopend)

    result = add_upsell_lines(
        tenant=tenant,
        order_id=lopend.pk,
        lines=lines,
        idempotency_key=idempotency_key,
        actor=actor,
        fulfilment_types=("counter",),
    )
    Table.objects.for_tenant(tenant).filter(pk=table.pk).update(last_order_at=timezone.now())
    log_activity(
        tenant=tenant,
        actor=actor,
        action="tafel_bijbesteld",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({len(lines)} regel(s))",
    )
    kassaprint.na_bestellen(
        tenant=tenant, order=lopend, kop=table.naam, actor=actor, apparaat=toestel
    )
    return result


def _lock_table_lezend(*, tenant: Tenant, table_id: int) -> Table:
    """Tafel tenant-gescoopt ophalen zonder lock (de order-lock zit in upsell)."""
    table: Table | None = Table.objects.for_tenant(tenant).filter(pk=table_id).first()
    if table is None:
        raise TableError(gettext("Onbekende tafel."))
    return table


def tenant_heeft_terminal(*, tenant: Tenant) -> bool:
    """Of deze bakkerij een gekoppelde pinterminal heeft."""
    from payments.models import MollieTerminal

    heeft: bool = MollieTerminal.objects.for_tenant(tenant).exists()
    return heeft


def start_pin_for_table(
    *,
    tenant: Tenant,
    table_id: int,
    device: KassaTrustedDevice,
    webhook_url: str,
    idempotency_key: UUID,
    amount: Decimal | None = None,
) -> tuple[Order, Decimal]:
    """Start een pinterminal-betaling voor wat er nog openstaat, of een deel (``amount``).

    Het geld loopt hiermee echt over de terminal, net als bij een afhaal-order:
    ``create_pos_payment`` maakt een openstaande betaling en pas de webhook zet
    hem op betaald. De tafel wordt dan door
    :func:`finish_table_after_payment` vrijgegeven, ook als de tablet intussen is
    weggeklikt.

    Weigert een tafel zonder lopende bestelling of met een bestelling die niet
    meer open staat (fail-closed).
    """
    # Laat importeren: tafel_betalen leunt op deze module, dus andersom kan alleen
    # binnen de functie. De grendel hoort daar thuis, bij de andere betaalwegen.
    from kassa.services.tafel_betalen import PIN, deelbedrag, weiger_bij_andere_betaling
    from payments.services_terminal import create_pos_payment

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    order = table.current_order
    if order is None:
        raise TableError(
            gettext("%(naam)s is vrij; er valt niets af te rekenen.") % {"naam": table.naam}
        )
    if not _is_afrekenbaar(order):
        raise TableError(
            gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": table.naam}
        )
    # Een tafel betaalt met een ding tegelijk; anders kan de gast twee keer
    # betalen voordat de eerste webhook binnen is.
    weiger_bij_andere_betaling(table=table, order=order, weg=PIN)

    openstaand = order.outstanding_balance
    if openstaand <= 0:
        raise TableError(gettext("De rekening van %(naam)s is al voldaan.") % {"naam": table.naam})

    payment = create_pos_payment(
        order=order,
        device=device,
        webhook_url=webhook_url,
        idempotency_key=idempotency_key,
        amount=deelbedrag(openstaand, amount),
    )
    log_activity(
        tenant=tenant,
        actor=device.user,
        action="tafel_pin_gestart",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({order.order_number}, EUR {payment.amount})",
    )
    return order, payment.amount


def finish_table_after_payment(order: Order) -> None:
    """Boek de betaling en geef de tafel vrij nadat de bestelling extern is voldaan.

    Aangeroepen vanuit de webhook-afronding van een toonbankbestelling: het geld
    is binnen en de order staat op afgerond, dus de tafel hoort weer vrij te zijn.
    Werkt ook als de kassa-tablet intussen is weggeklikt. No-op als er geen tafel
    aan deze bestelling hangt.

    Zet daarbij de betaalmethode om van ``not_paid`` naar de methode waarmee er
    daadwerkelijk betaald is. Dat is geen formaliteit: de dagomzet selecteert op
    betaalmethode en kent ``not_paid`` niet, dus zonder deze stap zou een tafel
    die over de pinterminal betaalt helemaal buiten de omzet en de boekhouding
    vallen.

    Pin en QR worden allebei ``mollie`` en niet ``pin``: een POS-betaling settelt
    via de Mollie-payout, dezelfde keuze als bij een afhaal-order
    (``kassa/services/pin_sale.py``). Lightning wordt ``bitcoin``, want dat geld
    komt niet via Mollie binnen en hoort in de boekhouding apart te staan.
    """
    # De order bepaalt de tafel: er is er hoogstens een, en die hoort per
    # definitie bij dezelfde bakkerij als de order zelf.
    table = Table.objects.filter(current_order=order).first()  # tenant-unscoped: via de order
    if table is None:
        return
    velden: dict[str, Any] = {"at_open_table": False}
    if order.payment_method == "not_paid":
        methode = _betaalde_methode(order)
        velden["payment_method"] = methode
        order.payment_method = methode
    # tenant-unscoped: dezelfde order waarvan de tafel zojuist is gevonden
    Order.objects.filter(pk=order.pk).update(**velden)
    table.current_order = None
    table.last_order_at = None
    table.save(update_fields=["current_order", "last_order_at", "updated_at"])
    log_activity(
        tenant=table.tenant,
        actor=None,
        action="tafel_afgerekend",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} ({order.order_number}, pinterminal)",
    )


def edit_table_lines(
    *, tenant: Tenant, actor: User, table_id: int, lines: list[dict[str, Any]]
) -> dict[str, Any]:
    """Corrigeer de regels van een lopende tafel: aantal aanpassen of eraf halen.

    ``lines`` is de lijst met regels die BLIJVEN (``{line_id, quantity}``); wat er
    niet in staat gaat eraf. Hergebruikt ``OrderEditService.update_order_lines``,
    dezelfde engine als de balie voor afhaal-orders, inclusief de dagomzet-correctie.

    Meestal is er aan een lopende tafel nog niets betaald en kan verlagen zonder
    terugbetaling. Heeft een gast al gesplitst betaald, dan is de ondergrens dat
    bedrag: lager zou geld terug moeten en dat pad bestaat hier niet. De service
    weigert dat aan de voordeur in plaats van de tafel klem te zetten.

    Fail-closed: alleen op een tafel met een bestelling die nog open staat, en
    elke regel moet bij die bestelling horen.
    """
    from orders.services.daily_revenue_correction import (
        handle_order_lines_changed_for_daily_revenue,
    )
    from orders.services.order_edit import OrderEditService
    from orders.services.order_edit_revenue import line_deltas

    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = table.current_order
        if order is None:
            raise TableError(
                gettext("%(naam)s is vrij; daar valt niets te wijzigen.") % {"naam": table.naam}
            )
        if not _is_afrekenbaar(order):
            raise TableError(
                gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": table.naam}
            )
        _weiger_bij_geld_onderweg(table=table, order=order)
        if not lines:
            raise TableError(
                gettext("Een tafel zonder regels bestaat niet; reken hem af of geef hem vrij.")
            )

        # De kassa wijzigt aantallen, geen prijzen: de opgeslagen stukprijs gaat
        # ongewijzigd mee, want update_order_lines verwacht hem.
        voor = list(order.lines.all())
        prijs_per_regel = {line.pk: line.unit_price_incl_vat for line in voor}
        updates: list[dict[str, Any]] = []
        for rij in lines:
            regel_id = int(rij["line_id"])
            if regel_id not in prijs_per_regel:
                raise TableError(gettext("Die regel hoort niet bij deze tafel."))
            updates.append(
                {
                    "line_id": regel_id,
                    "quantity": int(rij["quantity"]),
                    "price": prijs_per_regel[regel_id],
                }
            )

        OrderEditService().update_order_lines(
            order,
            updates,
            actor_user=actor,
            actor_type=ActorType.STAFF,
        )
        order.refresh_from_db()
        betaald = order.amount_paid
        if betaald > 0 and order.total < betaald:
            # Terugdraaien binnen dezelfde transactie: het alternatief is een
            # tafel met te veel betaald geld, en die is noch af te rekenen noch
            # vrij te geven.
            raise TableError(
                gettext(
                    "Er is al EUR %(bedrag)s betaald aan %(naam)s; "
                    "de rekening kan niet lager worden dan dat bedrag."
                )
                % {"bedrag": betaald, "naam": table.naam}
            )
        # Signed delta's, niet de voor-stand: de correctiehook boekt wat je
        # meegeeft er bovenop (zie order_edit_revenue.line_deltas voor hetzelfde pad).
        deltas = line_deltas(voor, order)
        if deltas:
            handle_order_lines_changed_for_daily_revenue(order, deltas)

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_regels_gewijzigd",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number}, EUR {order.total})",
        )
    return {"order_id": order.pk, "totaal": str(order.total), "regels": order.lines.count()}


def move_table(*, tenant: Tenant, actor: User, van_id: int, naar_id: int) -> Table:
    """Verhuis een lopend gezelschap naar een andere tafel.

    De bestelling blijft dezelfde; alleen de plek verandert. De doeltafel moet
    vrij zijn: twee gezelschappen op een tafel is samenvoegen, en dat is een
    andere handeling met andere gevolgen voor de rekening.
    """
    if van_id == naar_id:
        raise TableError(gettext("Dat is dezelfde tafel."))

    with transaction.atomic():
        # Altijd in dezelfde volgorde vergrendelen, anders kunnen twee kassa's
        # die elkaars tafels verhuizen op elkaar gaan wachten.
        eerst, tweede = sorted((van_id, naar_id))
        _lock_table(tenant=tenant, table_id=eerst)
        _lock_table(tenant=tenant, table_id=tweede)
        van = _lock_table_lezend(tenant=tenant, table_id=van_id)
        naar = _lock_table_lezend(tenant=tenant, table_id=naar_id)

        order = van.current_order
        if order is None:
            raise TableError(
                gettext("%(naam)s is vrij; er is niets te verhuizen.") % {"naam": van.naam}
            )
        if naar.is_bezet:
            raise TableError(
                gettext("%(naam)s is bezet; kies samenvoegen op de kaart, of een vrije tafel.")
                % {"naam": naar.naam}
            )

        naar.current_order = order
        naar.last_order_at = van.last_order_at or timezone.now()
        naar.save(update_fields=["current_order", "last_order_at", "updated_at"])
        van.current_order = None
        van.last_order_at = None
        van.save(update_fields=["current_order", "last_order_at", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_verhuisd",
            target_type=_TARGET_TYPE,
            target_id=naar.pk,
            target_label=f"{van.naam} naar {naar.naam} ({order.order_number})",
        )
    return naar


def add_tip_to_table(
    *, tenant: Tenant, actor: User, table_id: int, amount: Decimal, idempotency_key: UUID
) -> dict[str, Any]:
    """Zet een fooi op de rekening van een lopende tafel.

    De fooi gaat als vrije regel op de bestelling, met een eigen preset zodat het
    bedrag boekhoudkundig klopt: geen btw en een eigen grootboekrekening. Dat is
    bewust niet "het pinbedrag verhogen": de dagomzet rekent uit de regels, dus
    een fooi die alleen op de betaling zit is onzichtbaar in de omzet en leest
    bovendien als terug te geven geld.

    Zonder fooi-preset weigert de service (fail-closed): dan is niet vastgelegd
    op welke rekening de fooi hoort en zou hij stil als omzet landen.
    """
    from orders.models import FreeLinePreset

    preset = (
        FreeLinePreset.objects.for_tenant(tenant).active().filter(name__icontains="fooi").first()
    )
    if preset is None:
        raise TableError(
            gettext(
                "Er is nog geen fooi-knop ingesteld (vrije-verkoop preset 'Fooi' met 0 procent btw)."
            )
        )
    # De naam alleen is geen bewijs: een preset die "fooi" heet maar 9 procent
    # draagt laat het bedrag stil als btw-plichtige omzet landen. Fooi is geen
    # omzet, dus hier moet het tarief nul zijn.
    if preset.vat_category.rate != Decimal("0"):
        raise TableError(
            gettext("De fooi-knop staat op %(tarief)s procent btw; fooi hoort op nul.")
            % {"tarief": preset.vat_category.rate}
        )
    if amount <= 0:
        raise TableError(gettext("Een fooi moet groter dan nul zijn."))

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    fooi_order = table.current_order
    if fooi_order is None:
        raise TableError(
            gettext("%(naam)s is vrij; daar hoort geen fooi bij.") % {"naam": table.naam}
        )
    # Een fooi verhoogt het totaal; loopt er een betaling op het oude bedrag, dan
    # sluit de webhook de tafel af met het verschil onbetaald.
    _weiger_bij_geld_onderweg(table=table, order=fooi_order)

    from kassa.services.upsell import add_upsell_lines

    result = add_upsell_lines(
        tenant=tenant,
        order_id=fooi_order.pk,
        lines=[{"free_amount": amount, "preset_id": preset.pk, "description": preset.name}],
        idempotency_key=idempotency_key,
        actor=actor,
        fulfilment_types=("counter",),
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="tafel_fooi",
        target_type=_TARGET_TYPE,
        target_id=table.pk,
        target_label=f"{table.naam} (EUR {amount})",
    )
    return result


def split_pay_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    method: str,
    amount: Decimal,
    toestel: Toestel = None,
) -> dict[str, Any]:
    """Laat een gast zijn deel van de rekening betalen.

    Boekt een deelbetaling en laat de tafel staan zolang er nog iets openstaat.
    De betaling die het saldo op nul brengt rondt de bestelling af en geeft de
    tafel vrij, precies zoals een gewone afrekening.

    Met een pinterminal loopt pin over het apparaat, dus dan mag alleen contant
    gesplitst worden; anders zou de kassa naast de terminal om boeken.
    """
    from payments.counter_payment_service import (
        CounterPaymentError,
        record_counter_split_payment,
    )

    if method not in ("contant", "pin"):
        raise TableError(gettext("Onbekende betaalmethode."))
    if method == "pin" and tenant_heeft_terminal(tenant=tenant):
        raise TableError(gettext("Reken pin af via de pinterminal."))

    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = table.current_order
        if order is None:
            raise TableError(
                gettext("%(naam)s is vrij; er valt niets af te rekenen.") % {"naam": table.naam}
            )
        if not _is_afrekenbaar(order):
            raise TableError(
                gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": table.naam}
            )
        # Een deel contant aannemen terwijl er een QR loopt is dubbel innen: die
        # betaling komt daarna gewoon binnen op dezelfde rekening.
        _weiger_bij_geld_onderweg(table=table, order=order)

        try:
            record_counter_split_payment(order=order, method=method, amount=amount)
        except CounterPaymentError as exc:
            raise TableError(str(exc)) from exc

        order.refresh_from_db()
        rest = order.outstanding_balance
        klaar = rest <= 0
        if klaar:
            # tenant-unscoped: de order van deze tenant-gescoopte tafel
            Order.objects.filter(pk=order.pk).update(at_open_table=False)
            _naar_afgerond(order)
            table.current_order = None
            table.last_order_at = None
            table.save(update_fields=["current_order", "last_order_at", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_deelbetaling" if not klaar else "tafel_afgerekend",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=(
                f"{table.naam} ({order.order_number}, {method}, EUR {amount}"
                f"{', rest EUR ' + str(rest) if not klaar else ''})"
            ),
        )
    leg_la_vast(order, toestel)
    if klaar:
        markeer_verkoper(order, actor, toestel)
        bonnen_na_voldaan(
            table=table, order=order, actor=actor, toestel=toestel, contant=method == "contant"
        )
    return {
        "order_id": order.pk,
        "betaald": str(amount),
        "openstaand": str(rest),
        "klaar": klaar,
    }


def table_receipt(*, tenant: Tenant, actor: User, table_id: int, email: str = "") -> dict[str, Any]:
    """De bon van een lopende tafel: de regels op het scherm, en desgewenst gemaild.

    Hergebruikt de kanaal-onafhankelijke bon-service, dezelfde die de toonbank
    gebruikt. Zonder e-mailadres is dit alleen kijken; met adres gaat de bon de
    mailqueue in en wordt hij op de bestelling vastgelegd.
    """
    from orders.services.receipt import build_receipt_context, enqueue_receipt

    table = _lock_table_lezend(tenant=tenant, table_id=table_id)
    order = table.current_order
    if order is None:
        raise TableError(gettext("%(naam)s is vrij; er is geen bon.") % {"naam": table.naam})

    gemaild = False
    if email:
        order.receipt_email = email
        order.save(update_fields=["receipt_email", "updated_at"])
        gemaild = enqueue_receipt(order, email)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_bon_gemaild",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number})",
        )

    context = build_receipt_context(order)
    return {
        "tafel": table.naam,
        "order_number": order.order_number,
        "totaal": str(order.total),
        "openstaand": str(order.outstanding_balance),
        "regels": [
            {
                # line_id: de kassa stuurt hem terug bij het corrigeren van aantallen.
                "line_id": line.pk,
                "naam": line.product.name if line.product else (line.line_description or ""),
                "aantal": line.quantity,
                "bedrag": f"{line.display_total_incl_vat:.2f}",
                # Al naar keuken of bar (productiebon); de kassa zet er "In keuken" bij.
                "verzonden": 0 < line.quantity <= line.productie_verstuurd_aantal,
            }
            for line in order.lines.all()
        ],
        "btw": context.get("vat_breakdown", []),
        "gemaild": gemaild,
    }


def open_tables_overview(*, tenant: Tenant) -> list[dict[str, Any]]:
    """Alle tafels die nu openstaan, met bedrag en wachttijd.

    Voor de eigenaar die niet op de plattegrond wil kijken maar wil weten wat er
    nog uitstaat, en voor het afsluiten van de dag: een tafel die om sluitingstijd
    nog openstaat is geld dat nog geinde moet worden.
    """
    from kassa.services.balierekening import list_balie

    tafels = [t for t in list_tables(tenant=tenant) if t.is_bezet] + list_balie(tenant=tenant)
    tafels.sort(key=lambda t: t.last_order_at or timezone.now())
    return [
        {
            "naam": t.naam,
            # Zelfde maat als op de plattegrond: wat er nog moet komen, dus na
            # een deelbetaling het openstaand saldo en niet het ordertotaal.
            "bedrag": str(t.current_order.outstanding_balance) if t.current_order else "0.00",
            "stil_minuten": _stil_minuten(t),
            "order_number": t.current_order.order_number if t.current_order else "",
        }
        for t in tafels
    ]


def settle_table(
    *, tenant: Tenant, actor: User, table_id: int, method: str, toestel: Toestel = None
) -> Order:
    """Reken af wat er nog openstaat en geef de tafel weer vrij.

    Meestal is dat het hele ordertotaal. Heeft een gast al een deel betaald
    (``split_pay_table``), dan is het de rest: het openstaand saldo. Zonder die
    aftrek zou de kassa het volle bedrag nog een keer innen.

    De betaling loopt daarom altijd over ``record_counter_split_payment``, ook
    als er niets gesplitst is: die zet de betaalmethode op de bestelling zodra
    het saldo op nul staat, en dat is precies wat hier gebeurt. Daarna gaat de
    order naar ``completed`` zodat de omzet op de juiste methode landt.
    """
    from payments.counter_payment_service import (
        CounterPaymentError,
        record_counter_split_payment,
    )

    if method not in ("contant", "pin"):
        raise TableError(gettext("Onbekende betaalmethode."))
    # Handmatig "pin" boeken terwijl er een terminal hangt is precies hoe in juni
    # dubbele omzet ontstond: de klant pint op het apparaat en de kassa boekt er
    # nog eens bovenop. Wie een terminal heeft, rekent er ook over af.
    if method == "pin" and tenant_heeft_terminal(tenant=tenant):
        raise TableError(gettext("Reken pin af via de pinterminal."))

    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = table.current_order
        if order is None:
            raise TableError(
                gettext("%(naam)s is vrij; er valt niets af te rekenen.") % {"naam": table.naam}
            )
        if not _is_afrekenbaar(order):
            raise TableError(
                gettext("De bestelling van %(naam)s is al %(status)s; geef de tafel vrij.")
                % {"naam": table.naam, "status": _status_in_zin(order)}
            )
        # Contant aannemen terwijl er een QR of pin loopt is dubbel innen: die
        # betaling komt daarna gewoon binnen en de webhook sluit de tafel af.
        _weiger_bij_geld_onderweg(table=table, order=order)

        openstaand = order.outstanding_balance

        # tenant-unscoped: de order van deze tenant-gescoopte tafel
        Order.objects.filter(pk=order.pk).update(at_open_table=False)
        # Staat er niets meer open (alles al gesplitst betaald), dan is dit geen
        # betaling maar het afsluiten van een voldane rekening. Zou dit weigeren,
        # dan bleef de tafel bezet met een betaalde bestelling erop.
        if openstaand > 0:
            try:
                record_counter_split_payment(order=order, method=method, amount=openstaand)
            except CounterPaymentError as exc:
                raise TableError(str(exc)) from exc
        # De betaaldienst werkt zijn eigen gelockte kopie bij (payment_method);
        # zonder deze refresh geeft de service een verouderde order terug.
        order.refresh_from_db()
        _naar_afgerond(order)
        table.current_order = None
        table.last_order_at = None
        table.save(update_fields=["current_order", "last_order_at", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_afgerekend",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number}, {method})",
        )
    markeer_verkoper(order, actor, toestel)
    leg_la_vast(order, toestel)
    bonnen_na_voldaan(
        table=table, order=order, actor=actor, toestel=toestel, contant=method == "contant"
    )
    return order


def release_table(*, tenant: Tenant, actor: User, table_id: int) -> Table:
    """Maak een tafel vrij waarvan de bestelling niet meer open staat.

    De uitweg voor een tafel die vastloopt doordat zijn bestelling buiten de
    kassa om is afgerond, geannuleerd of terugbetaald. Een tafel met een lopende
    bestelling weigert (fail-closed): die moet je afrekenen, anders verdwijnt er
    geld uit beeld.
    """
    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = table.current_order
        if order is None:
            raise TableError(gettext("%(naam)s is al vrij.") % {"naam": table.naam})
        if _is_afrekenbaar(order):
            raise TableError(
                gettext("%(naam)s heeft een lopende bestelling; reken die eerst af.")
                % {"naam": table.naam}
            )

        # tenant-unscoped: de order van deze tenant-gescoopte tafel
        Order.objects.filter(pk=order.pk).update(at_open_table=False)
        table.current_order = None
        table.last_order_at = None
        table.save(update_fields=["current_order", "last_order_at", "updated_at"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_vrijgegeven",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number}, {order.status})",
        )
    return table


def _betaalde_methode(order: Order) -> str:
    """Waarmee deze bestelling betaald is, in de taal van de dagomzet.

    Bitcoin valt buiten Mollie. Een pin via een aanbieder met een eigen kenmerk (CCV) krijgt
    de betaalwijze van die aanbieder, zodat het geld niet in de Mollie-boekhouding landt.
    Pin via Mollie en QR settelen allebei via de Mollie-payout.
    """
    from payments.services_btcpay import BITCOIN_METHOD
    from payments.terminal_providers import provider_for_payment

    betaald = [p for p in order.payments.all() if p.status == "paid"]
    if any(p.method == BITCOIN_METHOD for p in betaald):
        return "bitcoin"
    for payment in betaald:
        if payment.pos_provider:
            provider = provider_for_payment(payment)
            if provider is not None:
                return provider.order_payment_method
    return "mollie"


def _naar_afgerond(order: Order) -> None:
    """Breng een betaalde tafel-order naar ``completed`` (bon, geen factuur)."""
    service = OrderStatusService()
    if order.status == "pending":
        service.transition(
            order, "processing", via="system", skip_auto_invoice=True, reason="Tafel afrekenen"
        )
    service.transition(order, "completed", via="system", reason="Tafel afrekenen")
