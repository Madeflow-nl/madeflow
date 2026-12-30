"""
Tests voor de Google Reviews service-laag (fetch_google_reviews, get_review_summary).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from core.services.google_reviews import (
    ERROR_CACHE_TIMEOUT,
    clear_review_caches,
    fetch_google_reviews,
    get_review_summary,
    reviews_cache_key,
    summary_cache_key,
)


class GoogleReviewsServiceTests(TestCase):
    """Tests for the Google Reviews service."""

    def setUp(self) -> None:
        self.place_id = "ChIJtest123"
        cache.clear()

    def tearDown(self) -> None:
        cache.clear()

    @override_settings(GOOGLE_PLACES_API_KEY="")
    def test_fetch_reviews_no_api_key_returns_empty_list(self) -> None:
        """When no API key is configured, return empty list."""
        result = fetch_google_reviews(self.place_id)
        self.assertEqual(result, [])

    def test_fetch_reviews_empty_place_id_returns_empty_list(self) -> None:
        """When place_id is empty, return empty list."""
        result = fetch_google_reviews("")
        self.assertEqual(result, [])

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_fetch_reviews_success(self, mock_get: MagicMock) -> None:
        """Test successful fetch of Google reviews."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {
                        "author_name": "Jan de Bakker",
                        "rating": 5,
                        "text": "Heerlijk brood!",
                        "relative_time_description": "2 weken geleden",
                    },
                    {
                        "author_name": "Marie",
                        "rating": 4,
                        "text": "Lekker gebak.",
                        "relative_time_description": "een maand geleden",
                    },
                ],
                "rating": 4.8,
                "user_ratings_total": 127,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        result = fetch_google_reviews(self.place_id)

        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["author_name"], "Jan de Bakker")
        self.assertEqual(result[0]["rating"], 5)
        self.assertEqual(result[0]["text"], "Heerlijk brood!")
        self.assertEqual(result[0]["relative_time_description"], "2 weken geleden")

        mock_get.assert_called_once()
        call_args = mock_get.call_args
        self.assertEqual(call_args[0][0], "https://maps.googleapis.com/maps/api/place/details/json")
        self.assertEqual(call_args[1]["params"]["place_id"], self.place_id)
        self.assertEqual(call_args[1]["params"]["key"], "test-api-key")
        # Zonder reviews_sort=newest geeft Google's default "most_relevant" jaar-oude reviews
        self.assertEqual(call_args[1]["params"]["reviews_sort"], "newest")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_get_review_summary_requests_newest_sort(self, mock_get: MagicMock) -> None:
        """Summary endpoint moet ook reviews_sort=newest sturen om recente reviews te krijgen."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {"reviews": [], "rating": 4.8, "user_ratings_total": 50},
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        get_review_summary(self.place_id)

        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args[1]["params"]["reviews_sort"], "newest")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_fetch_reviews_caches_result(self, mock_get: MagicMock) -> None:
        """Test that reviews are cached after first fetch."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [{"author_name": "Test", "rating": 5, "text": "Great!"}],
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        result1 = fetch_google_reviews(self.place_id)
        result2 = fetch_google_reviews(self.place_id)

        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(result1, result2)

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_fetch_reviews_api_error_returns_empty_list(self, mock_get: MagicMock) -> None:
        """Test graceful degradation on API error."""
        mock_get.side_effect = Exception("Network error")

        result = fetch_google_reviews(self.place_id)

        self.assertEqual(result, [])

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_fetch_reviews_api_status_error_returns_empty_list(self, mock_get: MagicMock) -> None:
        """Test graceful degradation on API status error."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"status": "INVALID_REQUEST"}
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        result = fetch_google_reviews(self.place_id)

        self.assertEqual(result, [])

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_get_review_summary_success(self, mock_get: MagicMock) -> None:
        """Test successful fetch of review summary."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {"author_name": "Test", "rating": 5, "text": "Great!"},
                ],
                "rating": 4.8,
                "user_ratings_total": 127,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        result = get_review_summary(self.place_id)

        self.assertEqual(result["rating"], 4.8)
        self.assertEqual(result["review_count"], 127)
        self.assertEqual(len(result["reviews"]), 1)

    @override_settings(GOOGLE_PLACES_API_KEY="")
    def test_get_review_summary_no_api_key_returns_defaults(self) -> None:
        """When no API key is configured, return default values."""
        result = get_review_summary(self.place_id)

        self.assertEqual(result["rating"], 0)
        self.assertEqual(result["review_count"], 0)
        self.assertEqual(result["reviews"], [])


class ReviewSorteringTests(TestCase):
    """Nieuwste is de standaard; meest relevant heeft een eigen cache en eigen aanvraag."""

    def setUp(self) -> None:
        self.place_id = "ChIJtest123"
        cache.clear()

    def tearDown(self) -> None:
        cache.clear()

    def _antwoord(self, mock_get: MagicMock, tekst: str) -> None:
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [{"author_name": "A", "rating": 5, "text": tekst}],
                "rating": 4.9,
                "user_ratings_total": 17,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_relevantste_vraagt_google_en_cachet_apart(self, mock_get: MagicMock) -> None:
        self._antwoord(mock_get, "nieuw")
        get_review_summary(self.place_id, tenant_id=3)
        self._antwoord(mock_get, "relevant")
        uit = get_review_summary(self.place_id, tenant_id=3, sortering="most_relevant")

        self.assertEqual(mock_get.call_args[1]["params"]["reviews_sort"], "most_relevant")
        self.assertEqual(uit["reviews"][0]["text"], "relevant")
        nieuwste = cache.get(summary_cache_key(self.place_id, 3))
        self.assertEqual(nieuwste["reviews"][0]["text"], "nieuw")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_onbekende_sortering_wordt_nieuwste(self, mock_get: MagicMock) -> None:
        self._antwoord(mock_get, "x")

        get_review_summary(self.place_id, sortering="willekeurig")

        self.assertEqual(mock_get.call_args[1]["params"]["reviews_sort"], "newest")

    def test_clear_leegt_ook_de_relevantste_cache(self) -> None:
        sleutel = summary_cache_key(self.place_id, 7, "most_relevant")
        cache.set(sleutel, {"rating": 5}, 300)

        clear_review_caches(self.place_id, tenant_id=7)

        self.assertIsNone(cache.get(sleutel))


class ReviewCacheKeyTests(TestCase):
    """De sleutels en het legen ervan horen bij elkaar te blijven."""

    def setUp(self) -> None:
        self.place_id = "ChIJtest123"
        cache.clear()

    def tearDown(self) -> None:
        cache.clear()

    def test_sleutels_dragen_tenant_en_place_id(self) -> None:
        """Twee tenants met hetzelfde place_id delen geen cache."""
        self.assertNotEqual(
            reviews_cache_key(self.place_id, 1), reviews_cache_key(self.place_id, 2)
        )
        self.assertNotEqual(
            summary_cache_key(self.place_id, 1), summary_cache_key(self.place_id, 2)
        )
        self.assertNotEqual(
            reviews_cache_key(self.place_id, 1), summary_cache_key(self.place_id, 1)
        )

    def test_clear_leegt_beide_caches_van_die_tenant(self) -> None:
        cache.set(reviews_cache_key(self.place_id, 7), ["x"], 300)
        cache.set(summary_cache_key(self.place_id, 7), {"rating": 5}, 300)

        clear_review_caches(self.place_id, tenant_id=7)

        self.assertIsNone(cache.get(reviews_cache_key(self.place_id, 7)))
        self.assertIsNone(cache.get(summary_cache_key(self.place_id, 7)))

    def test_clear_laat_andere_tenant_met_zelfde_place_id_staan(self) -> None:
        cache.set(reviews_cache_key(self.place_id, 7), ["van zeven"], 300)
        cache.set(reviews_cache_key(self.place_id, 8), ["van acht"], 300)

        clear_review_caches(self.place_id, tenant_id=7)

        self.assertEqual(cache.get(reviews_cache_key(self.place_id, 8)), ["van acht"])

    def test_clear_zonder_place_id_doet_niets(self) -> None:
        cache.set(reviews_cache_key("", 7), ["blijft"], 300)

        clear_review_caches("", tenant_id=7)

        self.assertEqual(cache.get(reviews_cache_key("", 7)), ["blijft"])

    def test_clear_dwingt_een_verse_ophaal_af(self) -> None:
        """Na legen gaat de eerstvolgende fetch weer naar Google."""
        with override_settings(GOOGLE_PLACES_API_KEY="test-api-key"):
            with patch("core.services.google_reviews.requests.get") as mock_get:
                mock_get.return_value = self._api_response("Eerste")
                fetch_google_reviews(self.place_id, tenant_id=7)
                fetch_google_reviews(self.place_id, tenant_id=7)
                self.assertEqual(mock_get.call_count, 1, "tweede aanroep hoort uit cache te komen")

                clear_review_caches(self.place_id, tenant_id=7)

                mock_get.return_value = self._api_response("Tweede")
                verse = fetch_google_reviews(self.place_id, tenant_id=7)

        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(verse[0]["author_name"], "Tweede")

    @staticmethod
    def _api_response(author: str) -> MagicMock:
        response = MagicMock()
        response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {
                        "author_name": author,
                        "rating": 5,
                        "text": "Lekker brood",
                        "relative_time_description": "een week geleden",
                    }
                ],
                "rating": 4.9,
                "user_ratings_total": 42,
            },
        }
        response.raise_for_status = MagicMock()
        return response


class ReviewErrorCacheTests(TestCase):
    """Een hik bij Google mag niet urenlang als 'geen reviews' blijven staan."""

    def setUp(self) -> None:
        self.place_id = "ChIJtest123"
        cache.clear()

    def tearDown(self) -> None:
        cache.clear()

    def test_error_cache_is_veel_korter_dan_een_geslaagde_ophaal(self) -> None:
        self.assertLessEqual(ERROR_CACHE_TIMEOUT, 60 * 15)

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.cache.set")
    @patch("core.services.google_reviews.requests.get")
    def test_fetch_bewaart_een_foutstatus_kort(
        self, mock_get: MagicMock, mock_set: MagicMock
    ) -> None:
        response = MagicMock()
        response.json.return_value = {"status": "OVER_QUERY_LIMIT"}
        response.raise_for_status = MagicMock()
        mock_get.return_value = response

        fetch_google_reviews(self.place_id, tenant_id=7)

        mock_set.assert_called_once_with(
            reviews_cache_key(self.place_id, 7), [], ERROR_CACHE_TIMEOUT
        )

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.cache.set")
    @patch("core.services.google_reviews.requests.get")
    def test_summary_bewaart_een_foutstatus_kort(
        self, mock_get: MagicMock, mock_set: MagicMock
    ) -> None:
        response = MagicMock()
        response.json.return_value = {"status": "OVER_QUERY_LIMIT"}
        response.raise_for_status = MagicMock()
        mock_get.return_value = response

        get_review_summary(self.place_id, tenant_id=7)

        self.assertEqual(mock_set.call_args[0][0], summary_cache_key(self.place_id, 7))
        self.assertEqual(mock_set.call_args[0][2], ERROR_CACHE_TIMEOUT)
