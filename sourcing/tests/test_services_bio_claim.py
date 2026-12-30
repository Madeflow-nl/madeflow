"""Tests voor BioCertificaat en de bio-claimcontrole (docs/features/winkelpaginas.md, "Keuring")."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat, traces_url_fout
from sourcing.services.bio_claim import (
    bio_claim_toegestaan,
    bio_houders,
    bio_producten,
    geldig_certificaat,
    mag_bio_heten,
)

DAG = date(2026, 11, 2)
TRACES = "https://webgate.ec.europa.eu/tracesnt/directory/publication/organic-operator/x.pdf"


class BioClaimTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.cert_landgoud = self._cert(
            self.landgoud, "NL-BIO-LG", date(2026, 7, 8), date(2029, 1, 1)
        )
        self.cert_eigen = self._cert(None, "NL-BIO-KRSB", date(2026, 1, 1), date(2027, 12, 31))

    def _cert(
        self,
        supplier: Supplier | None,
        nummer: str,
        van: date,
        tot: date,
        tenant: Tenant | None = None,
    ) -> BioCertificaat:
        return BioCertificaat.objects.create(
            tenant=tenant or self.tenant,
            supplier=supplier,
            nummer=nummer,
            geldig_van=van,
            geldig_tot=tot,
        )

    def _product(
        self, biologisch: bool = True, supplier: Supplier | None = None
    ) -> SimpleNamespace:
        return SimpleNamespace(
            pk=1,
            tenant_id=self.tenant.pk,
            biologisch=biologisch,
            supplier_id=supplier.pk if supplier else None,
        )

    def test_claim_mag_met_beide_certificaten_geldig(self) -> None:
        self.assertTrue(bio_claim_toegestaan(self._product(supplier=self.landgoud), op=DAG))

    def test_geen_claim_als_product_niet_biologisch_is(self) -> None:
        product = self._product(biologisch=False, supplier=self.landgoud)
        self.assertFalse(bio_claim_toegestaan(product, op=DAG))

    def test_geen_claim_zonder_leverancier(self) -> None:
        self.assertFalse(bio_claim_toegestaan(self._product(), op=DAG))

    def test_echt_product_zonder_leverancier_geeft_geen_claim(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Lennox", biologisch=True)
        self.assertFalse(bio_claim_toegestaan(product, op=DAG))

    def test_geen_claim_als_leverancierscertificaat_verlopen_is(self) -> None:
        product = self._product(supplier=self.landgoud)
        self.assertFalse(bio_claim_toegestaan(product, op=date(2029, 1, 2)))

    def test_geen_claim_als_eigen_certificaat_verlopen_is(self) -> None:
        product = self._product(supplier=self.landgoud)
        self.assertFalse(bio_claim_toegestaan(product, op=date(2028, 1, 1)))

    def test_grensdagen_tellen_mee(self) -> None:
        product = self._product(supplier=self.landgoud)
        self.assertTrue(bio_claim_toegestaan(product, op=date(2026, 7, 8)))
        self.assertFalse(bio_claim_toegestaan(product, op=date(2026, 7, 7)))

    def test_standaard_is_vandaag(self) -> None:
        verwacht = self.cert_landgoud.is_geldig_op(
            timezone.localdate()
        ) and self.cert_eigen.is_geldig_op(timezone.localdate())
        self.assertEqual(bio_claim_toegestaan(self._product(supplier=self.landgoud)), verwacht)

    def test_certificaat_van_andere_tenant_telt_niet(self) -> None:
        self.cert_eigen.delete()
        self._cert(
            None, "NL-BIO-ANDER", date(2026, 1, 1), date(2030, 1, 1), tenant=self.other_tenant
        )
        self.assertFalse(bio_claim_toegestaan(self._product(supplier=self.landgoud), op=DAG))

    def test_leverancier_van_andere_tenant_telt_niet(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        self._cert(
            vreemd, "NL-BIO-VREEMD", date(2026, 1, 1), date(2030, 1, 1), tenant=self.other_tenant
        )
        self.assertFalse(bio_claim_toegestaan(self._product(supplier=vreemd), op=DAG))

    def test_fout_geeft_geen_claim(self) -> None:
        with (
            patch(
                "sourcing.services.bio_claim.geldig_certificaat", side_effect=RuntimeError("stuk")
            ),
            self.assertLogs("sourcing.services.bio_claim", level="ERROR"),
        ):
            self.assertFalse(bio_claim_toegestaan(self._product(supplier=self.landgoud), op=DAG))

    def test_geldig_certificaat_kiest_de_langste_looptijd(self) -> None:
        self._cert(self.landgoud, "NL-BIO-LG-OUD", date(2025, 1, 1), date(2026, 12, 31))
        gevonden = geldig_certificaat(self.tenant.pk, self.landgoud.pk, DAG)
        self.assertEqual(gevonden, self.cert_landgoud)
        self.assertEqual(geldig_certificaat(self.tenant.pk, None, DAG), self.cert_eigen)

    def test_houders_met_eigen_certificaat(self) -> None:
        self.assertEqual(bio_houders(self.tenant.pk, op=DAG), {None, self.landgoud.pk})

    def test_houders_leeg_zonder_eigen_certificaat(self) -> None:
        self.cert_eigen.delete()
        self.assertEqual(bio_houders(self.tenant.pk, op=DAG), set())
        self.assertEqual(bio_houders(self.tenant.pk, op=date(2028, 1, 1)), set())

    def test_houders_negeren_andere_tenant(self) -> None:
        self.cert_eigen.delete()
        self._cert(
            None, "NL-BIO-ANDER", date(2026, 1, 1), date(2030, 1, 1), tenant=self.other_tenant
        )
        self.assertEqual(bio_houders(self.tenant.pk, op=DAG), set())

    def test_mag_bio_heten_volgt_de_productpagina(self) -> None:
        houders = bio_houders(self.tenant.pk, op=DAG)
        zonder_cert = Supplier.objects.create(tenant=self.tenant, name="Zonder")
        self.assertTrue(mag_bio_heten(self._product(supplier=self.landgoud), houders))
        # eigen product (geen leverancier) onder het eigen certificaat, zoals bio_eigen
        self.assertTrue(mag_bio_heten(self._product(), houders))
        self.assertFalse(mag_bio_heten(self._product(supplier=zonder_cert), houders))
        self.assertFalse(mag_bio_heten(self._product(biologisch=False), houders))
        self.assertFalse(mag_bio_heten(self._product(), {self.landgoud.pk}))

    def test_bio_producten_alleen_eigen_tenant(self) -> None:
        eigen = self._product(supplier=self.landgoud)
        vreemd = SimpleNamespace(
            pk=2, tenant_id=self.other_tenant.pk, biologisch=True, supplier_id=None
        )
        self.assertEqual(bio_producten(self.tenant.pk, [eigen, vreemd], op=DAG), [eigen])

    def test_bio_producten_leeg_zonder_eigen_certificaat(self) -> None:
        self.cert_eigen.delete()
        self.assertEqual(
            bio_producten(self.tenant.pk, [self._product(supplier=self.landgoud)], op=DAG), []
        )

    def test_bio_producten_fout_geeft_lege_lijst(self) -> None:
        with (
            patch("sourcing.services.bio_claim.bio_houders", side_effect=RuntimeError("stuk")),
            self.assertLogs("sourcing.services.bio_claim", level="ERROR"),
        ):
            self.assertEqual(bio_producten(self.tenant.pk, [self._product()], op=DAG), [])


class BioCertificaatModelTests(TwoTenantTestCase):
    def _nieuw(self, **velden: object) -> BioCertificaat:
        basis: dict[str, object] = {
            "tenant": self.tenant,
            "nummer": "NL-BIO-1",
            "geldig_van": date(2026, 1, 1),
            "geldig_tot": date(2027, 1, 1),
        }
        basis.update(velden)
        return BioCertificaat(**basis)

    def test_einddatum_voor_begindatum_wordt_geweigerd(self) -> None:
        cert = self._nieuw(geldig_tot=date(2025, 1, 1))
        with self.assertRaises(ValidationError):
            cert.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            cert.save()

    def test_traces_link_alleen_naar_het_eu_register(self) -> None:
        self.assertIsNone(traces_url_fout(TRACES))
        self.assertIsNone(traces_url_fout(""))
        self.assertIsNotNone(traces_url_fout("https://evil.example/organic-operator/x.pdf"))
        self.assertIsNotNone(traces_url_fout("http://webgate.ec.europa.eu/x.pdf"))
        self.assertIsNotNone(traces_url_fout("https://webgate.ec.europa.eu.evil.example/x.pdf"))
        with self.assertRaises(ValidationError):
            self._nieuw(traces_url="https://evil.example/x.pdf").full_clean()

    def test_leverancier_van_andere_tenant_wordt_geweigerd(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        with self.assertRaises(ValidationError):
            self._nieuw(supplier=vreemd).full_clean()

    def test_nummer_uniek_per_tenant(self) -> None:
        self._nieuw().save()
        self._nieuw(tenant=self.other_tenant).save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._nieuw().save()

    def test_geldig_op(self) -> None:
        cert = self._nieuw()
        self.assertTrue(cert.is_geldig_op(date(2026, 6, 1)))
        self.assertFalse(cert.is_geldig_op(date(2027, 1, 2)))
