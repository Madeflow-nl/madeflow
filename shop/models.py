"""
Shop models for the webshop.
"""

from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantManager, TenantQuerySet
from core.models import Tenant
from core.sanitize import sanitize_html
from core.translation_models import weiger_vertaalde_weergave


class FaqItem(models.Model):
    """
    FAQ item for the webshop.

    Each tenant can have their own set of FAQ items.
    Items are ordered by sort_order and can be toggled active/inactive.
    HTML in the answer field is sanitized on save via core.sanitize.
    """

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="faq_items",
        help_text="Tenant this FAQ item belongs to.",
    )
    question = models.CharField(
        max_length=300,
        help_text="The question (max 300 characters).",
    )
    answer = models.TextField(
        help_text="The answer (HTML from TipTap editor, sanitized on save).",
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        help_text="Display order (lower numbers appear first).",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Only active FAQ items are shown on the website.",
    )
    show_on_order_page = models.BooleanField(
        default=False,
        help_text="Toon deze vraag ook bij de bestelpagina.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantManager()
    tenant_objects = TenantManager()

    class Meta:
        ordering = ["sort_order", "created_at"]
        verbose_name = "FAQ Item"
        verbose_name_plural = "FAQ Items"

    def __str__(self) -> str:
        return self.question[:50]

    def save(self, *args: Any, **kwargs: Any) -> None:
        weiger_vertaalde_weergave(self)
        self.answer = sanitize_html(self.answer)
        super().save(*args, **kwargs)


class ContactBericht(models.Model):
    """Een bericht dat een bezoeker via het contactblok op de site stuurt.

    Tenant-scoped. Het record is de bron van waarheid: ook als de mail naar de
    bakker faalt blijft het bericht staan, zodat een klantvraag niet verdwijnt
    in een mailprobleem. Zelfde afweging als bij WorkshopAanvraag.
    """

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="contact_berichten",
        help_text="Tenant waar dit bericht bij hoort.",
    )
    naam = models.CharField(max_length=200)
    email = models.EmailField()
    bericht = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    afgehandeld = models.BooleanField(default=False)

    objects = TenantManager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Contactbericht"
        verbose_name_plural = "Contactberichten"

    def __str__(self) -> str:
        datum = self.created_at.strftime("%d-%m-%Y") if self.created_at else "concept"
        return f"{self.naam} ({datum})"


class WorkshopAanvraag(models.Model):
    """
    Aanvraag voor een Desembrood-workshop via de publieke webshop-pagina.

    Tenant-scoped (alleen zichtbaar voor de aanvragende tenant). De aanvraag is
    de bron van waarheid: ook als de notificatie- of bevestigingsmail faalt,
    blijft het record staan zodat de bakker de lead niet verliest.
    """

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="workshop_aanvragen",
        help_text="Tenant waar deze workshop-aanvraag bij hoort.",
    )
    naam = models.CharField(max_length=200)
    email = models.EmailField()
    opmerking = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    afgehandeld = models.BooleanField(default=False)

    objects = TenantManager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Workshop aanvraag"
        verbose_name_plural = "Workshop aanvragen"

    def __str__(self) -> str:
        datum = self.created_at.strftime("%d-%m-%Y") if self.created_at else "concept"
        return f"{self.naam} ({datum})"


class IndexNowMelding(models.Model):
    """Een gewijzigde winkelpagina die nog aan IndexNow doorgegeven moet worden.

    De cron ``ping_indexnow`` stuurt ze per minuut samen door en ruimt ze op
    (docs/features/winkelpaginas.md, "IndexNow"). Eén rij per adres: een tweede wijziging in
    dezelfde minuut geeft geen tweede melding.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="indexnow_meldingen")
    url = models.URLField(max_length=500)
    aangemaakt_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "url"], name="uniq_indexnow_url")]

    def __str__(self) -> str:
        return self.url


class KennisVraag(models.Model):
    """Een vakvraag van een klant of workshopdeelnemer, met het antwoord van de bakker.

    Elke gepubliceerde vraag is een eigen winkelpagina (``/winkel/kennis/vragen/<slug>/``),
    zodat zoekmachines en AI-assistenten precies dit antwoord vinden
    (docs/features/winkelpaginas.md, "Vraagpagina's"). Bewust los van ``FaqItem``: dat zijn
    praktische vragen over bestellen en afhalen, met een eigen plek op de bestelpagina.
    """

    ONDERWERPEN = [
        ("desem", "Desem"),
        ("temperatuur", "Temperatuur en planning"),
        ("bloem", "Bloem en meel"),
        ("bakken", "Kneden, vormen en bakken"),
    ]

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="kennisvragen")
    slug = models.SlugField(max_length=120)
    vraag = models.CharField(max_length=300)
    antwoord = models.TextField(help_text="Platte tekst; een witregel begint een nieuwe alinea.")
    onderwerp = models.CharField(max_length=20, choices=ONDERWERPEN)
    producten = models.ManyToManyField("products.Product", blank=True, related_name="kennisvragen")
    bron = models.CharField(max_length=200, blank=True, help_text="Bijv. 'Workshop 4 okt 2026'.")
    volgorde = models.PositiveIntegerField(default=0)
    gepubliceerd = models.BooleanField(default=False)
    aangemaakt_op = models.DateTimeField(auto_now_add=True)
    gewijzigd_op = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["volgorde", "pk"]
        verbose_name = "kennisvraag"
        verbose_name_plural = "kennisvragen"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "slug"], name="uniq_kennisvraag_slug")
        ]

    def __str__(self) -> str:
        return self.vraag


class KennisArtikel(models.Model):
    """Een verhaal van de bakker in de kennisrubriek, bijv. waarom zij biologisch en lokaal bakt.

    Elk gepubliceerd artikel is een eigen winkelpagina (``/winkel/kennis/<slug>/``,
    docs/features/winkelpaginas.md, "Artikelen"). Platte tekst zoals bij ``KennisVraag``: een
    witregel begint een nieuwe alinea, een regel die met ``## `` begint is een tussenkop. Geen
    HTML, zodat er niets te ontsmetten valt. De knoppen onderaan zijn interne paden.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="kennisartikelen")
    slug = models.SlugField(max_length=120)
    titel = models.CharField(max_length=200)
    beschrijving = models.CharField(
        max_length=160, help_text="Voor zoekmachines en het overzicht; max. 160 tekens."
    )
    tekst = models.TextField(
        help_text="Platte tekst; een witregel begint een nieuwe alinea, '## ' een tussenkop."
    )
    onderwerp = models.CharField(
        max_length=20,
        choices=KennisVraag.ONDERWERPEN,
        blank=True,
        help_text="Bij 'Bloem en meel' staat het artikel ook onder de bloemtypen en bloemkiezer.",
    )
    knoppen = models.JSONField(
        default=list,
        blank=True,
        help_text='Lijst van {"tekst": .., "url": "/winkel/.."}; alleen paden op deze site.',
    )
    volgorde = models.PositiveIntegerField(default=0)
    gepubliceerd = models.BooleanField(default=False)
    aangemaakt_op = models.DateTimeField(auto_now_add=True)
    gewijzigd_op = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["volgorde", "pk"]
        verbose_name = "kennisartikel"
        verbose_name_plural = "kennisartikelen"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "slug"], name="uniq_kennisartikel_slug")
        ]

    def __str__(self) -> str:
        return self.titel


# Vertaalrecords staan in een eigen module; hier geïmporteerd zodat Django ze registreert.
from shop.translation_models import FaqItemTranslation, TenantTextTranslation  # noqa: E402

__all__ = [
    "ContactBericht",
    "FaqItem",
    "FaqItemTranslation",
    "IndexNowMelding",
    "KennisArtikel",
    "KennisVraag",
    "TenantTextTranslation",
    "WorkshopAanvraag",
]
