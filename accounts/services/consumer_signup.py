"""Account aanmaken zonder bestelling (klantaccount, webshop).

Waarheids-contract: een bezoeker die alleen dit formulier invult krijgt nooit een
account en logt nooit in. `send_signup_link` mailt hoogstens een ondertekende
activatielink naar het opgegeven adres en zegt naar buiten niets over wat het
adres is (anti-enumeratie). Pas wie die mailbox opent komt met een geldig token
op `activate_signup` en krijgt daar het account.

Dit is de order-vrije tweelingroute van `consumer_invite.py`. Beide houden de
R1-regel overeind: een account ontstaat alleen na bewijs van mailbox-toegang
(`docs/audit/REDTEAM_2026-08-19.md`). Zie `docs/features/account-aanmaken.md`.

De consume-kant staat in `accounts/views/shop_signup.py`.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.core import signing
from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from accounts.models import CustomerAccount
from core.language_policy import allowed_languages, normalize_language, require_selectable_language
from core.logging import get_logger
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import Tenant
    from customers.models import Customer

logger = get_logger(__name__)

SIGNUP_SALT = "consumer-signup"
SIGNUP_MAX_AGE = 24 * 60 * 60  # 24 uur - zelfde venster als de order-uitnodiging
SIGNUP_SCOPE = "signup"


@dataclass(frozen=True)
class SignupContext:
    """Wat een geldig activatietoken draagt: adres en de gasttaal van de aanvraag."""

    email: str
    language: str


def _carried_language(tenant: Tenant, language: str) -> str:
    """Alleen een vrijgegeven taal die afwijkt van de bakkerijtaal reist mee; anders leeg."""
    code = normalize_language(language)
    if code is None or code not in allowed_languages(tenant) or code == tenant.default_language:
        return ""
    return code


def make_signup_token(tenant: Tenant, email: str, language: str = "") -> str:
    """Ondertekend token voor de activatielink naar dit adres.

    Draagt het adres in kleine letters en het tenant-id, zodat de consume-kant
    allebei opnieuw kan verifieren (fail-closed bij een token van een andere
    tenant). Het adres reist mee omdat er nog geen klantrecord hoeft te bestaan.
    De gasttaal reist mee zodat activeren op een ander apparaat zonder taalcookie
    toch de gekozen taal kent; zonder geldige afwijkende taal blijft de sleutel weg.
    """
    data: dict[str, Any] = {
        "scope": SIGNUP_SCOPE,
        "email": email.strip().lower(),
        "tenant": tenant.pk,
    }
    carried = _carried_language(tenant, language)
    if carried:
        data["language"] = carried
    return signing.dumps(data, salt=SIGNUP_SALT)


def load_signup_context(token: str, tenant: Tenant) -> SignupContext | None:
    """Geef adres en gasttaal uit dit activatietoken terug, of None.

    Fail-closed: None bij een ongeldige handtekening, een verlopen token, een
    verkeerde scope, een token van een andere tenant of een leeg adres. Muteert
    niets. Een token van de order-uitnodiging komt hier nooit door: die draagt
    een andere salt en een andere scope. Een oud token zonder taal of met een
    onbekende taal geeft een lege taal: de bakkerijtaal.
    """
    try:
        data: dict[str, Any] = signing.loads(token, max_age=SIGNUP_MAX_AGE, salt=SIGNUP_SALT)
    except signing.BadSignature:
        return None

    if data.get("scope") != SIGNUP_SCOPE:
        return None
    if data.get("tenant") != tenant.pk:
        return None

    email = str(data.get("email") or "").strip().lower()
    if not email:
        return None
    return SignupContext(email=email, language=normalize_language(data.get("language")) or "")


def load_signup_email(token: str, tenant: Tenant) -> str | None:
    """Alleen het adres uit `load_signup_context`, of None (zelfde fail-closed regels)."""
    context = load_signup_context(token, tenant)
    return context.email if context is not None else None


def send_signup_link(
    tenant: Tenant, email: str, request: HttpRequest | None = None, language: str = ""
) -> None:
    """Mail een activatielink naar `email`, of een herstel-link als er al een account is.

    Waarheids-contract: stuurt hoogstens een mail naar het opgegeven adres,
    muteert niets en logt niemand in. Raist nooit en geeft niets terug: de view
    antwoordt in alle gevallen hetzelfde (anti-enumeratie). Drie gevallen:

    * actief account in deze tenant -> wachtwoord-herstel-link naar datzelfde adres;
    * anders -> activatielink naar `/account/activeren/<token>/`, ook als het adres
      elders op het platform al een User is. Die link loopt bij het activeren
      fail-closed vast; hem hier al weigeren zou de responstijd een orakel maken.

    Elke tak verstuurt dus precies één mail: de duur van het verzoek zegt niets.
    `language` (de gasttaal) gaat alleen mee in de activatielink; een bestaand
    account houdt zijn eigen voorkeur.
    """
    from accounts.services import send_password_link
    from notifications.context import build_signup_activation_context
    from notifications.email_queue.render_language import presentatietaal
    from notifications.services import send_email

    address = (email or "").strip().lower()
    if not address:
        return

    # De aanvraag zelf is de gebruikersactie; het gelogde adres is wat de
    # bezoeker intypte, niet een bevestiging dat het bestaat.
    log_activity(
        tenant=tenant,
        actor=None,
        action="account_activatielink_aangevraagd",
        target_type="customeraccount",
        target_label=address,
        request=request,
    )

    account = (
        CustomerAccount.objects.filter(
            tenant=tenant, is_active=True, user__username__iexact=address
        )
        .select_related("user", "customer", "tenant")
        .first()
    )
    if account is not None:
        send_password_link(account, subject=gettext_noop("Wachtwoord herstellen"))
        return

    # Hoort het adres bij een andere bakkerij op het platform, dan gaat er tóch een
    # activatielink uit. Twee redenen. Eén: anders is deze tak de enige die geen
    # mail verstuurt, en dan verraadt de responstijd platform-breed of een adres
    # al een account heeft, terwijl de pagina juist niets mag verklappen. Twee:
    # stil niets sturen liet die klant achter op "kijk in je mailbox" zonder dat
    # er ooit iets kwam. Klikken loopt fail-closed vast op de check in
    # `activate_signup`, met de nette uitleg plus een link naar inloggen.

    activate_url = (
        f"{tenant.get_shop_url()}/account/activeren/{make_signup_token(tenant, address, language)}/"
    )
    # Context (onderwerp, knop) in dezelfde taal als de mail (77T022).
    mailcontext = _signup_mail_context(tenant, address, language)
    taal = mailcontext.language if mailcontext is not None else None
    with presentatietaal(taal) if taal else nullcontext():
        context = build_signup_activation_context(
            tenant=tenant,
            email=address,
            activate_url=activate_url,
            token_expiry_hours=SIGNUP_MAX_AGE // 3600,
        )
    send_email(
        template_name="notifications/account_welcome.html",
        context=context,
        recipient_email=address,
        tenant=tenant,
        email_type="account_welcome",
        communication_context=mailcontext,
    )


def _signup_mail_context(tenant: Tenant, address: str, language: str) -> Any:
    """Mailcontext in de gasttaal van de aanvraag (COMMIT_77C002); er is nog geen account.

    Elke aanvraag is een eigen event, met een unieke ID zonder token of adres. De gasttaal
    valt onder de vrijgaveregel; `None` (uitrol uit of fout) laat de mail NL zoals vroeger.
    """
    from uuid import uuid4

    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=tenant,
        event_key=f"signup-link:{uuid4().hex}",
        recipient=address,
        guest_language=language,
    )


def signup_welcome_redirect_url() -> str:
    """Bestellingen-URL met de welkom-parameters na het activeren.

    Zonder bestelling is er geen besteldag om vanaf te rekenen, dus de
    voorgestelde herinnerdag telt vanaf vandaag: twee dagen voor de dag waarop de
    klant hier staat, zelfde regel als `consumer_welcome_redirect_url(order)`.
    De welkom-modal (`static/js/account-bestellingen.js`) verwacht alle drie de
    parameters; zonder `dagnaam` toont hij een lege dag.
    """
    from django.urls import reverse
    from django.utils import timezone

    from accounts.services import DUTCH_DAYS

    suggested_day = (timezone.localtime(timezone.now()).weekday() - 2) % 7
    return (
        reverse("shop-orders")
        + f"?welkom=1&dag={suggested_day}&dagnaam={DUTCH_DAYS[suggested_day]}"
    )


def _store_signup_language(tenant: Tenant, customer: Customer, language: str) -> None:
    """Zet de gasttaal op het nieuwe record; onvrijgegeven of al gezet = niets doen."""
    from customers.models import Customer

    try:
        code = require_selectable_language(tenant, language)
    except ValueError:
        return
    # Voorwaardelijk: een voorkeur die er (door een race) al staat blijft staan.
    if Customer.objects.filter(pk=customer.pk, tenant=tenant, language_preference="").update(
        language_preference=code
    ):
        customer.language_preference = code


def _display_name(first_name: str, last_name: str) -> str:
    """Klantnaam uit voor- en achternaam; alleen de voornaam als de rest leeg is."""
    return " ".join(part for part in (first_name.strip(), last_name.strip()) if part)


@transaction.atomic
def activate_signup(
    *,
    tenant: Tenant,
    email: str,
    first_name: str,
    last_name: str,
    password: str,
    phone: str = "",
    monthly_update: bool = True,
    request: HttpRequest | None = None,
    language: str = "",
) -> CustomerAccount:
    """Maak het klantaccount na een geldige activatielink.

    Waarheids-contract: dit is de enige plek waar een account zonder bestelling
    ontstaat, en alleen met een adres dat uit een geldig token komt. Koppelt aan
    een bestaand klantrecord met hetzelfde adres binnen deze tenant zonder de
    naam daarvan te overschrijven, zodat eerdere bestellingen van die klant onder
    het account zichtbaar worden.

    Het e-mailadres van dat klantrecord wordt wel op de schrijfwijze uit het
    token gezet (kleine letters). Dat moet: `create_consumer_account` bouwt de
    gebruikersnaam uit `customer.email`, en inloggen, wachtwoord-vergeten en de
    inloglink matchen alle drie exact op `username`. Bleef er een hoofdletter in
    het record staan, dan kreeg de klant een account waar hij daarna niet meer
    in kon en waar geen van beide herstelroutes hem nog vond.

    Fail-closed vangnet achter de Form (ADR-0002 regel 2): ValueError bij een
    leeg adres, een lege voornaam, een adres dat al een User is (ongeacht
    schrijfwijze) of een klant die hier al een account heeft.

    De welkomstmail gaat alleen uit als de bakkerij geen eigen welkomstscherm
    heeft: met dat scherm zou de klant dezelfde uitleg twee keer krijgen.

    `language` uit het token komt alleen op een klantrecord dat hier nieuw
    ontstaat, en alleen als de taal nu nog vrijgegeven is. Een bestaand record
    wijzigt nooit op alleen het e-mailadres.
    """
    from accounts.services import create_consumer_account, enqueue_consumer_welcome
    from customers.models import Customer
    from customers.services.customer_lookup import get_or_create_customer_by_email

    address = (email or "").strip().lower()
    if not address:
        raise ValueError(gettext("Geen e-mailadres."))
    if not first_name.strip():
        raise ValueError(gettext("Vul je voornaam in."))

    from django.contrib.auth.models import User

    # create_consumer_account checkt exact op username; hier iexact, anders
    # ontstaan er twee Users die op hetzelfde adres duiden.
    if User.objects.filter(username__iexact=address).exists():
        raise ValueError(gettext("Er bestaat al een account met dit e-mailadres."))

    is_new_customer = not (
        Customer.objects.for_tenant(tenant).filter(email__iexact=address).exists()
    )
    customer = get_or_create_customer_by_email(
        tenant=tenant,
        name=_display_name(first_name, last_name),
        email=address,
        phone=phone.strip(),
    )
    if customer.email != address:
        # Zelfde adres, andere schrijfwijze: canoniek maken zodat de gebruikersnaam
        # klopt met wat de klant intypt. De naam op het record blijft ongemoeid.
        customer.email = address
        customer.save(update_fields=["email"])

    # De maandbericht-keuze is van de klant; een bestaand record dat al "nee" zei
    # zetten we niet stilzwijgend weer aan.
    if not monthly_update and customer.monthly_update_enabled:
        customer.monthly_update_enabled = False
        customer.save(update_fields=["monthly_update_enabled"])

    account = create_consumer_account(customer=customer, password=password, tenant=tenant)
    if is_new_customer and language:
        _store_signup_language(tenant, customer, language)

    user = account.user
    user.first_name = first_name.strip()
    user.last_name = last_name.strip()
    user.save(update_fields=["first_name", "last_name"])

    log_activity(
        tenant=tenant,
        actor=user,
        action="consumer_account_created",
        target_type="customer_account",
        target_id=account.pk,
        target_label=customer.name or user.username,
        request=request,
    )
    # Het welkomstscherm vertelt hetzelfde, en beter: de klant staat er al op als
    # de mail zou aankomen. Twee keer hetzelfde is een keer te veel.
    if not tenant.welcome_screen_enabled:
        enqueue_consumer_welcome(account)
    return account
