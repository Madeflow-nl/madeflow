"""AgendaItem: activiteit op de (externe) website van een tenant.

Niet te verwarren met de agenda-productbeschikbaarheid (datumkiezer in de
webshop-checkout): dit zijn evenementen (burendag, lunch, open training) die de
tenant in de backoffice beheert en die een externe site via de publieke feed
`/api/website/agenda/` uitleest.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext as _

from core.logging import get_logger
from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.validators import validate_uploaded_image

logger = get_logger(__name__)

ACTION_URL_PREFIXES = ("https://", "/", "mailto:", "tel:")


def validate_action_url(value: str) -> None:
    """Knop-link: alleen https, relatief pad, mailto: of tel: (geen javascript:/http:)."""
    if value and not value.startswith(ACTION_URL_PREFIXES):
        raise ValidationError(_("Link moet beginnen met https://, /, mailto: of tel:."))


class AgendaItem(models.Model):
    """Eén activiteit op de website-agenda van een tenant."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="website_agenda_items",
        help_text="Tenant waar dit agenda-item bij hoort.",
    )
    title = models.CharField(max_length=120, help_text="Titel, bv. 'Lunch tussen de paarden'.")
    subtitle = models.CharField(
        max_length=160, blank=True, default="", help_text="Korte ondertitel (optioneel)."
    )
    date = models.DateField(help_text="Datum van de activiteit.")
    time_text = models.CharField(
        max_length=40, blank=True, default="", help_text="Tijd als tekst, bv. '14:00 – 16:00'."
    )
    price_text = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Prijs als tekst, bv. '€ 50 p.p.'. Leeg = gratis.",
    )
    organizer = models.CharField(
        max_length=80, blank=True, default="", help_text="Wie organiseert (naam)."
    )
    summary = models.TextField(
        blank=True, default="", help_text="Korte samenvatting (1–2 zinnen) voor overzichten."
    )
    description = models.TextField(
        blank=True,
        default="",
        help_text="Volledige tekst; een lege regel begint een nieuwe alinea.",
    )
    image = models.ImageField(
        upload_to=tenant_upload_path("agenda/"),
        validators=[validate_uploaded_image],
        blank=True,
        help_text="Foto of poster (optioneel).",
    )
    action_label = models.CharField(
        max_length=40, blank=True, default="", help_text="Knoptekst, bv. 'Aanmelden'."
    )
    action_url = models.CharField(
        max_length=500,
        blank=True,
        default="",
        validators=[validate_action_url],
        help_text="Link achter de knop: https://…, /pad/, mailto:… of tel:…",
    )
    is_published = models.BooleanField(
        default=True, help_text="Alleen gepubliceerde items staan in de feed."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "website_agenda"
        ordering = ["date", "time_text", "created_at"]
        verbose_name = "Agenda-item"
        verbose_name_plural = "Agenda-items"

    def __str__(self) -> str:
        return f"{self.title} ({self.date:%d-%m-%Y})"

    def _image_has_changed(self) -> bool:
        if not self.pk:
            return bool(self.image)
        # tenant-unscoped: eigen pk self-diff bij save
        db_val = AgendaItem.objects.filter(pk=self.pk).values_list("image", flat=True).first()
        current = self.image.name if self.image else ""
        return current != (db_val or "")

    def _process_image_on_upload(self) -> None:
        """Nieuwe upload: verkleinen (max 800px), EXIF strippen, optimaliseren."""
        from branding.logo_processing import process_showcase_image

        if not self.image:
            return
        processed = process_showcase_image(self.image, name_prefix="agenda")
        old_name = self.image.name
        self.image.save(processed.name, processed, save=False)
        logger.info(f"Agenda image processed: {old_name} -> {self.image.name}")

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        if self._image_has_changed() and self.image:
            self._process_image_on_upload()
        super().save(*args, **kwargs)
