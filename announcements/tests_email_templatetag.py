from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.utils import timezone

from announcements.models import Announcement
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


def _template_source(template_path: str) -> str:
    return (Path(settings.BASE_DIR) / "templates" / template_path).read_text()


TODAY = timezone.localdate()
HTML_TAG_SRC = "{% load announcements_tags %}" "{% announcement_block_for channel %}"
TXT_TAG_SRC = "{% load announcements_tags %}" "{% announcement_block_text_for channel %}"


def _make(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "T",
        "body": "Body",
        "start_date": TODAY - timedelta(days=2),
        "end_date": TODAY + timedelta(days=2),
        "is_active": True,
        "show_in_order_confirmation": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


def _render_html(channel: str, **ctx_overrides) -> str:  # type: ignore[no-untyped-def]
    ctx_data: dict[str, object] = {"channel": channel, "accent": "#abc", "accent_light": "#def"}
    ctx_data.update(ctx_overrides)
    return Template(HTML_TAG_SRC).render(Context(ctx_data))


def _render_txt(channel: str, **ctx_overrides) -> str:  # type: ignore[no-untyped-def]
    ctx_data: dict[str, object] = {"channel": channel}
    ctx_data.update(ctx_overrides)
    return Template(TXT_TAG_SRC).render(Context(ctx_data))


class AnnouncementBlockTagTests(MadeFlowTestCase):
    def test_zero_announcements_renders_empty(self) -> None:
        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("border-radius", html)

    def test_one_announcement_renders_title_and_body(self) -> None:
        _make(
            self.tenant,
            title="Verbouwing",
            body="We zijn dicht t/m 14 juli.",
            show_in_order_confirmation=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertIn("Verbouwing", html)
        self.assertIn("We zijn dicht t/m 14 juli.", html)
        self.assertIn("border-radius", html)

    def test_two_announcements_in_chronological_order(self) -> None:
        first = _make(self.tenant, title="Eerste", show_in_order_confirmation=True)
        second = _make(self.tenant, title="Tweede", show_in_order_confirmation=True)
        Announcement.objects.filter(pk=first.pk).update(
            created_at=datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
        )
        Announcement.objects.filter(pk=second.pk).update(
            created_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertLess(html.index("Eerste"), html.index("Tweede"))

    def test_only_matching_channel_renders(self) -> None:
        _make(
            self.tenant,
            title="Alleen factuur",
            show_in_order_confirmation=False,
            show_in_invoice=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("Alleen factuur", html)

    def test_inactive_does_not_render(self) -> None:
        _make(
            self.tenant,
            title="Verborgen",
            is_active=False,
            show_in_order_confirmation=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("Verborgen", html)

    def test_xss_in_body_is_escaped(self) -> None:
        _make(
            self.tenant,
            title="OK",
            body="<script>alert(1)</script>",
            show_in_order_confirmation=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_xss_in_title_is_escaped(self) -> None:
        _make(
            self.tenant,
            title="<img onerror=x>",
            body="Body",
            show_in_order_confirmation=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("<img onerror", html)
        self.assertIn("&lt;img onerror", html)

    def test_tenant_resolved_via_order_when_not_explicit(self) -> None:
        _make(
            self.tenant,
            title="Via order",
            show_in_order_confirmation=True,
        )

        class _FakeOrder:
            tenant = self.tenant

        html = _render_html("order_confirmation", order=_FakeOrder())

        self.assertIn("Via order", html)

    def test_no_tenant_no_order_renders_empty(self) -> None:
        _make(self.tenant, title="Onzichtbaar", show_in_order_confirmation=True)

        html = _render_html("order_confirmation")

        self.assertNotIn("Onzichtbaar", html)


class AnnouncementBlockTextTagTests(MadeFlowTestCase):
    def test_text_tag_renders_empty_for_zero(self) -> None:
        txt = _render_txt("invoice", tenant=self.tenant)

        self.assertEqual(txt.strip(), "")

    def test_text_tag_renders_title_and_body(self) -> None:
        _make(
            self.tenant,
            title="Nieuw rekeningnummer",
            body="NL00 BANK 0123",
            show_in_invoice=True,
            show_in_order_confirmation=False,
        )

        txt = _render_txt("invoice", tenant=self.tenant)

        self.assertIn("Nieuw rekeningnummer", txt)
        self.assertIn("NL00 BANK 0123", txt)


class AnnouncementBlockTenantIsolationTests(TwoTenantTestCase):
    def test_other_tenant_announcement_not_visible(self) -> None:
        _make(
            self.other_tenant,
            title="Van andere bakkerij",
            show_in_order_confirmation=True,
        )

        html = _render_html("order_confirmation", tenant=self.tenant)

        self.assertNotIn("Van andere bakkerij", html)


class MailTemplateWireupTests(MadeFlowTestCase):
    """Smoke-tests: elke doel-mail-template heeft de juiste channel-binding.

    Voorkomt dat iemand per ongeluk een verkeerd kanaal in een template zet
    (bv. order_modified.html met channel 'order_confirmation' i.p.v.
    'order_modified').
    """

    WIRING = (
        ("emails/order_confirmed_pickup.html", "order_confirmation"),
        ("emails/order_confirmed_delivery.html", "order_confirmation"),
        ("emails/order_modified.html", "order_modified"),
        ("emails/ready_for_pickup.html", "ready_for_pickup"),
        ("emails/invoice_email.html", "invoice"),
    )

    def test_each_target_template_loads_announcements_tags(self) -> None:
        for tpl, _channel in self.WIRING:
            with self.subTest(template=tpl):
                source = _template_source(tpl)
                # Meertaligheid laadt in dezelfde regel ook i18n en mail_taal.
                self.assertRegex(source, r"\{% load [^%]*\bannouncements_tags\b")

    def test_each_target_template_calls_block_for_correct_channel(self) -> None:
        for tpl, channel in self.WIRING:
            with self.subTest(template=tpl, channel=channel):
                source = _template_source(tpl)
                expected = f'{{% announcement_block_for "{channel}" %}}'
                self.assertIn(expected, source)

    def test_invoice_email_txt_includes_text_block(self) -> None:
        source = _template_source("emails/invoice_email.txt")

        # Meertaligheid laadt in dezelfde regel ook i18n en mail_taal.
        self.assertRegex(source, r"\{% load [^%]*\bannouncements_tags\b")
        self.assertIn('{% announcement_block_text_for "invoice" %}', source)
