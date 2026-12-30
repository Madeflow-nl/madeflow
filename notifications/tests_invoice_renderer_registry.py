"""De extractie behoudt het bestaande import- en queuecontract."""

from __future__ import annotations

from django.test import SimpleTestCase

from notifications.email_queue import _renderers, _renderers_invoice, tasks


class InvoiceRendererRegistryTests(SimpleTestCase):
    def test_existing_imports_and_queue_use_the_same_invoice_functions(self) -> None:
        for name in ("invoice_send", "invoice_reminder"):
            with self.subTest(name=name):
                renderer = getattr(_renderers_invoice, "render_" + name)
                self.assertIs(getattr(_renderers, "render_" + name), renderer)
                self.assertIs(tasks.MAIL_TYPE_REGISTRY[name], renderer)
