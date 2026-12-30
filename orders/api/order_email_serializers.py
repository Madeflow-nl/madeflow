"""Serializers voor order-mail acties (Laag 2 van mail-communicatiesysteem)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from gifts.services.mail_policy import GIFT_NO_ROUTINE_MAIL, order_gets_mail
from notifications.models import EmailDeliveryLog
from notifications.services.resend import RESENDABLE_EMAIL_TYPES


class ResendOrderEmailSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideer een resend-verzoek voor een order-mail.

    - `email_type` is een ChoiceField op RESENDABLE_EMAIL_TYPES; ongeldige
      waarden worden door DRF zelf afgevangen ("is not a valid choice").
    - `validate` (cross-field): er moet eerder een EmailDeliveryLog van dit
      type voor deze order bestaan (logbron-check, matcht de UI die de knop
      alleen toont op bestaande mail-rijen). Vereist `order` in de
      serializer-context.
    - Een cadeauorder krijgt geen routinemail opnieuw (buitendeur van
      `gifts.services.mail_policy`; de resend-service toetst hetzelfde).
    """

    email_type = serializers.ChoiceField(choices=RESENDABLE_EMAIL_TYPES)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order = self.context.get("order")
        if order is None:
            raise serializers.ValidationError(
                {"non_field_errors": "Order ontbreekt in serializer-context."}
            )
        email_type = attrs["email_type"]
        if not order_gets_mail(order, email_type):
            raise serializers.ValidationError({"email_type": GIFT_NO_ROUTINE_MAIL})
        prior_exists = EmailDeliveryLog.objects.filter(
            tenant=order.tenant, order_id=order.id, email_type=email_type
        ).exists()
        if not prior_exists:
            raise serializers.ValidationError(
                {
                    "email_type": (
                        f"Type {email_type!r} hoort niet bij deze order: "
                        "deze mail is nog niet eerder verstuurd."
                    )
                }
            )
        return attrs
