"""Tests voor de escape-helpers van de boekhoud-providers (pure, geen Django nodig).

Borgt B7 (#14): vrije waarden (e-mail) kunnen een OData-filter of query-param niet
breken of injecteren.
"""

from __future__ import annotations

import urllib.parse
from unittest import TestCase

from orders.services.providers._escape import odata_literal, query_param


class ODataLiteralTests(TestCase):
    def test_plain_value_wrapped_in_quotes(self) -> None:
        """Gewone waarde komt terug als OData-literal met omringende quotes."""
        self.assertEqual(odata_literal("info@bakker.nl"), "'info@bakker.nl'")

    def test_single_quote_is_doubled(self) -> None:
        """Een single quote wordt verdubbeld volgens OData-conventie."""
        self.assertEqual(odata_literal("o'brien@x.nl"), "'o''brien@x.nl'")

    def test_injection_stays_one_literal(self) -> None:
        """Injectie-poging blijft één string-literal, geen extra filter-expressie."""
        # Email `x' or Name ne '` mag de filter niet uitbreiden.
        self.assertEqual(odata_literal("x' or Name ne '"), "'x'' or Name ne '''")


class QueryParamTests(TestCase):
    def test_ampersand_encoded(self) -> None:
        """`&` wordt ge-encodeerd zodat het geen extra query-param start."""
        self.assertEqual(query_param("a&b@x.nl"), "a%26b%40x.nl")

    def test_space_encoded(self) -> None:
        """Een spatie wordt ge-encodeerd (geen `+`, maar `%20` via safe='')."""
        self.assertEqual(query_param("a b"), "a%20b")

    def test_single_quote_encoded(self) -> None:
        """Een single quote wordt ge-encodeerd."""
        self.assertEqual(query_param("o'brien"), "o%27brien")

    def test_round_trips(self) -> None:
        """Een gewone e-mail blijft na decode gelijk (geen betekenisverlies)."""
        email = "klant+factuur@voorbeeld.nl"
        self.assertEqual(urllib.parse.unquote(query_param(email)), email)


class ProviderFilterCompositionTests(TestCase):
    """De manier waarop de providers de helpers samenstellen, blijft veilig."""

    def test_odata_filter_is_url_safe(self) -> None:
        """Exact/SnelStart: literal + URL-encode -> geen `&`, spatie of quote rauw."""
        email = "x' or 1 eq 1&q= @evil.nl"
        filter_expr = f"email eq {odata_literal(email)}"
        encoded = query_param(filter_expr)
        # Geen rauwe tekens die de URL/query konden breken.
        for raw in ("&", " ", "'"):
            self.assertNotIn(raw, encoded)
        # En decoderen geeft exact de bedoelde, ingeperkte filter terug.
        self.assertEqual(
            urllib.parse.unquote(encoded),
            "email eq 'x'' or 1 eq 1&q= @evil.nl'",
        )

    def test_moneybird_query_value_is_url_safe(self) -> None:
        """Moneybird: query-param-waarde bevat geen rauwe scheidingstekens."""
        encoded = query_param("a&b c@x.nl")
        for raw in ("&", " "):
            self.assertNotIn(raw, encoded)
