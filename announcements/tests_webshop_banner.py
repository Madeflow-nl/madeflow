from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.core.cache import cache
from django.template import Context, Template
from django.utils import timezone

from announcements.models import Announcement
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

TODAY = timezone.localdate()
TEMPLATE_SRC = "{% load announcements_tags %}{% announcement_banner %}"


def _make(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "T",
        "body": "Body",
        "start_date": TODAY - timedelta(days=2),
        "end_date": TODAY + timedelta(days=2),
        "is_active": True,
        "show_on_website": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


def _render(tenant) -> str:  # type: ignore[no-untyped-def]
    return Template(TEMPLATE_SRC).render(Context({"tenant": tenant}))


class AnnouncementBannerTagTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_no_announcements_renders_nothing_visible(self) -> None:
        html = _render(self.tenant)

        self.assertNotIn("mededelingen-banner-item", html)

    def test_one_active_announcement_renders_title_and_body(self) -> None:
        _make(self.tenant, title="Verbouwing tot 14 juli", body="We zijn dicht.")

        html = _render(self.tenant)

        self.assertIn("Verbouwing tot 14 juli", html)
        self.assertIn("We zijn dicht.", html)

    def test_two_active_announcements_render_in_chronological_order(self) -> None:
        first = _make(self.tenant, title="Eerste")
        second = _make(self.tenant, title="Tweede")
        Announcement.objects.filter(pk=first.pk).update(
            created_at=datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
        )
        Announcement.objects.filter(pk=second.pk).update(
            created_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
        )

        html = _render(self.tenant)

        self.assertLess(html.index("Eerste"), html.index("Tweede"))

    def test_inactive_announcement_does_not_render(self) -> None:
        _make(self.tenant, title="Verborgen", is_active=False)

        html = _render(self.tenant)

        self.assertNotIn("Verborgen", html)

    def test_other_channel_does_not_render(self) -> None:
        _make(
            self.tenant,
            title="Alleen factuur",
            show_on_website=False,
            show_in_invoice=True,
        )

        html = _render(self.tenant)

        self.assertNotIn("Alleen factuur", html)

    def test_announcement_outside_period_does_not_render(self) -> None:
        _make(
            self.tenant,
            title="Toekomst",
            start_date=TODAY + timedelta(days=100),
            end_date=TODAY + timedelta(days=110),
        )

        html = _render(self.tenant)

        self.assertNotIn("Toekomst", html)

    def test_renders_with_single_query_on_cache_miss(self) -> None:
        _make(self.tenant, title="Een")
        _make(self.tenant, title="Twee")
        cache.clear()

        with self.assertNumQueries(1):
            _render(self.tenant)

    def test_cache_hit_uses_zero_queries(self) -> None:
        _make(self.tenant, title="Een")
        _render(self.tenant)

        with self.assertNumQueries(0):
            _render(self.tenant)


class AnnouncementBannerTenantIsolationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_other_tenant_announcement_not_visible(self) -> None:
        _make(self.other_tenant, title="Van andere tenant")

        html = _render(self.tenant)

        self.assertNotIn("Van andere tenant", html)

    def test_cache_keyed_per_tenant(self) -> None:
        _make(self.tenant, title="Eigen banner")

        html_a = _render(self.tenant)
        html_b = _render(self.other_tenant)

        self.assertIn("Eigen banner", html_a)
        self.assertNotIn("Eigen banner", html_b)
