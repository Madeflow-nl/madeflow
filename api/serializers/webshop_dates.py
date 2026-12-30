"""Serializer voor de optionele ``products``-querystring op de date-endpoints.

``available_dates`` en ``checkout_config`` accepteren een ``products``-param
(comma-separated mandje-product-ids) om de groene datums op de mandje-inhoud te
filteren. Conform ADR-0002 leest de view de waarde via ``validated_data`` /
``cart_product_ids()``, niet via een kale ``request.query_params.get()``.

Bewust lenient: onbekende, niet-numerieke of lege entries worden stil
overgeslagen (nooit een 400). Een verwijderd/vreemd product-id in de
localStorage-kar mag de agenda niet laten crashen, en tenant-scoping gebeurt bij
het resolven van de ids naar producten in de view.

``aantallen`` (``id:aantal``-paren, komma-gescheiden) is de mandje-inhoud voor
"vol voor dit mandje". Ook lenient, met een grens op het aantal paren: elk paar
kost per kandidaat-dag een volle cap-toets, en een publiek verzoek mag dat niet
opblazen. Een groter mandje krijgt geen vol-check (geen 400: de checkout moet
blijven werken), de muur bij het plaatsen blijft staan.
"""

from __future__ import annotations

import datetime

from rest_framework import serializers

MAX_MANDJE_REGELS = 20
"""Boven zoveel ``aantallen``-paren slaat de datumcheck de vol-check over."""


class ProductsQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert de ``products``-querystring naar een lijst product-ids.

    ``date`` is optioneel en hoort bij de cap-restant: alleen mét een datum is
    "hoeveel kan er nog op die dag" te beantwoorden. Anders dan ``products`` is
    dit veld NIET lenient: een meegestuurde onleesbare datum levert een nette
    400 op (de frontend stuurt 'm alleen als ze er zelf een gekozen heeft, dus
    onzin duidt op een fout, niet op een oude localStorage-kar).
    """

    products = serializers.CharField(required=False, allow_blank=True, default="")
    date = serializers.DateField(required=False)
    aantallen = serializers.CharField(required=False, allow_blank=True, default="")

    def _paren(self) -> list[tuple[int, int]]:
        raw = self.validated_data.get("aantallen", "") or ""
        regels: list[tuple[int, int]] = []
        for deel in raw.split(","):
            pid, _sep, aantal = deel.strip().partition(":")
            # isdecimal, niet isdigit: "²" is een digit maar geen getal voor int().
            if pid.isdecimal() and aantal.isdecimal() and int(aantal) > 0:
                regels.append((int(pid), int(aantal)))
        return regels

    def mandje_regels(self) -> list[tuple[int, int]]:
        """``aantallen`` als ``(product_id, aantal)``; onleesbare of nul-paren vallen weg.

        Meer dan ``MAX_MANDJE_REGELS`` paren: leeg, dus geen vol-check (de
        respons is dan die van een oude kar). Vereist een voorafgaande ``is_valid()``.
        """
        regels = self._paren()
        return regels if len(regels) <= MAX_MANDJE_REGELS else []

    def cart_product_ids(self) -> list[int]:
        """Parse de gevalideerde ``products``-waarde naar een lijst ints.

        Niet-numerieke en lege entries worden stil overgeslagen. Zonder
        ``products`` gelden de ids uit ``aantallen``: wie aantallen stuurt, stuurt
        een mandje, en de besteltermijn per product moet dan ook meetellen (anders
        kan ``voorstel_dag`` een dag zijn die het plaatsen weigert). Vereist een
        voorafgaande ``is_valid()``-aanroep (leest ``self.validated_data``).
        """
        raw = self.validated_data.get("products", "") or ""
        ids: list[int] = []
        for part in raw.split(","):
            part = part.strip()
            if part.isdecimal():
                ids.append(int(part))
        if not ids:
            ids = list(dict.fromkeys(pid for pid, _n in self._paren()))
        return ids

    def requested_date(self) -> datetime.date | None:
        """De gevraagde datum, of None als de klant er nog geen gekozen heeft.

        Vereist een voorafgaande ``is_valid()``-aanroep.
        """
        value: datetime.date | None = self.validated_data.get("date")
        return value
