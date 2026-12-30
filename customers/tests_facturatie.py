"""COMMIT_5 tests: notities + facturatie-blok + account-acties.

Splitst uit customers/tests_views.py om de architectuur-baseline (default 400
regels voor .py) te respecteren zonder pin-uitzondering. Tests-file mag
natuurlijk groeien zolang het tests zijn, geen logica.
"""

from __future__ import annotations

from datetime import date

from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.models.activity import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from notifications.services.preferences import customer_wants


class CustomerNoteAndFacturatieTests(MadeFlowTestCase):
    """Notities, facturatie-blok rendering, account-acties (COMMIT_5)."""

    def setUp(self) -> None:
        super().setUp()
        user, _ = User.objects.get_or_create(
            username="acc5@klant.nl", defaults={"email": "acc5@klant.nl"}
        )
        self.customer.email = "acc5@klant.nl"
        self.customer.save(update_fields=["email"])
        self.account, _ = CustomerAccount.objects.get_or_create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            defaults={"invoice_frequency": "monthly"},
        )
        self.client.login(username="testuser", password="testpass")

    def test_notities_textarea_renders_existing_note(self) -> None:
        self.customer.note = "Klant haalt zelf af op woensdag."
        self.customer.save(update_fields=["note"])
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Klant haalt zelf af op woensdag.")
        self.assertContains(resp, "Interne notities")

    def test_notities_save_updates_customer_note(self) -> None:
        url = reverse("customers:update_note", args=[self.customer.pk])
        resp = self.client.post(url, {"note": "Nieuwe notitie"})
        self.assertEqual(resp.status_code, 302)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.note, "Nieuwe notitie")

    def test_facturatie_block_consolidates_into_chip_row(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        # De aparte frequentie-rij is opgegaan in de "Facturatie"-chip + modal.
        self.assertNotContains(resp, "Facturatie-frequentie")
        self.assertContains(resp, "Betaaltermijn (dagen)")
        self.assertContains(resp, "Op rekening kopen")
        self.assertContains(resp, "facturatieModal.show()")

    def test_chip_concept_when_periodic_with_date(self) -> None:
        """Periodiek + datum, auto uit -> concept-chip met datum."""
        self.account.invoice_frequency = "monthly"
        self.account.next_invoice_date = date(2026, 6, 1)
        self.account.save()
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "facturatie-chip--concept")
        self.assertContains(resp, "concept, maandelijks op 01-06-2026")

    def test_chip_handmatig_when_manual(self) -> None:
        self.account.invoice_frequency = "manual"
        self.account.next_invoice_date = None
        self.account.save()
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "facturatie-chip--neutral")
        self.assertContains(resp, ">handmatig<")

    def test_chip_nog_niet_ingepland_when_periodic_without_date(self) -> None:
        """Periodiek (monthly) maar geen datum -> chip toont 'nog niet ingepland'."""
        self.account.invoice_frequency = "monthly"
        self.account.next_invoice_date = None
        self.account.save()
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "nog niet ingepland")

    def test_signal_autosend_without_email_warning(self) -> None:
        """Auto-versturen aan zonder e-mailadres -> waarschuwing zichtbaar."""
        self.account.allows_on_account = True
        self.account.auto_send_invoice = True
        self.account.save()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "Wordt niet automatisch verstuurd: geen e-mailadres")

    def test_no_autosend_warning_when_email_present(self) -> None:
        """Auto-versturen aan mét e-mailadres -> geen waarschuwing."""
        self.account.allows_on_account = True
        self.account.auto_send_invoice = True
        self.account.save()
        # self.customer.email blijft gevuld (acc5@klant.nl uit setUp)
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertNotContains(resp, "Wordt niet automatisch verstuurd: geen e-mailadres")

    def test_modal_three_modes_and_fields_render(self) -> None:
        """De 3-standen-modal staat in de pagina met de drie standen + datumveld."""
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "Hoe factureren we deze klant?")
        self.assertContains(resp, "Concept klaarzetten")
        self.assertContains(resp, "Automatisch versturen")
        self.assertContains(resp, 'name="next_invoice_date"')
        self.assertContains(
            resp, reverse("customers:update_facturatie_mode", args=[self.customer.pk])
        )

    def test_modal_auto_greyed_out_without_email(self) -> None:
        """Beslist 3: stand Automatisch is grijs (disabled) als e-mail ontbreekt."""
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "facturatie-mode-option is-disabled")
        self.assertContains(resp, "vereist een e-mailadres")

    def test_modal_has_date_input_for_next_invoice_date(self) -> None:
        """De override-modal bevat het date-input-blok voor next_invoice_date."""
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "fieldName === 'next_invoice_date'")
        self.assertContains(resp, 'type="date"')

    def test_modal_tenant_note_when_bakkerij_breed_uit(self) -> None:
        """Bakkerij-breed auto uit -> melding + link naar Instellingen in de modal."""
        self.tenant.auto_send_invoices = False
        self.tenant.save(update_fields=["auto_send_invoices"])
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "staat bakkerij-breed uit")
        self.assertContains(resp, reverse("core:settings_tab", kwargs={"tab": "facturatie"}))

    def test_no_tenant_note_when_bakkerij_breed_aan(self) -> None:
        """Bakkerij-breed auto aan -> geen melding (de chip belooft dan terecht 'automatisch')."""
        self.tenant.auto_send_invoices = True
        self.tenant.save(update_fields=["auto_send_invoices"])
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertNotContains(resp, "staat bakkerij-breed uit")

    def test_account_acties_show_3_buttons_when_account_active(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "Wachtwoord-reset versturen")
        self.assertContains(resp, "Welkomstmail opnieuw versturen")
        self.assertContains(resp, "Account deactiveren")

    def test_facturatie_block_renders_discount_rows(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Korting (%)")
        self.assertContains(resp, "Korting ook over opties")
        self.assertContains(resp, "Korting ook over verzending")

    def test_discount_toggles_render_inline_toggle_and_post_form(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, 'class="toggle"')
        # Autosave-wiring + PRG scroll-behoud (geen naar-boven-springen na opslaan).
        self.assertContains(resp, "js-autosave-toggle")
        self.assertContains(resp, "customer_detail_scroll")
        self.assertContains(
            resp,
            reverse(
                "customers:update_account_setting",
                args=[self.customer.pk, "discount_includes_options"],
            ),
        )
        self.assertContains(
            resp,
            reverse(
                "customers:update_account_setting",
                args=[self.customer.pk, "discount_includes_shipping"],
            ),
        )

    def test_discount_help_text_renders(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "bo-overrides-help")
        self.assertContains(resp, "Persoonlijke korting bovenop de prijscategorie.")
        self.assertContains(resp, "Korting ook toepassen op opties (bv. snijden).")

    def test_discount_toggle_post_sets_and_clears_value(self) -> None:
        url = reverse(
            "customers:update_account_setting",
            args=[self.customer.pk, "discount_includes_options"],
        )
        # Aanzetten: checkbox meegestuurd als value=True
        resp = self.client.post(url, {"value": "True"})
        self.assertEqual(resp.status_code, 302)
        self.account.refresh_from_db()
        self.assertTrue(self.account.discount_includes_options)
        # Uitzetten: checkbox niet meegestuurd (lege post) -> False
        resp = self.client.post(url, {})
        self.account.refresh_from_db()
        self.assertFalse(self.account.discount_includes_options)

    def test_auto_send_invoice_without_email_shows_message_not_500(self) -> None:
        """Buitendeur-guard: auto-versturen aanzetten zonder e-mail = nette melding, geen 500."""
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        url = reverse(
            "customers:update_account_setting",
            args=[self.customer.pk, "auto_send_invoice"],
        )
        resp = self.client.post(url, {"value": "True"}, follow=True)

        self.assertEqual(resp.status_code, 200)  # via redirect, geen 500
        self.assertNotEqual(resp.redirect_chain, [])
        self.account.refresh_from_db()
        self.assertFalse(self.account.auto_send_invoice)  # guard hield
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("e-mailadres" in m for m in msgs), msgs)


class CustomerMailPreferencesViewTests(MadeFlowTestCase):
    """Klantkaart e-mailvoorkeuren-card: tonen + toggles omzetten (COMMIT_7).

    self.customer heeft GEEN account (MadeFlowTestCase) -> dekt het zonder-account-pad.
    """

    def setUp(self) -> None:
        super().setUp()
        self.client.login(username="testuser", password="testpass")
        self.url = reverse("customers:update_mail_preferences", args=[self.customer.pk])

    def test_card_rendert_met_toggles(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "E-mailvoorkeuren")
        self.assertContains(resp, 'name="baking_reminder_enabled"')
        self.assertContains(resp, 'name="review_request_enabled"')

    def test_zonder_account_toont_geen_account_bij_dagen(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "geen account")

    def test_post_zet_toggles_om(self) -> None:
        # baking uit (afwezig), review aan
        resp = self.client.post(self.url, {"review_request_enabled": "True"})
        self.assertEqual(resp.status_code, 302)
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.baking_reminder_enabled)
        self.assertTrue(self.customer.review_request_enabled)

    def test_effectieve_waarde_is_wat_guard_leest(self) -> None:
        self.client.post(self.url, {})  # beide uit
        self.customer.refresh_from_db()
        self.assertFalse(customer_wants("baking_reminder", self.customer))
        self.assertFalse(customer_wants("review_google", self.customer))

    def test_rol_onder_owner_geweigerd(self) -> None:
        from django.contrib.auth.models import User

        medewerker = User.objects.create_user(username="medew@test.nl", password="x")
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        self.client.logout()
        self.client.login(username="medew@test.nl", password="x")
        resp = self.client.post(self.url, {"review_request_enabled": "True"})
        self.assertEqual(resp.status_code, 403)


class CustomerMailPreferencesIsolationTests(TwoTenantTestCase):
    def test_klant_van_andere_tenant_404(self) -> None:
        self.client.login(username="testuser", password="testpass")
        url = reverse("customers:update_mail_preferences", args=[self.other_customer.pk])
        resp = self.client.post(
            url, {"review_request_enabled": "True"}, HTTP_HOST=self.tenant.get_backoffice_domain()
        )
        self.assertEqual(resp.status_code, 404)
        self.other_customer.refresh_from_db()
        self.assertTrue(self.other_customer.baking_reminder_enabled)  # ongewijzigd


class FacturatieModeViewTests(TwoTenantTestCase):
    """Buitendeur 3-standen-modal: opslaan + isolatie + rol + nette fout."""

    def setUp(self) -> None:
        super().setUp()
        user, _ = User.objects.get_or_create(
            username="fmview@klant.nl", defaults={"email": "fmview@klant.nl"}
        )
        self.customer.email = "fmview@klant.nl"
        self.customer.save(update_fields=["email"])
        self.account, _ = CustomerAccount.objects.get_or_create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            defaults={"invoice_frequency": "monthly", "allows_on_account": True},
        )
        self.url = reverse("customers:update_facturatie_mode", args=[self.customer.pk])
        self.client.login(username="testuser", password="testpass")

    def test_concept_save_flipt_velden(self) -> None:
        resp = self.client.post(
            self.url,
            {"mode": "concept", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.invoice_frequency, "weekly")
        self.assertFalse(self.account.auto_send_invoice)
        self.assertEqual(self.account.next_invoice_date, date(2099, 1, 1))

    def test_hand_save_zet_manual(self) -> None:
        resp = self.client.post(self.url, {"mode": "hand"}, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.invoice_frequency, "manual")
        self.assertFalse(self.account.auto_send_invoice)

    def test_auto_save_zet_vlag_aan_en_logt(self) -> None:
        resp = self.client.post(
            self.url,
            {"mode": "auto", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.assertTrue(self.account.auto_send_invoice)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="customer_facturatie_mode_updated",
                target_id=self.customer.pk,
            ).exists()
        )

    def test_auto_zonder_email_nette_melding_geen_500(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        resp = self.client.post(
            self.url,
            {"mode": "auto", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)  # via redirect, geen 500
        self.account.refresh_from_db()
        self.assertFalse(self.account.auto_send_invoice)  # niet opgeslagen
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("e-mailadres" in m for m in msgs), msgs)

    def test_klant_van_andere_tenant_404(self) -> None:
        url = reverse("customers:update_facturatie_mode", args=[self.other_customer.pk])
        resp = self.client.post(
            url, {"mode": "hand"}, HTTP_HOST=self.tenant.get_backoffice_domain()
        )
        self.assertEqual(resp.status_code, 404)

    def test_rol_onder_owner_geweigerd(self) -> None:
        medewerker = User.objects.create_user(username="fmmedew@test.nl", password="x")
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        self.client.logout()
        self.client.login(username="fmmedew@test.nl", password="x")
        resp = self.client.post(self.url, {"mode": "hand"})
        self.assertEqual(resp.status_code, 403)
