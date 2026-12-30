"""Tenant-model + slug-validator (centrale tenant-entiteit)."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils.translation import gettext, gettext_lazy
from django.utils.translation import gettext_lazy as _

from core.constants import MAX_ORDER_CUTOFF_DAYS, WINKEL_SYNONIEMEN_MAX
from core.language_policy import LANGUAGE_CHOICES, LANGUAGE_PACK_ALL, LANGUAGE_PACK_NL
from core.model_fields import EncryptedCharField
from core.services.host_urls import host_url
from core.validators import validate_open_days

from .tenant_schakelaars import TenantSchakelaars

# ---------------------------------------------------------------------------
# Tenant slug validation
# ---------------------------------------------------------------------------

RESERVED_TENANT_SLUGS: set[str] = {
    "www",
    "api",
    "mail",
    "smtp",
    "ftp",
    "admin",
    "staging",
    "app",
    "status",
    "madeflow",
}


def validate_tenant_slug(value: str) -> None:
    """Validate that a tenant slug is DNS-safe and not reserved.

    Rules:
    - No underscores (invalid in DNS hostnames)
    - Cannot end with '-backoffice' or '-kassa' (collides with the host pattern
      of another tenant's backoffice or kassa)
    - Cannot be a reserved slug (collides with infrastructure subdomains)
    """
    if "_" in value:
        raise ValidationError("Slug mag geen underscores bevatten (gebruik streepjes).")
    if value.endswith("-backoffice"):
        raise ValidationError("Slug mag niet eindigen op '-backoffice'.")
    if value.endswith("-kassa"):
        raise ValidationError("Slug mag niet eindigen op '-kassa'.")
    if value in RESERVED_TENANT_SLUGS:
        raise ValidationError(f"'{value}' is een gereserveerde slug.")


# Hostname (RFC 1123): één of meer labels (alfanumeriek + koppeltekens, niet aan
# begin/eind van een label) gescheiden door punten, eindigend op een TLD. Geen
# underscores, scheme, pad of spaties.
_DOMAIN_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$"
)


# Afzender per tenant: lokaal deel alleen kleine letters, cijfers en . _ -; de naam zonder
# regeleinden of andere stuurtekens (header-injectie). _get_from_email controleert opnieuw.
AFZENDER_LOKAAL_RE = re.compile(r"^[a-z0-9._-]+\Z")
AFZENDER_NAAM_RE = re.compile(r"^[^\x00-\x1f\x7f]*\Z")
AFZENDER_LOKAAL_VALIDATOR = RegexValidator(
    regex=AFZENDER_LOKAAL_RE,
    message=_("Gebruik alleen kleine letters, cijfers, punt, liggend streepje of koppelteken."),
)
AFZENDER_NAAM_VALIDATOR = RegexValidator(
    regex=AFZENDER_NAAM_RE,
    message=gettext_lazy("De afzendernaam mag geen regeleinden of andere stuurtekens bevatten."),
)


def default_verzenddagen() -> list[int]:
    """Standaard verzenddagen: maandag t/m vrijdag (ISO-weekdagen)."""
    return [1, 2, 3, 4, 5]


def validate_domain_hostname(value: str) -> None:
    """Valideer het eigen domein van een bakkerij (DNS-veilig, geen MadeFlow-infra).

    Puur een string-validatie (géén netwerk-call → geen SSRF). Regels: een geldig
    lowercase hostname met TLD (geen underscores/spaties/scheme/pad), niet op het
    platformdomein ``settings.MADEFLOW_DOMAIN`` (daarvoor is de 'Snel starten'-optie),
    en niet beginnend met ``backoffice`` (botst met het backoffice-subdomein).
    """
    from django.conf import settings as django_settings

    platform = django_settings.MADEFLOW_DOMAIN
    host = value.strip().lower()
    if not host:
        raise ValidationError("Vul een domein in.")
    if "_" in host:
        raise ValidationError("Domein mag geen underscores bevatten.")
    if not _DOMAIN_HOSTNAME_RE.match(host):
        raise ValidationError("Vul een geldig domein in, bijv. 'jouwbakkerij.nl'.")
    if host == platform or host.endswith(f".{platform}"):
        raise ValidationError(f"Kies hiervoor de optie 'Snel starten' (een {platform}-adres).")
    if host.startswith("backoffice"):
        raise ValidationError("Domein mag niet met 'backoffice' beginnen.")


class Tenant(TenantSchakelaars):
    """
    Tenant model. Represents a bakery organisation.

    Multiple tenants can coexist; each tenant owns its own data.
    """

    HOSTING_FULL = "full"
    HOSTING_MODULE = "module"
    HOSTING_MODE_CHOICES = [
        (HOSTING_FULL, "Full webshop"),
        (HOSTING_MODULE, "Bestelmodule"),
    ]

    FULFILMENT_MODE_CHOICES = [
        ("pickup_only", "Alleen afhalen"),
        ("delivery_only", "Alleen bezorgen"),
        ("pickup_and_delivery", "Afhalen en bezorgen"),
    ]

    NOTIFICATION_PREFERENCE_CHOICES = [
        ("email", "Alleen e-mail"),
        ("inbox", "Alleen backoffice inbox"),
        ("both", "E-mail en inbox"),
    ]

    EMAIL_PROVIDER_CHOICES = [
        ("", "Volg globale default"),
        ("mailgun", "Mailgun"),
        ("postmark", "Postmark"),
    ]

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True, validators=[validate_tenant_slug])
    default_language = models.CharField(
        max_length=2, choices=LANGUAGE_CHOICES, default="nl", editable=False
    )
    language_pack = models.CharField(
        max_length=16,
        choices=[(LANGUAGE_PACK_NL, "NL"), (LANGUAGE_PACK_ALL, "NL/EN/DE/FR")],
        default=LANGUAGE_PACK_NL,
        editable=False,
    )
    is_active = models.BooleanField(
        default=True,
        help_text=(
            "Uit = tenant volledig offline: alle domeinen (staging + custom) geven 404. "
            "Data blijft bestaan; weer aanzetten kan altijd (soft deactivation)."
        ),
    )
    cutoff_time = models.TimeField(
        null=True,
        blank=True,
        help_text="Cutoff-tijd voor afhaalbestellingen (bijv. 18:00 = bestellen vóór 18:00 de dag ervoor)",
    )
    domain = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Hoofddomein van de bakkerij (bijv. korenschoof.example). Subdomeinen worden automatisch afgeleid.",
    )
    hosting_mode = models.CharField(
        max_length=10,
        choices=HOSTING_MODE_CHOICES,
        default=HOSTING_FULL,
    )
    backoffice_domain = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optioneel afwijkend backoffice-domein (bijv. demo-backoffice.madeflow.nl). Leeg = backoffice.{domain}.",
    )
    free_shipping_threshold = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Minimaal bestelbedrag voor gratis verzending. Leeg = geen drempel (altijd verzendkosten).",
    )
    minimum_order_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
    )
    fulfilment_mode = models.CharField(
        max_length=30,
        choices=FULFILMENT_MODE_CHOICES,
        default="pickup_and_delivery",
        help_text="Welke fulfilment-opties zijn beschikbaar in de webshop.",
    )
    bezorgdag_kiezen = models.BooleanField(
        default=True,
        help_text=(
            "Uit = de klant kiest geen dag bij bezorgen; de webshop rekent de "
            "verzenddag zelf uit. Prijscategorie en klant kunnen dit overschrijven."
        ),
    )
    webshop_dag_vooraf = models.BooleanField(
        default=True,
        help_text=(
            "Aan = de webshop opent met dag en afhaalpunt kiezen (vers, op bestelling). "
            "Uit = direct naar de winkel; de dag kiest de klant pas bij het afrekenen, "
            "en alleen als het nodig is."
        ),
    )
    # Winkelweergave (docs/features/winkelweergave.md). Default raster = huidige winkel.
    WINKEL_WEERGAVE_CHOICES = [("raster", "Raster"), ("rijen", "Rijen per categorie")]
    winkel_weergave = models.CharField(
        max_length=10,
        choices=WINKEL_WEERGAVE_CHOICES,
        default="raster",
        help_text="Raster = alle producten onder elkaar; rijen = per categorie een schuifrij.",
    )
    # Coming-soon-gate (docs/features/winkel-dicht.md): webshop verwijst door naar het eigen domein.
    winkel_dicht = models.BooleanField(
        default=False,
        help_text=(
            "Winkel nog dicht: bezoekers van de webshop gaan naar het eigen domein. "
            "Uit = de winkel is open."
        ),
    )
    # Openbare productpagina's onder /winkel/<slug>/ (docs/features/winkelpaginas.md).
    winkelpaginas_aan = models.BooleanField(
        default=False, help_text="Een eigen, vindbare pagina per product onder /winkel/."
    )
    receptversies_aan = models.BooleanField(
        default=False,
        help_text="Receptversies en proeven op het receptscherm (ADR-0023). Uit = zonder versies.",
    )
    recept_rekenblad_aan = models.BooleanField(
        default=False,
        # Ook in de database: een migratietest die een oudere Tenant-stand aanmaakt kent dit
        # veld niet, en de kolom is NOT NULL (volle run Postgres, 5 dec 2026).
        db_default=False,
        help_text=(
            "Het receptscherm toont de grammen die de server uitrekent (het rekenblad, "
            "ADR-0027) in plaats van zelf te rekenen. Uit = het scherm rekent zelf, zoals voorheen."
        ),
    )
    winkelpaginas_auteur = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Wie de productpagina's schrijft, bijv. 'Sanne de Vries, bakker'.",
    )
    # ADR-0016: uit = de winkelpagina's van een bestelmodule-winkel staan in de webshop zelf
    # (bestellen.<domein>), met hetzelfde mandje; aan = op het hoofddomein via de proxy (ADR-0015).
    winkel_op_hoofddomein = models.BooleanField(
        default=True,
        help_text=(
            "Alleen bij de bestelmodule. Aan: winkelpagina's op het hoofddomein via de proxy. "
            "Uit: in de webshop op bestellen.{domein}; de website stuurt /winkel/ door (301)."
        ),
    )
    # Verhuizing: de winkel is opgegaan in een
    # andere webshop. Elke webshoplink gaat met een 301 naar dezelfde plek daar (verhuis_kaart),
    # behalve wat een klant met een lopende bestelling nog nodig heeft.
    verhuisd_naar = models.URLField(
        blank=True,
        default="",
        help_text="Leeg = niet verhuisd. Anders de webshop waar alles nu staat, bv. https://bestellen.korenschoof.example",
    )
    verhuis_kaart = models.JSONField(
        default=dict,
        blank=True,
        help_text="Oud pad naar nieuw pad, gemaakt door copy_tenant_content --samenvoegen.",
    )
    website_op_hoofddomein = models.BooleanField(
        default=False,
        help_text=(
            "Alleen bij de bestelmodule: MadeFlow serveert ook het hoofddomein, als website met de "
            "pagina's en zonder mandje. Elke link naar de winkel gaat naar bestellen.{domein}."
        ),
    )
    # Versie van de voorbeeldlink; ophogen trekt alle eerdere links in (shop/services/winkel_voorbeeld.py).
    winkel_voorbeeld_versie = models.PositiveIntegerField(default=0)
    winkel_synoniemen = models.TextField(
        blank=True,
        default="",
        max_length=WINKEL_SYNONIEMEN_MAX,
        help_text="Eén groep per regel, woorden gescheiden door komma's (desem, zuurdesem).",
    )
    tekst_even_op = models.CharField(
        max_length=40,
        default="Uitverkocht",
        help_text="Tekst bij een product dat op is.",
    )
    brievenbuspakje_aan = models.BooleanField(
        default=False,
        help_text="Aan = kleine bestellingen gaan als brievenbuspakje in plaats van pakket.",
    )
    brievenbus_max_gram = models.PositiveIntegerField(
        default=2000,
        help_text="Maximaal totaalgewicht in grammen voor een brievenbuspakje.",
    )
    pakket_max_gram = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Maximaal gewicht in grammen per pakket. Zwaarder wordt meer pakketten, elk tegen "
            "de pakketprijs. Leeg = één pakket per bestelling."
        ),
    )
    verzenddagen = models.JSONField(
        default=default_verzenddagen,
        blank=True,
        validators=[validate_open_days],
        help_text=(
            "Weekdagen waarop de bakkerij pakketten verstuurt (ISO: 1=maandag, "
            "7=zondag). Leeg = geen verzenddag: dan kan er niet per post besteld worden."
        ),
    )
    delivery_area_text = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Beschrijving bezorggebied, bijv. 'Bunnik, Zeist en Driebergen'. Wordt getoond op de homepage.",
    )
    delivery_day_text = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Bezorgdag info, bijv. 'Bezorging op vrijdag'. Wordt getoond op de homepage.",
    )
    order_prefix = models.CharField(
        max_length=5,
        default="BLU",
        help_text='Order number prefix (e.g., "KEK", "BLU"). Max 5 characters.',
    )
    google_place_id = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Google Maps Place ID van de bakkerij",
    )
    webshop_alles_order = models.PositiveIntegerField(
        default=0,
        help_text=(
            "Positie van de 'Alles'-tab tussen de categorie-tabs in de webshop (0 = eerst). Ligt "
            "op dezelfde volgorde-schaal als de display_order van categorieën."
        ),
    )

    # === Cutoff uitbreiding ===
    order_cutoff_days = models.PositiveSmallIntegerField(
        default=1,
        validators=[MaxValueValidator(MAX_ORDER_CUTOFF_DAYS)],
        help_text="Minimaal aantal dagen van tevoren bestellen (0 = zelfde dag, max 7)",
    )
    production_lead_days = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(7)],
        help_text="Aantal dagen voor afhaal dat er gebakken wordt (0 = zelfde dag, max 7)",
    )
    extra_telt_in_limiet = models.BooleanField(
        default=True,
        help_text=(
            "Aan: de extra uit de productiematrix (winkelvoorraad) gaat af van de dag-, "
            "week- en periodelimiet. Uit: de extra telt alleen in de deegpot."
        ),
    )
    recurring_order_advance_days = models.PositiveSmallIntegerField(
        default=7,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text=(
            "Aantal dagen voor afhaal dat automatische herhaalbestellingen "
            "in de orderlijst verschijnen (default 7, max 30)"
        ),
    )

    # === Tekst-op-product ===
    default_custom_text_max_chars = models.PositiveSmallIntegerField(
        default=30,
        validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text=(
            "Standaard maximum aantal tekens voor persoonlijke teksten op "
            "producten. Per product overschrijfbaar via Product.custom_text_max_chars."
        ),
    )

    order_expiry_days = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Aantal dagen waarna onbetaalde bestellingen automatisch geannuleerd worden",
    )
    require_payment_before_processing = models.BooleanField(
        default=False,
        help_text=(
            "Staat dit aan, dan blijft een 'nog niet betaald'-bestelling in de wacht "
            "(pending) tot de betaling binnen is, i.p.v. meteen definitief. Afrekenen "
            "bij afhalen (cod) is uitgezonderd en blijft direct verwerkt."
        ),
    )

    # === Tijdsblokken afhaal ===
    time_slots_enabled = models.BooleanField(
        default=False,
        help_text="Kill switch: tijdsblokken voor afhaal aan of uit voor deze bakkerij.",
    )
    default_slot_capacity = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text=(
            "Standaard maximum aantal bestellingen per tijdsblok. Per locatie en per blok "
            "overschrijfbaar."
        ),
    )
    cancellation_message = models.TextField(
        blank=True,
        default="",
        help_text="Standaardtekst die in de annuleringsmail naar de klant wordt gestuurd",
    )

    # === Self-service ophaalpunt (QR) ===
    selfservice_pickup_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: klant rekent zelf af aan een ophaalpunt via statische QR. "
            "Zet aan in de backoffice."
        ),
    )

    # === Vakantiemodus ===
    vacation_mode = models.BooleanField(default=False)
    vacation_start = models.DateField(null=True, blank=True)
    vacation_end = models.DateField(null=True, blank=True)
    vacation_message = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Banner tekst voor klanten tijdens vakantie",
    )

    # === Bedrijfsgegevens ===
    company_name = models.CharField(max_length=200, blank=True, default="")
    company_address = models.CharField(max_length=300, blank=True, default="")
    company_postcode = models.CharField(
        max_length=10,
        blank=True,
        default="",
        help_text="Postcode van het bedrijfsadres",
    )
    company_city = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Plaats van het bedrijfsadres",
    )
    company_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Telefoonnummer van de bakkerij",
    )
    kvk_number = models.CharField(max_length=20, blank=True, default="")
    btw_number = models.CharField(max_length=30, blank=True, default="")
    iban = models.CharField(max_length=40, blank=True, default="")
    bank_account_name = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Tenaamstelling bankrekening. Laat leeg om bedrijfsnaam te gebruiken.",
    )
    notification_email = models.EmailField(blank=True, default="")

    # === Homepage ===
    featured_product_count = models.PositiveIntegerField(
        default=3,
        help_text="Aantal featured producten op de homepage. Bij meer gemarkeerde producten: willekeurige selectie.",
    )
    show_faq = models.BooleanField(
        default=False,
        help_text="Toon veelgestelde vragen op de homepage",
    )

    # === Reviews ===
    reviews_enabled = models.BooleanField(default=False)

    # === Bakherinnering ===
    baking_reminder_enabled = models.BooleanField(
        default=True,
        help_text="Stuur klanten de avond voor het afhalen een bakherinnering.",
    )

    # === Magic-link login (webshop) ===
    magic_link_enabled = models.BooleanField(
        default=True,
        help_text=(
            "Laat klanten inloggen via een e-mail-inloglink (naast wachtwoord). "
            "Standaard aan voor nieuwe webshops, uit voor bestaande."
        ),
    )

    # === Socials ===
    social_instagram = models.URLField(blank=True, default="")
    social_facebook = models.URLField(blank=True, default="")
    social_tiktok = models.URLField(blank=True, default="")
    wikidata_url = models.URLField(
        blank=True,
        default="",
        help_text=(
            "Het Wikidata-item van de bakkerij, bijv. https://www.wikidata.org/wiki/Q142105804. "
            "Gaat met de socials als sameAs in de markup, zodat Google en AI-assistenten de "
            "bakkerij herkennen."
        ),
    )

    # === Juridische pagina's ===
    legal_terms_title = models.CharField(max_length=100, default="Algemene voorwaarden")
    legal_terms_content = models.TextField(blank=True, default="")
    legal_privacy_title = models.CharField(max_length=100, default="Privacyverklaring")
    legal_privacy_content = models.TextField(blank=True, default="")
    legal_cookies_title = models.CharField(max_length=100, default="Cookiebeleid")
    legal_cookies_content = models.TextField(blank=True, default="")

    # === Email configuratie ===
    mailgun_domain = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Mailgun verzenddomein voor deze bakkerij (bijv. mg.korenschoof.example).",
    )
    # Provider-agnostisch verzenddomein (Postmark e.a.). Additief naast mailgun_domain;
    # bij de cutover bepaalt het From-adres het geverifieerde Postmark-domein.
    sender_domain = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Verzenddomein voor deze bakkerij (provider-agnostisch, bijv. mg.korenschoof.example).",
    )
    # Eigen afzender ("Sanne van De Korenschoof" <sanne@...>); geldt alleen met een eigen
    # sender_domain, leeg = bestelling@ zonder naam (_get_from_email).
    afzender_naam = models.CharField(
        max_length=80,
        blank=True,
        default="",
        validators=[AFZENDER_NAAM_VALIDATOR],
        help_text="Naam in het Van-veld van mails, bijv. Sanne van De Korenschoof. Leeg = geen naam.",
    )
    afzender_lokaal = models.CharField(
        max_length=64,
        blank=True,
        default="",
        validators=[AFZENDER_LOKAAL_VALIDATOR],
        help_text="Deel vóór de @ van het afzenderadres, bijv. jan. Leeg = bestelling.",
    )
    # Per-tenant provider-override. Leeg = volg de globale EMAIL_PROVIDER-default.
    email_provider = models.CharField(
        max_length=20,
        choices=EMAIL_PROVIDER_CHOICES,
        blank=True,
        default="",
        help_text="Mail-provider voor deze bakkerij. Leeg = volg de globale default.",
    )
    notification_preference = models.CharField(
        max_length=10,
        choices=NOTIFICATION_PREFERENCE_CHOICES,
        default="both",
        help_text="Waar de bakker notificaties ontvangt.",
    )

    # === Recepturen ===
    default_production_loss = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        default=Decimal("5.0"),
        help_text="Standaard productieverlies % (deeg dat verloren gaat bij verwerking)",
    )
    default_bake_loss = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        default=Decimal("10.0"),
        help_text="Standaard bakverlies % (gewichtsverlies door verdamping in de oven)",
    )
    default_input_mode = models.CharField(
        max_length=10,
        choices=[("gram", "Gram"), ("pct", "Bakkers %")],
        default="gram",
        help_text="Default invoermodus voor nieuwe recepten",
    )
    voorraad_actief = models.BooleanField(
        default=False,
        help_text=(
            "Opt-in per bakkerij: zet de voorraad-schatting van maak-artikelen aan. "
            "Uit = de bakker ziet geen voorraad. Per recept bepaalt houd_voorraad wat meetelt."
        ),
    )
    bereiding_actief = models.BooleanField(
        default=False,
        help_text=(
            "Opt-in per bakkerij: bereidingsdagen gebruiken (winkelpot). Uit = geen enkele "
            "bereidingsgroep telt mee en bestellen werkt als voorheen."
        ),
    )
    winkelvoorraad_aan = models.BooleanField(
        default=False,
        # Ook in de database: een migratietest die een oudere Tenant-stand aanmaakt kent dit
        # veld niet, en de kolom is NOT NULL.
        db_default=False,
        help_text=(
            "Opt-in per bakkerij: het scherm Winkelvoorraad nu (wat ligt er, wat is gereserveerd, "
            "wat is vrij) met zijn tellingen en de API. Uit = geen zijbalkitem en de pagina en "
            "de API geven 404."
        ),
    )
    vandaag_te_koop_publiek = models.BooleanField(
        default=False,
        help_text=(
            "Opt-in per bakkerij: toon op de website wat er vandaag nog vrij te koop is "
            "(alleen productnaam, foto en aantal). Uit = de openbare stand is leeg."
        ),
    )
    vandaag_reserveren = models.BooleanField(
        default=False,
        help_text="Opt-in: klanten reserveren en betalen direct uit 'Vandaag nog te koop'.",
    )
    reserveer_minuten = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Zo lang ligt gereserveerd brood vast terwijl de klant betaalt.",
    )

    # === Mollie ===
    mollie_api_key = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Mollie API key voor deze tenant. Leeg = geen Mollie-betalingen voor deze tenant.",
    )

    # === Facturatie ===
    invoice_prefix = models.CharField(
        max_length=10,
        default="MF",
        help_text="Prefix voor factuurnummers, bijv. MF, WS, KEK.",
        validators=[
            RegexValidator(
                regex=r"^[A-Za-z0-9]{1,10}$",
                message=_("Prefix mag alleen letters en cijfers bevatten (max 10 tekens)."),
            )
        ],
    )
    credit_note_prefix = models.CharField(
        max_length=10,
        default="CN",
        help_text="Prefix voor creditfactuurnummers, bijv. CN.",
    )

    # === Verzamelfacturatie ===
    auto_send_invoices = models.BooleanField(
        default=False,
        help_text="True = cron verstuurt facturen direct, False = facturen als concept.",
    )
    invoice_day_of_week = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(6)],
        help_text="Factuurdag: 0=maandag t/m 6=zondag.",
    )
    auto_invoice_on_cod = models.BooleanField(
        default=False,
        help_text=(
            "True = bij een cod-order met factuurwens wordt automatisch een "
            "factuur aangemaakt. False = handmatig. Default uit om plotselinge "
            "factuurstroom bij activering te voorkomen."
        ),
    )

    # === Automatische betalingsherinneringen ===
    payment_reminders_enabled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Moment waarop de automatische betalingsherinneringen zijn aangezet. "
            "Leeg = uit. Alleen facturen met een vervaldatum op of na dit moment "
            "worden automatisch herinnerd; oudere achterstanden blijven handmatig, "
            "zodat aanzetten geen golf mails naar bestaande klanten stuurt."
        ),
    )
    reminder_1_days_after_due = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Aantal dagen na de vervaldatum voor de 1e herinnering.",
    )
    reminder_2_days_after_r1 = models.PositiveSmallIntegerField(
        default=14,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Aantal dagen na de werkelijke verzenddatum van de 1e herinnering voor de 2e.",
    )
    dunning_days_after_r2 = models.PositiveSmallIntegerField(
        default=7,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text=(
            "Aantal dagen na de werkelijke verzenddatum van de 2e herinnering waarop de "
            "aanmaning wordt klaargezet. De aanmaning zelf verstuurt de eigenaar handmatig."
        ),
    )

    # === B2B portaal ===
    b2b_upsell_category = models.ForeignKey(
        "products.ProductCategory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="upsell_tenants",
        help_text="Categorie die getoond wordt als upsell in het klantportaal. Leeg = geen upsell.",
    )

    # === Beveiliging ===
    totp_active = models.BooleanField(
        default=True,
        help_text=(
            "Hoofdschakelaar tweestapsverificatie voor deze tenant (secure by "
            "default). Uit = niemand in de tenant wordt verplicht, ook de eigenaar "
            "niet (bewuste, gelogde risk-acceptance via de Beveiliging-tab)."
        ),
    )

    # === Demo ===
    is_demo = models.BooleanField(
        default=False,
        help_text="Demo-tenant: wordt automatisch ververst door refresh_demo_orders cron.",
    )

    demo_dataset = models.CharField(
        max_length=32,
        blank=True,
        default="",
        editable=False,
        help_text="Versie van een afzonderlijke demodataset; leeg behoudt de bestaande demo-route.",
    )

    # === Onboarding ===
    onboarding_completed = models.BooleanField(default=True)
    onboarding_step = models.PositiveSmallIntegerField(default=0)

    EXPORT_FORMAT_CHOICES = [
        ("snelstart", "SnelStart"),
        ("exact", "Exact Online"),
        ("moneybird", "Moneybird"),
    ]
    accounting_export_format = models.CharField(
        max_length=20,
        choices=EXPORT_FORMAT_CHOICES,
        blank=True,
        default="",
        help_text="Boekhoudpakket voor CSV-export. Geen API-koppeling nodig.",
    )

    # === Custom domain verificatie ===
    domain_verified = models.BooleanField(
        default=False,
        help_text="True = custom domain is geverifieerd en actief. Pas na DNS-verificatie in fase 4 op True zetten.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(default_language__in=["nl", "en", "de", "fr"]),
                name="tenant_default_language_supported",
            ),
            models.CheckConstraint(
                condition=models.Q(language_pack__in=[LANGUAGE_PACK_NL, LANGUAGE_PACK_ALL]),
                name="tenant_language_pack_complete",
            ),
            models.UniqueConstraint(
                models.functions.Lower("domain"),
                condition=~models.Q(domain=""),
                name="tenant_domain_case_insensitive_unique",
            ),
        ]
        app_label = "core"
        verbose_name = "Tenant"
        verbose_name_plural = "Tenants"

    def __str__(self) -> str:
        return self.name

    # --- Staging domains (always available via slug.madeflow.nl) ---

    def get_staging_shop_domain(self) -> str:
        """Return staging shop domain: {slug}.madeflow.nl."""
        from django.conf import settings as django_settings

        return f"{self.slug}.{django_settings.MADEFLOW_DOMAIN}"

    def get_staging_backoffice_domain(self) -> str:
        """Return staging backoffice domain: {slug}-backoffice.madeflow.nl."""
        from django.conf import settings as django_settings

        return f"{self.slug}-backoffice.{django_settings.MADEFLOW_DOMAIN}"

    # --- Primary domains (custom domain with staging fallback) ---

    def get_shop_domain(self) -> str:
        """Return the shop domain based on hosting mode.

        Uses custom domain only when domain_verified=True.
        Falls back to staging domain otherwise.
        """
        if not self.domain or not self.domain_verified:
            return self.get_staging_shop_domain()
        if self.hosting_mode == self.HOSTING_MODULE:
            return f"bestellen.{self.domain}"
        return self.domain

    def get_backoffice_domain(self) -> str:
        """Return the backoffice domain.

        Uses custom domain only when domain_verified=True.
        Falls back to staging domain otherwise.
        """
        if self.backoffice_domain and self.domain_verified:
            return self.backoffice_domain
        if not self.domain or not self.domain_verified:
            return self.get_staging_backoffice_domain()
        return f"backoffice.{self.domain}"

    def get_shop_url(self) -> str:
        """Return the full shop URL."""
        return host_url(self.get_shop_domain())

    def get_backoffice_url(self) -> str:
        """Return the full backoffice URL."""
        return host_url(self.get_backoffice_domain())

    def get_staging_kassa_domain(self) -> str:
        """Return staging kassa domain: {slug}-kassa.madeflow.nl."""
        from django.conf import settings as django_settings

        return f"{self.slug}-kassa.{django_settings.MADEFLOW_DOMAIN}"

    def get_kassa_domain(self) -> str:
        """Return the kassa (POS) domain.

        Uses the custom ``kassa.{domain}`` only when domain_verified=True;
        valt anders terug op het staging-domein.
        """
        if not self.domain or not self.domain_verified:
            return self.get_staging_kassa_domain()
        return f"kassa.{self.domain}"

    def get_kassa_url(self) -> str:
        """Return the full kassa (POS) URL."""
        return host_url(self.get_kassa_domain())

    def clean(self) -> None:
        """Validate vacation mode, verzenddagen and cutoff days."""
        super().clean()

        # Validate vacation mode requires start and end dates
        if self.vacation_mode:
            if not self.vacation_start:
                raise ValidationError(
                    {
                        "vacation_start": "Vakantie startdatum is verplicht wanneer vakantiemodus actief is."
                    }
                )
            if not self.vacation_end:
                raise ValidationError(
                    {
                        "vacation_end": "Vakantie einddatum is verplicht wanneer vakantiemodus actief is."
                    }
                )
            if (
                self.vacation_start
                and self.vacation_end
                and self.vacation_end < self.vacation_start
            ):
                raise ValidationError(
                    {"vacation_end": "Vakantie einddatum moet na de startdatum liggen."}
                )

        # Versturen zonder verzenddag: de klant zou nooit een dag krijgen (vangnet
        # naast BestelprocessForm, docs/features/verzenden-per-post.md).
        if not self.bezorgdag_kiezen and not self.verzenddagen:
            raise ValidationError({"verzenddagen": gettext("Kies minstens één verzenddag.")})

        # TextField.max_length geldt alleen in formulieren; vangnet naast BestelprocessForm.
        if len(self.winkel_synoniemen) > WINKEL_SYNONIEMEN_MAX:
            fout = gettext("Maximaal %(aantal)s tekens aan synoniemen.")
            raise ValidationError({"winkel_synoniemen": fout % {"aantal": WINKEL_SYNONIEMEN_MAX}})

        # Validate order_cutoff_days max (zie core.constants.MAX_ORDER_CUTOFF_DAYS)
        if self.order_cutoff_days > MAX_ORDER_CUTOFF_DAYS:
            te_vroeg = gettext("Maximaal 7 dagen van tevoren bestellen.")
            raise ValidationError({"order_cutoff_days": te_vroeg})

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> Tenant:
        """Return the default tenant (pk=1).

        .. deprecated::
            Will be removed once all callers use ``request.tenant``
            or explicit ``--tenant-id`` parameters.
        """
        import warnings

        warnings.warn(
            "Tenant.load() is deprecated. Use request.tenant or --tenant-id instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return cls.objects.get(pk=1)
