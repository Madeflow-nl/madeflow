"""Tests voor orders.services.invoice_pdf_naming.make_pdf_filename."""

from __future__ import annotations

from unittest.mock import patch

from django.test import SimpleTestCase

from orders.services.invoice_pdf_naming import make_pdf_filename


class MakePdfFilenameTests(SimpleTestCase):
    """Stateloze helper - SimpleTestCase (geen DB nodig)."""

    def test_make_filename_format(self) -> None:
        """Output matcht 'factuur-<nummer>-<32hex>.pdf'."""
        filename = make_pdf_filename("2026-001")
        self.assertRegex(filename, r"^factuur-2026-001-[0-9a-f]{32}\.pdf$")

    def test_make_filename_unique(self) -> None:
        """Twee aanroepen met identiek invoice_number leveren verschillende filenames."""
        a = make_pdf_filename("2026-001")
        b = make_pdf_filename("2026-001")
        self.assertNotEqual(a, b)

    def test_make_filename_credit_prefix(self) -> None:
        """prefix-keyword werkt voor creditnotas."""
        filename = make_pdf_filename("2026-005", prefix="creditfactuur")
        self.assertRegex(filename, r"^creditfactuur-2026-005-[0-9a-f]{32}\.pdf$")

    def test_make_filename_mocked_uuid(self) -> None:
        """Deterministisch resultaat via mock op uuid4."""
        with patch("orders.services.invoice_pdf_naming.uuid.uuid4") as mock_uuid:
            mock_uuid.return_value.hex = "a3f9c2d1deadbeefcafebabe12345678"
            filename = make_pdf_filename("2026-001")
        self.assertEqual(filename, "factuur-2026-001-a3f9c2d1deadbeefcafebabe12345678.pdf")
