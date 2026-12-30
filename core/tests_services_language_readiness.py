"""Gereedheidscheck weigert een onvolledig talenpakket (COMMIT_94)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from core.models import Tenant
from core.services.language_readiness import (
    DISPLAY_PROTOCOL,
    PACK_LANGUAGES,
    WORKER_PROTOCOL,
    check_language_readiness,
    content_gaps,
    coverage_ids,
    load_evidence,
)
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from pages.models import Page
from products.models import Product, ProductTranslation
from shop.models import FaqItem

DEKKING = '{"rijen": ["K01", "M01"]}'
RELEASE = "abc123"


def ok() -> None:
    """Catalogi in orde."""


_ROOT = Path(__file__).resolve().parent.parent
_RIJEN = _ROOT / "i18n/dekking_rijen.json"


class LanguageReadinessTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dekking = Path(folder.name) / "dekking_rijen.json"
        self.dekking.write_text(DEKKING, encoding="utf-8")
        # Standaardinhoud van een nieuwe tenant (systeempagina's, FAQ, juridische titels)
        # telt terecht als ontbrekend; deze tests beginnen met een lege winkel.
        Page.objects.filter(tenant=self.tenant).delete()
        FaqItem.objects.filter(tenant=self.tenant).delete()
        Tenant.objects.filter(pk=self.tenant.pk).update(
            legal_terms_title="", legal_privacy_title="", legal_cookies_title=""
        )
        self.tenant.refresh_from_db()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", description="Desem met zaden."
        )
        for language in PACK_LANGUAGES:
            self.translate(language)

    def translate(self, language: str) -> None:
        ProductTranslation.objects.create(
            tenant=self.tenant,
            product=self.product,
            field="description",
            language=language,
            text=f"Sourdough ({language}).",
            translation_version=1,
            source_hash=object_source_hash(self.product, "product", "description"),
        )

    def evidence(self, **changes: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "release_version": RELEASE,
            "worker_protocol": WORKER_PROTOCOL,
            "display_protocol": DISPLAY_PROTOCOL,
            "coverage": {"K01": "gereed", "M01": "gereed"},
            "reviews": {
                language: {"reviewer": "Beoordelaar", "release_version": RELEASE}
                for language in PACK_LANGUAGES
            },
        }
        data.update(changes)
        return data

    def check(self, evidence: Any, catalog: Any = ok) -> Any:
        return check_language_readiness(
            tenant=self.tenant,
            release_version=RELEASE,
            evidence=evidence,
            dekking=self.dekking,
            catalog_check=catalog,
        )

    def codes(self, report: Any) -> set[tuple[str, str]]:
        return {(gap.code, gap.language) for gap in report.gaps}

    def test_complete_validated_pack_gives_a_dry_report(self) -> None:
        report = self.check(self.evidence())
        self.assertTrue(report.ready)
        self.assertEqual(
            report.lines(), [f"GEREED (droog) tenant={self.tenant.slug} release={RELEASE}"]
        )
        self.assertEqual(coverage_ids(self.dekking), ["K01", "M01"])

    def test_english_ready_and_french_missing_keeps_all_three_off(self) -> None:
        ProductTranslation.objects.filter(language="fr").delete()
        report = self.check(self.evidence())
        self.assertFalse(report.ready)
        self.assertEqual(self.codes(report), {("content_missing", "fr")})
        self.assertIn(f"product:{self.product.pk}.description", report.lines()[1])
        self.assertNotIn("Desem", "\n".join(report.lines()))

    def test_stale_source_or_open_coverage_fails(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(description="Nu met spelt.")
        stale = self.check(self.evidence())
        self.assertEqual({code for code, _ in self.codes(stale)}, {"content_missing"})
        self.assertEqual(len(stale.gaps), 3)
        Product.objects.filter(pk=self.product.pk).update(description="Desem met zaden.")
        open_row = self.check(self.evidence(coverage={"K01": "gereed"}))
        self.assertEqual([(g.code, g.detail) for g in open_row.gaps], [("coverage_open", "M01")])

    def test_missing_or_stale_evidence_and_protocols_fail_closed(self) -> None:
        self.assertEqual(self.codes(self.check(None)), {("evidence_missing", "")})
        reviews = self.evidence()["reviews"]
        reviews["de"] = {"reviewer": "Beoordelaar", "release_version": "oud"}
        reviews["en"] = {"reviewer": " ", "release_version": RELEASE}
        cases = {
            "evidence_stale": self.evidence(release_version="oud"),
            "worker_protocol_stale": self.evidence(worker_protocol="none"),
            "display_protocol_stale": self.evidence(display_protocol="none"),
        }
        for code, evidence in cases.items():
            with self.subTest(code=code):
                self.assertIn(code, {g.code for g in self.check(evidence).gaps})
        self.assertEqual(
            self.codes(self.check(self.evidence(reviews=reviews))),
            {("review_stale", "de"), ("review_missing", "en")},
        )

    def test_broken_catalog_or_unreadable_manifest_blocks(self) -> None:
        def broken() -> None:
            raise ValueError("fuzzy")

        report = self.check(self.evidence(), catalog=broken)
        self.assertEqual(
            [(g.code, g.detail) for g in report.gaps], [("catalog_invalid", "ValueError")]
        )
        bad = self.dekking.with_name("bewijs.json")
        bad.write_text("geen json", encoding="utf-8")
        self.assertIsNone(load_evidence(bad))
        self.assertIsNone(load_evidence(self.dekking.with_name("bestaat-niet.json")))

    def test_other_tenant_content_never_counts_and_nothing_is_written(self) -> None:
        Product.objects.create(tenant=self.other_tenant, name="Spelt", description="Spelt.")
        before = (self.tenant.language_pack, ProductTranslation.objects.count())
        self.assertTrue(self.check(self.evidence()).ready)
        self.tenant.refresh_from_db()
        self.assertEqual((self.tenant.language_pack, ProductTranslation.objects.count()), before)

    def test_fresh_tenant_defaults_and_real_coverage_map_fail_today(self) -> None:
        # Een nieuwe tenant heeft NL-standaardinhoud zonder vertaling: terecht niet gereed.
        report = check_language_readiness(
            tenant=self.other_tenant,
            release_version=RELEASE,
            evidence=self.evidence(),
            dekking=self.dekking,
            catalog_check=ok,
        )
        self.assertFalse(report.ready)
        self.assertEqual({g.language for g in report.gaps}, set(PACK_LANGUAGES))
        rows = coverage_ids(_RIJEN)
        self.assertGreaterEqual(len(rows), 37)
        self.assertIn("K01", rows)
        self.assertIn("G03", rows)

    def test_missing_empty_or_broken_coverage_map_is_a_gap_never_ready(self) -> None:
        for content in (
            None,
            "",
            "[]",
            '{"rijen": []}',
            '{"rijen": ["K01", "K01"]}',
            '{"rijen": ["x"]}',
        ):
            with self.subTest(content=content):
                if content is None:
                    self.dekking.unlink(missing_ok=True)
                else:
                    self.dekking.write_text(content, encoding="utf-8")
                report = self.check(self.evidence())
                self.assertFalse(report.ready)
                self.assertIn(("coverage_map_invalid", ""), self.codes(report))

    def test_content_gaps_names_kind_id_and_field_per_language(self) -> None:
        self.assertEqual(content_gaps(self.tenant, "de"), [])
        ProductTranslation.objects.filter(language="de").delete()
        gaps = content_gaps(self.tenant, "de")
        self.assertEqual(
            [(g.code, g.language, g.detail) for g in gaps],
            [("content_missing", "de", f"product:{self.product.pk}.description")],
        )
