"""
Tests for Google Place search endpoint and google_place_id settings save.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from core.services.google_reviews import reviews_cache_key, summary_cache_key

from .models import Tenant, TenantStaff


class GooglePlaceSearchViewTests(TestCase):
    """Tests for the GooglePlaceSearchView AJAX endpoint."""

    def setUp(self) -> None:
        UserModel = get_user_model()
        self.tenant = Tenant.objects.get(pk=1)
        self.staff_user = UserModel.objects.create_user(
            username="staffuser",
            email="staff@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.url = reverse("core:google_place_search")

    def test_requires_login(self) -> None:
        """Non-authenticated user gets redirect."""
        resp = self.client.get(self.url, {"q": "bakkerij"})
        self.assertEqual(resp.status_code, 302)

    def test_requires_staff(self) -> None:
        """Non-staff user gets 403."""
        UserModel = get_user_model()
        non_staff = UserModel.objects.create_user(
            username="regular",
            email="regular@example.com",
            password="testpass123",
            is_staff=False,
        )
        self.client.force_login(non_staff)
        resp = self.client.get(self.url, {"q": "bakkerij"})
        self.assertEqual(resp.status_code, 403)

    def test_empty_query_returns_empty(self) -> None:
        """GET without query returns empty results."""
        self.client.force_login(self.staff_user)
        resp = self.client.get(self.url, {"q": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"results": []})

    def test_no_query_param_returns_empty(self) -> None:
        """GET without q param returns empty results."""
        self.client.force_login(self.staff_user)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"results": []})

    @patch("core.views.settings")
    def test_no_api_key_returns_error(self, mock_settings: MagicMock) -> None:
        """GET without API key returns error message."""
        mock_settings.GOOGLE_PLACES_API_KEY = ""
        self.client.force_login(self.staff_user)
        resp = self.client.get(self.url, {"q": "bakkerij"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["results"], [])
        self.assertIn("error", data)

    @patch("core.views.http_requests.post")
    def test_search_returns_results(self, mock_post: MagicMock) -> None:
        """GET with query returns formatted Places API results."""
        mock_post.return_value.json.return_value = {
            "places": [
                {
                    "id": "ChIJ_test123",
                    "displayName": {"text": "Bakkerij Koekenhuis"},
                    "formattedAddress": "Broodstraat 1, 1234 AB Amsterdam",
                    "rating": 4.7,
                    "userRatingCount": 128,
                },
                {
                    "id": "ChIJ_test456",
                    "displayName": {"text": "Bakkerij Smit"},
                    "formattedAddress": "Korenweg 5, 5678 CD Utrecht",
                },
            ],
        }
        mock_post.return_value.raise_for_status = MagicMock()

        self.client.force_login(self.staff_user)

        with self.settings(GOOGLE_PLACES_API_KEY="test-key-123"):
            resp = self.client.get(self.url, {"q": "bakkerij amsterdam"})

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["results"]), 2)

        first = data["results"][0]
        self.assertEqual(first["place_id"], "ChIJ_test123")
        self.assertEqual(first["name"], "Bakkerij Koekenhuis")
        self.assertEqual(first["address"], "Broodstraat 1, 1234 AB Amsterdam")
        self.assertEqual(first["rating"], 4.7)
        self.assertEqual(first["review_count"], 128)

        second = data["results"][1]
        self.assertEqual(second["place_id"], "ChIJ_test456")
        self.assertIsNone(second["rating"])
        self.assertIsNone(second["review_count"])

    @patch("core.views.http_requests.post")
    def test_search_api_error_returns_error(self, mock_post: MagicMock) -> None:
        """GET when Places API fails returns error message."""
        import requests

        mock_post.side_effect = requests.RequestException("API error")

        self.client.force_login(self.staff_user)

        with self.settings(GOOGLE_PLACES_API_KEY="test-key-123"):
            resp = self.client.get(self.url, {"q": "bakkerij"})

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["results"], [])
        self.assertIn("error", data)

    @patch("core.views.http_requests.post")
    def test_search_sends_correct_api_request(self, mock_post: MagicMock) -> None:
        """Verify the correct API URL, headers and body are sent."""
        mock_post.return_value.json.return_value = {"places": []}
        mock_post.return_value.raise_for_status = MagicMock()

        self.client.force_login(self.staff_user)

        with self.settings(GOOGLE_PLACES_API_KEY="my-api-key"):
            self.client.get(self.url, {"q": "test bakkerij"})

        mock_post.assert_called_once()
        call_args = mock_post.call_args

        self.assertEqual(
            call_args[0][0],
            "https://places.googleapis.com/v1/places:searchText",
        )
        self.assertEqual(call_args[1]["headers"]["X-Goog-Api-Key"], "my-api-key")
        self.assertEqual(call_args[1]["json"]["textQuery"], "test bakkerij")
        self.assertEqual(call_args[1]["json"]["maxResultCount"], 5)


class SettingsBedrijfGooglePlaceTests(TestCase):
    """Tests for saving google_place_id via the bedrijf settings tab."""

    def setUp(self) -> None:
        cache.clear()
        UserModel = get_user_model()
        self.tenant = Tenant.objects.get(pk=1)
        self.staff_user = UserModel.objects.create_user(
            username="bedrijfuser",
            email="bedrijf@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.client.force_login(self.staff_user)
        self.url = reverse("core:settings_tab", kwargs={"tab": "bedrijf"})

    def tearDown(self) -> None:
        cache.clear()

    def _post_bedrijf(self, **extra: str) -> None:
        """POST to bedrijf tab with minimum required fields."""
        tenant = Tenant.load()
        data = {
            "name": tenant.name or "Test Bakkerij",
            "company_name": tenant.company_name or "",
            "company_address": tenant.company_address or "",
            "google_place_id": "",
            "kvk_number": "",
            "btw_number": "",
            "iban": "",
            "notification_email": "",
            "order_prefix": tenant.order_prefix or "TST",
        }
        data.update(extra)
        self.client.post(self.url, data)

    def test_save_google_place_id(self) -> None:
        """POST with google_place_id saves it to Tenant."""
        self._post_bedrijf(google_place_id="ChIJ_test123")
        tenant = Tenant.load()
        self.assertEqual(tenant.google_place_id, "ChIJ_test123")

    def test_clear_google_place_id(self) -> None:
        """POST with empty google_place_id clears it."""
        tenant = Tenant.load()
        tenant.google_place_id = "ChIJ_old"
        tenant.save()

        self._post_bedrijf(google_place_id="")
        tenant = Tenant.load()
        self.assertEqual(tenant.google_place_id, "")

    def test_change_google_place_id_leegt_de_echte_review_caches(self) -> None:
        """Na het wijzigen van het place_id staat er geen review-cache meer.

        Bewust door de echte cache heen en niet met een mock: de vorige versie
        van deze test controleerde een zelf-getypte sleutel zonder tenant-deel,
        was groen, terwijl het legen in werkelijkheid nooit iets raakte.
        """
        tenant = Tenant.load()
        tenant.google_place_id = "ChIJ_old"
        tenant.save()

        oud_reviews = reviews_cache_key("ChIJ_old", tenant.pk)
        oud_summary = summary_cache_key("ChIJ_old", tenant.pk)
        nieuw_reviews = reviews_cache_key("ChIJ_new", tenant.pk)
        nieuw_summary = summary_cache_key("ChIJ_new", tenant.pk)
        for key in (oud_reviews, oud_summary, nieuw_reviews, nieuw_summary):
            cache.set(key, ["oude waarde"], 300)

        self._post_bedrijf(google_place_id="ChIJ_new")

        for key in (oud_reviews, oud_summary, nieuw_reviews, nieuw_summary):
            self.assertIsNone(cache.get(key), f"cache-sleutel {key} is niet geleegd")

    def test_same_place_id_does_not_invalidate_cache(self) -> None:
        """Saving the same google_place_id does not invalidate cache."""
        tenant = Tenant.load()
        tenant.google_place_id = "ChIJ_same"
        tenant.save()

        key = reviews_cache_key("ChIJ_same", tenant.pk)
        cache.set(key, ["blijft staan"], 300)

        self._post_bedrijf(google_place_id="ChIJ_same")

        self.assertEqual(cache.get(key), ["blijft staan"])

    def test_google_place_id_preserved_with_other_fields(self) -> None:
        """google_place_id is saved alongside other bedrijf fields."""
        self._post_bedrijf(
            name="Bakkerij Test",
            company_name="Test B.V.",
            google_place_id="ChIJ_test789",
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.name, "Bakkerij Test")
        self.assertEqual(tenant.company_name, "Test B.V.")
        self.assertEqual(tenant.google_place_id, "ChIJ_test789")


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class ReviewsVerversenTest(TestCase):
    """De knop 'Recensies verversen' leegt de cache van deze bakkerij."""

    def setUp(self) -> None:
        cache.clear()
        UserModel = get_user_model()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.google_place_id = "ChIJ_korenschoof"
        self.tenant.save()
        self.gebruiker = UserModel.objects.create_user(
            username="verversuser",
            email="ververs@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.gebruiker, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.gebruiker)
        self.url = reverse("core:settings_tab", kwargs={"tab": "bedrijf"})

    def tearDown(self) -> None:
        cache.clear()

    def test_verversen_leegt_beide_caches(self) -> None:
        reviews = reviews_cache_key("ChIJ_korenschoof", self.tenant.pk)
        summary = summary_cache_key("ChIJ_korenschoof", self.tenant.pk)
        cache.set(reviews, ["oud"], 300)
        cache.set(summary, {"rating": 1}, 300)

        self.client.post(self.url, {"action": "ververs_reviews"})

        self.assertIsNone(cache.get(reviews))
        self.assertIsNone(cache.get(summary))

    def test_verversen_laat_een_andere_bakkerij_met_rust(self) -> None:
        eigen = reviews_cache_key("ChIJ_korenschoof", self.tenant.pk)
        andere = reviews_cache_key("ChIJ_korenschoof", 999)
        cache.set(eigen, ["van mij"], 300)
        cache.set(andere, ["van een ander"], 300)

        self.client.post(self.url, {"action": "ververs_reviews"})

        self.assertIsNone(cache.get(eigen))
        self.assertEqual(cache.get(andere), ["van een ander"])

    def test_opslaan_valt_binnen_het_formulier_met_koppeling(self) -> None:
        """Regressie: een geneste <form> in de recensiekaart sloot het Bedrijf-formulier
        af, waardoor Opslaan buiten het formulier viel en niets deed."""
        html = self.client.get(self.url).content.decode()
        start = html.index('class="settings-form"')
        formulier = html[start : html.index("</form>", start)]
        self.assertNotIn("<form", formulier)
        self.assertIn(">Opslaan</button>", formulier)
        # Bij Enter kiest de browser de eerste submit-knop van het formulier: dat moet
        # Opslaan zijn. De verversknop hoort via form= bij een los formulier erna.
        self.assertNotIn('value="ververs_reviews"', formulier)
        self.assertIn('form="ververs-reviews-form"', formulier)
        los = html[html.index('id="ververs-reviews-form"') :]
        self.assertIn('value="ververs_reviews"', los[: los.index("</form>")])

    def test_opslaan_met_koppeling_bewaart_iban(self) -> None:
        response = self.client.post(
            self.url,
            {
                "name": self.tenant.name,
                "order_prefix": "KRS",
                "google_place_id": "ChIJ_korenschoof",
                "iban": "NL91ABNA0417164300",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.iban, "NL91ABNA0417164300")
        self.assertEqual(self.tenant.google_place_id, "ChIJ_korenschoof")

    def test_zonder_koppeling_gebeurt_er_niets(self) -> None:
        self.tenant.google_place_id = ""
        self.tenant.save()

        response = self.client.post(self.url, {"action": "ververs_reviews"})

        self.assertEqual(response.status_code, 302)

    def test_de_actie_komt_in_het_activiteitenlog(self) -> None:
        from core.models import ActivityLog

        self.client.post(self.url, {"action": "ververs_reviews"})

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, target_label="Recensies ververst"
            ).exists()
        )

    def test_de_gewone_opslag_blijft_werken(self) -> None:
        """Zonder de action gaat de post nog steeds door het bedrijfsformulier."""
        tenant = Tenant.load()
        self.client.post(
            self.url,
            {
                "name": "Nieuwe Naam",
                "company_name": "",
                "company_address": "",
                "google_place_id": "ChIJ_korenschoof",
                "kvk_number": "",
                "btw_number": "",
                "iban": "",
                "notification_email": "",
                "order_prefix": tenant.order_prefix or "TST",
            },
        )

        self.assertEqual(Tenant.load().name, "Nieuwe Naam")
