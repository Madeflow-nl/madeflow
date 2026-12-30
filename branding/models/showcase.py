"""ShowcaseCard: foto+quote-kaart voor 'Uit de bakkerij' homepage-sectie."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from core.logging import get_logger
from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.validators import validate_uploaded_image

logger = get_logger(__name__)


class ShowcaseCard(models.Model):
    """A showcase card for the 'Uit de bakkerij' homepage section.

    Each card has a photo (left card) and quote text (right card) displayed
    in the overlapping angled card layout. Maximum 4 active cards per tenant.
    """

    objects = TenantQuerySet.as_manager()

    MAX_ACTIVE_CARDS = 4

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="showcase_cards",
        help_text="Tenant this showcase card belongs to.",
    )
    image = models.ImageField(
        upload_to=tenant_upload_path("showcase/"),
        validators=[validate_uploaded_image],
        help_text="Foto voor de fotokaart.",
    )
    caption = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Onderschrift onder de foto (bijv. 'Pain d'Epi').",
    )
    quote = models.TextField(
        help_text="Tekst op de tekstkaart (bijv. 'Het deeg heeft de hele nacht de tijd gehad...').",
    )
    signature = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Ondertekening onder de quote (bijv. '- de bakker').",
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        help_text="Volgorde (lager = eerder).",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Alleen actieve kaarten worden getoond op de homepage.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "branding"
        ordering = ["sort_order", "created_at"]
        verbose_name = "Showcase kaart"
        verbose_name_plural = "Showcase kaarten"

    def __str__(self) -> str:
        return self.quote[:50] if self.quote else f"ShowcaseCard #{self.pk}"

    def clean(self) -> None:
        """Validate max 4 active cards per tenant."""
        if self.is_active:
            qs = ShowcaseCard.objects.filter(is_active=True, tenant_id=self.tenant_id).exclude(
                pk=self.pk
            )
            if qs.count() >= self.MAX_ACTIVE_CARDS:
                raise ValidationError(
                    f"Maximaal {self.MAX_ACTIVE_CARDS} actieve showcase kaarten toegestaan."
                )

    def _image_has_changed(self) -> bool:
        """Check if image field has changed compared to the database."""
        if not self.pk:
            return bool(self.image)
        # tenant-unscoped: eigen pk self-diff bij save
        db_val = ShowcaseCard.objects.filter(pk=self.pk).values_list("image", flat=True).first()
        current = self.image.name if self.image else ""
        return current != (db_val or "")

    def _process_image_on_upload(self) -> None:
        """Auto-process showcase image when uploaded.

        Resizes to max 800px, strips EXIF, optimizes.
        """
        from ..logo_processing import process_showcase_image

        if not self.image:
            return

        processed = process_showcase_image(self.image)
        old_name = self.image.name
        self.image.save(processed.name, processed, save=False)
        logger.info(f"Showcase image processed: {old_name} -> {self.image.name}")

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Process image on upload and validate."""
        self.full_clean()
        if self._image_has_changed() and self.image:
            self._process_image_on_upload()
        super().save(*args, **kwargs)
