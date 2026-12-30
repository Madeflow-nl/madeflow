"""De rekenkern van de kassatelling: wat MadeFlow zelf aan contant geld verwacht.

Eén bron voor beide schillen (kassa-iPad en backoffice). De rekenregels staan in
``docs/features/kassatelling.md``; hier staan ze in code, nergens anders.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, QuerySet, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from core.constants import GIFT_VOUCHER_METHOD
from core.models import Tenant
from core.models.audit_log import AuditLog
from core.services.activity_log import log_activity
from kassa.models import Kaslade, Kastelling
from kassa.services.kastelling_bedragen import coupures_naar_euro
from kassa.services.kastelling_selectie import kasgeld_betalingen, kasgeld_teruggaven
from orders.models import Order
from payments.models import Refund

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest

NUL = Decimal("0.00")

# De audit-actie die `kassa/services/retour.py` schrijft bij een balie-retour.
# `Order.refunded_at` is hier geen bruikbaar spoor: dat veld wordt alleen door het
# Mollie-refund-pad gezet (`payments/refund_service.py`), niet door een contante
# retour aan de balie. De audit-regel is dus de enige plek waar het moment en de
# methode van een contante teruggave staan.
RETOUR_ACTIE = "kassa_retour"


def systeem_kasgeld(
    tenant: Tenant,
    vanaf_moment: datetime | None,
    tot_moment: datetime,
    kaslade: Kaslade | None = None,
) -> Decimal:
    """Wat er volgens MadeFlow tussen twee telmomenten in de la ging, netto.

    Waarheids-contract. Returnt altijd een ``Decimal``, ook bij een leeg tijdvak
    (dan ``Decimal("0.00")``, nooit ``None``), zodat een caller het zonder check
    bij een startbedrag mag optellen. Positief is geld erbij, en de uitkomst kan
    negatief zijn als er in het tijdvak meer terugbetaald is dan verkocht.

    Erin: de contante betalingen uit ``kasgeld_betalingen`` (tijdvak
    ``(vanaf_moment, tot_moment]``, op betaalmoment). Eraf: de contante
    teruggaven, langs de twee paden waarlangs geld de la verlaat.

    **Gesommeerd over ``Payment.amount``, niet over ``order.total``.** Een
    betaling weet wat er werkelijk over de toonbank ging; een order weet alleen
    wat de klant bij het bestellen koos, en dat veld wordt daarna nooit
    bijgewerkt. Op productie bleken alle 43 als ``cod`` gemarkeerde orders van
    Een bakkerij via Mollie betaald (1.259,25 euro, commit ``2ef65014e``): op
    het orderveld rekenen zou dat als contant boeken. Bovendien telt een
    bijbetaling of een gesplitste rekening zo voor precies het bedrag dat contant
    is voldaan, in plaats van voor de hele order of voor niets.

    Bewust **geen locatie-filter**. ``orders/services/daily_revenue.py``
    groepeert op ``order.pickup_location_id``, dat NULL kan zijn; op productie
    hangt sinds juni 1.577,84 euro aan de winkel en 1.529,43 euro aan geen
    enkele locatie. Per locatie rekenen mist dus ongeveer de helft van het geld.

    Drie vaste aggregaties, nooit een loop per dag of per betaling. De uitkomst is
    op de cent afgerond: een databank-som kan meer decimalen teruggeven dan een
    bedrag heeft, en dan zou het getal op het scherm afwijken van wat er straks
    in de telling staat.
    """
    # audit: geen gebruikersactie - leest alleen, muteert niets
    ontvangen = kasgeld_betalingen(tenant, vanaf_moment, tot_moment, kaslade).aggregate(
        som=Sum("amount")
    )["som"]
    teruggegeven = kasgeld_teruggaven(tenant, vanaf_moment, tot_moment, kaslade).aggregate(
        som=Sum("amount")
    )["som"]
    retouren = _contante_retouren(tenant, vanaf_moment, tot_moment, kaslade)
    return ((ontvangen or NUL) - (teruggegeven or NUL) - retouren).quantize(NUL)


def _contante_retouren(
    tenant: Tenant,
    vanaf_moment: datetime | None,
    tot_moment: datetime,
    kaslade: Kaslade | None = None,
) -> Decimal:
    """Wat er in het tijdvak contant is teruggegeven bij een volledige balie-retour.

    Dit is het andere teruggave-pad naast ``kasgeld_teruggaven``: een afgeronde
    kassa-verkoop die helemaal wordt teruggedraaid (``kassa/services/retour.py``).
    Dat pad schrijft geen ``Refund``-record, alleen een audit-regel, en zet ook
    ``Order.refunded_at`` niet (dat veld hoort bij het Mollie-pad,
    ``payments/refund_service.py``). De audit-regel is dus de enige plek waar het
    moment en de methode van zo'n teruggave staan.

    Het bedrag komt van de order zelf en niet uit de audit-regel: ``field_changes``
    bewaart het als string in JSON, en een som over een JSON-string is niet
    draagbaar tussen PostgreSQL en de test-database. Een teruggedraaide order is
    terminal, dus ``order.total`` is daar hetzelfde bedrag.

    Geen filter op betaalmethode: een pin-verkoop die contant wordt terugbetaald
    haalt net zo goed geld uit de la als een contante verkoop.
    """
    regels = AuditLog.objects.for_tenant(tenant).filter(
        action=RETOUR_ACTIE,
        field_changes__refund_methode="contant",
        timestamp__lte=tot_moment,
    )
    if vanaf_moment is not None:
        regels = regels.filter(timestamp__gt=vanaf_moment)

    orders = Order.objects.for_tenant(tenant).filter(pk__in=regels.values("target_id"))
    if kaslade is not None:
        orders = _retouren_in_la(orders, kaslade)
    som = orders.aggregate(som=Sum("total"))["som"]
    # Wat bij zo'n retour terug op een cadeaubon is gezet, kwam niet uit de la.
    op_bon = None
    if tenant.gift_vouchers_in_use:  # alleen dan kan er een bondeel zijn; anders geen query
        op_bon = Refund.objects.filter(
            payment__order__in=orders,
            status=Refund.STATUS_REFUNDED,
            metadata__method=GIFT_VOUCHER_METHOD,
        ).aggregate(som=Sum("amount"))["som"]
    bedrag: Decimal = ((som or NUL) - (op_bon or NUL)).quantize(NUL)
    return bedrag


def _retouren_in_la(orders: QuerySet[Order], kaslade: Kaslade) -> QuerySet[Order]:
    """De retour-orders van deze la: via de la van hun betalingen (PLAN_KASLADES).

    Een order zonder betaling in een andere la hoort bij de standaardla.
    """
    from kassa.services.kaslade_betaling import in_la
    from payments.models import Payment

    betalingen = Payment.objects.filter(order__in=orders)
    eigen = in_la(betalingen, kaslade).values("order_id")
    if not kaslade.standaard:
        return orders.filter(pk__in=eigen)
    elders = betalingen.exclude(pk__in=in_la(betalingen, kaslade).values("pk")).values("order_id")
    return orders.exclude(pk__in=elders)


def _tellingen(tenant: Tenant, kaslade: Kaslade | None) -> QuerySet[Kastelling]:
    """De ketting van deze la; tellingen van vóór de lades horen bij de standaardla (keuze 3a)."""
    qs: QuerySet[Kastelling] = Kastelling.objects.for_tenant(tenant)
    if kaslade is None:
        return qs
    if kaslade.standaard:
        return qs.filter(Q(kaslade=kaslade) | Q(kaslade__isnull=True))
    return qs.filter(kaslade=kaslade)


class KastellingKettingError(ValueError):
    """De ketting klopt niet: een telling die niet na de vorige telling ligt."""


def volgende_telling(
    tenant: Tenant, kaslade: Kaslade | None = None
) -> tuple[datetime | None, Decimal | None]:
    """Het vertrekpunt voor een nieuwe telling: ``(vanaf_moment, startbedrag)``.

    Waarheids-contract. ``vanaf_moment`` is het ``geteld_op`` van de laatste
    telling van deze tenant en is de ondergrens (exclusief) van het tijdvak.
    ``startbedrag`` is het ``restbedrag`` van diezelfde telling, de ketting-regel
    ``startbedrag(n+1) = restbedrag(n)`` uit ``docs/features/kassatelling.md``.

    Bij de allereerste telling van een tenant is er geen voorganger en komt er
    ``(None, None)`` uit: het scherm vraagt dan zelf om het startbedrag in plaats
    van het voor te vullen. ``None`` is hier dus geen fout maar een toestand.

    Alleen lezen, zonder slot. Voor het opslaan is dit niet genoeg: gebruik
    ``vergrendel_ketting`` binnen dezelfde transactie als de schrijfactie.
    """
    # audit: geen gebruikersactie - leest alleen, muteert niets
    vorige: Kastelling | None = _tellingen(tenant, kaslade).order_by("-geteld_op").first()
    if vorige is None:
        return None, None
    return vorige.geteld_op, vorige.restbedrag


def vergrendel_ketting(
    tenant: Tenant,
    geteld_op: datetime,
    verwacht_vanaf_moment: datetime | None,
    kaslade: Kaslade | None = None,
) -> Kastelling | None:
    """Grendel de ketting van deze tenant en geef de laatste telling terug.

    **Contract voor de caller**: aanroepen binnen het ``transaction.atomic()``-blok
    dat ook de nieuwe telling wegschrijft. Het slot loopt tot het einde van die
    transactie; roep je deze functie in een eigen transactie aan en schrijf je
    daarbuiten, dan wint het slot niets.

    Het slot ligt op de **tenant-rij**, niet op de vorige telling. Bij de
    allereerste telling van een tenant is er namelijk geen vorige rij om te
    vergrendelen, en juist dan kunnen twee gelijktijdige opslagen allebei
    "vorige = None" als vertrekpunt nemen en twee eerste schakels maken. De
    tenant-rij bestaat altijd en is per bakkerij het natuurlijke ankerpunt van de
    ketting. Zelfde gedachte als ``record_counter_payment``
    (``payments/counter_payment_service.py``), dat de order-rij grendelt zodat
    gelijktijdige registraties serialiseren.

    ``verwacht_vanaf_moment`` is het vertrekpunt dat de caller uit
    ``volgende_telling`` kreeg toen hij het scherm opbouwde. Binnen het slot
    wordt dat vergeleken met het werkelijke vertrekpunt. Wijkt het af, dan heeft
    iemand anders in de tussentijd een telling opgeslagen en wordt deze
    geweigerd. Dat is de enige manier om twee gelijktijdige eerste tellingen te
    scheiden: zonder voorganger is er geen rij om over te struikelen, en zouden
    ze allebei "vorige = None" als vertrekpunt nemen en de la twee keer tellen.

    Fail-closed: een ``geteld_op`` die niet strikt na de vorige telling ligt
    raiset eveneens ``KastellingKettingError``. Nooit stil corrigeren naar de
    vorige waarde, want dan zou een verkeerd ingestelde klok een tijdvak
    onzichtbaar inkorten en het verschil bij de volgende telling laten opduiken.
    """
    # audit: geen gebruikersactie - neemt alleen een slot, de caller muteert
    Tenant.objects.select_for_update().get(pk=tenant.pk)
    vorige: Kastelling | None = _tellingen(tenant, kaslade).order_by("-geteld_op").first()
    werkelijk_vanaf = vorige.geteld_op if vorige is not None else None
    if werkelijk_vanaf != verwacht_vanaf_moment:
        raise KastellingKettingError(
            _(
                "Er is inmiddels een andere telling opgeslagen. Ververs het scherm "
                "en tel de kassalade opnieuw, anders klopt het tijdvak niet."
            )
        )
    if vorige is not None and geteld_op <= vorige.geteld_op:
        raise KastellingKettingError(
            _("Telmoment %(telmoment)s ligt niet na de vorige telling (%(vorige)s).")
            % {
                "telmoment": f"{geteld_op:%d-%m-%Y %H:%M}",
                "vorige": f"{vorige.geteld_op:%d-%m-%Y %H:%M}",
            }
        )
    return vorige


def sla_telling_op(
    *,
    tenant: Tenant,
    actor: User | None,
    geteld_op: datetime,
    coupures: dict[str, int],
    bankafdracht: Decimal,
    reden: str,
    meldgrens: Decimal,
    verwacht_vanaf_moment: datetime | None,
    startbedrag: Decimal | None = None,
    beginmoment: datetime | None = None,
    request: HttpRequest | None = None,
    kaslade: Kaslade | None = None,
) -> Kastelling:
    """Leg een telling vast: de vier rekenregels toepassen en het antwoord bevriezen.

    Waarheids-contract. Bij succes staat er een nieuwe ``Kastelling``-rij en is
    die af: alle zeven bedragen zijn bevroren en worden nooit meer herrekend.
    Bij elke afwijzing is er niets geschreven (alles in een transactie).

    De vier regels, woordelijk uit ``docs/features/kassatelling.md``::

        verwacht_in_la   = startbedrag + systeem_kasgeld
        verschil         = totaal_geteld - verwacht_in_la
        restbedrag       = totaal_geteld - bankafdracht
        startbedrag(n+1) = restbedrag(n)

    De meldgrens gaat mee de telling in, niet alleen de uitkomst: wie later
    terugkijkt moet kunnen zien of dit verschil destijds gemeld moest worden,
    ook als de bakkerij haar grens intussen heeft verzet.

    Waarom bevriezen: het systeembedrag wordt gesommeerd over orders die daarna
    nog bewerkt, gesplitst of geannuleerd kunnen worden. Zou het scherm
    herberekenen, dan gaf een afgesloten telling met terugwerkende kracht een
    ander antwoord en was het verschil dat iemand die avond verklaarde er een
    week later niet meer. Zelfde reden als ``sourcing.MassabalansArchief``.

    ``startbedrag`` en ``beginmoment`` tellen alleen bij de allereerste telling van
    een tenant; daarna komen ze uit de ketting (het ``restbedrag`` en het
    ``geteld_op`` van de vorige telling) en wordt een meegegeven waarde genegeerd.
    Zo kan het scherm de ketting niet doorbreken.

    Bij die eerste telling zijn ze allebei **verplicht**, en dat is een fix, geen
    detail. De eerste schakel van een ketting wordt met de hand gezet, en een
    beginstand is een bedrag *plus* een moment. Zonder dat moment telt
    ``systeem_kasgeld`` het hele verleden mee: gemeten op productie zou de eerste
    telling van een bakkerij dan 3.172,00 euro aan contante betalingen sinds
    9 juni opvoeren, tegen een la met ongeveer 155 euro erin, en meteen om een
    reden vragen voor een verschil van drie mille dat niets betekent. Met het
    beginmoment op de laatste telling uit het oude appje is dat verschil nul.

    Fail-closed vangnet naast ``KastellingForm`` (ADR-0002 regel 2): een
    bankafdracht hoger dan het getelde totaal en een verschil boven de meldgrens
    zonder reden worden hier nog een keer geweigerd. **Boven** de meldgrens is
    strikt: een verschil dat er precies gelijk aan is mag zonder reden door, zodat
    een meldgrens van nul niet elke kloppende telling meldingsplichtig maakt.

    Raises:
        KastellingKettingError: als de ketting verschoven is of ``geteld_op``
            niet na de vorige telling ligt.
        ValueError: bij een bankafdracht boven het getelde totaal, een verschil
            boven de meldgrens zonder reden, een eerste telling zonder
            startbedrag of beginmoment, of een beginmoment na het telmoment.
    """
    # 40-regel-marker: de vier rekenregels, twee vangnetten en het schrijven horen
    # binnen een transactie en een slot; opsplitsen zou het slot juist verzwakken.
    totaal_geteld = coupures_naar_euro(coupures)
    if bankafdracht > totaal_geteld:
        raise ValueError(
            _("Je kunt niet meer naar de bank brengen dan er geteld in de kassalade ligt.")
        )

    with transaction.atomic():
        vorige = vergrendel_ketting(tenant, geteld_op, verwacht_vanaf_moment, kaslade)
        if vorige is not None:
            vanaf_moment = vorige.geteld_op
            effectief_startbedrag = vorige.restbedrag
        else:
            if startbedrag is None or beginmoment is None:
                raise ValueError(
                    _("De eerste telling heeft een startbedrag en een beginmoment nodig.")
                )
            if beginmoment > geteld_op:
                raise ValueError(_("Het beginmoment kan niet na het telmoment liggen."))
            vanaf_moment = beginmoment
            effectief_startbedrag = startbedrag

        kasgeld = systeem_kasgeld(tenant, vanaf_moment, geteld_op, kaslade)
        verwacht_in_la = effectief_startbedrag + kasgeld
        verschil = totaal_geteld - verwacht_in_la
        restbedrag = totaal_geteld - bankafdracht

        if abs(verschil) > meldgrens and not reden.strip():
            raise ValueError(_("Een verschil boven de meldgrens moet een reden hebben."))

        periode_start, periode_eind, _dagen = periode_venster(
            tenant, vanaf_moment, geteld_op, kaslade
        )
        telling = Kastelling.objects.create(
            tenant=tenant,
            kaslade=kaslade,
            geteld_op=geteld_op,
            periode_start=periode_start,
            periode_eind=periode_eind,
            coupures=coupures,
            totaal_geteld=totaal_geteld,
            startbedrag=effectief_startbedrag,
            bankafdracht=bankafdracht,
            restbedrag=restbedrag,
            systeem_kasgeld=kasgeld,
            verwacht_in_la=verwacht_in_la,
            verschil=verschil,
            meldgrens=meldgrens,
            reden=reden.strip(),
            aangemaakt_door=actor,
        )
        log_activity(
            tenant=tenant,
            actor=actor,
            action="kassatelling_opgeslagen",
            target_type="kassatelling",
            target_id=telling.pk,
            target_label=f"{periode_start:%d-%m-%Y} t/m {telling.periode_eind:%d-%m-%Y}",
            request=request,
        )
        return telling


def _lokale_dag(moment: datetime) -> date:
    """De kalenderdag van een moment in de tijdzone van de bakkerij.

    Kaal `.date()` op een aware datetime geeft de UTC-dag, en tussen middernacht
    en 02:00 lokale tijd is dat de dag ervoor. Wie na sluitingstijd de la telt,
    zou dan een label als "8 juli t/m 7 juli" op zijn telling krijgen. Het
    rekenwerk loopt op timestamps en blijft kloppen; dit gaat puur over het label.
    """
    return timezone.localtime(moment).date()


def periode_venster(
    tenant: Tenant,
    vanaf_moment: datetime | None,
    tot_moment: datetime,
    kaslade: Kaslade | None = None,
) -> tuple[date, date, int]:
    """Het leesbare label boven een tijdvak: `(eerste dag, laatste dag, aantal dagen)`.

    Puur weergave; de timestamps blijven de rekengrens. Eén definitie, gedeeld
    door de service (die hem bevriest op de telling) en door beide schermen (die
    hem tonen vóór het opslaan). Zou elk zijn eigen versie hebben, dan kan het
    scherm een andere periode noemen dan het vastgelegde record.

    De eerste dag is de dag na de vorige telling, maar **nooit later dan de
    laatste dag**. Tel je twee keer op dezelfde dag (een tussentijdse
    bankafdracht, een dienstwissel, of de eerste dag van de uitrol), dan zou dat
    anders "8 juli t/m 7 juli" opleveren, tot in de PDF-bestandsnaam aan toe. Nu
    krimpt het label netjes tot die ene dag.

    ``vanaf_moment`` mag ``None`` zijn: dan is er geen ondergrens en begint het
    label bij de oudste meegetelde betaling, of bij de teldag zelf als er niets in
    zat. Sinds de eerste telling een verplicht beginmoment heeft, geven de
    schermen en `sla_telling_op` dat nooit meer door; de tak blijft staan voor een
    directe aanroeper die echt het hele verleden wil labelen.
    Beschrijvend dus, niet normatief: het zegt "hier begint wat je ziet", niet
    "hier begint waarover gerekend is".
    """
    # audit: geen gebruikersactie - leest alleen, muteert niets
    eind = _lokale_dag(tot_moment)
    if vanaf_moment is not None:
        start = min(_lokale_dag(vanaf_moment) + timedelta(days=1), eind)
    else:
        oudste = (
            kasgeld_betalingen(tenant, None, tot_moment, kaslade)
            .order_by("paid_at")
            .values_list("paid_at", flat=True)
            .first()
        )
        start = eind if oudste is None else _lokale_dag(oudste)
    return start, eind, (eind - start).days + 1


def eerdere_tellingen(tenant: Tenant, kaslade: Kaslade | None = None) -> QuerySet[Kastelling]:
    """De tellingen van deze bakkerij, nieuwste eerst, klaar om te tonen.

    Waarheids-contract: alleen lezen. De rijen dragen hun bevroren bedragen en
    worden nooit opnieuw doorgerekend, ook niet als de onderliggende orders
    sindsdien bewerkt zijn. Dat is het hele punt van bevriezen.

    `select_related` op de gebruiker, zodat een lijst met tellingen van
    verschillende medewerkers geen query per rij kost.
    """
    # audit: geen gebruikersactie - leest alleen, muteert niets
    rijen: QuerySet[Kastelling] = (
        _tellingen(tenant, kaslade).select_related("aangemaakt_door").order_by("-geteld_op")
    )
    return rijen
