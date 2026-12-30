from __future__ import annotations

from typing import Any

from rest_framework import serializers

ONE_CLICK_FIELD = "List-Unsubscribe"


class NewsletterUnsubscribeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Knop of pagina-JS: expliciet afmelden of, daarna, expliciet weer aanmelden."""

    action = serializers.ChoiceField(
        choices=("unsubscribe", "resubscribe"),
        error_messages={"required": "Kies afmelden of weer aanmelden."},
    )


class NewsletterOneClickSerializer(serializers.Serializer):  # type: ignore[misc]
    """RFC 8058: het mailprogramma post exact `List-Unsubscribe=One-Click`."""

    def get_fields(self) -> dict[str, Any]:
        # Veldnaam met koppelteken kan niet als klasse-attribuut.
        return {ONE_CLICK_FIELD: serializers.ChoiceField(choices=("One-Click",))}
