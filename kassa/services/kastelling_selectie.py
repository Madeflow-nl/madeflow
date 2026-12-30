"""Welk geld ging er tussen twee telmomenten fysiek in en uit de kassalade.

Eén vraag, één antwoord, en het antwoord komt van de **betalingen**, niet van de
orders. De uitleg waarom staat bij `kasgeld_betalingen` en in
`docs/features/kassatelling.md`.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from django.db.models import Q, QuerySet

from kassa.services.kaslade_betaling import in_la
from payments.models import Payment, Refund

if TYPE_CHECKING:
    from core.models import Tenant
    from kassa.models_kaslade import Kaslade

# Het balie-label waaronder een betaling in de la belandt. `pin` is de andere
# balie-methode (`core/constants.py` COUNTER_PAYMENT_METHODS) maar gaat naar de
# terminal, niet in de la.
KASGELD_METHODE = "contant"

# Een contante teruggave op een verlaagde vooruitbetaalde afhaal-order
# (`kassa/services/afhaal_edit.py`) legt zichzelf vast als Refund zonder
# Mollie-id en met deze methode in de metadata. Dat is de enige plek waar dat
# bedrag als Decimal staat; de audit-regel bewaart het als string in JSON.
TERUGGAVE_METHODE = "contant"


def kasgeld_betalingen(
    tenant: Tenant,
    vanaf_moment: datetime | None,
    tot_moment: datetime,
    kaslade: Kaslade | None = None,
) -> QuerySet[Payment]:
    """De contante betalingen die tussen twee telmomenten in de la gingen.

    Waarheids-contract. De queryset bevat precies de betaalde `Payment`-regels van
    `tenant` met methode `contant` waarvan het betaalmoment (`paid_at`) in het
    tijdvak `(vanaf_moment, tot_moment]` valt. `vanaf_moment` mag `None` zijn: dan
    is er geen ondergrens en telt alles tot `tot_moment` mee. Sinds de eerste
    telling een verplicht beginmoment heeft, geven de schermen en `sla_telling_op`
    dat nooit meer door. De ondergrens is exclusief en de bovengrens inclusief,
    zodat een betaling nooit in twee tellingen valt.

    **Waarom de betaling en niet de order.** `order.payment_method` legt vast wat
    de klant bij het bestellen koos en wordt daarna nooit bijgewerkt. Gemeten op
    productie (een bakkerij, 1 juli t/m 7 september 2026, zie commit `2ef65014e`):
    alle 43 als `cod` gemarkeerde orders waren via Mollie betaald, samen
    1.259,25 euro. Op het orderveld rekenen boekt dat geld als contant terwijl het
    nooit in de la lag. De dagomzet is om die reden al omgezet naar
    Payment-leidend; de kastelling volgt hier dezelfde weg.

    Een betaling weet bovendien wat een order niet weet: het **bedrag** dat
    werkelijk contant over de toonbank ging. Een Mollie-vooruitbetaalde order met
    een upsell die contant is bijbetaald levert een `Payment` van alleen dat
    restant (`record_counter_delta_payment`), en een gesplitste rekening levert
    een `Payment` per gast (`record_counter_split_payment`). Op orderniveau zou
    zo'n order helemaal meetellen of helemaal niet, en allebei is fout.

    Geen aparte uitsluiting van split-kinderen meer: een kind dat de betaalstatus
    van zijn moeder erft heeft zelf geen `Payment`, dus dubbeltellen kan niet. Een
    kind dat wel apart contant is afgerekend heeft er wel een, en dat geld lag er
    ook echt.

    Wat hier bewust niet in zit: `pin`, `mollie`, `bitcoin` en `on_account`, en
    orders die zonder geregistreerde betaling zijn afgerond. Dat laatste is een
    bewuste keuze: is er contant geld aangenomen zonder het vast te leggen, dan
    weet MadeFlow dat niet, en dan hoort dat als overschot in de la te verschijnen
    met een verplichte reden. Dat is precies waar deze feature voor is.

    Ook geen locatie-filter: op productie hangt ongeveer de helft van het contante
    geld aan geen enkele afhaallocatie.
    """
    # Ook contant op een factuur aan de balie (kassa.services.factuur_betalen): die hangt aan
    # de factuur, niet aan een bestelling.
    betalingen: QuerySet[Payment] = Payment.objects.filter(
        Q(order__tenant=tenant) | Q(invoice__tenant=tenant),
        method=KASGELD_METHODE,
        status="paid",
        paid_at__lte=tot_moment,
    )
    if vanaf_moment is not None:
        betalingen = betalingen.filter(paid_at__gt=vanaf_moment)
    if kaslade is not None:  # PLAN_KASLADES: alleen het geld van deze la
        betalingen = in_la(betalingen, kaslade)
    return betalingen


def kasgeld_teruggaven(
    tenant: Tenant,
    vanaf_moment: datetime | None,
    tot_moment: datetime,
    kaslade: Kaslade | None = None,
) -> QuerySet[Refund]:
    """De contante teruggaven op een verlaagde vooruitbetaalde afhaal-order.

    Dit is het tweede pad waarlangs geld de la verlaat, naast de volledige
    balie-retour (die geen `Refund` schrijft, alleen een audit-regel; zie
    `kassa/services/kastelling.py`). Het gaat om een order die vooruit betaald is
    en waarvan bij het afhalen iets afvalt: de kassier geeft het verschil contant
    terug. De order houdt dan zijn oorspronkelijke betaalmethode, dus zonder deze
    post zou dat geld nergens vandaan lijken te komen.

    Alleen teruggaven die daadwerkelijk zijn uitgevoerd (`refunded`) en die
    contant zijn gedaan: een Mollie-terugstorting raakt de la niet.
    """
    teruggaven: QuerySet[Refund] = Refund.objects.filter(
        payment__order__tenant=tenant,
        mollie_refund_id__isnull=True,
        metadata__method=TERUGGAVE_METHODE,
        status=Refund.STATUS_REFUNDED,
        created_at__lte=tot_moment,
    )
    if vanaf_moment is not None:
        teruggaven = teruggaven.filter(created_at__gt=vanaf_moment)
    if kaslade is not None:  # de la van de betaling waarop teruggegeven is
        teruggaven = in_la(teruggaven, kaslade, "payment__")
    return teruggaven
