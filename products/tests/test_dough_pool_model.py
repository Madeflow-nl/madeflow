"""Tests voor de deegpot-modellen: isolatie, uniciteit en de vorm van het weekschema."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import (
    DoughPool,
    DoughPoolMember,
    DoughPoolOverride,
    Product,
    validate_bake_schedule,
)

DAG = date(2026, 9, 3)

# Woensdag bakt 80 kg voor donderdag en vrijdag; de rest van de week niet.
SCHEMA_WOENSDAG = {
    "1": {"bakes": False, "kilos": "0", "serves": []},
    "2": {"bakes": False, "kilos": "0", "serves": []},
    "3": {"bakes": True, "kilos": "80.000", "serves": [4, 5]},
    "4": {"bakes": False, "kilos": "0", "serves": []},
    "5": {"bakes": False, "kilos": "0", "serves": []},
    "6": {"bakes": False, "kilos": "0", "serves": []},
    "7": {"bakes": False, "kilos": "0", "serves": []},
}


def _schema_met(dag: str, **velden: object) -> dict[str, object]:
    """Kopie van het woensdag-schema met een dag vervangen."""
    schema: dict[str, object] = {key: dict(waarde) for key, waarde in SCHEMA_WOENSDAG.items()}
    schema[dag] = velden
    return schema


class BakeScheduleValidatorTests(MadeFlowTestCase):
    """De validator weigert elke vorm die de venster-service niet kan lezen."""

    def test_leeg_schema_mag(self) -> None:
        validate_bake_schedule({})

    def test_volledig_weekschema_mag(self) -> None:
        validate_bake_schedule(SCHEMA_WOENSDAG)

    def test_geen_dict_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(["3"])  # type: ignore[arg-type]

    def test_onvolledige_keys_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule({"3": {"bakes": True, "kilos": "80.000", "serves": [4]}})

    def test_key_buiten_1_tot_7_weigert(self) -> None:
        schema = {key: dict(waarde) for key, waarde in SCHEMA_WOENSDAG.items()}
        del schema["7"]
        schema["8"] = {"bakes": False, "kilos": "0", "serves": []}
        with self.assertRaises(ValidationError):
            validate_bake_schedule(schema)

    def test_ontbrekend_veld_in_dag_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="80.000"))

    def test_negatieve_kilos_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="-1.000", serves=[4]))

    def test_kilos_als_getal_weigert(self) -> None:
        """Alleen een string: een float zou 80.1 als 80.09999... opslaan."""
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos=80.0, serves=[4]))

    def test_kilos_geen_getal_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="tachtig", serves=[4]))

    def test_bakdag_zonder_kilos_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="0", serves=[4]))

    def test_bakdag_zonder_afhaaldagen_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="80.000", serves=[]))

    def test_niet_bakdag_met_kilos_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=False, kilos="80.000", serves=[]))

    def test_niet_bakdag_met_afhaaldagen_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=False, kilos="0", serves=[4]))

    def test_afhaaldag_buiten_1_tot_7_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="80.000", serves=[8]))

    def test_dubbele_afhaaldag_binnen_een_bakdag_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            validate_bake_schedule(_schema_met("3", bakes=True, kilos="80.000", serves=[4, 4]))

    def test_twee_bakdagen_op_dezelfde_afhaaldag_mag(self) -> None:
        """Vrijdag voor het weekend en zaterdag nog bijmaken voor zondag.

        Die kilo's tellen op voor de gedeelde dag; welke bak wat draagt volgt uit
        de bakdatum (``products/services/dough_window.py``).
        """
        schema = _schema_met("1", bakes=True, kilos="40.000", serves=[4])
        validate_bake_schedule(schema)

    def test_veld_validators_lopen_bij_full_clean(self) -> None:
        pool = DoughPool(
            name="Wit basisdeeg",
            tenant=self.tenant,
            bake_schedule=_schema_met("3", bakes=True, kilos="-5.000", serves=[4]),
        )
        with self.assertRaises(ValidationError):
            pool.full_clean()


class DoughPoolMemberConstraintTests(MadeFlowTestCase):
    """Een product hoort bij hoogstens een pot, en weegt nooit nul gram."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=SCHEMA_WOENSDAG
        )
        self.andere_pool = DoughPool.objects.create(name="Donker basisdeeg", tenant=self.tenant)
        self.product = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def test_product_in_twee_potten_weigert(self) -> None:
        DoughPoolMember.objects.create(pool=self.pool, product=self.product, tenant=self.tenant)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPoolMember.objects.create(
                pool=self.andere_pool, product=self.product, tenant=self.tenant
            )

    def test_inactieve_pot_houdt_lidmaatschap(self) -> None:
        """Uitzetten mag geen herinrichting kosten (bewuste keuze in de constraint)."""
        lid = DoughPoolMember.objects.create(
            pool=self.pool, product=self.product, tenant=self.tenant
        )
        self.pool.is_active = False
        self.pool.save(update_fields=["is_active"])
        lid.refresh_from_db()
        self.assertEqual(lid.pool_id, self.pool.pk)

    def test_handmatig_gewicht_nul_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPoolMember.objects.create(
                pool=self.pool,
                product=self.product,
                tenant=self.tenant,
                manual_dough_grams=Decimal("0.00"),
            )

    def test_handmatig_gewicht_negatief_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPoolMember.objects.create(
                pool=self.pool,
                product=self.product,
                tenant=self.tenant,
                manual_dough_grams=Decimal("-10.00"),
            )

    def test_handmatig_gewicht_leeg_mag(self) -> None:
        lid = DoughPoolMember.objects.create(
            pool=self.pool, product=self.product, tenant=self.tenant
        )
        lid.refresh_from_db()
        self.assertIsNone(lid.manual_dough_grams)


class DoughPoolOverrideConstraintTests(MadeFlowTestCase):
    """De dag-uitzondering mag nul zijn (feestdag), nooit negatief."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(name="Wit basisdeeg", tenant=self.tenant)

    def test_nul_kilo_mag(self) -> None:
        override = DoughPoolOverride.objects.create(
            pool=self.pool, date=DAG, kilos=Decimal("0.000"), tenant=self.tenant
        )
        override.refresh_from_db()
        self.assertEqual(override.kilos, Decimal("0.000"))

    def test_negatieve_kilo_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPoolOverride.objects.create(
                pool=self.pool, date=DAG, kilos=Decimal("-1.000"), tenant=self.tenant
            )

    def test_twee_uitzonderingen_op_dezelfde_dag_weigert(self) -> None:
        DoughPoolOverride.objects.create(
            pool=self.pool, date=DAG, kilos=Decimal("60.000"), tenant=self.tenant
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPoolOverride.objects.create(
                pool=self.pool, date=DAG, kilos=Decimal("40.000"), tenant=self.tenant
            )


class DoughPoolTenantIsolationTests(TwoTenantTestCase):
    """Geen pot, lid of uitzondering lekt over de tenant-grens."""

    def setUp(self) -> None:
        super().setUp()
        self.pool = DoughPool.objects.create(name="Wit basisdeeg", tenant=self.tenant)
        self.andere_pool = DoughPool.objects.create(name="Wit basisdeeg", tenant=self.other_tenant)

    def test_pot_van_andere_tenant_niet_zichtbaar(self) -> None:
        zichtbaar = DoughPool.objects.for_tenant(self.tenant)
        self.assertEqual(list(zichtbaar), [self.pool])

    def test_zelfde_naam_bij_twee_tenants_mag(self) -> None:
        """Uniciteit geldt per tenant, niet globaal."""
        self.assertEqual(DoughPool.objects.filter(name="Wit basisdeeg").count(), 2)

    def test_zelfde_naam_binnen_een_tenant_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoughPool.objects.create(name="Wit basisdeeg", tenant=self.tenant)

    def test_lid_van_andere_tenant_niet_zichtbaar(self) -> None:
        product = Product.objects.create(name="Desembrood", tenant=self.tenant)
        ander_product = Product.objects.create(name="Desembrood", tenant=self.other_tenant)
        lid = DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.andere_pool, product=ander_product, tenant=self.other_tenant
        )
        zichtbaar = DoughPoolMember.objects.for_tenant(self.tenant)
        self.assertEqual(list(zichtbaar), [lid])

    def test_zelfde_product_naam_in_beide_tenants_mag(self) -> None:
        """De uniciteit op (tenant, product) blokkeert geen andere bakkerij."""
        product = Product.objects.create(name="Desembrood", tenant=self.tenant)
        ander_product = Product.objects.create(name="Desembrood", tenant=self.other_tenant)
        DoughPoolMember.objects.create(pool=self.pool, product=product, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.andere_pool, product=ander_product, tenant=self.other_tenant
        )
        self.assertEqual(DoughPoolMember.objects.count(), 2)

    def test_uitzondering_van_andere_tenant_niet_zichtbaar(self) -> None:
        override = DoughPoolOverride.objects.create(
            pool=self.pool, date=DAG, kilos=Decimal("60.000"), tenant=self.tenant
        )
        DoughPoolOverride.objects.create(
            pool=self.andere_pool, date=DAG, kilos=Decimal("20.000"), tenant=self.other_tenant
        )
        zichtbaar = DoughPoolOverride.objects.for_tenant(self.tenant)
        self.assertEqual(list(zichtbaar), [override])

    def test_half_overlappende_bakdagen_worden_geweigerd(self) -> None:
        """Vrijdag voor za+zo en zaterdag voor zo+ma: dan is niet te bepalen
        welke bak een order draagt, en zou de teller van een gok afhangen."""
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["5"] = {"bakes": True, "kilos": "100.000", "serves": [6, 7]}
        schema["6"] = {"bakes": True, "kilos": "40.000", "serves": [7, 1]}
        with self.assertRaises(ValidationError):
            validate_bake_schedule(schema)

    def test_een_bijbak_binnen_de_hoofdbak_mag(self) -> None:
        """De dagen van de bijbak zitten in die van de bak waarop hij aanvult."""
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["5"] = {"bakes": True, "kilos": "100.000", "serves": [6, 7]}
        schema["6"] = {"bakes": True, "kilos": "40.000", "serves": [7]}
        validate_bake_schedule(schema)

    def test_bakken_zonder_gedeelde_dag_mogen_los_van_elkaar(self) -> None:
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["3"] = {"bakes": True, "kilos": "80.000", "serves": [4, 5]}
        schema["6"] = {"bakes": True, "kilos": "40.000", "serves": [7]}
        validate_bake_schedule(schema)

    def test_bak_die_terugbakt_over_de_weekgrens_wordt_geweigerd(self) -> None:
        """Zaterdag bakt voor za/zo/ma en maandag bakt weer voor de zaterdag erna.

        Die twee blijven elkaar een week vooruit duwen, dus er is geen bak meer
        bij een afhaaldag te vinden. Aan de voordeur weigeren, want in de
        rekening zou hij eeuwig doorlopen.
        """
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["6"] = {"bakes": True, "kilos": "100.000", "serves": [6, 7, 1]}
        schema["1"] = {"bakes": True, "kilos": "40.000", "serves": [1, 6]}
        with self.assertRaises(ValidationError):
            validate_bake_schedule(schema)

    def test_twee_bakken_die_elkaar_bedienen_worden_geweigerd(self) -> None:
        """Maandag bakt voor dinsdag en dinsdag voor de maandag erna."""
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["1"] = {"bakes": True, "kilos": "100.000", "serves": [2]}
        schema["2"] = {"bakes": True, "kilos": "40.000", "serves": [1]}
        with self.assertRaises(ValidationError):
            validate_bake_schedule(schema)

    def test_groep_die_precies_binnen_een_week_past_mag(self) -> None:
        """Maandag voor de hele week: zeven dagen, dus nog net een groep."""
        schema = {str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)}
        schema["1"] = {"bakes": True, "kilos": "100.000", "serves": [1, 2, 3, 4, 5, 6, 7]}
        validate_bake_schedule(schema)
