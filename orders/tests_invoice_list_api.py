"""Tests for invoice list + detail API endpoints."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import Client
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice


class InvoiceListApiTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/list/ endpoint."""

    url = "/orders/facturen/api/list/"

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        today = date.today()

        # Open invoice (due in future)
        self.inv_open = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=today - timedelta(days=5),
            due_date=today + timedelta(days=25),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            is_paid=False,
            recipient_snapshot={"person": "Jan Bakker", "company": "", "email": "jan@example.com"},
        )

        # Overdue invoice
        self.inv_overdue = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0002",
            invoice_date=today - timedelta(days=60),
            due_date=today - timedelta(days=30),
            total_excl_vat=Decimal("200.00"),
            total_vat=Decimal("18.00"),
            total_incl_vat=Decimal("218.00"),
            is_paid=False,
            recipient_snapshot={
                "person": "Piet Koek",
                "company": "Koek BV",
                "email": "piet@example.com",
            },
        )

        # Paid invoice
        self.inv_paid = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0003",
            invoice_date=today - timedelta(days=90),
            due_date=today - timedelta(days=60),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            is_paid=True,
            recipient_snapshot={
                "person": "Karin Taart",
                "company": "",
                "email": "karin@example.com",
            },
        )

    def _get(self, params: str = "") -> dict[str, Any]:
        url = f"{self.url}?{params}" if params else self.url
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        result: dict[str, Any] = json.loads(resp.content)
        return result

    # --- Tab filters ---

    def test_tab_alle(self) -> None:
        data = self._get("tab=alle")
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["items"]), 3)

    def test_tab_open(self) -> None:
        """Open = verstuurd, onbetaald, nog niet vervallen."""
        self.inv_open.sent_at = timezone.now() - timedelta(days=1)
        self.inv_open.save(update_fields=["sent_at"])

        data = self._get("tab=open")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["invoice_number"], "MF-2026-0001")

    def test_tab_open_excludes_unsent(self) -> None:
        """Een concept hoort in Niet verstuurd, niet in Open.

        Regressie: de tab telde alleen is_paid en due_date, waardoor honderden
        nooit verstuurde concepten als "Open" meetelden en dezelfde facturen
        dubbel in Open en Niet verstuurd stonden.
        """
        data = self._get("tab=open")
        self.assertEqual(data["total"], 0)

    def test_tab_verlopen(self) -> None:
        self.inv_overdue.sent_at = timezone.now() - timedelta(days=40)
        self.inv_overdue.save(update_fields=["sent_at"])

        data = self._get("tab=verlopen")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["invoice_number"], "MF-2026-0002")

    def test_tab_verlopen_excludes_unsent(self) -> None:
        """Nooit verstuurd is niet te laat: de klant heeft niets gekregen."""
        data = self._get("tab=verlopen")
        self.assertEqual(data["total"], 0)

    def test_tab_betaald(self) -> None:
        data = self._get("tab=betaald")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["invoice_number"], "MF-2026-0003")

    # --- Niet verstuurd-tab ---

    def test_tab_niet_verstuurd_lists_unsent(self) -> None:
        """Alle drie de fixtures hebben sent_at=None en zijn geen credit -> alledrie."""
        data = self._get("tab=niet_verstuurd")
        self.assertEqual(data["total"], 3)

    def test_tab_niet_verstuurd_excludes_sent(self) -> None:
        self.inv_open.sent_at = timezone.now()
        self.inv_open.save(update_fields=["sent_at"])

        data = self._get("tab=niet_verstuurd")
        numbers = [item["invoice_number"] for item in data["items"]]
        self.assertEqual(data["total"], 2)
        self.assertNotIn("MF-2026-0001", numbers)

    def test_tab_niet_verstuurd_excludes_credit_note(self) -> None:
        credit = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            is_credit_note=True,
            recipient_snapshot={"person": "Credit Klant", "company": "", "email": "c@example.com"},
        )

        data = self._get("tab=niet_verstuurd")
        numbers = [item["invoice_number"] for item in data["items"]]
        self.assertNotIn(credit.invoice_number, numbers)

    def test_niet_verstuurd_reason_no_email(self) -> None:
        no_email = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9002",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            recipient_snapshot={"person": "Geen Mail", "company": "", "email": ""},
        )

        data = self._get("tab=niet_verstuurd")
        item = next(i for i in data["items"] if i["invoice_number"] == no_email.invoice_number)
        self.assertEqual(item["not_sent_reason"], "geen e-mailadres")

    def test_niet_verstuurd_reason_pending(self) -> None:
        data = self._get("tab=niet_verstuurd")
        item = next(i for i in data["items"] if i["invoice_number"] == "MF-2026-0001")
        self.assertEqual(item["not_sent_reason"], "nog niet verstuurd")

    def test_tab_niet_verstuurd_tenant_isolation(self) -> None:
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere",
            kvk_number="87654321",
            btw_number="NL009876543B01",
            iban="NL00INGB0009876543",
            invoice_prefix="AND",
        )
        Invoice.objects.create(
            tenant=other_tenant,
            invoice_number="AND-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            recipient_snapshot={"person": "Ander", "company": "", "email": ""},
        )

        data = self._get("tab=niet_verstuurd")
        numbers = [item["invoice_number"] for item in data["items"]]
        self.assertNotIn("AND-2026-0001", numbers)
        self.assertEqual(data["counts"]["niet_verstuurd"], 3)

    # --- Counts ---

    def test_counts_correct(self) -> None:
        """Onverstuurde fixtures tellen alleen in Niet verstuurd."""
        data = self._get()
        self.assertEqual(data["counts"]["alle"], 3)
        self.assertEqual(data["counts"]["open"], 0)
        self.assertEqual(data["counts"]["verlopen"], 0)
        self.assertEqual(data["counts"]["betaald"], 1)
        self.assertEqual(data["counts"]["niet_verstuurd"], 3)

    def test_counts_do_not_double_count(self) -> None:
        """Elke onbetaalde factuur zit in precies een van de drie tabs."""
        self.inv_open.sent_at = timezone.now() - timedelta(days=1)
        self.inv_open.save(update_fields=["sent_at"])
        self.inv_overdue.sent_at = timezone.now() - timedelta(days=40)
        self.inv_overdue.save(update_fields=["sent_at"])

        counts = self._get()["counts"]
        self.assertEqual(counts["open"], 1)
        self.assertEqual(counts["verlopen"], 1)
        # De betaalde fixture heeft ook geen verzenddatum en telt daarom mee in
        # Niet verstuurd; die tab gaat over verzending, niet over betaling.
        self.assertEqual(counts["niet_verstuurd"], 1)
        self.assertEqual(
            counts["open"] + counts["verlopen"] + counts["betaald"],
            counts["alle"],
            "elke factuur zit in precies een van Open / Te laat / Betaald",
        )

    # --- Search ---

    def test_search_invoice_number(self) -> None:
        data = self._get("search=0002")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["invoice_number"], "MF-2026-0002")

    def test_search_customer_name(self) -> None:
        data = self._get("search=Bakker")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["customer_name"], "Jan Bakker")

    def test_search_company_name(self) -> None:
        data = self._get("search=Koek BV")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["customer_name"], "Koek BV")

    # --- Sorting ---

    def test_sort_total_asc(self) -> None:
        data = self._get("sort=total_incl_vat&order=asc")
        totals = [item["total_incl_vat"] for item in data["items"]]
        self.assertEqual(totals, ["54.50", "109.00", "218.00"])

    def test_sort_invoice_date_default_desc(self) -> None:
        """Default sort is invoice_date desc."""
        data = self._get()
        dates = [item["invoice_date"] for item in data["items"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

    # --- Pagination ---

    def test_pagination_limit(self) -> None:
        data = self._get("limit=2&offset=0")
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(data["total"], 3)

    def test_pagination_offset(self) -> None:
        data = self._get("limit=2&offset=2")
        self.assertEqual(len(data["items"]), 1)

    # --- Response format ---

    def test_item_fields(self) -> None:
        self.inv_open.sent_at = timezone.now() - timedelta(days=1)
        self.inv_open.save(update_fields=["sent_at"])
        data = self._get("tab=open")
        item = data["items"][0]
        expected_keys = {
            "id",
            "invoice_number",
            "customer_name",
            "invoice_date",
            "due_date",
            "total_incl_vat",
            "status",
            "status_label",
            "status_badge_class",
            "is_paid",
            "is_credit_note",
            "has_pdf",
            "first_order_id",
            "sent_at",
            "not_sent_reason",
            "reminder_count",
            "last_reminder_sent_at",
            "accounting_sync_status",
            "accounting_synced_at",
            "days_overdue",
            "reminder_stage",
            "dunning_ready",
            "dunning_sent_at",
            "next_action",
            # Sinds de automatische incasso (PLAN_HERHALING_INCASSO): chip
            # "INC" zolang de afschrijving loopt.
            "direct_debit_pending",
        }
        self.assertEqual(set(item.keys()), expected_keys)

    def test_status_labels(self) -> None:
        """De API levert de statuscode van het model plus het centrale label.

        Regressie: de API had een eigen driewaardig vocabulaire (open/verlopen/
        betaald) dat ``sent_at`` negeerde, waardoor een nooit verstuurde factuur
        als "Open" in de lijst stond alsof er geld onderweg was.
        """
        for inv in (self.inv_open, self.inv_overdue, self.inv_paid):
            inv.sent_at = timezone.now() - timedelta(days=1)
            inv.save(update_fields=["sent_at"])

        data = self._get()
        rows = {item["invoice_number"]: item for item in data["items"]}
        self.assertEqual(rows["MF-2026-0001"]["status"], "sent")
        self.assertEqual(rows["MF-2026-0001"]["status_label"], "Open")
        self.assertEqual(rows["MF-2026-0002"]["status"], "overdue")
        self.assertEqual(rows["MF-2026-0002"]["status_label"], "Te laat")
        self.assertEqual(rows["MF-2026-0003"]["status"], "paid")
        self.assertEqual(rows["MF-2026-0003"]["status_label"], "Betaald")

    def test_unsent_invoice_is_a_concept_not_open(self) -> None:
        """Zonder verzenddatum is het een concept, geen openstaande vordering."""
        data = self._get()
        rows = {item["invoice_number"]: item for item in data["items"]}
        self.assertEqual(rows["MF-2026-0001"]["status"], "draft")
        self.assertEqual(rows["MF-2026-0001"]["status_label"], "Concept")

    def test_status_badge_class_comes_from_the_central_mapping(self) -> None:
        """Regressie: de frontend mapte statussen zelf, met eigen woorden."""
        from core.constants import INVOICE_STATUS_BADGE_CLASSES

        data = self._get()
        for item in data["items"]:
            self.assertEqual(
                item["status_badge_class"],
                INVOICE_STATUS_BADGE_CLASSES[item["status"]],
                item["invoice_number"],
            )

    # --- Auth ---

    def test_requires_login(self) -> None:
        anon = Client()
        resp = anon.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_requires_staff(self) -> None:
        from core.models import TenantStaff

        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).delete()
        self.user.is_staff = False
        self.user.save()
        resp = self.client.get(self.url)
        self.assertIn(resp.status_code, (302, 403))


class InvoiceDetailApiTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/detail/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0010",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            is_paid=False,
            recipient_snapshot={
                "person": "Jan Bakker",
                "company": "Bakkerij Jan",
                "email": "jan@example.com",
                "phone": "0612345678",
                "address_lines": ["Broodstraat 1", "1234 AB Amsterdam"],
                "vat_id": "",
                "kvk_number": "",
            },
            line_items=[
                {"description": "Brood", "quantity": 10, "line_total": "100.00", "line_tax": "9.00"}
            ],
            vat_breakdown=[{"rate": "9", "base": "100.00", "tax": "9.00"}],
        )

    def test_detail_returns_full_data(self) -> None:
        resp = self.client.get(f"/orders/facturen/api/{self.invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["invoice_number"], "MF-2026-0010")
        self.assertEqual(data["total_excl_vat"], "100.00")
        self.assertEqual(data["total_vat"], "9.00")
        self.assertEqual(data["total_incl_vat"], "109.00")
        self.assertEqual(data["customer_name"], "Bakkerij Jan")
        self.assertIsInstance(data["line_items"], list)
        self.assertIsInstance(data["vat_breakdown"], list)
        self.assertIsInstance(data["recipient_snapshot"], dict)
        self.assertIsInstance(data["order_numbers"], list)
        self.assertIsNone(data["paid_at"])
        self.assertIsNone(data["sent_at"])
        self.assertNotIn("pdf_url", data)

    def test_detail_404_wrong_tenant(self) -> None:
        """Invoice van andere tenant geeft 404."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere",
            kvk_number="87654321",
            btw_number="NL009876543B01",
            iban="NL00INGB0009876543",
            invoice_prefix="AND",
        )
        other_invoice = Invoice.objects.create(
            tenant=other_tenant,
            invoice_number="AND-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            recipient_snapshot={"person": "Ander", "company": ""},
        )
        resp = self.client.get(f"/orders/facturen/api/{other_invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 404)

    def test_detail_nonexistent_returns_404(self) -> None:
        resp = self.client.get("/orders/facturen/api/99999/detail/")
        self.assertEqual(resp.status_code, 404)

    def test_detail_requires_login(self) -> None:
        anon = Client()
        resp = anon.get(f"/orders/facturen/api/{self.invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 302)

    def test_response_contains_no_media_url(self) -> None:
        """Regressievangnet: detail-API mag geen /media/-URL of pdf_url-veld lekken."""
        resp = self.client.get(f"/orders/facturen/api/{self.invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertNotIn("pdf_url", data)
        self.assertNotIn("/media/", json.dumps(data))

    def test_403_for_non_owner_role(self) -> None:
        """TenantStaff met ROLE_BAKER krijgt 403 op detail-endpoint (alleen ROLE_OWNER)."""
        from core.models import TenantStaff

        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_BAKER,
        )
        resp = self.client.get(f"/orders/facturen/api/{self.invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 403)


class InvoiceMarkPaidTests(MadeFlowTestCase):
    """Tests voor /orders/facturen/api/<id>/mark-paid/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0020",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            is_paid=False,
            recipient_snapshot={"person": "Test", "company": ""},
        )

    def _url(self, invoice_id: int | None = None) -> str:
        pk = invoice_id or self.invoice.pk
        return f"/orders/facturen/api/{pk}/mark-paid/"

    def test_mark_paid_success(self) -> None:
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 200)
        data: dict[str, Any] = json.loads(resp.content)
        self.assertTrue(data["ok"])
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)

    def test_mark_paid_already_paid(self) -> None:
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 400)

    def test_mark_paid_wrong_tenant(self) -> None:
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere2",
            kvk_number="87654322",
            btw_number="NL009876544B01",
            iban="NL00INGB0009876544",
            invoice_prefix="AN2",
        )
        other_invoice = Invoice.objects.create(
            tenant=other_tenant,
            invoice_number="AN2-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            recipient_snapshot={"person": "Ander", "company": ""},
        )
        resp = self.client.post(self._url(other_invoice.pk))
        self.assertEqual(resp.status_code, 404)

    def test_mark_paid_requires_post(self) -> None:
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 405)

    def test_mark_paid_requires_login(self) -> None:
        anon = Client()
        resp = anon.post(self._url())
        self.assertEqual(resp.status_code, 302)


class InvoiceListReminderFieldsTests(MadeFlowTestCase):
    """De lijst-API levert de herinnering-staat uit de beslislaag, niet zelf berekend."""

    url = "/orders/facturen/api/list/"

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()
        self.today = date.today()
        self.tenant.payment_reminders_enabled_at = timezone.now() - timedelta(days=90)
        self.tenant.reminder_1_days_after_due = 1
        self.tenant.reminder_2_days_after_r1 = 14
        self.tenant.dunning_days_after_r2 = 7
        self.tenant.save()

    def _invoice(self, number: str = "MF-2026-0500", **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": number,
            "invoice_date": self.today - timedelta(days=20),
            "due_date": self.today + timedelta(days=4),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "line_items": [],
            "vat_breakdown": [],
            "recipient_snapshot": {"person": "Jan", "email": "jan@example.com"},
            "sent_at": timezone.now() - timedelta(days=20),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _row(self, invoice: Invoice) -> dict[str, Any]:
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        rows = [r for r in data["items"] if r["id"] == invoice.pk]
        self.assertEqual(len(rows), 1)
        row: dict[str, Any] = rows[0]
        return row

    def test_days_overdue_counts_from_due_date(self) -> None:
        invoice = self._invoice(due_date=self.today - timedelta(days=12))
        self.assertEqual(self._row(invoice)["days_overdue"], 12)

    def test_days_overdue_never_negative(self) -> None:
        """Een factuur die nog niet verlopen is staat niet 'min 4 dagen te laat'."""
        invoice = self._invoice(due_date=self.today + timedelta(days=4))
        self.assertEqual(self._row(invoice)["days_overdue"], 0)

    def test_paid_invoice_has_no_overdue_days(self) -> None:
        invoice = self._invoice(
            due_date=self.today - timedelta(days=30), is_paid=True, paid_at=timezone.now()
        )
        self.assertEqual(self._row(invoice)["days_overdue"], 0)

    def test_reminder_stage_is_exposed(self) -> None:
        invoice = self._invoice(
            reminder_count=1, last_reminder_sent_at=timezone.now() - timedelta(days=2)
        )
        self.assertEqual(self._row(invoice)["reminder_stage"], 1)

    def test_next_action_announces_the_first_reminder(self) -> None:
        invoice = self._invoice(due_date=self.today + timedelta(days=4))
        action = self._row(invoice)["next_action"]
        self.assertEqual(action["label"], "1e herinnering")
        self.assertEqual(action["on"], (self.today + timedelta(days=5)).isoformat())

    def test_next_action_empty_when_nothing_will_happen(self) -> None:
        invoice = self._invoice(is_paid=True, paid_at=timezone.now())
        self.assertIsNone(self._row(invoice)["next_action"])

    def test_dunning_flags_are_exposed(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.now() - timedelta(days=10),
            dunning_ready_at=timezone.now() - timedelta(days=2),
        )
        row = self._row(invoice)
        self.assertTrue(row["dunning_ready"])
        self.assertIsNone(row["dunning_sent_at"])
        self.assertIsNone(row["next_action"], "de ladder eindigt bij de aanmaning")

    def test_detail_api_has_the_same_fields(self) -> None:
        """QuickView en lijst delen één bron; anders lopen chip en knop uiteen."""
        invoice = self._invoice(due_date=self.today + timedelta(days=4))
        resp = self.client.get(f"/orders/facturen/api/{invoice.pk}/detail/")
        self.assertEqual(resp.status_code, 200)
        detail = json.loads(resp.content)
        row = self._row(invoice)
        for key in ("days_overdue", "reminder_stage", "dunning_ready", "next_action"):
            self.assertEqual(detail[key], row[key], key)


class InvoiceListPageMarkupTests(MadeFlowTestCase):
    """De facturenlijst rendert de kaart-rij, niet meer de oude tabel."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()

    def test_page_renders_card_rows(self) -> None:
        resp = self.client.get("/orders/facturen/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "invoices-cards")
        self.assertContains(resp, "invoices-cards.css")
        self.assertContains(resp, "urgencyGroups()")

    def test_old_table_markup_is_gone(self) -> None:
        """Regressie: tabel en mobiele rijen zijn vervangen, niet verdubbeld."""
        resp = self.client.get("/orders/facturen/")
        self.assertNotContains(resp, 'class="desktop-table"')
        self.assertNotContains(resp, 'class="mobile-rows"')

    def test_dunning_action_is_offered_in_the_row_menu(self) -> None:
        resp = self.client.get("/orders/facturen/")
        self.assertContains(resp, "sendDunning(row.item.id)")

    def test_tab_label_says_te_laat(self) -> None:
        """Woordkeuze-consolidatie: de tab heet nu net als de badge."""
        resp = self.client.get("/orders/facturen/")
        self.assertContains(resp, "Te laat")
        self.assertNotContains(resp, ">Verlopen<")
