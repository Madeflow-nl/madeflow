"""Dedicated tests voor core/forms.py.

Conform CLAUDE.md werkwijze-regel "Form/Serializer tests: verplicht in
dezelfde commit". Tests voor verhuisde forms staan nu in hun app:
branding/tests_forms.py, pages/tests_forms.py, orders/tests_forms.py,
products/tests_forms.py, production/tests_forms.py.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from core.forms import (
    BoekhoudingForm,
    GoogleLocationMappingForm,
    GoogleOAuthCallbackForm,
    OAuthFinishForm,
    OAuthResultForm,
    ReviewsVerversenForm,
    SupportClickForm,
    SupportQuestionForm,
)
from core.services.oauth_state import store_oauth_state
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation


class BoekhoudingFormTests(MadeFlowTestCase):
    """accounting_export_format verhuisde in COMMIT_2 van FacturatieForm hierheen."""

    def test_valid_choice(self) -> None:
        form = BoekhoudingForm({"accounting_export_format": "snelstart"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["accounting_export_format"], "snelstart")

    def test_valid_empty_choice(self) -> None:
        # required=False -> leeg is "geen pakket gekozen"
        form = BoekhoudingForm({"accounting_export_format": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["accounting_export_format"], "")

    def test_invalid_choice(self) -> None:
        form = BoekhoudingForm({"accounting_export_format": "evil"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("accounting_export_format", form.errors)


class SupportClickFormTests(MadeFlowTestCase):
    def test_valid_short_path(self) -> None:
        form = SupportClickForm({"page_path": "/klanten/"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["page_path"], "/klanten/")

    def test_valid_empty_path(self) -> None:
        # page_path is required=False
        form = SupportClickForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data.get("page_path", ""), "")

    def test_clean_truncates_long_path_to_500(self) -> None:
        # Contract uit core.tests_support: 600 chars -> exact 500 na clean
        long_path = "/a" * 400  # 800 chars
        form = SupportClickForm({"page_path": long_path}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(len(form.cleaned_data["page_path"]), 500)

    def test_invalid_path_over_max_length_2000(self) -> None:
        # max_length=2000 is een veiligheidsvangnet tegen extreme input
        form = SupportClickForm({"page_path": "x" * 2001}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("page_path", form.errors)


class OAuthResultFormTests(MadeFlowTestCase):
    """Statuskaartje van de OAuth-callback-redirect (?koppeling/?status).

    Beide velden zijn ChoiceField's: alleen bekende waarden zijn valid, zodat
    ruwe query-input nooit tot een getoonde toast leidt (fail-closed).
    """

    def test_valid_moneybird_gelukt(self) -> None:
        form = OAuthResultForm({"koppeling": "moneybird", "status": "gelukt"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["koppeling"], "moneybird")
        self.assertEqual(form.cleaned_data["status"], "gelukt")

    def test_valid_exact_mislukt(self) -> None:
        form = OAuthResultForm({"koppeling": "exact", "status": "mislukt"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["koppeling"], "exact")

    def test_invalid_unknown_provider(self) -> None:
        form = OAuthResultForm(
            {"koppeling": "boekhoudgemak", "status": "gelukt"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("koppeling", form.errors)

    def test_invalid_unknown_status(self) -> None:
        form = OAuthResultForm({"koppeling": "moneybird", "status": "hacked"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("status", form.errors)

    def test_invalid_empty(self) -> None:
        form = OAuthResultForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class GoogleOAuthCallbackFormTests(MadeFlowTestCase):
    """Callback-form van de Google-koppeling (plain forms.Form, geen TenantForm).

    ``clean_state`` consumeert het eenmalige state-nonce en stasht tenant +
    provider; fail-closed bij een onbekend/opgebruikt nonce of ontbrekende code.
    """

    def test_valid_state_stashes_tenant_and_provider(self) -> None:
        state = store_oauth_state(self.tenant.pk, "google")
        form = GoogleOAuthCallbackForm({"code": "auth-code", "state": state})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tenant"], self.tenant)
        self.assertEqual(form.cleaned_data["provider"], "google")

    def test_invalid_unknown_state(self) -> None:
        form = GoogleOAuthCallbackForm({"code": "auth-code", "state": "does-not-exist"})
        self.assertFalse(form.is_valid())
        self.assertIn("state", form.errors)

    def test_invalid_missing_code(self) -> None:
        state = store_oauth_state(self.tenant.pk, "google")
        form = GoogleOAuthCallbackForm({"state": state})
        self.assertFalse(form.is_valid())
        self.assertIn("code", form.errors)


class GoogleLocationMappingFormTests(MadeFlowTestCase):
    """Per-locatie mapping-form: dynamische velden + fail-closed op de keuze."""

    def setUp(self) -> None:
        super().setUp()
        self.loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.google_locations = [{"name": "locations/1", "title": "Bakkerij - Dorp"}]

    def _field(self) -> str:
        return GoogleLocationMappingForm.field_name(self.loc.pk)

    def test_valid_mapping_persists(self) -> None:
        form = GoogleLocationMappingForm(
            {self._field(): "locations/1"},
            tenant=self.tenant,
            google_locations=self.google_locations,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data[self._field()], "locations/1")
        form.save()
        self.loc.refresh_from_db()
        self.assertEqual(self.loc.google_location_name, "locations/1")

    def test_valid_empty_unlinks(self) -> None:
        self.loc.google_location_name = "locations/1"
        self.loc.save(update_fields=["google_location_name"])
        form = GoogleLocationMappingForm(
            {self._field(): ""},
            tenant=self.tenant,
            google_locations=self.google_locations,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.loc.refresh_from_db()
        self.assertEqual(self.loc.google_location_name, "")

    def test_invalid_unknown_google_location(self) -> None:
        form = GoogleLocationMappingForm(
            {self._field(): "locations/999"},  # niet in de gecachte lijst
            tenant=self.tenant,
            google_locations=self.google_locations,
        )
        self.assertFalse(form.is_valid())
        self.assertIn(self._field(), form.errors)


class GoogleLocationMappingFormIsolationTests(TwoTenantTestCase):
    """Tenant-isolatie: andermans PickupLocation is niet adresseerbaar."""

    def test_other_tenant_location_not_in_form(self) -> None:
        own = PickupLocation.objects.create(tenant=self.tenant, name="Eigen")
        other = PickupLocation.objects.create(tenant=self.other_tenant, name="Ander")
        form = GoogleLocationMappingForm(
            tenant=self.tenant,
            google_locations=[{"name": "locations/1", "title": "X"}],
        )
        self.assertIn(GoogleLocationMappingForm.field_name(own.pk), form.fields)
        self.assertNotIn(GoogleLocationMappingForm.field_name(other.pk), form.fields)


class SupportQuestionFormTests(MadeFlowTestCase):
    """Tests for SupportQuestionForm (buitendeur van de support-modal)."""

    def test_valid_message(self) -> None:
        form = SupportQuestionForm(
            {"message": "  Mijn baklijst print niet.  ", "page_path": "/production/"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["message"], "Mijn baklijst print niet.")

    def test_empty_message_invalid(self) -> None:
        form = SupportQuestionForm({"message": "   "}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_too_long_message_invalid(self) -> None:
        form = SupportQuestionForm({"message": "x" * 2001}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_page_path_truncated(self) -> None:
        form = SupportQuestionForm({"message": "vraag", "page_path": "x" * 600}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(len(form.cleaned_data["page_path"]), 500)


class ReviewsVerversenFormTests(MadeFlowTestCase):
    """Lege buitendeur: de actie zelf is de invoer."""

    def test_zonder_velden_geldig(self) -> None:
        self.assertTrue(ReviewsVerversenForm({}, tenant=self.tenant).is_valid())

    def test_kent_de_tenant(self) -> None:
        """De binding op de tenant is waar dit form voor bestaat."""
        form = ReviewsVerversenForm({}, tenant=self.tenant)

        self.assertEqual(form.tenant, self.tenant)

    def test_extra_meegestuurde_velden_worden_genegeerd(self) -> None:
        form = ReviewsVerversenForm({"tenant_id": "999"}, tenant=self.tenant)

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data, {})


class OAuthFinishFormTests(SimpleTestCase):
    """B1: de overdrachtssleutel is verplicht en begrensd."""

    def test_sleutel_verplicht(self) -> None:
        self.assertFalse(OAuthFinishForm({}).is_valid())
        self.assertFalse(OAuthFinishForm({"k": "x" * 129}).is_valid())
        self.assertTrue(OAuthFinishForm({"k": "abc"}).is_valid())


class OAuthDoorstuurFormTests(SimpleTestCase):
    """PLAN_KLANTENLAAG_SCHEIDING: alleen de state, begrensd; de view valideert de rest."""

    def test_state_is_optioneel_en_begrensd(self) -> None:
        from core.forms import OAuthDoorstuurForm

        self.assertTrue(OAuthDoorstuurForm({}).is_valid())
        self.assertTrue(OAuthDoorstuurForm({"state": "p.abc"}).is_valid())
        self.assertFalse(OAuthDoorstuurForm({"state": "p." + "a" * 300}).is_valid())
