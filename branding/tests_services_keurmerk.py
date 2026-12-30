"""Keurmerk per bakkerij: letterlijke regel, https-vangnet en de omzetting van skal_nummer."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from branding.models import BrandKit
from branding.services.keurmerk_omzetten import maak_keurmerk_leeg, zet_skal_om
from core.test_base import TwoTenantTestCase
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat

DAG = date(2026, 11, 16)
TRACES = "https://webgate.ec.europa.eu/tracesnt/directory/publication/organic-operator/XX.pdf"


class KeurmerkRegelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kit = BrandKit.load(self.tenant)

    def zet(self, **velden: str) -> None:
        for naam, waarde in velden.items():
            setattr(self.kit, f"keurmerk_{naam}", waarde)

    def test_regel_is_letterlijk_wat_de_bakker_invult(self) -> None:
        self.zet(orgaan="Testcontrole", nummer="TC-123", code="XX-BIO-99")
        self.assertEqual(self.kit.keurmerk_regel, "Testcontrole TC-123 · XX-BIO-99")

    def test_zonder_code_geen_keurmerk_en_model_weigert(self) -> None:
        # EU 2018/848 art. 32: bij een biovermelding hoort de code van de controle-instantie.
        self.zet(orgaan="Testcontrole", nummer="TC-123", code=" ")
        self.assertFalse(self.kit.keurmerk_aan)
        self.assertEqual((self.kit.keurmerk_regel, self.kit.keurmerk_houder), ("", ""))
        with self.assertRaises(ValidationError) as ctx:
            self.kit.full_clean()
        self.assertIn("keurmerk_code", ctx.exception.message_dict)

    def test_houder_en_code_los_voor_de_oude_volgorde(self) -> None:
        self.zet(orgaan="", nummer="TC-123", code="XX-BIO-99")
        self.assertTrue(self.kit.keurmerk_aan)
        self.assertEqual(self.kit.keurmerk_houder, "TC-123")
        self.assertEqual(self.kit.keurmerk_regel, "TC-123 · XX-BIO-99")

    def test_zonder_nummer_geen_keurmerk(self) -> None:
        self.zet(orgaan="Testcontrole", code="XX-BIO-99", nummer="  ")
        self.assertEqual(self.kit.keurmerk_regel, "")

    def test_link_alleen_https(self) -> None:
        for fout in ("http://voorbeeld.test/c", "javascript:alert(1)", "//voorbeeld.test/c"):
            with self.subTest(link=fout):
                self.zet(link=fout)
                with self.assertRaises(ValidationError) as ctx:
                    self.kit.full_clean()
                self.assertIn("keurmerk_link", ctx.exception.message_dict)
        self.zet(link="https://voorbeeld.test/certificaat")
        self.kit.full_clean()


class SkalOmzettenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kit = BrandKit.load(self.tenant)
        BrandKit.objects.filter(pk=self.kit.pk).update(skal_nummer="123456")

    def cert(self, tenant_id: int, supplier: Supplier | None = None, **extra: object) -> None:
        waarden: dict[str, object] = {
            "nummer": f"XX-BIO-99.{tenant_id}.{supplier.pk if supplier else 0}.{len(extra)}",
            "geldig_van": date(2026, 1, 1),
            "geldig_tot": date(2027, 12, 31),
            "traces_url": TRACES,
        }
        waarden.update(extra)
        BioCertificaat.objects.create(tenant_id=tenant_id, supplier=supplier, **waarden)

    def omzetten(self) -> BrandKit:
        zet_skal_om(BrandKit, BioCertificaat, DAG)
        return BrandKit.objects.get(pk=self.kit.pk)

    def test_skal_wordt_keurmerk_met_traces_link_van_eigen_certificaat(self) -> None:
        self.cert(self.tenant.pk)
        kit = self.omzetten()
        self.assertEqual(
            (kit.keurmerk_orgaan, kit.keurmerk_nummer, kit.keurmerk_code, kit.keurmerk_link),
            ("Skal", "123456", "NL-BIO-01", TRACES),
        )
        self.assertEqual(kit.keurmerk_regel, "Skal 123456 · NL-BIO-01")
        self.assertEqual(kit.skal_nummer, "123456")

    def test_zonder_eigen_geldig_certificaat_lege_link(self) -> None:
        leverancier = Supplier.objects.create(tenant=self.tenant, name="Molen")
        self.cert(self.tenant.pk, supplier=leverancier)
        self.cert(self.tenant.pk, geldig_tot=date(2026, 6, 30))
        self.cert(self.other_tenant.pk)
        kit = self.omzetten()
        self.assertEqual((kit.keurmerk_nummer, kit.keurmerk_link), ("123456", ""))

    def test_zonder_skal_nummer_of_al_ingevuld_blijft_alles_staan(self) -> None:
        andere = BrandKit.load(self.other_tenant)
        BrandKit.objects.filter(pk=self.kit.pk).update(keurmerk_nummer="EIGEN-1")
        self.assertEqual(zet_skal_om(BrandKit, BioCertificaat, DAG), 0)
        kit = BrandKit.objects.get(pk=self.kit.pk)
        self.assertEqual((kit.keurmerk_nummer, kit.keurmerk_orgaan), ("EIGEN-1", ""))
        self.assertEqual(BrandKit.objects.get(pk=andere.pk).keurmerk_nummer, "")

    def test_terugweg_maakt_keurmerk_leeg_en_laat_skal_staan(self) -> None:
        self.omzetten()
        maak_keurmerk_leeg(BrandKit)
        kit = BrandKit.objects.get(pk=self.kit.pk)
        self.assertEqual((kit.keurmerk_regel, kit.skal_nummer), ("", "123456"))
