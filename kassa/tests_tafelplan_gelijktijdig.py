"""Gelijktijdigheid op de tafels: twee kassa's die tegelijk dezelfde tafel pakken.

Dit is de test die alleen op de echte database iets bewijst. De rij-vergrendeling
(``select_for_update``) laat de tweede transactie wachten tot de eerste klaar is;
SQLite kan dat niet en geeft "database is locked", dus daar slaan we hem over.

Draaien op Postgres:
    docker compose -f docker-compose.dev.yml run --rm \\
        -e DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test \\
        -e DATABASE_URL=postgres://bakery:bakery@db:5432/bakery_backoffice \\
        web sh -lc 'python manage.py test kassa.tests_tafelplan_gelijktijdig'
"""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.db import connection, connections
from django.test import TransactionTestCase

from core.models import Tenant, TenantStaff
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    open_table,
    save_floor_plan,
    settle_table,
)
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "Rij-vergrendeling is alleen op de echte database te toetsen (SQLite lockt de hele file).",
)
class TafelGelijktijdigTests(TransactionTestCase):
    """Twee kassa's tegelijk op dezelfde tafel, op een database die dat aankan."""

    def setUp(self) -> None:
        super().setUp()
        # TransactionTestCase leegt de database echt, dus de bakkerij hier zelf
        # neerzetten in plaats van de singleton uit de migraties te lenen.
        self.tenant = Tenant.objects.create(name="Zaal", slug="zaal")
        self.user = User.objects.create_user(username="bediening", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("9.00")}
        )
        self.prijs, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Winkel"}
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Coupe", is_active=True, vat_category=self.vat
        )
        ProductPrice.objects.create(
            product=self.product, category=self.prijs, price=Decimal("4.00")
        )
        [self.tafel] = save_floor_plan(
            tenant=self.tenant,
            actor=self.user,
            tafels=[
                {
                    "naam": "Tafel 1",
                    "pos_x": 200,
                    "pos_y": 200,
                    "shape": "rond",
                    "seats": 2,
                    "size_x": 110,
                    "size_y": 110,
                }
            ],
        )

    def _regels(self) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": 1}]

    def _parallel(self, taak: Any, aantal: int) -> list[Any]:
        """Voer *taak* met *aantal* threads tegelijk uit; elke thread eigen verbinding."""

        def wikkel(index: int) -> Any:
            try:
                return taak(index)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=aantal) as pool:
            return list(pool.map(wikkel, range(aantal)))

    def test_maar_een_kassa_opent_de_tafel(self) -> None:
        def poging(_: int) -> str:
            try:
                open_table(
                    tenant=self.tenant,
                    actor=self.user,
                    table_id=self.tafel.pk,
                    lines=self._regels(),
                )
            except TableError:
                return "bezet"
            return "geopend"

        uitkomsten = self._parallel(poging, 4)

        self.assertEqual(uitkomsten.count("geopend"), 1, uitkomsten)
        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        assert order is not None
        self.assertEqual(order.lines.count(), 1)

    def test_gelijktijdig_bijbestellen_telt_alles_een_keer(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        def poging(_: int) -> None:
            add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=self._regels(),
                idempotency_key=uuid4(),
            )

        self._parallel(poging, 4)

        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        assert order is not None
        regel = order.lines.first()
        assert regel is not None
        # Een keer geopend plus vier keer bijbesteld: vijf stuks, niet meer en niet minder.
        self.assertEqual(regel.quantity, 5)

    def test_maar_een_kassa_rekent_af(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        def poging(_: int) -> str:
            try:
                settle_table(
                    tenant=self.tenant,
                    actor=self.user,
                    table_id=self.tafel.pk,
                    method="contant",
                )
            except TableError:
                return "te laat"
            return "afgerekend"

        uitkomsten = self._parallel(poging, 3)

        self.assertEqual(uitkomsten.count("afgerekend"), 1, uitkomsten)
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
