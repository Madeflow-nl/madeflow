"""Tests voor de forms van de website-agenda."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from website_agenda.forms import AgendaItemActionForm, AgendaItemForm


class AgendaItemFormTests(MadeFlowTestCase):
    def _data(self, **overrides: str) -> dict[str, str]:
        data = {"title": "Burendag", "date": "2030-05-17", "action_url": "", "action_label": ""}
        data.update(overrides)
        return data

    def test_valid_minimal(self) -> None:
        form = AgendaItemForm(self._data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["action_url"], "")

    def test_title_and_date_required(self) -> None:
        form = AgendaItemForm({"title": "", "date": ""}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)
        self.assertIn("date", form.errors)

    def test_action_url_scheme_whitelist(self) -> None:
        for url in (
            "https://korenschoof.example/lunch/",
            "/lunch/",
            "mailto:eef@x.nl",
            "tel:+31612345678",
        ):
            form = AgendaItemForm(self._data(action_url=url), tenant=self.tenant)
            self.assertTrue(form.is_valid(), (url, form.errors))
        for url in ("javascript:alert(1)", "http://onveilig.nl", "ftp://x"):
            form = AgendaItemForm(self._data(action_url=url), tenant=self.tenant)
            self.assertFalse(form.is_valid(), url)
            self.assertIn("action_url", form.errors)

    def test_action_label_defaults_when_url_given(self) -> None:
        form = AgendaItemForm(self._data(action_url="/lunch/"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["action_label"], "Meer informatie")


class AgendaItemActionFormTests(MadeFlowTestCase):
    def test_requires_item_id(self) -> None:
        self.assertFalse(AgendaItemActionForm({}, tenant=self.tenant).is_valid())
        self.assertTrue(AgendaItemActionForm({"item_id": "3"}, tenant=self.tenant).is_valid())
