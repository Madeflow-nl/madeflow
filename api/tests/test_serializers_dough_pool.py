"""Serializer-tests voor pot-beheer: de buitendeur uit ADR-0002.

Per veld een geldige en een ongeldige invoer. Het schrijfpad erachter (logboek,
vangnet, tenant-grens) staat in ``products/tests/test_services_dough_pool_admin.py``.
"""

from __future__ import annotations

from api.serializers.dough_pool import (
    DoughPoolDayKilosSerializer,
    DoughPoolMemberSerializer,
    DoughPoolMembersSerializer,
    DoughPoolSerializer,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product
from recipes.models import Recipe


def _schema(kilos: str = "80.000", serves: list[int] | None = None) -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": serves or [4, 5]}
    return schema


class DoughPoolSerializerTests(MadeFlowTestCase):
    """De buitendeur weigert een schema dat de engine niet kan lezen."""

    def test_geldig_weekschema_komt_erdoor(self) -> None:
        serializer = DoughPoolSerializer(data={"name": "Wit", "bake_schedule": _schema()})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_kilos_negatief_wordt_geweigerd(self) -> None:
        serializer = DoughPoolSerializer(data={"name": "Wit", "bake_schedule": _schema("-5.000")})
        self.assertFalse(serializer.is_valid())
        self.assertIn("bake_schedule", serializer.errors)

    def test_onbekende_dag_wordt_geweigerd(self) -> None:
        schema = _schema()
        schema["8"] = {"bakes": False, "kilos": "0", "serves": []}
        serializer = DoughPoolSerializer(data={"name": "Wit", "bake_schedule": schema})
        self.assertFalse(serializer.is_valid())

    def test_twee_bakdagen_voor_dezelfde_afhaaldag_mag(self) -> None:
        """Een bijbak hoort erbij: vrijdag voor het weekend, zaterdag nog wat voor zondag.

        De kilo's tellen op voor de gedeelde dag; de bakdatum bepaalt vanaf
        wanneer een bak meetelt.
        """
        schema = _schema()
        schema["1"] = {"bakes": True, "kilos": "20.000", "serves": [4]}
        serializer = DoughPoolSerializer(
            data={"name": "Wit", "bake_schedule": schema}, context={"tenant": self.tenant}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_bakdag_zonder_kilos_wordt_geweigerd(self) -> None:
        serializer = DoughPoolSerializer(data={"name": "Wit", "bake_schedule": _schema("0")})
        self.assertFalse(serializer.is_valid())

    def test_naam_is_verplicht(self) -> None:
        serializer = DoughPoolSerializer(data={"bake_schedule": _schema()})
        self.assertFalse(serializer.is_valid())
        self.assertIn("name", serializer.errors)


class DoughPoolMembersSerializerTests(MadeFlowTestCase):
    """De ledenlijst: geen dubbelen, geen producten van een andere bakkerij."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def _serializer(self, data: dict[str, object]) -> DoughPoolMembersSerializer:
        return DoughPoolMembersSerializer(data=data, context={"tenant": self.tenant})

    def test_geldige_lijst_komt_erdoor(self) -> None:
        serializer = self._serializer({"members": [{"product_id": self.brood.pk}]})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_dubbel_product_wordt_geweigerd(self) -> None:
        serializer = self._serializer(
            {"members": [{"product_id": self.brood.pk}, {"product_id": self.brood.pk}]}
        )
        self.assertFalse(serializer.is_valid())

    def test_onbekend_product_wordt_geweigerd(self) -> None:
        serializer = self._serializer({"members": [{"product_id": 999999}]})
        self.assertFalse(serializer.is_valid())

    def test_handmatig_gewicht_van_nul_wordt_geweigerd(self) -> None:
        """Nul gram deeg zou betekenen dat het product gratis uit de bak komt."""
        serializer = self._serializer(
            {"members": [{"product_id": self.brood.pk, "manual_dough_grams": "0.00"}]}
        )
        self.assertFalse(serializer.is_valid())


class DoughPoolMemberSerializerTests(MadeFlowTestCase):
    """Het losse lid: product plus een eventueel handmatig deeggewicht."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def test_lid_zonder_handmatig_gewicht_mag(self) -> None:
        """Leeg betekent: reken het uit het stuksgewicht."""
        serializer = DoughPoolMemberSerializer(data={"product_id": self.brood.pk})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_handmatig_gewicht_komt_als_decimal_terug(self) -> None:
        serializer = DoughPoolMemberSerializer(
            data={"product_id": self.brood.pk, "manual_dough_grams": "913.92"}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(str(serializer.validated_data["manual_dough_grams"]), "913.92")

    def test_negatief_gewicht_wordt_geweigerd(self) -> None:
        """Deeg kan niet aangroeien; dat is invoer-rot, geen getal om mee te rekenen."""
        serializer = DoughPoolMemberSerializer(
            data={"product_id": self.brood.pk, "manual_dough_grams": "-100.00"}
        )
        self.assertFalse(serializer.is_valid())

    def test_product_is_verplicht(self) -> None:
        serializer = DoughPoolMemberSerializer(data={"manual_dough_grams": "913.92"})
        self.assertFalse(serializer.is_valid())


class DoughPoolDayKilosSerializerTests(MadeFlowTestCase):
    """De uitzondering per bakdag."""

    def test_geldige_uitzondering(self) -> None:
        serializer = DoughPoolDayKilosSerializer(data={"date": "2026-04-15", "kilos": "40.000"})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_nul_kilo_mag(self) -> None:
        """Vandaag geen deeg uit deze pot is een geldige instelling."""
        serializer = DoughPoolDayKilosSerializer(data={"date": "2026-04-15", "kilos": "0"})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_negatieve_kilo_wordt_geweigerd(self) -> None:
        serializer = DoughPoolDayKilosSerializer(data={"date": "2026-04-15", "kilos": "-1.000"})
        self.assertFalse(serializer.is_valid())

    def test_datum_is_verplicht(self) -> None:
        serializer = DoughPoolDayKilosSerializer(data={"kilos": "40.000"})
        self.assertFalse(serializer.is_valid())


class DoughPoolSerializerTenantTests(TwoTenantTestCase):
    """De buitendeur kijkt niet over de bakkerij-grens."""

    def test_recept_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = Recipe.objects.create(name="Wit deeg", tenant=self.other_tenant)
        serializer = DoughPoolSerializer(
            data={"name": "Wit", "bake_schedule": _schema(), "recipe_id": vreemd.pk},
            context={"tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("recipe_id", serializer.errors)

    def test_eigen_recept_komt_erdoor(self) -> None:
        eigen = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        serializer = DoughPoolSerializer(
            data={"name": "Wit", "bake_schedule": _schema(), "recipe_id": eigen.pk},
            context={"tenant": self.tenant},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_twee_varianten_van_hetzelfde_product_worden_geweigerd(self) -> None:
        """Ze landen op dezelfde capacity-root; welk gewicht zou dan winnen?"""
        ouder = Product.objects.create(name="Desembrood", tenant=self.tenant)
        een = Product.objects.create(name="Groot", tenant=self.tenant, parent=ouder)
        twee = Product.objects.create(name="Klein", tenant=self.tenant, parent=ouder)
        serializer = DoughPoolMembersSerializer(
            data={"members": [{"product_id": een.pk}, {"product_id": twee.pk}]},
            context={"tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
