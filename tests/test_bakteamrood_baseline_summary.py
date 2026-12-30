"""Publicatiecontract voor de geredigeerde BakteamROOD-nulmeting."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "docs" / "audit" / "BAKTEAMROOD_NULMETING_2026-09-03.md"
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PHONE = re.compile(r"(?:\+31|0)\s*6(?:[\s-]*\d){8}\b")


@unittest.skipUnless(SUMMARY.is_file(), "auditdocs ontbreken in runtime-image")
class BakteamRoodBaselineSummaryTests(SimpleTestCase):
    def test_summary_is_explicit_incomplete_and_commit_bound(self) -> None:
        text = SUMMARY.read_text(encoding="utf-8")

        self.assertIn("## Uitkomst: INCOMPLETE", text)
        self.assertIn("313239c0fae6540821457aaee85de393f6e69338", text)
        self.assertIn("c206430b2ecc475617105db42d23501eff296286", text)
        self.assertIn("Productie geverifieerd: nee", text)
        self.assertIn("Netwerk gebruikt: nee", text)
        self.assertIn("Er is geen totaalscore", text)

    def test_alle_leads_hebben_complete_of_incomplete_status(self) -> None:
        text = SUMMARY.read_text(encoding="utf-8")
        for lead in (
            "application_security",
            "tenant_identity",
            "supply_chain",
            "secrets_privacy",
            "infrastructure_runtime",
            "business_integrity",
        ):
            row = next(line for line in text.splitlines() if line.startswith(f"| {lead} |"))
            self.assertRegex(row, r"\| (?:COMPLETE|INCOMPLETE)")

    def test_summary_bevat_geen_email_of_telefoonwaarde(self) -> None:
        text = SUMMARY.read_text(encoding="utf-8")

        self.assertIsNone(EMAIL.search(text))
        self.assertIsNone(PHONE.search(text))

    def test_findings_volgen_oorzaak_plus_sink_contract(self) -> None:
        text = SUMMARY.read_text(encoding="utf-8")
        keys = re.findall(r"Deduplication key: `([^`]+)`", text)

        self.assertEqual(len(keys), 5)
        self.assertTrue(all(key.count("::") == 1 for key in keys))
        self.assertEqual(len(keys), len(set(keys)))
