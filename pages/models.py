"""Content pages voor tenant websites."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.translation_models import weiger_vertaalde_weergave
from core.validators import validate_uploaded_image, validate_uploaded_video


class Page(models.Model):
    """Een pagina op de tenant website.

    Twee types:
    - content: vrije tekst pagina (over ons, agenda, contact, etc.)
    - shop: rendert de webshop homepage (producten, hero, locaties)

    Eén pagina per tenant kan is_landing=True zijn (waar / naartoe redirectt).
    """

    TYPE_CONTENT = "content"
    TYPE_SHOP = "shop"

    TYPE_CHOICES = [
        (TYPE_CONTENT, "Content pagina"),
        (TYPE_SHOP, "Webshop"),
    ]

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pages",
    )
    title = models.CharField(
        max_length=200,
        help_text="Paginatitel, gebruikt in navigatie en browser tab.",
    )
    slug = models.SlugField(
        max_length=100,
        help_text="URL-pad, bijv. 'agenda' voor /agenda/.",
    )
    page_type = models.CharField(
        max_length=10,
        choices=TYPE_CHOICES,
        default=TYPE_CONTENT,
    )
    content = models.TextField(
        blank=True,
        help_text="Pagina-inhoud (HTML). Alleen voor content pagina's.",
    )
    meta_description = models.CharField(
        max_length=160,
        blank=True,
        help_text="SEO meta description (max 160 tekens).",
    )
    external_url = models.URLField(
        blank=True,
        default="",
        help_text=(
            "Laat leeg voor een gewone pagina. Vul een adres in om deze regel in "
            "het menu naar een andere site te laten wijzen, bijvoorbeeld naar de "
            "hoofdsite van de bakkerij."
        ),
    )
    is_landing = models.BooleanField(
        default=False,
        help_text="True = dit is de landingspagina (waar / naartoe gaat).",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Inactieve pagina's zijn niet bereikbaar en niet zichtbaar in navigatie.",
    )
    is_system = models.BooleanField(
        default=False,
        help_text="Systeempagina's kunnen niet verwijderd worden en hun slug is vast.",
    )
    show_in_nav = models.BooleanField(
        default=True,
        help_text="Toon in de navigatiebalk.",
    )
    nav_order = models.PositiveIntegerField(
        default=0,
        help_text="Volgorde in de navigatiebalk (lager = eerder).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nav_order", "title"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "slug"],
                name="unique_page_slug_per_tenant",
            ),
        ]

    def __str__(self) -> str:
        return self.title

    def get_absolute_url(self) -> str:
        """Waar deze regel in het menu naartoe wijst.

        Een ingevuld external_url wint: dan is deze regel een doorverwijzing naar
        een andere site en bestaat er geen eigen pagina achter.
        """
        return self.external_url or f"/{self.slug}/"

    @property
    def is_doorverwijzing(self) -> bool:
        """True als deze regel naar een andere site wijst."""
        return bool(self.external_url)

    def clean(self) -> None:
        super().clean()
        if self.is_system and self.pk:
            # tenant-unscoped: eigen pk self-diff in clean()
            current_slug = Page.objects.filter(pk=self.pk).values_list("slug", flat=True).first()
            if current_slug and self.slug != current_slug:
                raise ValidationError(
                    {"slug": gettext("De slug van een systeempagina kan niet gewijzigd worden.")}
                )
        if self.is_system and self.slug == "assortiment" and not self.is_active:
            raise ValidationError(
                {"is_active": gettext("De assortimentspagina kan niet gedeactiveerd worden.")}
            )

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        if self.is_system:
            raise ValidationError(gettext("Systeempagina's kunnen niet verwijderd worden."))
        return super().delete(*args, **kwargs)

    def save(self, *args: Any, **kwargs: Any) -> None:
        weiger_vertaalde_weergave(self)
        # Een systeempagina kan geen doorverwijzing zijn: een omgeleide webshop
        # of assortiment maakt de bestelstroom onbereikbaar.
        if self.is_system:
            self.external_url = ""
        # Zorg dat er maar 1 landing page per tenant is
        if self.is_landing:
            Page.objects.filter(tenant=self.tenant, is_landing=True).exclude(pk=self.pk).update(
                is_landing=False
            )
        super().save(*args, **kwargs)


class PageSection(models.Model):
    """Een blok op een pagina.

    Een pagina is een rij blokken, niet een veld met vrije HTML. Reden: de
    bakker beheert haar eigen site en die typt geen HTML. Elk blok heeft
    dezelfde handvatten (kop, tekst, foto, knop); het type bepaalt hoe ze
    getoond worden en welke gegevens MadeFlow er zelf bij haalt.

    De blokken die MadeFlow zelf vult (producten, locaties, recensies, agenda)
    hebben alleen een kop nodig; de inhoud komt uit de bakkerij zelf, zodat
    prijzen en openingstijden op één plek blijven staan.

    Het hero-blok is het openingsbeeld van een pagina: een grote foto met de
    titel eroverheen. Zonder dat begint elke pagina met een kop op een leeg
    vlak, en dat is het verschil tussen een pagina met tekst en een website.
    """

    TYPE_HERO = "hero"
    TYPE_TEKST = "tekst"
    TYPE_KAARTEN = "kaarten"
    TYPE_VRAGEN = "vragen"
    TYPE_TEKST_FOTO = "tekst_foto"
    TYPE_PRODUCTEN = "producten"
    TYPE_LOCATIES = "locaties"
    TYPE_RECENSIES = "recensies"
    TYPE_AGENDA = "agenda"
    TYPE_CONTACT = "contact"
    TYPE_WELKOM = "welkom"
    TYPE_CATEGORIEEN = "categorieen"
    TYPE_NIEUW = "nieuw"

    TYPE_CHOICES = [
        (TYPE_HERO, "Openingsbeeld met tekst"),
        (TYPE_TEKST, "Tekst"),
        (TYPE_KAARTEN, "Rij kaarten"),
        (TYPE_VRAGEN, "Uitklapvragen"),
        (TYPE_TEKST_FOTO, "Tekst naast foto"),
        (TYPE_PRODUCTEN, "Producten uit de webshop"),
        (TYPE_LOCATIES, "Waar je ons vindt"),
        (TYPE_RECENSIES, "Recensies"),
        (TYPE_AGENDA, "Agenda"),
        (TYPE_CONTACT, "Contact"),
        (TYPE_WELKOM, "Welkom met portret"),
        (TYPE_CATEGORIEEN, "Categorieën als tegels"),
        (TYPE_NIEUW, "Nieuw in de winkel"),
    ]

    # Blokken die hun inhoud uit MadeFlow halen: daar is alleen een kop in te
    # vullen, de rest zou de bakker dubbel laten bijhouden.
    ZELFVULLENDE_TYPES = frozenset(
        {
            TYPE_PRODUCTEN,
            TYPE_LOCATIES,
            TYPE_RECENSIES,
            TYPE_AGENDA,
            TYPE_CATEGORIEEN,
            TYPE_NIEUW,
        }
    )

    # Types die uit losse items bestaan: een rij kaarten, een lijst vragen.
    ITEM_TYPES = frozenset({TYPE_KAARTEN, TYPE_VRAGEN})

    # Het categorieblok vult zichzelf, maar de bakker kan er kaarten onder zetten om
    # te kiezen welke categorieën als tegel komen, met een korte uitleg erbij. Bij het
    # nieuw-blok kiest ze zo zelf welke producten in de rij staan.
    KIES_ITEM_TYPES = frozenset({TYPE_CATEGORIEEN, TYPE_NIEUW})

    # Types met een portret: het bolletje van het welkomblok, en bij de producten
    # wie ze kiest ("Wat ik deze week zou kiezen").
    PORTRET_TYPES = frozenset({TYPE_WELKOM, TYPE_PRODUCTEN})

    # Types die een foto tonen. Het openingsbeeld hoort hier net zo goed bij als
    # het tekst-naast-foto-blok: het template zet zijn foto bovenaan de pagina,
    # dus moet de bakker hem ook kunnen kiezen.
    FOTO_TYPES = frozenset({TYPE_HERO, TYPE_TEKST_FOTO, TYPE_WELKOM})

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="page_sections",
    )
    page = models.ForeignKey(
        Page,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    section_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default=TYPE_TEKST,
    )
    order = models.PositiveIntegerField(
        default=0,
        help_text="Volgorde op de pagina (lager = hoger).",
    )
    heading = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Kop boven het blok. Leeg = geen kop.",
    )
    kicker = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Klein regeltje boven de kop, bijvoorbeeld 'Uit de bakkerij'.",
    )
    body = models.TextField(
        blank=True,
        default="",
        help_text="De tekst van het blok.",
    )
    image = models.ImageField(
        upload_to="pages/sections/",
        blank=True,
        null=True,
        help_text="Foto bij dit blok.",
    )
    image_alt = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Wat er op de foto staat, voor wie hem niet ziet.",
    )
    link_url = models.URLField(
        blank=True,
        default="",
        help_text="Waar de knop naartoe gaat. Leeg = geen knop.",
    )
    link_text = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Tekst op de knop.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Uit = het blok staat niet op de pagina, maar blijft bewaard.",
    )
    # Alleen voor het welkomblok: wie je welkom heet, in een rond bolletje over
    # de grote foto. Met een filmpje beweegt het bolletje; zonder blijft het een
    # portret.
    portret = models.ImageField(
        upload_to=tenant_upload_path("pages/portretten/"),
        blank=True,
        null=True,
        validators=[validate_uploaded_image],
        help_text="Rond portret in het welkomblok.",
    )
    video = models.FileField(
        upload_to=tenant_upload_path("pages/video/"),
        blank=True,
        null=True,
        validators=[validate_uploaded_video],
        help_text="Kort welkomstfilmpje (mp4 of webm) in het bolletje.",
    )
    ondertekening = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Naam onder de welkomsttekst, bijvoorbeeld 'Sanne de Vries'.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "pk"]
        indexes = [models.Index(fields=["page", "order"])]

    def __str__(self) -> str:
        return f"{self.get_section_type_display()} op {self.page.title}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        weiger_vertaalde_weergave(self)
        super().save(*args, **kwargs)

    @property
    def vult_zichzelf(self) -> bool:
        """True als MadeFlow de inhoud van dit blok zelf levert."""
        return self.section_type in self.ZELFVULLENDE_TYPES

    @property
    def heeft_items(self) -> bool:
        """True als de bakker items onder dit blok zet (kaarten, vragen of gekozen tegels)."""
        return self.section_type in self.ITEM_TYPES | self.KIES_ITEM_TYPES

    @property
    def heeft_portret(self) -> bool:
        """True als dit blok een portret toont, en de bakker er dus een kiest."""
        return self.section_type in self.PORTRET_TYPES

    @property
    def heeft_foto(self) -> bool:
        """True als dit blok een foto toont, en de bakker er dus een kiest."""
        return self.section_type in self.FOTO_TYPES

    def clean(self) -> None:
        super().clean()
        # Een blok hoort bij dezelfde tenant als zijn pagina; anders lekt een
        # blok naar de site van een andere bakkerij.
        if self.page_id and self.tenant_id and self.page.tenant_id != self.tenant_id:
            raise ValidationError({"page": gettext("De pagina hoort bij een andere bakkerij.")})
        if self.link_text and not self.link_url:
            raise ValidationError({"link_url": gettext("Een knop zonder bestemming kan niet.")})
        # Een bewegend bolletje zonder gezicht: de bezoeker weet niet wie er praat
        # en de pagina toont zonder filmpje een leeg rondje.
        if self.video and not self.portret:
            raise ValidationError(
                {"portret": gettext("Kies eerst een portret voor bij het filmpje.")}
            )


class PageSectionItem(models.Model):
    """Een los item onder een blok: een kaart of een uitklapvraag.

    Een rij kaarten en een lijst vragen hebben dezelfde vorm: een kop en een
    tekst, bij een kaart eventueel met een knop. Eén model voor allebei, want
    twee bijna identieke modellen lopen na de eerste wijziging uit elkaar.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="page_section_items",
    )
    section = models.ForeignKey(
        PageSection,
        on_delete=models.CASCADE,
        related_name="items",
    )
    order = models.PositiveIntegerField(
        default=0,
        help_text="Volgorde binnen het blok (lager = eerder).",
    )
    title = models.CharField(
        max_length=200,
        help_text="De kop van de kaart, of de vraag.",
    )
    body = models.TextField(
        blank=True,
        default="",
        help_text="De tekst van de kaart, of het antwoord.",
    )
    link_url = models.URLField(
        blank=True,
        default="",
        help_text="Waar de kaart naartoe gaat. Leeg = geen link.",
    )
    link_text = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Tekst van de link op de kaart.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "pk"]
        indexes = [models.Index(fields=["section", "order"])]

    def __str__(self) -> str:
        return self.title

    def save(self, *args: Any, **kwargs: Any) -> None:
        weiger_vertaalde_weergave(self)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        # Een item hoort bij dezelfde tenant als zijn blok; anders lekt het naar
        # de site van een andere bakkerij.
        if self.section_id and self.tenant_id and self.section.tenant_id != self.tenant_id:
            raise ValidationError({"section": gettext("Het blok hoort bij een andere bakkerij.")})
        if self.link_text and not self.link_url:
            raise ValidationError({"link_url": gettext("Een link zonder bestemming kan niet.")})


# Vertaalrecords staan in een eigen module; hier geïmporteerd zodat Django ze registreert.
from pages.translation_models import (  # noqa: E402
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)

__all__ = [
    "Page",
    "PageSection",
    "PageSectionItem",
    "PageSectionItemTranslation",
    "PageSectionTranslation",
    "PageTranslation",
]
