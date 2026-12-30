from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext

from core.storage import tenant_upload_path
from core.validators import validate_uploaded_image


class Announcement(models.Model):
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="announcements",
    )
    title = models.CharField(max_length=120)
    body = models.TextField(max_length=2000)
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True)
    blocks_orders = models.BooleanField(default=False)
    pickup_locations = models.ManyToManyField(
        "orders.PickupLocation",
        blank=True,
        related_name="closures",
    )
    # Optionele foto boven de tekst in de mail. Verwerkt tot JPEG (mailclients
    # tonen geen WebP) via announcements.services_image.prepare_announcement_image.
    image = models.ImageField(
        upload_to=tenant_upload_path("announcements/"),
        blank=True,
        null=True,
        validators=[validate_uploaded_image],
    )
    show_on_website = models.BooleanField(default=False)
    show_in_order_confirmation = models.BooleanField(default=False)
    show_in_order_modified = models.BooleanField(default=False)
    show_in_ready_for_pickup = models.BooleanField(default=False)
    show_in_invoice = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        db_table = "announcements_announcement"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("tenant", "is_active", "start_date", "end_date")),
        ]

    def clean(self) -> None:
        super().clean()

        self.title = self.title.strip()
        self.body = self.body.strip()

        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "Einddatum moet op of na startdatum liggen."})

        channels = (
            self.show_on_website,
            self.show_in_order_confirmation,
            self.show_in_order_modified,
            self.show_in_ready_for_pickup,
            self.show_in_invoice,
        )
        if not self.blocks_orders and not any(channels):
            raise ValidationError(gettext("Selecteer minimaal een kanaal."))

    def is_currently_active(self, on_date: date | None = None) -> bool:
        if on_date is None:
            on_date = timezone.localdate()
        return self.is_active and self.start_date <= on_date <= self.end_date

    def __str__(self) -> str:
        return f"{self.title} ({self.start_date} t/m {self.end_date})"
