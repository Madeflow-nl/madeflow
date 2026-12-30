"""Tests voor get_google_reviews_for_display: volgorde en filter.

De nieuwste review hoort vooraan te staan. Google levert die volgorde zelf
(``reviews_sort=newest``); deze laag mag hem alleen doorgeven. Hier stond een
``random.shuffle`` die dat weggooide, waardoor een verse review op een
willekeurige plek in de rij belandde.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.test import TestCase

from shop.services.homepage_service import get_google_reviews_for_display


def _review(author: str, rating: int = 5) -> dict[str, Any]:
    return {
        "author_name": author,
        "rating": rating,
        "text": "Lekker brood",
        "relative_time_description": "een week geleden",
    }


class GoogleReviewsVolgordeTest(TestCase):
    """De volgorde van Google blijft staan, de 4-sterrenfilter blijft werken."""

    def _display(self, reviews: list[dict[str, Any]]) -> dict[str, Any]:
        summary = {"rating": 4.9, "review_count": 120, "reviews": reviews}
        with patch(
            "core.services.google_reviews.get_review_summary", return_value=summary
        ) as mock_summary:
            result = get_google_reviews_for_display("ChIJtest123", tenant_id=7)
        mock_summary.assert_called_once_with("ChIJtest123", tenant_id=7, sortering="newest")
        return result

    def test_nieuwste_review_blijft_vooraan(self) -> None:
        result = self._display([_review("Nieuwste"), _review("Ouder"), _review("Oudst")])

        namen = [r["name"] for r in result["reviews"]]
        self.assertEqual(namen, ["Nieuwste", "Ouder", "Oudst"])

    def test_lage_beoordeling_valt_weg_maar_de_rest_houdt_zijn_volgorde(self) -> None:
        result = self._display(
            [_review("Nieuwste"), _review("Mopperaar", rating=2), _review("Ouder")]
        )

        namen = [r["name"] for r in result["reviews"]]
        self.assertEqual(namen, ["Nieuwste", "Ouder"])

    def test_hoogstens_vijf_reviews(self) -> None:
        result = self._display([_review(f"Klant {i}") for i in range(8)])

        self.assertEqual(len(result["reviews"]), 5)
        self.assertEqual(result["reviews"][0]["name"], "Klant 0")

    def test_score_en_aantal_komen_uit_de_samenvatting(self) -> None:
        result = self._display([_review("Nieuwste")])

        self.assertEqual(result["review_score"], "4.9")
        self.assertEqual(result["review_count"], 120)
