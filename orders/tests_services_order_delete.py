"""Toets de voorwaarden en het resultaat van verwijderen door de tenant-eigenaar."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone

from core.models import ActivityLog, AuditLog, Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import (
    AccountingSyncLog,
    DailyRevenue,
    Invoice,
    Order,
    OrderLine,
    OrderStatusLog,
    PickupLocation,
    Retour,
)
from orders.services.daily_revenue import lock_revenue_run
from orders.services.daily_revenue_correction import handle_order_cancellation_for_daily_revenue
from orders.services.order_delete import beschikbaar_voor, mag_weg, regels_voor, verwijder
from payments.models import Payment, Refund
from products.models import Product
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from site_settings.models import BakerySettings

BON_DATUM = date(2026, 5, 6)  # gelijk aan FrozenTimeMixin.FIXED_NOW


class _BonBase(FrozenTimeMixin, MadeFlowTestCase):
    """Fixtures: een locatie, een product, en een regel die de poort haalt."""

    def setUp(self) -> None:
        super().setUp()
        BakerySettings.objects.update_or_create(tenant=self.tenant, defaults={"country": "NP"})
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _bon(self, **kwargs: Any) -> Order:
        """Een contante kassabon van vandaag met één regel en een betaalde contante betaling."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "payment_method": "contant",
            "order_date": timezone.make_aware(datetime.combine(BON_DATUM, datetime.min.time())),
            "pickup_date": BON_DATUM,
            "pickup_location": self.location,
            "total": Decimal("5.50"),
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.05"),
            total_price=Decimal("5.05"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.45"),
            unit_price_incl=Decimal("5.50"),
        )
        Payment.objects.create(order=order, amount=Decimal("5.50"), status="paid", method="contant")
        return order

    def _dagstaat(self, **kwargs: Any) -> DailyRevenue:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "date": BON_DATUM,
            "location": self.location,
            "order_count": 1,
            "total_excl_vat": Decimal("5.05"),
            "total_vat": Decimal("0.45"),
            "total_incl_vat": Decimal("5.50"),
        }
        defaults.update(kwargs)
        return DailyRevenue.objects.create(**defaults)


class MagBonVerwijderenTests(_BonBase):
    """Voorwaarden voor het tonen van de verwijderknop."""

    def test_beschikbaar_voor_nepal_ook_met_eerder_klein_opgeslagen_landcode(self) -> None:
        BakerySettings.objects.filter(tenant=self.tenant).update(country="np")
        assert beschikbaar_voor(self.tenant)
        BakerySettings.objects.filter(tenant=self.tenant).update(country="NL")
        assert not beschikbaar_voor(self.tenant)
        BakerySettings.objects.filter(tenant=self.tenant).delete()
        assert not beschikbaar_voor(self.tenant)
        assert not BakerySettings.objects.filter(tenant=self.tenant).exists()

    def test_contante_bon_zonder_blokkades_mag_weg(self) -> None:
        mag, reden = mag_weg(self._bon(), tenant=self.tenant)
        assert mag is True
        assert reden == ""

    def test_onbetaalde_bestelling_mag_weg(self) -> None:
        regel = self._bon(payment_method="not_paid")
        regel.payments.all().delete()
        assert mag_weg(regel, tenant=self.tenant) == (True, "")

    def test_geslaagde_niet_contante_betaling_blokkeert(self) -> None:
        regel = self._bon()
        Payment.objects.create(
            order=regel, amount=Decimal("5.50"), status="paid", method="pointofsale"
        )
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "betaling" in reden.lower()

    def test_betaling_zonder_methode_blokkeert_want_fail_closed(self) -> None:
        regel = self._bon()
        Payment.objects.create(order=regel, amount=Decimal("5.50"), status="paid", method="")
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False

    def test_mislukte_pinpoging_blokkeert_niet(self) -> None:
        regel = self._bon()
        Payment.objects.create(
            order=regel, amount=Decimal("5.50"), status="expired", method="pointofsale"
        )
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is True, reden

    def test_bon_in_een_dagstaat_mag_niet_weg(self) -> None:
        regel = self._bon(daily_revenue=self._dagstaat(accounting_sync_status="synced"))
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "dagomzet" in reden.lower()

    def test_bon_met_correctie_dagstaat_mag_niet_weg(self) -> None:
        """Een al gecorrigeerde regel heeft ook daily_revenue leeg; de correctie verraadt hem."""
        regel = self._bon()
        self._dagstaat(
            is_correction=True,
            booking_date=BON_DATUM,
            correction_order=regel,
            order_count=0,
            total_excl_vat=Decimal("-5.05"),
            total_vat=Decimal("-0.45"),
            total_incl_vat=Decimal("-5.50"),
        )
        regel.refresh_from_db()
        assert regel.daily_revenue_id is None
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "gecorrigeerd" in reden.lower() or "terugbetaald" in reden.lower()

    def test_terugbetaalde_bon_mag_niet_weg(self) -> None:
        regel = self._bon(status="refunded")
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "terugbetaald" in reden.lower()

    def test_deelterugbetaling_houdt_contante_bestelling_vast(self) -> None:
        regel = self._bon()
        Refund.objects.create(
            payment=regel.payments.get(), amount=Decimal("1.00"), status=Refund.STATUS_REFUNDED
        )
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert not mag
        assert "terugbetaling" in reden
        with self.assertRaises(ValueError):
            verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
        assert regel.payments.exists()

    def test_bon_met_refunded_at_mag_niet_weg(self) -> None:
        regel = self._bon(refunded_at=timezone.now())
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False

    def test_bon_met_factuur_mag_niet_weg(self) -> None:
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            invoice_date=BON_DATUM,
            due_date=BON_DATUM + timedelta(days=14),
            total_excl_vat=Decimal("5.05"),
            total_vat=Decimal("0.45"),
            total_incl_vat=Decimal("5.50"),
        )
        regel = self._bon(invoice=factuur)
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "factuur" in reden.lower()

    def test_gesplitste_bon_mag_niet_weg(self) -> None:
        ouder = self._bon(is_split_parent=True)
        kind = self._bon(split_parent=ouder)
        for regel in (ouder, kind):
            mag, reden = mag_weg(regel, tenant=self.tenant)
            assert mag is False, f"regel {regel.pk} zou geweigerd moeten worden"
            assert "gesplitst" in reden.lower()

    def test_bon_met_retour_mag_niet_weg(self) -> None:
        regel = self._bon()
        Retour.objects.create(tenant=self.tenant, order=regel)
        mag, reden = mag_weg(regel, tenant=self.tenant)
        assert mag is False
        assert "retour" in reden.lower()


class PoortDekkingTests(_BonBase):
    """Bewijst dat de poort geen beschermde relatie overslaat."""

    def test_alle_protect_relaties_worden_gescand(self) -> None:
        from orders.services.order_delete import beschermde_relaties

        verwacht = {
            rel.get_accessor_name()
            for rel in Order._meta.related_objects
            if rel.field.remote_field.on_delete is models.PROTECT
        }
        assert {naam for naam, _label in beschermde_relaties()} == verwacht

    def test_elke_protect_relatie_heeft_een_nederlands_label(self) -> None:
        from orders.services.order_delete import beschermde_relaties

        for _naam, label in beschermde_relaties():
            assert label
            assert label.islower() or " " in label, f"label {label!r} leest niet als gewone taal"


class VerwijderBonTests(_BonBase):
    """Definitieve verwijdering, herberekening en terugrollen bij een blokkade."""

    def test_bon_regels_statuslog_en_betaling_gaan_mee(self) -> None:
        regel = self._bon()
        bon_pk = regel.pk
        OrderStatusLog.objects.create(order=regel, old_status="processing", new_status="completed")

        with patch("orders.services.order_delete.lock_revenue_run", wraps=lock_revenue_run) as slot:
            nummer = verwijder(regel, tenant=self.tenant, eigenaar=self.staff)

        slot.assert_called_once_with(self.tenant)
        assert nummer
        assert not Order.objects.filter(pk=bon_pk).exists()
        assert not OrderLine.objects.filter(order_id=bon_pk).exists()
        assert not OrderStatusLog.objects.filter(order_id=bon_pk).exists()
        assert not Payment.objects.filter(order_id=bon_pk).exists()

    def test_ook_gekoppelde_bestelregel_wordt_zonder_activiteit_losgemaakt(self) -> None:
        regel = self._bon()
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            start_date=BON_DATUM,
            next_run_date=BON_DATUM,
        )
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=schedule,
            product=self.product,
            quantity=1,
            created_by_actor="customer",
            consumed_order=regel,
            consumed_order_line=OrderLine.objects.get(order=regel),
            consumed_at=timezone.now(),
        )
        activiteiten = ActivityLog.objects.filter(tenant=self.tenant)
        audit = AuditLog.objects.filter(tenant=self.tenant)
        aantallen = (activiteiten.count(), audit.count())
        with self.assertNoLogs(level="INFO"):
            verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
        extra.refresh_from_db()
        assert extra.consumed_order_line_id is None
        assert extra.consumed_order_id is None
        assert (activiteiten.count(), audit.count()) == aantallen

    def test_directe_aanroep_weigert_vreemde_tenant_en_gewijzigd_land(self) -> None:
        regel = self._bon()
        ander = Tenant.objects.create(name="Tweede bakkerij", slug="tweede")
        BakerySettings.objects.create(tenant=ander, country="NP")
        assert regels_voor(self.tenant).filter(pk=regel.pk).exists()
        assert not regels_voor(ander).filter(pk=regel.pk).exists()
        BakerySettings.objects.filter(tenant=self.tenant).update(country="NL")
        for tenant in (ander, self.tenant):
            with self.subTest(tenant=tenant.pk):
                assert not mag_weg(regel, tenant=tenant)[0]
                with self.assertRaises((ValueError, PermissionDenied)):
                    verwijder(regel, tenant=tenant, eigenaar=self.staff)
                assert Order.objects.filter(pk=regel.pk).exists()

    def test_onverzonden_dagomzet_wordt_herberekend_bij_verwijderen(self) -> None:
        dag = self._dagstaat()
        eerste = self._bon(daily_revenue=dag)
        tweede = self._bon(daily_revenue=dag)
        with self.assertNoLogs(level="INFO"):
            verwijder(eerste, tenant=self.tenant, eigenaar=self.staff)
        dag.refresh_from_db()
        assert dag.order_count == 1
        assert dag.total_incl_vat == tweede.total
        with self.assertNoLogs(level="INFO"):
            verwijder(tweede, tenant=self.tenant, eigenaar=self.staff)
        assert not DailyRevenue.objects.filter(pk=dag.pk).exists()

    def test_gewone_annulering_behoudt_dagomzetmelding(self) -> None:
        regel = self._bon(daily_revenue=self._dagstaat())
        with self.assertLogs("orders.services.daily_revenue_correction", level="INFO") as logs:
            handle_order_cancellation_for_daily_revenue(regel)
        assert f"herberekend na annulering order {regel.pk}" in logs.output[0]

    def test_verzending_tussen_bevestigen_en_verwijderen_blokkeert(self) -> None:
        dag = self._dagstaat()
        regel = self._bon(daily_revenue=dag)
        assert mag_weg(regel, tenant=self.tenant)[0]
        AccountingSyncLog.objects.create(
            daily_revenue=dag, record_type="daily_revenue", provider="moneybird", status="pending"
        )
        with self.assertRaises(ValueError):
            verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
        assert Order.objects.filter(pk=regel.pk).exists()
        assert not ActivityLog.objects.filter(tenant=self.tenant, action="order_deleted").exists()

    def test_geweigerde_bon_wordt_niet_verwijderd(self) -> None:
        regel = self._bon(daily_revenue=self._dagstaat(accounting_sync_status="synced"))
        bon_pk = regel.pk

        try:
            verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
        except ValueError as exc:
            assert "dagomzet" in str(exc).lower()
        else:
            raise AssertionError("verwijder had moeten weigeren")

        assert Order.objects.filter(pk=bon_pk).exists()

    def test_protect_vangnet_weigert_in_plaats_van_een_500(self) -> None:
        """Glipt een beschermde relatie langs de poort, dan stopt het vangnet de delete."""
        regel = self._bon()
        bon_pk = regel.pk
        Retour.objects.create(tenant=self.tenant, order=regel)

        with patch("orders.services.order_delete.mag_weg", return_value=(True, "")):
            try:
                verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
            except ValueError as exc:
                assert "retour" in str(exc).lower() or "kan niet weg" in str(exc).lower()
            else:
                raise AssertionError("de delete had moeten falen op de PROTECT-relatie")

        assert Order.objects.filter(pk=bon_pk).exists()

    def test_tweede_aanroep_op_dezelfde_bon_faalt_netjes(self) -> None:
        regel = self._bon()
        verwijder(regel, tenant=self.tenant, eigenaar=self.staff)

        try:
            verwijder(regel, tenant=self.tenant, eigenaar=self.staff)
        except ValueError:
            pass
        else:
            raise AssertionError("een al verwijderde regel kan niet nog eens weg")
