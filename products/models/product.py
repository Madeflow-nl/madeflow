"""Product-model: kern-entiteit voor verkoopbare items.

Bevat ook image-processing pipeline (resize/center-crop naar 800x800 WebP)
en SKU-generatie. Bewust >400 regels: god-class waarvan body-split een
aparte refactor-klasse is (zie PLAN_GODFILES_OPRUIMEN Buiten scope).
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext as _

from core.allergen_service import normalize_allergens
from core.constants import MAX_PRODUCT_LEAD_DAYS, TIP_MAX
from core.storage import tenant_upload_path
from core.validators import validate_download_pdf, validate_open_days, validate_uploaded_image
from products.validators import validate_allergen_codes

from ._queryset import ProductQuerySet

# Gangen op de productiebon; Dish (het kassasysteem van de eerste horecaklant) gebruikt er negen.
GANG_MIN = 1
GANG_MAX = 9


def download_upload_path(instance: Any, filename: str) -> str:
    """Pad voor de pdf van een digitaal product, met onraadbare naam.

    ``/media/`` is zonder auth bereikbaar; de volle 32-hex UUID is de enige
    horde (zelfde norm als ``make_pdf_filename`` voor facturen). De originele
    bestandsnaam komt er niet in; de mail-bijlage krijgt later een schone naam.
    """
    return tenant_upload_path("products/downloads/")(instance, f"download-{uuid.uuid4().hex}.pdf")


def meer_info_url_fout(url: str) -> str | None:
    """Waarom deze meer-info-link niet mag, of ``None``. Leeg mag.

    Alleen een pad op de eigen webshop (``/workshop/``) of een ``https://``-adres;
    geen ``//host``, ``javascript:`` of spaties (de link komt in een ``href``).
    """
    if not url:
        return None
    if any(teken.isspace() for teken in url):
        return _("Een link mag geen spaties bevatten.")
    if url.startswith("/") and not url.startswith("//"):
        return None
    if url.startswith("https://") and len(url) > len("https://"):
        return None
    return _("Begin de link met / (een pagina van je webshop) of met https://.")


class Product(models.Model):
    """
    Represents a product in the bakery domain.
    """

    IMAGE_MAX_SIZE = (800, 800)

    objects: models.Manager[Product] = ProductQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="products",
    )
    name = models.CharField(max_length=200)
    sku = models.CharField(max_length=100, db_index=True, default="", blank=True)
    # Adres van de openbare productpagina (products/services/slug.py).
    slug = models.SlugField(max_length=210, null=True, blank=True, db_index=False, editable=False)
    slug_vastgezet_op = models.DateTimeField(null=True, blank=True, editable=False)
    description = models.TextField(blank=True)
    short_description = models.TextField(
        max_length=160,
        blank=True,
        default="",
        help_text="Korte beschrijving (tile). Max 160 tekens. Leeg = automatisch ingekorte uitgebreide beschrijving.",
    )
    is_active = models.BooleanField(default=True, help_text="Whether product is currently active")
    image = models.ImageField(
        upload_to=tenant_upload_path("products/images/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Product image (auto-resized to max 800×800 WebP)",
    )

    BADGE_CHOICES = [
        ("none", "Geen badge"),
        ("stock", "Beperkte voorraad"),
        ("soldout", "Uitverkocht"),
    ]

    badge_type = models.CharField(
        max_length=10,
        choices=BADGE_CHOICES,
        default="none",
        help_text="Badge op productkaart (Beperkte voorraad, Uitverkocht)",
    )
    rating_score = models.DecimalField(
        max_digits=2,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Gemiddelde beoordeling (1.0-5.0). Leeg = geen rating tonen.",
    )
    rating_count = models.PositiveIntegerField(
        default=0,
        help_text="Aantal beoordelingen",
    )
    image_secondary = models.ImageField(
        upload_to=tenant_upload_path("products/images/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Tweede productfoto voor hover crossfade (auto-resized naar max 800x800 WebP)",
    )

    vat_category = models.ForeignKey(
        "products.VatCategory",
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
        help_text="BTW-categorie voor dit product (bijv. Laag 9%, Hoog 21%)",
    )
    is_shipping_fee = models.BooleanField(
        default=False,
        help_text="True voor het verzendkosten-product. Max één actief per verzendsoort per tenant.",
    )
    shipping_kind = models.CharField(
        max_length=20,
        choices=[
            ("bezorgen", "Bezorgen"),
            ("pakket", "Pakket"),
            ("brievenbuspakje", "Brievenbuspakje"),
            ("retourlabel", "Retourlabel"),
            ("kleine_bestelling", "Toeslag kleine bestelling"),
        ],
        default="bezorgen",
        help_text="Verzendsoort van een verzendkosten-product. Alleen betekenisvol als is_shipping_fee.",
    )
    brievenbus_per_pakje = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Hoeveel passen er in één brievenbuspakje? Leeg = past niet.",
    )
    retourneerbaar = models.BooleanField(
        default=True,
        help_text="Mag de klant dit product per post terugsturen (docs/features/retour.md)?",
    )
    baking_reminder_enabled = models.BooleanField(
        default=True,
        help_text=(
            "Krijgt de klant de avond vooraf een bakherinnering? Zet uit voor een "
            "workshop; een bestelling met alleen zulke producten krijgt er geen."
        ),
    )
    # Tip van de bakker in het productvenster (docs/features/winkelweergave.md).
    tip = models.TextField(
        blank=True,
        default="",
        max_length=TIP_MAX,
        help_text="Korte tip van de bakker bij dit product (in het productvenster en de bevestiging).",
    )
    herkomst = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Waar het vandaan komt, bijv. 'Spelt uit de Noordoostpolder'.",
    )
    # Productkennis op de openbare pagina (docs/features/winkelpaginas.md, "Productkennis").
    gebruik = models.TextField(blank=True, default="", help_text="Waar je het voor gebruikt.")
    waarom_de_bakker = models.TextField(
        blank=True, default="", help_text="Waarom de bakker dit zelf gebruikt (vooral gereedschap)."
    )
    # Biologisch (docs/features/winkelweergave.md, "Bio-vermelding"; besluit 9 okt 2026):
    # aan = het EU-biologo op de kaart en in het productvenster, met de herkomst van de
    # landbouwgrondstoffen en de controlecode. Alleen voor gecertificeerde voedingsproducten
    # (minstens 95% biologisch); niet voor gereedschap, kommen of workshops.
    # De enige bron van deze labels: backoffice-keuzelijst en webshop lezen hier (get_..._display).
    # "NL-landbouw" mag als alle landbouwgrondstoffen in Nederland geteeld zijn
    # (Verordening (EU) 2018/848, art. 32 lid 2; besluit 2 nov 2026).
    BIO_LANDBOUW_CHOICES = [
        ("nl", "NL-landbouw"),
        ("eu", "EU-landbouw"),
        ("niet_eu", "niet-EU-landbouw"),
        ("eu_niet_eu", "EU-/niet-EU-landbouw"),
    ]
    biologisch = models.BooleanField(
        default=False,
        help_text="Gecertificeerd biologisch: toont het EU-biologo met de herkomst.",
    )
    bio_landbouw = models.CharField(
        max_length=12,
        blank=True,
        default="",
        choices=BIO_LANDBOUW_CHOICES,
        help_text="Waar de landbouwgrondstoffen geteeld zijn; verplicht bij het EU-biologo.",
    )
    # Link "Meer over dit product" in het productvenster (docs/features/winkelweergave.md).
    meer_info_url = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Link naar meer uitleg, bijv. /workshop/ of https://...",
    )
    exclude_from_production = models.BooleanField(
        default=False,
        help_text="Uitsluiten van productieplanning (bijv. verpakkingsmateriaal, verzendkosten)",
    )
    # Twee deuren (intern plan): vers brood gaat nooit per post.
    niet_per_post = models.BooleanField(
        default=False,
        help_text="Aan = alleen afhalen (bijv. vers brood); de postwinkel toont het niet.",
    )

    # ── Product detail info ──────────────────────────────────
    ingredients_text = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Ingrediëntenlijst als lopende tekst (bijv. 'tarwebloem, water, zout').",
    )
    allergens = models.JSONField(
        default=list,
        blank=True,
        validators=[validate_allergen_codes],
        help_text="EU-allergenen als lijst codes (bijv. ['gluten', 'milk']). Zie core.constants.EU_ALLERGEN_CODES.",
    )
    weight_grams = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Gewicht per stuk in grammen. Gebruikt voor kg-prijsweergave en productieberekening.",
    )
    # Per batch (Recipe.batch_invoer): hoeveel stuks van dit product één keer het recept oplevert.
    # Leeg = het aantal van het recept (default_quantity). Zelfde deeg per batch, ander aantal:
    # het stuksgewicht volgt (recipes/services/batch_yield.py, stuksgewicht_per_batch).
    stuks_per_batch = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Stuks per keer het recept (alleen bij een recept per batch). Leeg = het aantal van het recept.",
    )
    # Rekent dit product in hele batches van zijn recept (alleen bij een recept per batch)? Een
    # vastgelegde keuze, geen telling van de dag (COMMIT_R14a). Alleen de schrijver zet hem:
    # ``recipes/services/productgewicht.kies_hele_batches``, bij koppelen, bij stuks per batch en
    # bij per batch zetten.
    hele_batches = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Rekent in hele batches van het recept (vastgelegd bij koppelen of per batch zetten).",
    )
    weight_display = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Vrije gewichtsweergave (bijv. '± 780 g', 'doos van 12').",
    )
    tags = models.JSONField(
        default=list,
        blank=True,
        help_text="Productlabels als lijst strings (bijv. ['Biologisch', 'Desembrood']).",
    )

    # ── Nutrition snapshot (synced from recipe calculation) ──
    energy_kj = models.DecimalField(
        max_digits=7,
        decimal_places=0,
        null=True,
        blank=True,
        help_text="Energie in kJ per 100g (snapshot uit receptberekening)",
    )
    fat = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Vetten in g per 100g",
    )
    saturated_fat = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Waarvan verzadigd vet in g per 100g",
    )
    carbohydrates = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Koolhydraten in g per 100g",
    )
    sugars = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Waarvan suikers in g per 100g",
    )
    protein = models.DecimalField(
        max_digits=7,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Eiwitten in g per 100g",
    )
    salt = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Zout in g per 100g",
    )

    # ── Variant support ────────────────────────────────────
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="variants",
    )
    # Herkomst op de openbare pagina (docs/features/winkelpaginas.md, "Herkomst en leverancier").
    supplier = models.ForeignKey(
        "sourcing.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="producten",
        help_text="Van wie dit product komt; voedt herkomst en bio-claim op de productpagina.",
    )
    variant_name = models.CharField(max_length=100, blank=True)
    display_order = models.PositiveIntegerField(default=0, db_index=True)

    # ── Recipe koppeling (1:1, nullable) ─────────────────
    recipe = models.ForeignKey(
        "recipes.Recipe",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
    )

    # Doorverkochte grondstof (zak meel): telt in de massabalans als uitgang van dit ingrediënt,
    # aantal x weight_grams. Alleen zonder recept; validatie in products/services/massabalans_koppeling.py.
    massabalans_ingredient = models.ForeignKey(
        "recipes.Ingredient",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Grondstof die de deur uitgaat bij verkoop van dit product (massabalans).",
    )

    recipe_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip van laatste sync van receptgegevens naar dit product.",
    )
    # De declaratie zoals MadeFlow hem laatst uit het recept schreef. Staat ``ingredients_text``
    # gelijk aan deze tekst, dan volgt hij het recept; anders schreef de bakker hem zelf en blijft
    # hij staan (koude blik 4d75c0e1a, H1; besluiten de productowner 10 dec 2026).
    recipe_ingredients_text = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text="Ingrediëntendeclaratie zoals laatst uit het recept geschreven (leeg = onbekend).",
    )
    # Allergenen die het recept op het product zette terwijl de declaratie een eigen tekst van de
    # bakker was: die tekst noemt ze mogelijk niet. De backoffice waarschuwt tot de bakker de tekst
    # aanpast of synchroniseert (besluit productowner 10 dec 2026, "1a"). Zie ``declaratie_mist``.
    # Nullable: oude code (deploy-venster, terugdraaien) maakt producten zonder deze kolom aan.
    allergenen_buiten_tekst = models.JSONField(
        default=list,
        null=True,
        blank=True,
        help_text="Allergeencodes die na een eigen declaratietekst automatisch bijkwamen.",
    )

    # ── Nieuw-vlag ─────────────────────────────────────────
    is_new_until = models.DateField(
        null=True,
        blank=True,
        help_text="Product wordt als 'nieuw' getoond tot en met deze datum.",
    )

    # ── Homepage featured ───────────────────────────────
    is_featured = models.BooleanField(
        default=False,
        help_text="Toon dit product op de homepage",
    )

    # ── Webshop-volgorde ─────────────────────────────────
    webshop_order = models.PositiveIntegerField(
        default=0,
        db_index=True,
        help_text="Globale volgorde in de webshop (lager = eerder). Ingesteld via sleep-paneel.",
    )

    # ── Tekst-op-product ────────────────────────────────
    allows_custom_text = models.BooleanField(
        default=False,
        help_text="Sta toe dat de klant een persoonlijke tekst invult bij bestelling (bijv. naam op taart).",
    )
    custom_text_fee = models.DecimalField(
        max_digits=14,
        decimal_places=6,
        null=True,
        blank=True,
        help_text=(
            "Optionele meerprijs excl BTW voor persoonlijke tekst. 6 decimalen voor "
            "BTW round-trip precisie, zie ADR-0006. Leeg = gratis."
        ),
    )
    custom_text_max_chars = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Override voor maximum aantal tekens op dit product. Leeg = "
            "tenant-default (Tenant.default_custom_text_max_chars) gebruiken."
        ),
    )

    # ── Beschikbaarheid ───────────────────────────────────
    available_from = models.DateField(
        null=True,
        blank=True,
        help_text="Product beschikbaar vanaf deze datum. Leeg = geen startdatum.",
    )
    available_until = models.DateField(
        null=True,
        blank=True,
        help_text="Product beschikbaar tot en met deze datum. Leeg = geen einddatum.",
    )
    available_days: models.JSONField[list[int]] = models.JSONField(
        default=list,
        blank=True,
        validators=[validate_open_days],
        help_text="Weekdagen waarop beschikbaar (ISO: 1=ma, 7=zo). Leeg = alle dagen.",
    )
    min_order_cutoff_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(MAX_PRODUCT_LEAD_DAYS)],
        verbose_name="Besteltijd-ondergrens (dagen)",
        help_text="Leeg = volgt algemene besteltijd. Verlengt de besteltijd, verkort nooit.",
    )

    # ── Dagcapaciteit ────────────────────────────────────
    daily_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximaal aantal per dag. Leeg = onbeperkt.",
    )
    low_stock_threshold = models.PositiveIntegerField(
        default=3,
        help_text="Toon 'bijna op' badge wanneer beschikbaar aantal onder deze drempel zakt.",
    )
    weekly_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximaal aantal per week (ma-zo). Leeg = onbeperkt.",
    )

    # ── Voorraad ───────────────────────────────────
    houd_voorraad = models.BooleanField(
        default=False,
        help_text=(
            "Houd voorraad bij op dit artikel, ook zonder recept. Het voorraad-saldo "
            "wordt dan een verkooplimiet: op nul weigert de webshop. Los van de "
            "recept-opt-in (Recipe.houd_voorraad), die alleen inzicht geeft."
        ),
    )

    # Een hoofdproduct dat alleen via een variant te bestellen is (bv. koffie per
    # zak): het hoofdproduct zelf is dan geen bestelregel. Zet de catalogus-import
    # aan; de regel staat in products/services/bestelbaar.py (sinds 28 sep 2026).
    alleen_via_varianten = models.BooleanField(
        default=False,
        help_text=(
            "Alleen via een variant te bestellen: het hoofdproduct zelf kan geen "
            "bestelregel worden (de prijs erop is de vanaf-prijs voor de kaart)."
        ),
    )

    # ── Zichtbaarheid in de winkel ───────────────────────
    hide_outside_availability = models.BooleanField(
        default=False,
        help_text="Verberg dit product in de winkel buiten zijn beschikbare periode.",
    )
    hide_when_sold_out = models.BooleanField(
        default=False,
        help_text="Verberg dit product in de winkel zolang het uitverkocht is.",
    )
    hide_from_webshop = models.BooleanField(
        default=False,
        help_text="Alleen aan de kassa verkopen, niet tonen in de webshop.",
    )
    # Productiebon aan de kassa (ADR-0024, PLAN_BONPRINTERS): op welke bon het product komt
    # bij bijbestellen en afrekenen, en in welke gang (volgorde op de bon). Leeg = geen bon.
    productie_soort = models.ForeignKey(
        "kassa.ProductieSoort",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
        help_text="Op welke productiebon dit product komt (Bar, Keuken). Leeg = geen bon.",
    )
    gang = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(GANG_MIN), MaxValueValidator(GANG_MAX)],
        help_text="Gang 1 t/m 9: de volgorde op de productiebon.",
    )
    is_boeking = models.BooleanField(
        default=False,
        help_text=(
            "Boeking (workshop, proeverij): afrekenen als afspraak, los van andere "
            "producten, zonder aantal of vaste bestelling."
        ),
    )
    is_digitaal = models.BooleanField(
        default=False,
        help_text=(
            "Digitaal product (recept, uitleg): gratis, zonder bezorgen of ophalen; "
            "de klant krijgt de pdf per mail."
        ),
    )
    # Receptkoppeling (docs/features/winkelpaginas.md, "Recepten"): welke producten in dit
    # recept zitten. Alleen zinvol bij een recept (is_digitaal); tenant-grendel in
    # products/receivers.py.
    producten_in_recept = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="in_recepten"
    )
    # Receptinhoud (opbrengst, ingrediënten, stappen) voor de receptpagina en de markup;
    # vorm bewaakt door products/services/receptinhoud.py. Leeg = geen receptpagina-inhoud.
    recept_inhoud = models.JSONField(default=dict, blank=True)
    download_bestand = models.FileField(
        upload_to=download_upload_path,
        blank=True,
        validators=[validate_download_pdf],
        help_text="De pdf die de klant per mail krijgt (alleen bij een digitaal product).",
    )
    # Taal van download_bestand (COMMIT_87). Leeg = onbekend: oude uploads worden niet geraden.
    download_taal = models.CharField(
        max_length=2,
        blank=True,
        default="",
        choices=[("nl", "nl"), ("en", "en"), ("de", "de"), ("fr", "fr")],
    )

    # ── Archivering ──────────────────────────────────────
    is_archived = models.BooleanField(default=False)

    categories: models.ManyToManyField[Any, Product] = models.ManyToManyField(
        "products.ProductCategory", blank=True, related_name="products"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        ordering = ["name"]
        indexes = [
            models.Index(fields=["tenant", "is_active"]),
            models.Index(fields=["tenant", "is_archived"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "sku"], name="unique_tenant_sku"),
            models.UniqueConstraint(
                fields=["tenant", "slug"],
                condition=models.Q(slug__isnull=False),
                name="uniq_product_slug_per_tenant",
            ),
            models.UniqueConstraint(
                fields=["tenant", "shipping_kind"],
                condition=models.Q(is_shipping_fee=True, is_active=True),
                name="uniq_actief_verzendproduct_per_soort",
            ),
            models.CheckConstraint(
                condition=models.Q(gang__gte=GANG_MIN, gang__lte=GANG_MAX),
                name="product_gang_1_tot_9",
            ),
        ]

    @property
    def declaratie_mist(self) -> list[str]:
        """Allergeencodes die op het product staan maar die een eigen declaratietekst mogelijk
        niet noemt (besluit productowner 10 dec 2026, "1a"). Leeg als de tekst het recept volgt."""
        tekst = (self.ingredients_text or "").strip()
        if not tekst or tekst == (self.recipe_ingredients_text or "").strip():
            return []
        return [c for c in self.allergenen_buiten_tekst or [] if c in (self.allergens or [])]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """Validate model constraints."""
        super().clean()
        if self.parent and self.parent.parent_id:
            raise ValidationError("Een variant kan geen varianten hebben.")
        if self.supplier is not None and self.supplier.tenant_id != self.tenant_id:
            raise ValidationError({"supplier": "Deze leverancier hoort niet bij deze bakkerij."})
        if self.productie_soort is not None and self.productie_soort.tenant_id != self.tenant_id:
            raise ValidationError(
                {"productie_soort": "Deze productiesoort hoort niet bij deze bakkerij."}
            )
        # TextField.max_length geldt alleen in formulieren; vangnet naast de serializer.
        if len(self.tip) > TIP_MAX:
            raise ValidationError({"tip": f"Maximaal {TIP_MAX} tekens."})
        fout = meer_info_url_fout(self.meer_info_url)
        if fout:
            raise ValidationError({"meer_info_url": fout})

    def _normaliseer_digitaal(self, save_kwargs: dict[str, Any]) -> None:
        """Fail-closed vangnet: een digitaal product gaat nooit de productie in.

        Geldt op elk schrijfpad (API, import, shell). Bij ``update_fields`` gaat
        het veld mee, anders zou de normalisatie stil niet opgeslagen worden.
        """
        if not self.is_digitaal or self.exclude_from_production:
            return
        self.exclude_from_production = True
        update_fields = save_kwargs.get("update_fields")
        if update_fields is not None:
            save_kwargs["update_fields"] = {*update_fields, "exclude_from_production"}

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save the product, auto-generating SKU and processing images."""
        if getattr(self, "_vertaalde_weergave", False):
            raise ValueError("Product met vertaalde weergave wordt nooit opgeslagen.")
        # Lokale import: products.services importeert Product, dus een
        # module-level import zou een circulaire import veroorzaken.
        from products.services import image_processing, slug, thumbnails

        # Fail-closed vangnet: normaliseer allergenen op elk schrijfpad
        # (import, shell, bulk). De serializer/form blijft de luide
        # buitendeur (400 bij ongeldige code); dit dekt callers die die
        # overslaan. drop_unknown=True zodat een niet-allergeen geen
        # latere serializer-400 veroorzaakt bij bewerken.
        self.allergens = normalize_allergens(self.allergens or [], drop_unknown=True)
        self._normaliseer_digitaal(kwargs)

        if self.sku:
            super().save(*args, **kwargs)
        else:
            self._save_with_generated_sku(*args, **kwargs)
        update_fields = kwargs.get("update_fields")
        if update_fields is None or "name" in update_fields:
            slug.ken_slug_toe(self)
        fields_to_update: list[str] = []
        for field_name in ("image", "image_secondary"):
            if image_processing.process_image_field(self, field_name, self.IMAGE_MAX_SIZE):
                fields_to_update.append(field_name)
        if fields_to_update:
            super().save(update_fields=fields_to_update)
        # Kleine versie voor tegels/mandje (docs/features/snelle-productfotos.md).
        # Na de verwerking hierboven, zodat hij uit de definitieve foto komt.
        for field_name in ("image", "image_secondary"):
            thumbnails.ensure_thumbnail_safely(getattr(self, field_name))

    @property
    def image_small_url(self) -> str | None:
        """Url van de kleine foto (360 px), terugval op de volle; None zonder foto."""
        from products.services.thumbnails import thumbnail_url

        return thumbnail_url(self.image)

    @property
    def image_secondary_small_url(self) -> str | None:
        """Als ``image_small_url``, voor de tweede foto (hover op de tegel)."""
        from products.services.thumbnails import thumbnail_url

        return thumbnail_url(self.image_secondary)

    def _save_with_generated_sku(self, *args: Any, **kwargs: Any) -> None:
        """Insert met auto-gegenereerde SKU, race-bestendig.

        Bij gelijktijdige inserts kunnen twee producten dezelfde SKU genereren
        (check-then-insert race). De savepoint vangt de unique-botsing op zonder
        een omliggende transactie te breken, en probeert het met een verse SKU.
        """
        from django.db import IntegrityError, transaction

        for attempt in range(5):
            self.sku = self._generate_sku(self.tenant_id)
            try:
                with transaction.atomic():
                    super().save(*args, **kwargs)
                return
            except IntegrityError as exc:
                # Portable over backends: Postgres noemt de constraint
                # 'unique_tenant_sku', SQLite de kolommen '...sku'. Beide bevatten
                # 'sku'; we komen hier alleen op het auto-SKU-pad, dus dat volstaat.
                if "sku" not in str(exc).lower() or attempt == 4:
                    raise

    @staticmethod
    def _generate_sku(tenant_id: int) -> str:
        """Generate next SKU in sequence with retry on collision."""
        import uuid

        max_retries = 5
        for _attempt in range(max_retries):
            last = Product.objects.filter(tenant_id=tenant_id, sku__startswith="SKU-").aggregate(
                models.Max("sku")
            )["sku__max"]
            if last:
                try:
                    num = int(last.split("-")[1]) + 1
                except (ValueError, IndexError):
                    num = 1
            else:
                num = 1

            candidate = f"SKU-{num:04d}"
            if not Product.objects.filter(tenant_id=tenant_id, sku=candidate).exists():
                return candidate

            # Collision: try next number
            candidate = f"SKU-{num + 1:04d}"
            if not Product.objects.filter(tenant_id=tenant_id, sku=candidate).exists():
                return candidate

        # Fallback: UUID-based SKU
        return f"SKU-{uuid.uuid4().hex[:8].upper()}"

    def archive(self) -> None:
        """Archive product and all its variants."""
        self.is_archived = True
        self.is_active = False
        self.save(update_fields=["is_archived", "is_active", "updated_at"])
        self.variants.update(is_archived=True, is_active=False)

    def restore(self) -> None:
        """Restore archived product."""
        self.is_archived = False
        self.save(update_fields=["is_archived", "updated_at"])

    def effective_custom_text_max_chars(self) -> int:
        """Geeft het effectieve max-tekens voor custom_text op dit product.

        Per-product override (``custom_text_max_chars``) wint als die ingevuld is;
        anders valt het terug op de tenant-default. Geen extra query: gebruikt
        ``self.tenant`` als die al geladen is (callers laden product met
        ``select_related('tenant')``).
        """
        if self.custom_text_max_chars is not None:
            return self.custom_text_max_chars
        return self.tenant.default_custom_text_max_chars

    @property
    def effective_short_description(self) -> str:
        from products.utils import truncate_chars_word_boundary

        return self.short_description or truncate_chars_word_boundary(self.description, 160)

    @property
    def effective_long_description(self) -> str:
        return self.description or self.short_description or ""

    @property
    def is_new(self) -> bool:
        """Product is 'nieuw' als is_new_until in de toekomst of vandaag is."""
        from django.utils import timezone

        if self.is_new_until is None:
            return False
        return self.is_new_until >= timezone.localdate()

    @property
    def is_recipe_stale(self) -> bool:
        """True when the linked recipe has been updated after the last sync."""
        if self.recipe is None:
            return False
        if self.recipe_synced_at is None:
            return True
        return self.recipe.updated_at > self.recipe_synced_at

    @property
    def echte_sync_achterstand(self) -> bool:
        """Zou "Sync nu" iets veranderen (``sync_products.echte_achterstand``; oranje 10 dec)?"""
        from recipes.services.sync_products import echte_achterstand

        return echte_achterstand(self)

    @property
    def effectieve_massabalans_ingredient_id(self) -> int | None:
        """Het ingrediënt voor de massabalans: eigen koppeling, anders die van het hoofdproduct."""
        if self.massabalans_ingredient_id:
            return int(self.massabalans_ingredient_id)
        if self.parent_id and self.parent is not None and self.parent.massabalans_ingredient_id:
            return int(self.parent.massabalans_ingredient_id)
        return None

    @property
    def capacity_root(self) -> Product:
        """Product waar de capaciteit op leeft: parent voor varianten, self voor standalone."""
        if self.parent_id and self.parent is not None:
            return self.parent
        return self

    @property
    def boeking_effectief(self) -> bool:
        """Boeking-vlag met variant->parent-fallback (zie docs/features/boeking-product.md).

        Een variant van een boeking is zelf ook een boeking, ook als de vlag alleen
        op de parent staat. Callers laden varianten met ``select_related("parent")``.
        """
        if self.is_boeking:
            return True
        return bool(self.parent_id and self.parent is not None and self.parent.is_boeking)

    def effective_min_order_cutoff_days(self) -> int | None:
        """Besteltijd-ondergrens met variant->parent-fallback.

        Een variant zonder eigen `min_order_cutoff_days` erft die van de parent
        (net als de beschikbaarheidsvelden in `is_available_on`). None = geen
        ondergrens, het product volgt de algemene besteltijd.
        """
        if self.min_order_cutoff_days is not None:
            return self.min_order_cutoff_days
        if self.parent_id and self.parent is not None:
            return self.parent.min_order_cutoff_days
        return None

    def is_available_on(self, check_date: datetime.date) -> bool:
        """Check if this product is available on a given date.

        Checks is_active, is_archived, available_from, available_until,
        and available_days. Variants without own availability fields
        delegate to parent.
        """
        if not self.is_active or self.is_archived:
            return False

        has_own_availability = (
            self.available_from is not None
            or self.available_until is not None
            or len(self.available_days) > 0
        )
        if not has_own_availability and self.parent is not None:
            return self.parent.is_available_on(check_date)

        if self.available_from and check_date < self.available_from:
            return False
        if self.available_until and check_date > self.available_until:
            return False
        if self.available_days and check_date.isoweekday() not in self.available_days:
            return False

        return True

    def get_default_price(self) -> Decimal | None:
        """Return default-category price excl BTW (ignores is_available for display)."""
        product_price = self.prices.filter(category__is_default=True).first()
        if product_price:
            return product_price.price
        return None

    # Backwards compat alias — callers should prefer get_default_price()
    get_retail_price = get_default_price
