"""
Tests voor de integratie van Google Reviews op de shop-homepage.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from core.models import Tenant


class HomepageGoogleReviewsTests(TestCase):
    """Tests for Google Reviews on the homepage."""

    def setUp(self) -> None:
        self.client = Client()
        tenant = Tenant.objects.first()
        if tenant is None:
            tenant = Tenant.objects.create(
                name="Test Bakery",
                slug="test-bakery",
            )
        self.tenant: Tenant = tenant
        self.tenant.domain = "shop.test"
        self.tenant.domain_verified = True
        self.tenant.google_place_id = ""
        self.tenant.save()
        cache.clear()

    def _get_homepage(self, **kwargs: Any) -> Any:
        """Get homepage with correct host header for shop routing."""
        with self.settings(ALLOWED_HOSTS=["shop.test", "localhost", "testserver"]):
            return self.client.get("/", HTTP_HOST="shop.test", follow=True, **kwargs)

    def tearDown(self) -> None:
        cache.clear()

    def test_homepage_without_google_place_id_no_reviews_section(self) -> None:
        """When no google_place_id is set, reviews section is not shown."""
        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Wat onze klanten zeggen")
        self.assertNotContains(response, "home-reviews-section")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_with_reviews_shows_section(self, mock_get: MagicMock) -> None:
        """When reviews are available, section is shown."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {
                        "author_name": "Jan Bakker",
                        "rating": 5,
                        "text": "Fantastisch brood!",
                        "relative_time_description": "2 weken geleden",
                    },
                ],
                "rating": 4.8,
                "user_ratings_total": 127,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wat onze klanten zeggen")
        self.assertContains(response, "Jan Bakker")
        self.assertContains(response, "Fantastisch brood!")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_filters_low_rated_reviews(self, mock_get: MagicMock) -> None:
        """Reviews with less than 4 stars are filtered out."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {"author_name": "Good Review", "rating": 5, "text": "Excellent!"},
                    {"author_name": "Bad Review", "rating": 2, "text": "Not great."},
                    {"author_name": "OK Review", "rating": 4, "text": "Pretty good."},
                ],
                "rating": 3.7,
                "user_ratings_total": 50,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Good Review")
        self.assertContains(response, "OK Review")
        self.assertNotContains(response, "Bad Review")
        self.assertNotContains(response, "Not great.")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_limits_to_5_reviews(self, mock_get: MagicMock) -> None:
        """At most 5 reviews are shown."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {"author_name": f"Reviewer {i}", "rating": 5, "text": f"Review {i}"}
                    for i in range(10)
                ],
                "rating": 5.0,
                "user_ratings_total": 100,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertEqual(content.count("home-review-card"), 5)

    @override_settings(GOOGLE_PLACES_API_KEY="")
    def test_homepage_graceful_degradation_no_api_key(self) -> None:
        """When no API key configured, page loads without reviews."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Wat onze klanten zeggen")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_graceful_degradation_api_error(self, mock_get: MagicMock) -> None:
        """When API fails, page loads without reviews."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        mock_get.side_effect = Exception("Network error")

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Wat onze klanten zeggen")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_truncates_long_review_text(self, mock_get: MagicMock) -> None:
        """Long review text is truncated to 150 characters."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

        long_text = "A" * 200
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "OK",
            "result": {
                "reviews": [
                    {"author_name": "Long Reviewer", "rating": 5, "text": long_text},
                ],
                "rating": 5.0,
                "user_ratings_total": 1,
            },
        }
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, long_text)
        self.assertContains(response, "A" * 147 + "...")

    @override_settings(GOOGLE_PLACES_API_KEY="test-api-key")
    @patch("core.services.google_reviews.requests.get")
    def test_homepage_structured_data_with_reviews(self, mock_get: MagicMock) -> None:
        """AggregateRating JSON-LD is added when reviews are available."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()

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

        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "application/ld+json")
        self.assertContains(response, '"@type": "Bakery"')
        self.assertContains(response, '"@type": "AggregateRating"')
        self.assertContains(response, '"ratingValue": "4.8"')
        self.assertContains(response, '"reviewCount": "127"')

    def test_homepage_no_structured_data_without_reviews(self) -> None:
        """No AggregateRating JSON-LD when no reviews are available."""
        response = self._get_homepage()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "AggregateRating")
