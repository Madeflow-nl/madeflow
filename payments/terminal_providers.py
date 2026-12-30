"""De stekkerdoos: per terminal en per betaling de juiste betaalaanbieder (ADR-0020).

Alles wat over een pinbetaling beslist staat boven deze naad en bestaat één keer
(``payments/pin_attempt.py`` en de aanroepers). Een aanbieder is hier alleen een
vertaler: uitspraak lezen, intrekken proberen, status laten landen.

Fail-closed: een onbekende aanbieder is een configuratiefout. Er wordt nooit stil
teruggevallen op een andere aanbieder (zelfde regel als ADR-0012 voor mail).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol

from django.core.exceptions import ImproperlyConfigured

from payments.pin_attempt import Verdict

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.models import MollieTerminal, Payment


@dataclass(frozen=True)
class Reading:
    """De uitspraak van een aanbieder over één betaling, op één moment."""

    verdict: Verdict
    # Het antwoord van de aanbieder zelf; alleen de eigen stekker leest dit.
    raw: Any


@dataclass(frozen=True)
class Submission:
    """Het antwoord van een aanbieder op het versturen van een pinopdracht."""

    provider_id: str
    # ``DEAD`` kan alleen bij een replay: de aanbieder gaf de oude opdracht terug en die
    # is intussen verlopen, ingetrokken of mislukt.
    verdict: Verdict
    # Het statuswoord van de aanbieder zelf; alleen voor de log.
    provider_status: str


# Wat de start doet met een onzekere poging (ADR-0020, aanvulling Pin Vandaag).
# ``set_aside``: herhalen met dezelfde sleutel (de aanbieder is idempotent), op een andere
# bestelling opzijzetten, na het sleutelvenster afwijzen. Mollie en CCV.
# ``check_last_then_set_aside``: de aanbieder is niet idempotent; eerst ``resolve_ambiguous``
# (staat de onzekere opdracht op de terminal?), dan pas herstarten of opzijzetten. Geen
# afwijzing op leeftijd. Pin Vandaag.
AMBIGUOUS_SET_ASIDE = "set_aside"
AMBIGUOUS_CHECK_LAST = "check_last_then_set_aside"


@dataclass(frozen=True)
class Resolution:
    """Wat de aanbieder weet van een onzekere opdracht.

    ``provider_id`` leeg = niet gevonden op de terminal. Anders het kenmerk van de opdracht
    die met onze sleutel op de terminal staat, met zijn uitspraak.
    """

    provider_id: str = ""
    verdict: Verdict = Verdict.OPEN
    provider_status: str = ""

    @property
    def found(self) -> bool:
        return bool(self.provider_id)


class AmbiguityResolver(Protocol):
    """Een stekker met ``ambiguous_policy = AMBIGUOUS_CHECK_LAST`` kan dit."""

    def resolve_ambiguous(
        self, session: Any, *, intent: Payment, terminal: MollieTerminal
    ) -> Resolution:
        """Staat de onzekere opdracht (``intent.idempotency_key``) op de terminal?

        Raises:
            TerminalSubmitError: de aanbieder gaf geen bruikbaar antwoord; dan weten we het
                niet en start er niets nieuws.
        """


def ambiguous_policy(provider: object) -> str:
    """Het herstelbeleid van een stekker; zonder eigen keuze het bestaande (opzijzetten)."""
    return str(getattr(provider, "ambiguous_policy", AMBIGUOUS_SET_ASIDE))


class TerminalSubmitError(Exception):
    """De aanbieder nam de pinopdracht niet (aantoonbaar) aan.

    ``definitive`` beslist de stekker, nooit de neutrale code (ADR-0020, regel 3):
    ``True`` = bewezen afgewezen, de bestelling mag met een nieuwe sleutel opnieuw;
    ``False`` = uitkomst onbekend, de poging blijft leven en is herneembaar met dezelfde
    sleutel. De oorspronkelijke fout hangt als ``__cause__``. ``busy``: de terminal is nog
    met een andere betaling bezig (alleen ter uitleg aan de kassier).
    """

    def __init__(self, message: str, *, definitive: bool, busy: bool = False) -> None:
        super().__init__(message)
        self.definitive = definitive
        self.busy = busy


class TerminalProvider(Protocol):
    """Wat een aanbieder moet kunnen om een pinterminal te bedienen.

    De tenant gaat expliciet mee: de aanroeper heeft hem al gescoped, en de stekker
    hoeft hem zo niet opnieuw uit de database te halen.
    """

    key: str
    # Kolom op ``Payment`` waarin het kenmerk van deze aanbieder staat.
    reference_field: str
    # Hoe lang dezelfde idempotentiesleutel bij deze aanbieder dezelfde opdracht teruggeeft.
    idempotency_window: timedelta
    # Mag een lopende pin lokaal worden afgesloten als de bestelling anders is afgehandeld?
    # ``True`` alleen als de klant daarna bij deze aanbieder niet meer kan betalen zonder dat
    # wij het merken. ``False``: de pin gaat opzij en blijft leven tot de aanbieder zelf een
    # uitspraak doet (ADR-0020 regel 5).
    orphan_may_close_locally: bool
    # Betaalwijze (``Order.payment_method``) van een toonbankbestelling die via deze
    # aanbieder gepind wordt: zij bepaalt in welke boekhouding het geld landt.
    order_payment_method: str

    def open_session(self, tenant: Tenant) -> Any:
        """Open een sessie met de eigen sleutel van de tenant.

        Raises:
            ImproperlyConfigured: geen eigen sleutel (fail-closed; nooit een platformsleutel).
        """

    def terminal_occupied(
        self, session: Any, *, tenant: Tenant, terminal: MollieTerminal, exclude_order: Order
    ) -> bool:
        """Staat er bij de aanbieder nog een opdracht open op deze terminal?

        Alleen om de kassier uit te leggen wat er aan de hand is. Een aanbieder die dit
        niet kan navragen antwoordt ``False``; een leesfout blokkeert nooit een verkoop.
        """

    def submit(
        self,
        session: Any,
        *,
        order: Order,
        terminal: MollieTerminal,
        payment: Payment,
        charge: Decimal,
        webhook_url: str,
        key: str,
    ) -> Submission:
        """Verstuur de pinopdracht; met dezelfde ``key`` is dit een replay.

        Raises:
            TerminalSubmitError: niet aangenomen; ``definitive`` zegt of dat zeker is.
        """

    def read(self, tenant: Tenant, payment: Payment) -> Reading:
        """Haal de uitspraak op. Muteert niets. Leesfouten bubbelen door."""

    def cancel(self, tenant: Tenant, payment: Payment, reading: Reading) -> bool:
        """Probeer in te trekken. Alleen waar bij bewezen intrekking."""

    def refresh(self, tenant: Tenant, payment: Payment) -> None:
        """Haal de uitspraak op en laat hem lokaal landen."""


# Sleutel -> stekker. Vaste lijst in code, niet instelbaar van buiten. Tests voegen
# een neppe aanbieder toe met ``patch.dict(PROVIDERS, ...)``.
PROVIDERS: dict[str, TerminalProvider] = {}


def _providers() -> dict[str, TerminalProvider]:
    if "mollie" not in PROVIDERS:
        from payments.terminal_provider_mollie import MollieTerminalProvider

        PROVIDERS["mollie"] = MollieTerminalProvider()
    if "ccv" not in PROVIDERS:
        from payments.terminal_provider_ccv import CcvTerminalProvider

        PROVIDERS["ccv"] = CcvTerminalProvider()
    if "pinvandaag" not in PROVIDERS:
        from payments.terminal_provider_pinvandaag import PinVandaagTerminalProvider

        PROVIDERS["pinvandaag"] = PinVandaagTerminalProvider()
    return PROVIDERS


def provider_for_terminal(terminal: MollieTerminal) -> TerminalProvider:
    """De stekker van deze terminal.

    Raises:
        ImproperlyConfigured: onbekende aanbieder (fail-closed; nooit stil naar een
            andere aanbieder).
    """
    provider = _providers().get(terminal.provider)
    if provider is None:
        raise ImproperlyConfigured(
            f"Onbekende pinterminal-aanbieder {terminal.provider!r} (terminal={terminal.pk})."
        )
    return provider


def order_payment_method_for(terminal: MollieTerminal) -> str:
    """De betaalwijze voor een toonbankbestelling die op deze terminal gepind wordt.

    Raises:
        ImproperlyConfigured: onbekende aanbieder; dan komt er ook geen bestelling.
    """
    return provider_for_terminal(terminal).order_payment_method


def provider_for_payment(payment: Payment) -> TerminalProvider | None:
    """De stekker waarvan het kenmerk op deze betaling staat, of ``None``.

    ``None`` betekent: nog geen aanbieder-kenmerk (gereserveerd of onzeker verstuurd).
    Zo'n poging wordt in het startpad afgehandeld, waar de terminal bekend is.

    Het neutrale paar ``pos_provider`` + ``pos_reference`` gaat voor: staat daar een
    kenmerk, dan beslist ``pos_provider`` en niets anders. Een eigen kolom (Mollie)
    telt pas daarna.

    Raises:
        ImproperlyConfigured: het kenmerk hoort bij een aanbieder zonder stekker
            (fail-closed; nooit stil naar een andere aanbieder).
    """
    neutral = payment.POS_REFERENCE_FIELD
    if getattr(payment, neutral, ""):
        if not payment.pos_provider:
            return None
        provider = _providers().get(payment.pos_provider)
        if provider is None:
            raise ImproperlyConfigured(
                f"Onbekende pinterminal-aanbieder {payment.pos_provider!r} (betaling={payment.pk})."
            )
        return provider
    for provider in _providers().values():
        if provider.reference_field == neutral:
            continue
        if getattr(payment, provider.reference_field, None):
            return provider
    return None


def reference_of(payment: Payment) -> str:
    """Het kenmerk van de aanbieder op deze betaling; leeg zolang er geen is."""
    provider = provider_for_payment(payment)
    if provider is None:
        return ""
    return str(getattr(payment, provider.reference_field))


def refresh_pos_payment(tenant: Tenant, payment: Payment) -> None:
    """Ververs de status van een lopende pinbetaling bij zijn aanbieder.

    Zonder aanbieder-kenmerk valt er niets op te vragen: dan gebeurt er niets.
    Fouten van de aanbieder bubbelen door; de aanroeper beslist of hij ze slikt.
    """
    provider = provider_for_payment(payment)
    if provider is None:
        return
    provider.refresh(tenant, payment)
