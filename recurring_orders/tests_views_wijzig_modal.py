"""View-tests: het fragment van de wijzig-modal in de backoffice (COMMIT_07).

GET /herhalingen/<id>/wijzigen/: medewerker vanaf employee, kassa 403, andere
bakkerij 404, gestopte afspraak 404. FIXED_NOW woensdag 6 mei 2026; klaarstaande
bestelling voor vrijdag 8 mei (fixtures uit `tests_services_extra_in_order`).
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from core.models import TenantStaff
from orders.models import Order, PickupLocation
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleTemplateLine
from recurring_orders.services.schedule_state import schedule_actions
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class _ModalBase(_ExtraInOrderBase):
    def _url(self, schedule: OrderSchedule | None = None) -> str:
        return f"/herhalingen/{(schedule or self.schedule).pk}/wijzigen/"

    def _get(self, client: Client | None = None, schedule: OrderSchedule | None = None) -> Any:
        # Geen HTTP_HOST: de testclient-host "testserver" is de eigen bakkerij.
        return (client or self.client).get(self._url(schedule))

    def _data(self) -> dict[str, Any]:
        response = self._get()
        self.assertEqual(response.status_code, 200, response.content[:300])
        gevonden = re.search(
            r'<script id="rec-wijzig-data"[^>]*>(.*?)</script>', response.content.decode(), re.S
        )
        assert gevonden is not None
        return json.loads(gevonden.group(1))  # type: ignore[no-any-return]

    def _medewerker(self, rol: str) -> Client:
        user = User.objects.create_user(username=f"m-{rol}", password="pw")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol)
        client = Client()
        client.force_login(user)
        return client


class WijzigModalToegangTests(_ModalBase):
    def test_medewerker_krijgt_het_fragment(self) -> None:
        response = self._get(self._medewerker(TenantStaff.ROLE_EMPLOYEE))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-rec-wijzig")

    def test_kassa_krijgt_403(self) -> None:
        response = self._get(self._medewerker(TenantStaff.ROLE_CASHIER))
        self.assertEqual(response.status_code, 403)

    def test_andere_bakkerij_is_404(self) -> None:
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        van_ander = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=order,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
        )
        self.assertEqual(self._get(schedule=van_ander).status_code, 404)

    def test_gestopte_afspraak_is_404_en_heeft_geen_wijzigen_actie(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        self.schedule.refresh_from_db()

        self.assertEqual(self._get().status_code, 404)
        labels = [a.label for a in schedule_actions(self.schedule, mandate_pending=False)]
        self.assertNotIn("Wijzigen", labels)


class WijzigModalInhoudTests(_ModalBase):
    def test_regels_met_optie_tekst_en_variant(self) -> None:
        maat = Product.objects.create(
            tenant=self.tenant,
            name="Koffie",
            variant_name="1 kg",
            parent=self.croissant,
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=maat, category=self.price_category, price=Decimal("20.00")
        )
        optie = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        template = self.schedule.template
        assert template is not None
        template.lines.update(
            selected_options=[{"id": str(optie.pk), "name": "Gesneden", "price": "0.50"}],
            custom_text="Voor Els",
        )
        ScheduleTemplateLine.objects.create(template=template, product=maat, quantity=1)

        regels = self._data()["regels"]

        self.assertEqual(regels[0]["opties"], [{"id": optie.pk, "name": "Gesneden"}])
        self.assertEqual(regels[0]["custom_text"], "Voor Els")
        self.assertEqual(regels[1]["naam"], "Croissant")
        self.assertEqual(regels[1]["variant"], "1 kg")

    def test_kiezer_krijgt_de_prijscategorie_van_de_klant(self) -> None:
        """Niet die van de medewerker: de klant hier zit in een eigen categorie."""
        from products.models import PriceCategory

        zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, slug="horeca", name="Horeca", display_incl_vat=False
        )
        self.customer.price_category = zakelijk
        self.customer.save(update_fields=["price_category"])

        data = self._data()

        self.assertEqual(data["price_category_slug"], "horeca")
        self.assertFalse(data["incl_btw"])

    def test_stukprijs_uit_de_categorie_van_de_klant(self) -> None:
        """De medewerker heeft geen klantaccount; de prijs komt van de klant (5,00 + 9% btw)."""
        self.assertEqual(self._data()["regels"][0]["stukprijs"], "5.45")

    def test_afhaalpunten_van_de_bakkerij_en_kiesbare_dagen(self) -> None:
        PickupLocation.objects.create(
            tenant=self.other_tenant, name="Elders", address="Elders 1, 9999 ZZ Ergens"
        )
        data = self._data()

        self.assertEqual([loc["name"] for loc in data["locaties"]], ["Bakkerij"])
        dagen = [d["iso"] for d in data["datums"][str(self.location.pk)]]
        # Cutoff 18:00 + 2 dagen op woensdag 12:00: vrijdag 8 mei is de eerste dag.
        self.assertEqual(dagen[0], "2026-05-08")

    def test_melding_klaarstaande_gaat_mee(self) -> None:
        data = self._data()

        self.assertEqual(data["melding"]["soort"], "mee")
        self.assertEqual(data["klaarstaande_order"], self.klaar.order_number)
        self.assertIn(self.klaar.order_number or "", data["melding"]["tekst"])

    def test_mail_keuze_met_e_mailadres(self) -> None:
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        html = self._get().content.decode()

        self.assertIn("Opslaan + klant mailen", html)
        self.assertIn("Opslaan zonder mail", html)

    def test_klant_zonder_e_mailadres_alleen_opslaan(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        html = self._get().content.decode()

        self.assertNotIn("Opslaan + klant mailen", html)
        self.assertIn("heeft geen e-mailadres, dus er gaat geen mail", html)
