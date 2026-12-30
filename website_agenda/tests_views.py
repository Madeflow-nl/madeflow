"""Tests voor de settings-tab 'Agenda' en de publieke feed /api/website/agenda/."""

from __future__ import annotations

import datetime as dt

from django.http import HttpResponse
from django.test import override_settings

from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from website_agenda.models import AgendaItem

TAB_URL = "/settings/agenda/"
FEED_URL = "/api/website/agenda/"


def _item(tenant: object, **overrides: object) -> AgendaItem:
    data: dict[str, object] = {
        "tenant": tenant,
        "title": "Lunch tussen de paarden",
        "date": dt.date(2030, 6, 6),
        "price_text": "€ 50 p.p.",
        "action_url": "https://korenschoof.example/lunch/",
        "action_label": "Aanmelden",
    }
    data.update(overrides)
    return AgendaItem.objects.create(**data)


@override_settings(ALLOWED_HOSTS=["*"])
class AgendaSettingsTabTests(AgendaEnBioAanMixin, MadeFlowTestCase):
    def _post(self, data: dict[str, str]) -> HttpResponse:
        return self.client.post(TAB_URL, data)  # type: ignore[return-value]

    def test_tab_renders(self) -> None:
        _item(self.tenant)
        response = self.client.get(TAB_URL)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lunch tussen de paarden")
        self.assertContains(response, "Activiteit toevoegen")

    def test_create_update_toggle_delete(self) -> None:
        response = self._post(
            {"action": "create", "title": "Burendag", "date": "2030-05-17", "is_published": "on"}
        )
        self.assertEqual(response.status_code, 302)
        item = AgendaItem.objects.get(tenant=self.tenant, title="Burendag")
        self.assertTrue(item.is_published)

        self._post(
            {
                "action": "update",
                "item_id": str(item.pk),
                "title": "Burendag 2030",
                "date": "2030-05-18",
            }
        )
        item.refresh_from_db()
        self.assertEqual(item.title, "Burendag 2030")
        self.assertEqual(item.date, dt.date(2030, 5, 18))
        self.assertFalse(item.is_published)  # checkbox niet meegestuurd = uit

        self._post({"action": "toggle", "item_id": str(item.pk)})
        item.refresh_from_db()
        self.assertTrue(item.is_published)

        self._post({"action": "delete", "item_id": str(item.pk)})
        self.assertFalse(AgendaItem.objects.filter(tenant=self.tenant, pk=item.pk).exists())

    def test_create_with_mailto_action(self) -> None:
        self._post(
            {
                "action": "create",
                "title": "Open training",
                "date": "2030-06-14",
                "action_url": "mailto:eef@korenschoof.example?subject=Open%20training",
            }
        )
        item = AgendaItem.objects.get(tenant=self.tenant, title="Open training")
        self.assertTrue(item.action_url.startswith("mailto:"))
        self.assertEqual(item.action_label, "Meer informatie")

    def test_invalid_create_shows_error_and_creates_nothing(self) -> None:
        self._post({"action": "create", "title": "", "date": "geen-datum"})
        self.assertEqual(AgendaItem.objects.filter(tenant=self.tenant).count(), 0)

    def test_requires_login(self) -> None:
        self.client.logout()
        response = self.client.get(TAB_URL)
        self.assertIn(response.status_code, (302, 403))


@override_settings(ALLOWED_HOSTS=["*"])
class AgendaTabIsolationTests(AgendaEnBioAanMixin, TwoTenantTestCase):
    def test_other_tenant_item_not_editable(self) -> None:
        other = _item(self.other_tenant, title="Van de buren")
        self.client.post(TAB_URL, {"action": "delete", "item_id": str(other.pk)})
        self.assertTrue(AgendaItem.objects.filter(tenant=self.other_tenant, pk=other.pk).exists())
        response = self.client.get(TAB_URL)
        self.assertNotContains(response, "Van de buren")


@override_settings(ALLOWED_HOSTS=["*"])
class AgendaFeedTests(AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def test_feed_lists_published_items_of_own_tenant_only(self) -> None:
        _item(self.tenant, title="Komend", date=dt.date(2030, 1, 1))
        _item(self.tenant, title="Verborgen", is_published=False)
        _item(self.tenant, title="Geweest", date=dt.date(2020, 1, 1))
        _item(self.other_tenant, title="Van de buren")
        self.client.logout()
        response = self.client.get(FEED_URL)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        titels_alles = [i["titel"] for i in data["alles"]]
        self.assertEqual(titels_alles, ["Geweest", "Komend"])
        self.assertEqual([i["titel"] for i in data["komend"]], ["Komend"])
        self.assertNotIn("Van de buren", titels_alles)
        komend = data["komend"][0]
        self.assertEqual(
            komend["id"], f"item-{AgendaItem.objects.get(tenant=self.tenant, title='Komend').pk}"
        )
        self.assertEqual(
            komend["actie"],
            {"type": "link", "url": "https://korenschoof.example/lunch/", "label": "Aanmelden"},
        )
        self.assertEqual(komend["prijs_tekst"], "€ 50 p.p.")
        self.assertFalse(komend["verleden"])
        self.assertTrue(data["alles"][0]["verleden"])

    def test_description_becomes_safe_html_paragraphs(self) -> None:
        _item(self.tenant, description="Eerste alinea\nmet regel.\n\n<b>Tweede</b>")
        self.client.logout()
        data = self.client.get(FEED_URL).json()
        self.assertEqual(
            data["alles"][0]["beschrijving"],
            "<p>Eerste alinea<br>met regel.</p><p>&lt;b&gt;Tweede&lt;/b&gt;</p>",
        )

    def test_cors_header_only_for_tenant_domain(self) -> None:
        self.tenant.domain = "korenschoof.example"
        self.tenant.save(update_fields=["domain"])
        _item(self.tenant)
        self.client.logout()
        ok = self.client.get(FEED_URL, HTTP_ORIGIN="https://korenschoof.example")
        self.assertEqual(ok["Access-Control-Allow-Origin"], "https://korenschoof.example")
        self.assertIn("max-age=300", ok["Cache-Control"])
        nope = self.client.get(FEED_URL, HTTP_ORIGIN="https://kwaadwillend.nl")
        self.assertFalse(nope.has_header("Access-Control-Allow-Origin"))

    def test_post_not_allowed(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.post(FEED_URL, {}).status_code, 405)
