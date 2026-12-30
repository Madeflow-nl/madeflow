"""Ondertekende bevestiglink voor een incasso-machtiging.

De klant krijgt per mail een link naar de publieke bevestigpagina. Er is geen
login, dus het token is het enige bewijs: het draagt de tenant, het mandaat en
het moment van versturen, en wordt fail-closed geladen.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.core import signing

from core.logging import get_logger
from recurring_orders.services.schedule_state import schedule_state

if TYPE_CHECKING:
    from core.models import Tenant
    from payments.models import DirectDebitMandate

logger = get_logger(__name__)

MANDATE_INVITE_SALT = "recurring-mandate-invite"
MANDATE_INVITE_SCOPE = "recurring-mandate"
#: Zeven dagen: lang genoeg voor een klant die niet elke dag mailt, kort genoeg
#: om een gelekte link niet maanden bruikbaar te laten zijn.
MANDATE_INVITE_MAX_AGE = 7 * 24 * 60 * 60


def mandate_expires_at(mandate: DirectDebitMandate) -> datetime | None:
    """Wanneer deze aanvraag vervalt, of None als er nooit een mail uitging.

    Waarheids-contract: puur. ``invite_sent_at`` plus dezelfde zeven dagen die
    het token geldig houdt (``MANDATE_INVITE_MAX_AGE``). Bewust die ene bron:
    "Mail opnieuw sturen" verzet ``invite_sent_at`` en maakt daarmee de oude
    link dood, dus met dezelfde bron begint de vervaltermijn vanzelf opnieuw en
    lopen link en aanvraag altijd samen af. Nooit een dode link met een levende
    aanvraag eronder, of andersom.

    ``requested_at`` blijft wat het is: een spoor van wanneer het begon, dat
    nergens gedrag stuurt.
    """
    if mandate.invite_sent_at is None:
        return None
    return mandate.invite_sent_at + timedelta(seconds=MANDATE_INVITE_MAX_AGE)


def _invite_stamp(mandate: DirectDebitMandate) -> int:
    """Het verzendmoment als hele seconden sinds epoch, of 0.

    Bewust een getal en geen ISO-string: dezelfde tijd komt uit de database met
    een andere tijdzone-notatie terug dan uit het geheugen ("+00:00" tegen
    "+02:00"), en dan zou een net gemaakt token niet meer laden. Seconden zijn
    fijn genoeg: "Mail opnieuw sturen" is op één per uur begrensd.
    """
    if mandate.invite_sent_at is None:
        return 0
    return int(mandate.invite_sent_at.timestamp())


def make_mandate_invite_token(mandate: DirectDebitMandate) -> str:
    """Ondertekend token voor de bevestigpagina van deze machtiging.

    Draagt tenant-id, mandaat-id en het ``invite_sent_at`` van dit moment.
    Dat laatste maakt oudere links ongeldig zodra de bakker "Mail opnieuw
    sturen" gebruikt: de consume-kant vergelijkt het met de database.
    """
    return signing.dumps(
        {
            "scope": MANDATE_INVITE_SCOPE,
            "mandate": mandate.pk,
            "tenant": mandate.tenant_id,
            "invite_sent_at": _invite_stamp(mandate),
        },
        salt=MANDATE_INVITE_SALT,
    )


def load_mandate_invite(token: str, tenant: Tenant) -> DirectDebitMandate | None:
    """Geef de machtiging terug waar dit token bij hoort, of None.

    Waarheids-contract (fail-closed): None bij een ongeldige handtekening, een
    verlopen token (ouder dan zeven dagen), een verkeerde scope, een andere
    bakkerij, een machtiging die niet meer op ``pending`` staat, een herhaling
    die gestopt is (ingetrokken of beeindigd), of een token van vóór de laatste
    verstuurde mail. Muteert niets.

    De grens is bewust "gestopt", niet "wacht niet meer". Een lopende herhaling
    die de bakker omzet naar incasso blijft namelijk op ``is_active=True`` staan
    (er wordt al brood gebakken) en krijgt tóch een bevestigmail: die machtiging
    moet nog opgehaald worden. Eiste deze check ``awaiting_confirmation``, dan
    was precies die link dood, kreeg de klant zeven dagen later "je aanvraag is
    vervallen", en liep zijn herhaling door op incasso zonder machtiging.

    De aanroeper toont bij None exact dezelfde neutrale tekst als bij een
    verlopen link. Een eigen melding voor "ingetrokken" zou een willekeurige
    bezoeker vertellen dat dit adres ooit een aanvraag had.
    """
    from payments.models import DirectDebitMandate

    try:
        data: dict[str, Any] = signing.loads(
            token, max_age=MANDATE_INVITE_MAX_AGE, salt=MANDATE_INVITE_SALT
        )
    except (signing.BadSignature, signing.SignatureExpired):
        return None

    if data.get("scope") != MANDATE_INVITE_SCOPE:
        return None
    if data.get("tenant") != tenant.pk:
        return None

    mandate_id = data.get("mandate")
    if not isinstance(mandate_id, int):
        return None

    mandate: DirectDebitMandate | None = (
        DirectDebitMandate.objects.for_tenant(tenant)
        .select_related("customer", "schedule", "tenant")
        .filter(pk=mandate_id, status=DirectDebitMandate.STATUS_PENDING)
        .first()
    )
    if mandate is None:
        return None

    if data.get("invite_sent_at") != _invite_stamp(mandate):
        return None

    if mandate.schedule is None or schedule_state(mandate.schedule).gestopt:
        return None

    return mandate


MANDATE_RETURN_SALT = "recurring-mandate-return"
MANDATE_RETURN_SCOPE = "recurring-mandate-return"
#: Twee uur: lang genoeg om na iDEAL terug te komen (ook als de klant even
#: wegloopt), kort genoeg om geen bruikbare sleutel te laten rondslingeren.
MANDATE_RETURN_MAX_AGE = 2 * 60 * 60


def make_mandate_return_token(mandate: DirectDebitMandate) -> str:
    """Ondertekend token voor de terugkeerpagina na iDEAL.

    Eigen scope en salt, en bewust NIET het uitnodigings-token: dat is na een
    geslaagde betaling niet meer geldig (de machtiging staat dan niet meer op
    ``pending``), terwijl juist dan de terugkeerpagina moet werken.
    """
    return signing.dumps(
        {
            "scope": MANDATE_RETURN_SCOPE,
            "mandate": mandate.pk,
            "tenant": mandate.tenant_id,
        },
        salt=MANDATE_RETURN_SALT,
    )


def load_mandate_return(token: str, tenant: Tenant) -> DirectDebitMandate | None:
    """Geef de machtiging van dit terugkeer-token, of None.

    Waarheids-contract (fail-closed): None bij een ongeldige handtekening, een
    verlopen token, een verkeerde scope of een andere bakkerij. Anders dan bij
    het uitnodigings-token wordt hier NIET op status gefilterd: de pagina moet
    juist na een geslaagde betaling nog werken. Muteert niets.
    """
    from payments.models import DirectDebitMandate

    try:
        data: dict[str, Any] = signing.loads(
            token, max_age=MANDATE_RETURN_MAX_AGE, salt=MANDATE_RETURN_SALT
        )
    except (signing.BadSignature, signing.SignatureExpired):
        return None

    if data.get("scope") != MANDATE_RETURN_SCOPE:
        return None
    if data.get("tenant") != tenant.pk:
        return None

    mandate_id = data.get("mandate")
    if not isinstance(mandate_id, int):
        return None

    mandate: DirectDebitMandate | None = (
        DirectDebitMandate.objects.for_tenant(tenant)
        .select_related("tenant", "customer", "first_payment")
        .filter(pk=mandate_id)
        .first()
    )
    return mandate
