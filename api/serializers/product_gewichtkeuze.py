"""De keuze tussen batchgewicht en productgewicht in het productformulier (productowner 10 dec 2026).

Passen gewicht en stuks per batch van een product niet bij de batch van zijn recept, dan kiest de
bakker en verandert niets stil (``recipes.services.productgewicht.gewicht_keuze_bij_opslaan``).
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers


class GewichtKeuzeMixin(serializers.Serializer):  # type: ignore[misc]
    """Het veld ``gewicht_keuze`` en de controle ervan voor ``ProductManagementSerializer``.

    "batch" is al gedaan door het gewicht te sturen dat de batch geeft; "stuk" laat het product
    zijn gewicht houden en per stuk rekenen (``kies_gewicht``).
    """

    gewicht_keuze = serializers.ChoiceField(
        choices=["batch", "stuk"], write_only=True, required=False
    )

    def _eis_gewicht_bij_koppelen(self, attrs: dict[str, Any]) -> None:
        """Koppelen zonder gewicht: per stuk het gewicht, per batch de stuks (``vraag_bij_koppelen``)."""
        from recipes.services.productgewicht import vraag_bij_koppelen

        veld = vraag_bij_koppelen(self.instance, attrs)
        if veld == "stuks_per_batch":
            tekst = _(
                "Hoeveel stuks komen er uit één batch? Het gewicht van het product volgt daaruit."
            )
        elif veld:
            tekst = _(
                "Vul het gewicht van het product in: het recept rekent het aantal stuks uit dit "
                "gewicht."
            )
        if veld:
            raise serializers.ValidationError({veld: tekst})

    def _eis_gewicht_keuze(self, attrs: dict[str, Any]) -> None:
        """Passen gewicht en stuks niet bij de batch, dan kiest de bakker (productowner 10 dec 2026).

        Alleen als recept, gewicht of stuks nu veranderen (een ongewijzigd product dat al afwijkt
        blokkeert niet) en zolang er geen ``gewicht_keuze`` meekomt. De fout draagt de getallen
        voor het keuzeblok van het scherm.
        """
        from recipes.services.productgewicht import gewicht_keuze_vraag

        if attrs.get("gewicht_keuze") or ("recipe" not in attrs and self.instance is None):
            return
        product = self.instance
        keuze = gewicht_keuze_vraag(
            product,
            attrs.get("recipe", getattr(product, "recipe", None)),
            attrs.get("weight_grams", getattr(product, "weight_grams", None)),
            attrs.get("stuks_per_batch", getattr(product, "stuks_per_batch", None)),
        )
        if keuze is not None:
            raise serializers.ValidationError({"gewicht_keuze": keuze})

    def _kies_gewicht(self, product: Any, keuze: str | None) -> None:
        """ "stuk": het product houdt zijn gewicht en rekent per stuk (``kies_gewicht``)."""
        from recipes.services.productgewicht import kies_gewicht

        recept = product.recipe
        if keuze == "stuk" and recept is not None:
            request = self.context.get("request")
            kies_gewicht(
                recept, product.pk, "stuk", actor=getattr(request, "user", None), request=request
            )
