"""Vast uitgegeven cadeaurecht; een verwijzing vertegenwoordigt één doorgave."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models
from django.db.models.functions import Lower, Trim

from core.managers import TenantQuerySet
from core.model_fields import EncryptedCharField


class GiftGrant(models.Model):
    class Source(models.TextChoices):
        SIGNUP = "signup", "Aanmelding"
        REFERRAL = "referral", "Doorgegeven"

    objects: models.Manager[GiftGrant] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    campaign = models.ForeignKey("gifts.GiftCampaign", on_delete=models.PROTECT)
    email = models.EmailField()
    first_name = models.CharField(max_length=80, blank=True, default="")
    giver_name = models.CharField(max_length=80, blank=True, default="")
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    # Wanneer de mailbox bewezen is (bevestigklik, al bevestigde lezer of doorgegeven
    # cadeau). Alleen bevestigde rechten tellen tegen de campagnelimiet (B7/B9,
    # BakteamROOD okt 2026); onbevestigde ruimt run_cron na 24 uur op.
    confirmed_at = models.DateTimeField(null=True, blank=True)
    code = EncryptedCharField(max_length=255, blank=True, default="")
    code_digest = models.CharField(max_length=64, blank=True, default="")
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.SIGNUP)
    referred_by = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="referral"
    )
    order = models.OneToOneField(
        "orders.Order", null=True, blank=True, on_delete=models.PROTECT, related_name="gift_grant"
    )
    # De ene gratis eenheid: een echte productregel met expliciete cadeauverwijzing.
    order_line = models.OneToOneField(
        "orders.OrderLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="gift_grant",
    )

    class Meta:
        indexes = [models.Index(fields=["tenant", "campaign"], name="gift_grant_tenant_campaign")]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code_digest"],
                condition=~models.Q(code_digest=""),
                name="gift_grant_tenant_code_digest",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(code="", code_digest="")
                    | (~models.Q(code="") & ~models.Q(code_digest=""))
                ),
                name="gift_grant_complete_credentials",
            ),
            models.UniqueConstraint(
                Lower(Trim("email")), models.F("campaign"), name="gift_grant_campaign_email"
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at=models.F("issued_at") + timedelta(days=90)),
                name="gift_grant_exact_ninety_days",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(source="signup", referred_by__isnull=True)
                    | models.Q(source="referral", referred_by__isnull=False)
                ),
                name="gift_grant_source_matches_parent",
            ),
            models.CheckConstraint(
                condition=models.Q(referred_by__isnull=True)
                | ~models.Q(referred_by=models.F("pk")),
                name="gift_grant_no_self_referral",
            ),
            models.CheckConstraint(
                condition=models.Q(order_line__isnull=True) | models.Q(order__isnull=False),
                name="gift_grant_line_needs_order",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        for field in ("campaign", "product", "referred_by", "order"):
            if getattr(self, f"{field}_id"):
                try:
                    related = getattr(self, field)
                except ObjectDoesNotExist:
                    errors[field] = "Deze verwijzing bestaat niet."
                    continue
                if related.tenant_id != self.tenant_id:
                    errors[field] = "Deze verwijzing hoort bij een andere bakkerij."
        if (
            self.referred_by_id
            and "referred_by" not in errors
            and self.referred_by is not None
            and self.referred_by.campaign_id != self.campaign_id
        ):
            errors["referred_by"] = "Doorgeven kan alleen binnen dezelfde campagne."
        if self.order_line_id:
            try:
                line_order_id = self.order_line.order_id if self.order_line else None
            except ObjectDoesNotExist:
                line_order_id = None
            if line_order_id is None or line_order_id != self.order_id:
                errors["order_line"] = "De cadeauregel hoort bij een andere bestelling."
        errors.update(self._immutable_errors())
        if errors:
            raise ValidationError(errors)

    def _immutable_errors(self) -> dict[str, str]:
        if self._state.adding:
            return {}
        fields = (
            "tenant_id",
            "campaign_id",
            "email",
            "product_id",
            "issued_at",
            "expires_at",
            "source",
            "referred_by_id",
            "giver_name",
        )
        # tenant-unscoped: oorspronkelijke tenant controleren vóór een wijziging, nooit extern tonen.
        original_query = GiftGrant.objects.filter(pk=self.pk)
        original = original_query.values(
            *fields, "order_id", "order_line_id", "code", "code_digest"
        ).first()
        if original is None:
            return {"__all__": "Het oorspronkelijke cadeaurecht bestaat niet meer."}
        if any(original[field] != getattr(self, field) for field in fields):
            return {"__all__": "Een uitgegeven cadeaurecht kan niet worden gewijzigd."}
        if original["code"] and (
            original["code"] != self.code or original["code_digest"] != self.code_digest
        ):
            return {"__all__": "De code van een uitgegeven cadeau staat vast."}
        if original["order_id"] is not None and original["order_id"] != self.order_id:
            return {"order": "Een verzilverd cadeau blijft bij zijn oorspronkelijke bestelling."}
        if (
            original["order_line_id"] is not None
            and original["order_line_id"] != self.order_line_id
        ):
            return {"order_line": "De cadeauregel blijft bij zijn oorspronkelijke bestelling."}
        return {}

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = self.email.strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)
