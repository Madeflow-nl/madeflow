"""Smoke-test voor recurring_orders flow na deploy.

Test de DRF Serializer + ViewSet + service stack tegen de echte database via
APIRequestFactory (geen HTTP-host, geen middleware-gedoe, geen ALLOWED_HOSTS
gedoe). Aangemaakte schedules worden aan het eind verwijderd via try/finally
cleanup - geen test-data residue.

Wat wordt getest per tenant:
- create-happy: nieuwe schedule op een ongebruikte template-order -> 201
- create-duplicate: zelfde combo opnieuw -> 400 met juiste foutmelding
- pause-valid: pauze-datum in toekomst -> 200
- pause-past: pauze-datum in verleden -> 400
- resume: clear paused_until -> 200
- stop: is_active=False -> 200

Usage:
    python manage.py smoke_recurring_orders
    python manage.py smoke_recurring_orders --tenant=testbakker-feature
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from core.models import Tenant, TenantStaff
from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.views import OrderScheduleViewSet


def _smoke_user(tenant: Tenant) -> User | None:
    """Kies een actieve gebruiker die de personeelsflow werkelijk mag uitvoeren."""
    for staff in TenantStaff.objects.filter(
        tenant=tenant, is_active=True, user__is_active=True
    ).select_related("user"):
        user: User = staff.user
        if tenant.is_demo or user.is_superuser or staff.has_role(TenantStaff.ROLE_EMPLOYEE):
            return user
    return User.objects.filter(is_superuser=True, is_active=True).first()


class Command(BaseCommand):
    help = "Smoke-test recurring_orders endpoints (post-deploy). Cleanup aan einde."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Tenant slug (default: alle met orders).")

    def handle(self, *args: Any, **options: Any) -> None:
        slug = options.get("tenant")
        if slug:
            tenants = list(Tenant.objects.filter(slug=slug))
            if not tenants:
                self.stderr.write(self.style.ERROR(f"Tenant '{slug}' niet gevonden."))
                return
        else:
            # Tenants met echte orders (skipt lege moeder-tenant 'default').
            tenants = list(Tenant.objects.filter(orders__isnull=False).distinct())
            if not tenants:
                self.stderr.write(self.style.ERROR("Geen tenants met orders gevonden."))
                return

        total_passed = 0
        total_checks = 0
        any_setup_fail = False

        for tenant in tenants:
            self.stdout.write("=" * 60)
            self.stdout.write(f"TENANT: {tenant.slug} (id={tenant.pk})")
            self.stdout.write("=" * 60)

            created_schedule_ids: list[int] = []
            try:
                # Deze command draait tegen featuredata. De API-flow zelf moet
                # echt worden getest, maar een deploy-smoke mag nooit met een
                # klant communiceren. Het patchdoel is het lokale importsymbool
                # dat zowel create- als pause-bevestigingen in de wachtrij zet.
                with patch("recurring_orders.services.create.enqueue"):
                    results = self._run_smoke_tests(tenant, created_schedule_ids)
            finally:
                if created_schedule_ids:
                    deleted, _ = OrderSchedule.objects.filter(id__in=created_schedule_ids).delete()
                    self.stdout.write(f"  (cleanup: {deleted} test-schedule(s) verwijderd)")

            if len(results) == 1 and results[0][1] is None:
                self.stdout.write(f"  [SKIP] {results[0][0]}: {results[0][2]}")
                self.stdout.write("")
                continue

            passed = sum(1 for r in results if r[1])
            total_passed += passed
            total_checks += len(results)
            if any(r[0] == "setup" and not r[1] for r in results):
                any_setup_fail = True

            for name, ok, detail in results:
                icon = "OK " if ok else "FAIL"
                line = f"  [{icon}] {name}: {detail}"
                self.stdout.write(line if ok else self.style.ERROR(line))
            self.stdout.write("")

        self.stdout.write("=" * 60)
        if total_checks == 0:
            self.stdout.write(self.style.ERROR("FAIL: bij geen enkele tenant iets getest"))
        elif total_passed == total_checks and not any_setup_fail:
            self.stdout.write(self.style.SUCCESS(f"ALL PASS {total_passed}/{total_checks}"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"FAIL {total_checks - total_passed}/{total_checks} "
                    f"(of setup-fail op een of meer tenants)"
                )
            )

    def _run_smoke_tests(
        self, tenant: Tenant, created_ids: list[int]
    ) -> list[tuple[str, bool | None, str]]:
        """Voer alle checks uit. Append gemaakte schedule_ids naar created_ids voor cleanup."""
        results: list[tuple[str, bool | None, str]] = []

        user = _smoke_user(tenant)
        if user is None:
            return [
                (
                    "setup",
                    False,
                    f"Geen bevoegde medewerker of superuser beschikbaar voor tenant {tenant.slug}",
                )
            ]

        # Geldige afhaal-template zonder bestaande schedule. Oude featuredata
        # bevat ook pickup-orders zonder afhaalpunt; die worden door de echte
        # aanmaakservice terecht fail-closed geweigerd en zijn geen happy path.
        # De startdatum (morgen) moet na de afhaaldatum van de bronbestelling
        # liggen (services/create.py, sinds 702b8e856); een order voor morgen of
        # later is dus ook geen happy path. Een bestelling met een cadeau evenmin: daar
        # mag geen vaste bestelling van komen (GIFT_NO_SCHEDULE, gifts/services/order_policy.py).
        tomorrow_date = timezone.localdate() + timedelta(days=1)
        template = (
            Order.objects.filter(
                tenant=tenant,
                fulfilment_type="pickup",
                customer__isnull=False,
                pickup_location__isnull=False,
                pickup_date__lt=tomorrow_date,
            )
            .exclude(recurring_schedules__isnull=False)
            .exclude(gift_grant__isnull=False)
            # Een boeking (workshop) kun je niet herhalen: ook geen happy path.
            .exclude(lines__product__is_boeking=True)
            # Een interne bestelling voor een eigen verkooppunt herhaal je niet
            # (serializer weigert terecht): ook geen happy path.
            .exclude(created_via="intern")
            .order_by("-pickup_date")
            .first()
        )
        if template is None:
            # Geen bruikbare bronorder (alleen post, alleen toekomstige afhaalorders, een
            # cadeau, een boeking of een interne bestelling): bij deze tenant valt niets te herhalen. Overslaan met de
            # reden; het geheel faalt alleen als bij geen enkele tenant iets getest is.
            heeft_afhalen = Order.objects.filter(
                tenant=tenant,
                fulfilment_type="pickup",
                customer__isnull=False,
                pickup_location__isnull=False,
            ).exists()
            reden = (
                "geen afhaalbestelling van vandaag of eerder (alleen toekomstige, cadeau, boeking of intern)"
                if heeft_afhalen
                else "geen afhaalbestellingen"
            )
            return [("setup", None, f"overgeslagen: {reden} in {tenant.slug}")]

        # APIRequestFactory: directe view-aanroep, omzeilt ALLOWED_HOSTS en TenantRoutingMiddleware.
        factory = APIRequestFactory()
        # De eerste dag moet kunnen (afhaalpunt open, producten te krijgen; sinds 5 okt 2026,
        # recurring_orders/services/eerste_dag.py): zelfde voorstel als de modal "Herhaal
        # automatisch", anders is het geen happy path (morgen kan een dichte dag zijn).
        from recurring_orders.services.eerste_dag import voorstel_eerste_dag

        start = voorstel_eerste_dag(template, tomorrow_date) or tomorrow_date
        tomorrow = start.isoformat()

        create_view = OrderScheduleViewSet.as_view({"post": "create"})
        pause_view = OrderScheduleViewSet.as_view({"post": "pause"})
        resume_view = OrderScheduleViewSet.as_view({"post": "resume"})
        stop_view = OrderScheduleViewSet.as_view({"post": "stop"})

        def call(view: Any, url: str, data: Any = None, **kwargs: Any) -> Any:
            req = factory.post(url, data=data, format="json")
            req.tenant = tenant
            force_authenticate(req, user=user)
            return view(req, **kwargs)

        # Check 1: create happy
        payload = {
            "customer": template.customer_id,
            "template_order": template.pk,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": tomorrow,
        }
        r1 = call(create_view, "/api/order-schedules/", data=payload)
        if r1.status_code == 201:
            schedule_id = r1.data.get("id")
            if schedule_id is not None:
                created_ids.append(int(schedule_id))
            results.append(("create-happy", True, f"201 (schedule id={schedule_id})"))
        else:
            results.append(
                ("create-happy", False, f"verwacht 201, kreeg {r1.status_code}: {dict(r1.data)}")
            )
            return results

        # Check 2: create duplicate -> 400
        r2 = call(create_view, "/api/order-schedules/", data=payload)
        if r2.status_code == 400:
            errors = r2.data
            msg = ""
            if "template_order" in errors:
                msg = str(errors["template_order"][0])[:120]
            elif "non_field_errors" in errors:
                msg = str(errors["non_field_errors"][0])[:120]
            ok = "herhaling" in msg.lower() or "bestaat al" in msg.lower()
            results.append(("create-duplicate", ok, f"400 ({msg})"))
        else:
            results.append(
                (
                    "create-duplicate",
                    False,
                    f"verwacht 400, kreeg {r2.status_code} - dit is de bug!",
                )
            )

        # Check 3: pause valid
        future = (timezone.localdate() + timedelta(days=7)).isoformat()
        r3 = call(pause_view, "/pause/", data={"until_date": future}, pk=schedule_id)
        results.append(
            ("pause-valid", r3.status_code == 200, f"{r3.status_code} (until_date={future})")
        )

        # Check 4: pause past -> 400
        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        r4 = call(pause_view, "/pause/", data={"until_date": past}, pk=schedule_id)
        results.append(("pause-past-blocked", r4.status_code == 400, f"{r4.status_code}"))

        # Check 5: resume
        r5 = call(resume_view, "/resume/", pk=schedule_id)
        if r5.status_code == 200:
            schedule = OrderSchedule.objects.get(pk=schedule_id)
            results.append(
                ("resume", schedule.paused_until is None, f"paused_until={schedule.paused_until}")
            )
        else:
            results.append(("resume", False, f"verwacht 200, kreeg {r5.status_code}"))

        # Check 6: stop
        r6 = call(stop_view, "/stop/", pk=schedule_id)
        if r6.status_code == 200:
            schedule = OrderSchedule.objects.get(pk=schedule_id)
            results.append(("stop", not schedule.is_active, f"is_active={schedule.is_active}"))
        else:
            results.append(("stop", False, f"verwacht 200, kreeg {r6.status_code}"))

        return results
