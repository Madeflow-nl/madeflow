"""Schema-tests voor het ``auto_invoice_on_cod`` veld op Tenant.

Behoort bij PLAN_ORDER_MAIL_FIX COMMIT_1. Het veld is in COMMIT_1 toegevoegd
als optionele tenant-instelling. COMMIT_4 voegde een form-binding en service-
laag skip-check toe, maar die zijn weer teruggedraaid (zie Tripwire in
``docs/plans/PLAN_ORDER_MAIL_FIX.md``): drafts schaden niemand en de bestaande
``_auto_create_invoice`` doet zelf al de juiste check op betaalde Payment-
records. Het veld blijft als dead column op Tenant voor toekomstige cleanup.
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase


class TenantAutoInvoiceOnCodTests(MadeFlowTestCase):
    """Smoke- en setter-tests voor auto_invoice_on_cod (dead column)."""

    def test_default_is_false(self) -> None:
        self.assertFalse(self.tenant.auto_invoice_on_cod)

    def test_setter_persists(self) -> None:
        self.tenant.auto_invoice_on_cod = True
        self.tenant.save(update_fields=["auto_invoice_on_cod"])
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.auto_invoice_on_cod)
