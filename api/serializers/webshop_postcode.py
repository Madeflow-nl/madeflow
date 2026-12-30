"""Buitendeur van GET /api/postcode/ (docs/features/checkout-post.md, punt 6).

Alleen een Nederlandse postcode en een huisnummer: het endpoint is geen open proxy
naar PDOK, er gaat nooit vrije tekst door.
"""

from __future__ import annotations

from django.utils.translation import gettext
from rest_framework import serializers

from orders.services.postcode_opzoeken import MAX_HUISNUMMER, normaliseer_postcode


class PostcodeQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    postcode = serializers.CharField(max_length=10)
    huisnummer = serializers.IntegerField(min_value=1, max_value=MAX_HUISNUMMER)

    def validate_postcode(self, waarde: str) -> str:
        schoon = normaliseer_postcode(waarde)
        if schoon is None:
            raise serializers.ValidationError(
                gettext("Vul een Nederlandse postcode in, zoals 1234 AB.")
            )
        return schoon
