"""upsert_table: één tafel van de getekende zaal opslaan (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_15)."""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from kassa.models import Table
from kassa.services.tafel_opslaan import upsert_table, vind_bestaande


def _rij(naam: str, **extra: object) -> dict[str, object]:
    return {"naam": naam, "pos_x": 100, "pos_y": 100, "shape": "rond", "seats": 2, **extra}


class UpsertTableTests(TwoTenantTestCase):
    def test_nieuwe_tafel_met_ruimte(self) -> None:
        tafel = upsert_table(tenant=self.tenant, rij=_rij("7", ruimte="Terras"), bestaand={})
        self.assertEqual(
            (tafel.tenant_id, tafel.naam, tafel.ruimte), (self.tenant.pk, "7", "Terras")
        )

    def test_bestaande_op_naam_bijgewerkt_zonder_dubbele(self) -> None:
        oud = upsert_table(tenant=self.tenant, rij=_rij("Tafel 1"), bestaand={})
        nieuw = upsert_table(
            tenant=self.tenant, rij=_rij("tafel 1", ruimte="Salon"), bestaand={oud.pk: oud}
        )
        self.assertEqual(nieuw.pk, oud.pk)
        self.assertEqual(Table.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(Table.objects.get(pk=oud.pk).ruimte, "Salon")

    def test_vind_bestaande_op_id_dan_naam(self) -> None:
        a = upsert_table(tenant=self.tenant, rij=_rij("A"), bestaand={})
        b = upsert_table(tenant=self.tenant, rij=_rij("B"), bestaand={})
        bestaand = {a.pk: a, b.pk: b}
        self.assertEqual(vind_bestaande(rij={"id": b.pk}, naam="A", bestaand=bestaand), b)
        self.assertEqual(vind_bestaande(rij={}, naam="a", bestaand=bestaand), a)
        self.assertIsNone(vind_bestaande(rij={}, naam="Z", bestaand=bestaand))
