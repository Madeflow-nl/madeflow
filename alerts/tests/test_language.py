"""Opgeslagen meldingen renderbaar per werktaal (COMMIT_86)."""

from __future__ import annotations

from unittest.mock import patch

from django.utils.translation import gettext_lazy as _

from alerts.language import ALERT_EVENTS, AlertEvent, AlertEventError, render_alert
from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import TwoTenantTestCase

# Testgebeurtenis; echte codes komen met hun eigen tekstbatch in het register.
EVENT = AlertEvent(
    title=_("Order {nummer} wacht"),
    message=_("{aantal} regels wachten op {klant}."),
    params=frozenset({"nummer", "aantal", "klant"}),
)
PARAMS = {"nummer": "2026-0042", "aantal": 3, "klant": "Pain aux céréales BV"}


@patch.dict(ALERT_EVENTS, {"test_order_wacht": EVENT})
class AlertLanguageTests(TwoTenantTestCase):
    def maak(self, **extra: object) -> Alert:
        return AlertService.create(
            tenant=self.tenant,
            alert_type="test",
            title="Order 2026-0042 wacht",
            message="3 regels wachten op Pain aux céréales BV.",
            **extra,  # type: ignore[arg-type]
        )

    def test_same_event_renders_with_identical_facts_in_every_language(self) -> None:
        alert = self.maak(event_code="test_order_wacht", event_params=PARAMS)
        for taal in ("de", "fr", "en"):
            with self.subTest(taal=taal):
                tekst = render_alert(alert, taal)
                self.assertEqual((tekst.language, tekst.historical), (taal, False))
                for feit in ("2026-0042", "3", "Pain aux céréales BV"):
                    self.assertIn(feit, tekst.title + tekst.message)
        # De opgeslagen NL-tekst blijft ongemoeid.
        alert.refresh_from_db()
        self.assertEqual(alert.title, "Order 2026-0042 wacht")

    def test_old_or_unknown_alert_shows_dutch_history_never_invented(self) -> None:
        oud = self.maak()
        onbekend = Alert.objects.create(
            tenant=self.tenant,
            alert_type="test",
            title="Vrije tekst",
            message="Handgeschreven.",
            event_code="bestaat_niet",
            event_params={"x": 1},
        )
        for alert in (oud, onbekend):
            tekst = render_alert(alert, "de")
            self.assertEqual(
                (tekst.title, tekst.language, tekst.historical), (alert.title, "nl", True)
            )

    def test_create_refuses_unknown_event_or_bad_params(self) -> None:
        voorbeelden = (
            {"event_code": "bestaat_niet", "event_params": {}},
            {"event_code": "test_order_wacht", "event_params": {"nummer": "1"}},
            {"event_code": "test_order_wacht", "event_params": {**PARAMS, "extra": "x"}},
            {"event_code": "test_order_wacht", "event_params": {**PARAMS, "aantal": [1]}},
            {"event_code": "test_order_wacht", "event_params": {**PARAMS, "aantal": True}},
        )
        for extra in voorbeelden:
            with self.subTest(extra=extra), self.assertRaises(AlertEventError):
                self.maak(**extra)
        self.assertFalse(Alert.objects.exists())

    def test_api_renders_in_staff_language_and_keeps_other_tenant_out(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.staff.language_preference = "de"
        self.staff.save(update_fields=["language_preference"])
        self.maak(event_code="test_order_wacht", event_params=PARAMS)
        self.maak()
        AlertService.create(
            tenant=self.other_tenant, alert_type="test", title="Andere", message="Andere"
        )
        rijen = self.client.get("/api/alerts/unread/").json()
        self.assertEqual(sorted(r["language"] for r in rijen), ["de", "nl"])
        self.assertNotIn("Andere", [r["title"] for r in rijen])
        self.assertTrue(any("2026-0042" in r["title"] for r in rijen if r["language"] == "de"))
