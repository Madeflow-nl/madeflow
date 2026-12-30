"""Klanten samenvoegen: bevestigscherm en uitvoering (docs/features/klanten-samenvoegen.md)."""

from __future__ import annotations

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from customers.tests_services_customer_merge import SamenvoegBasis


class CustomerMergeViewTests(SamenvoegBasis):
    def test_dubbel_adres_bij_bewerken_leidt_naar_het_samenvoegscherm(self) -> None:
        resp = self.client.post(
            f"/customers/{self.bron.pk}/edit/",
            {"name": "Test Klant", "email": "test@example.com", "same_as_billing": "1"},
        )
        self.assertRedirects(
            resp,
            f"/customers/{self.bron.pk}/samenvoegen/?doel={self.customer.pk}",
            fetch_redirect_response=False,
        )

    def test_samenvoegscherm_na_dubbel_adres_toont_geen_foutmelding(self) -> None:
        resp = self.client.post(
            f"/customers/{self.bron.pk}/edit/",
            {"name": "Test Klant", "email": "test@example.com", "same_as_billing": "1"},
            follow=True,
        )
        self.assertContains(resp, ">Samenvoegen</button>")
        self.assertEqual(list(resp.context["messages"]), [])

    def test_bevestigscherm_toont_beide_klanten_en_de_knop(self) -> None:
        self._order(self.bron, "T-1")
        resp = self.client.get(f"/customers/{self.bron.pk}/samenvoegen/?doel={self.customer.pk}")
        self.assertContains(resp, "tset@example.com")
        self.assertContains(resp, "test@example.com")
        self.assertContains(resp, "Bestellingen: 1")
        self.assertContains(resp, ">Samenvoegen</button>")

    def test_bevestigscherm_zonder_knop_bij_een_blokkade(self) -> None:
        user = User.objects.create_user(username="tset@example.com")
        CustomerAccount.objects.create(user=user, customer=self.bron, tenant=self.tenant)
        resp = self.client.get(f"/customers/{self.bron.pk}/samenvoegen/?doel={self.customer.pk}")
        self.assertContains(resp, "webshop-account")
        self.assertNotContains(resp, ">Samenvoegen</button>")

    def test_post_voegt_samen_en_landt_op_het_doel(self) -> None:
        order = self._order(self.bron, "T-1")
        resp = self.client.post(
            f"/customers/{self.bron.pk}/samenvoegen/", {"doel": self.customer.pk}
        )
        self.assertRedirects(
            resp, f"/customers/{self.customer.pk}/?tab=overzicht", fetch_redirect_response=False
        )
        order.refresh_from_db()
        self.assertEqual(order.customer_id, self.customer.pk)

    def test_klant_van_andere_bakkerij_als_doel_wijzigt_niets(self) -> None:
        resp = self.client.post(
            f"/customers/{self.bron.pk}/samenvoegen/", {"doel": self.other_customer.pk}
        )
        self.assertEqual(resp.status_code, 302)
        self.bron.refresh_from_db()
        self.assertFalse(self.bron.is_archived)
        self.assertEqual(self.bron.email, "tset@example.com")
