"""De bereide laag in de beschikbaarheids-engine: tonen, reserveren en bewerken."""

from __future__ import annotations

from datetime import date

from products.models import DailyCapacityOverride
from products.services.availability import (
    check_and_reserve,
    get_availability,
    get_bulk_availability,
    get_effective_available,
)
from products.services.prepared_layer import LAYER_KIND, bereide_ruimte, prepared_layer
from products.tests.test_services_prepared_layer import DONDERDAG, VRIJDAG, _Base


class BereideLaagEngineTests(_Base):
    def _vrij(self, dag: date) -> int | None:
        return get_availability(self.brood, dag, self.tenant)

    def test_voorbeeld_uit_het_plan(self) -> None:
        self._voorbeeld()
        self.assertEqual(self._vrij(VRIJDAG), 8)
        self._bestel(VRIJDAG, 6)
        self.assertEqual(self._vrij(VRIJDAG), 2)
        self.assertEqual(self._vrij(DONDERDAG), 4)
        self._bestel(VRIJDAG, 2)
        self.assertEqual(self._vrij(VRIJDAG), 0)
        self.assertEqual(self._vrij(DONDERDAG), 2)
        ruimte = bereide_ruimte([self.brood.pk], VRIJDAG, self.tenant)[self.brood.pk]
        self.assertEqual(ruimte[DONDERDAG].totaal, 28)
        self.assertEqual(ruimte[VRIJDAG].totaal, 22)

    def test_koek_buiten_de_deegpot_raakt_na_vastleggen_niet_uitverkocht(self) -> None:
        # De productowner, 25 nov 2026: speculaas en kokosmakronen stonden na het
        # vastleggen op uitverkocht, terwijl ze uit de vriezer komen.
        self._voorbeeld()
        speculaas = self._product("Gevulde speculaas")
        self._bestel(VRIJDAG, 8, product=speculaas)
        self.assertEqual(self._vrij(VRIJDAG), 8)  # eerste lezer legt vast
        self.assertIsNone(prepared_layer(speculaas, VRIJDAG, self.tenant))
        self.assertIsNone(get_availability(speculaas, VRIJDAG, self.tenant))

    def test_annuleren_geeft_de_ruimte_terug(self) -> None:
        self._voorbeeld()
        self.assertEqual(self._vrij(VRIJDAG), 8)  # eerste lezer legt vast
        laat = self._bestel(VRIJDAG, 8)
        self.assertEqual(self._vrij(VRIJDAG), 0)
        laat.status = "cancelled"
        laat.save(update_fields=["status"])
        self.assertEqual(self._vrij(VRIJDAG), 8)

    def test_zonder_bodem_alleen_de_eigen_extra(self) -> None:
        self._voorbeeld(bodem=None)
        self.assertEqual(self._vrij(VRIJDAG), 6)

    def test_wacht_op_betaling_claimt_en_kassaverkoop_niet(self) -> None:
        self._voorbeeld(bodem=None)
        self._bestel(VRIJDAG, 2, status="pending")
        self._bestel(VRIJDAG, 3, status="completed", fulfilment_type="counter")
        self.assertEqual(self._vrij(VRIJDAG), 4)

    def test_product_zonder_stand_valt_buiten_de_laag(self) -> None:
        self._voorbeeld()
        ander = self._product("Nietgepland")
        self.assertEqual(self._vrij(VRIJDAG), 8)
        self.assertIsNone(prepared_layer(ander, VRIJDAG, self.tenant))
        self.assertIsNone(get_availability(ander, VRIJDAG, self.tenant))

    def test_andere_tenant_telt_niet_mee_en_heeft_geen_laag(self) -> None:
        self._voorbeeld()
        vreemd = self._product("Vreemd", self.other_tenant)
        self._bestel(VRIJDAG, 9, product=vreemd)
        self.assertEqual(self._vrij(VRIJDAG), 8)
        self.assertIsNone(prepared_layer(vreemd, VRIJDAG, self.other_tenant))

    def test_dag_instelling_zet_de_dag_niet_meer_dicht(self) -> None:
        self._voorbeeld()
        DailyCapacityOverride.objects.create(
            tenant=self.tenant, product=self.brood, date=VRIJDAG, capacity=14
        )
        self.assertEqual(self._vrij(VRIJDAG), 8)

    def test_bulk_geeft_hetzelfde_getal_als_enkel(self) -> None:
        self._voorbeeld()
        ander = self._product("Nietgepland")
        bulk = get_bulk_availability([self.brood.pk, ander.pk], VRIJDAG, self.tenant)
        info = bulk[self.brood.pk]
        assert info is not None
        self.assertEqual(info.available, 8)
        self.assertEqual(info.binding_kind, LAYER_KIND)
        self.assertIsNone(bulk[ander.pk])

    def test_reserveren_weigert_boven_de_vrije_ruimte(self) -> None:
        self._voorbeeld()
        self.assertEqual(check_and_reserve(self.brood, VRIJDAG, self.tenant, 8), (True, 8))
        self.assertEqual(check_and_reserve(self.brood, VRIJDAG, self.tenant, 9), (False, 8))

    def test_reserveren_voor_product_zonder_stand_blijft_onbeperkt(self) -> None:
        self._voorbeeld()
        ander = self._product("Nietgepland")
        self.assertEqual(check_and_reserve(ander, VRIJDAG, self.tenant, 99), (True, None))

    def test_bewerken_krijgt_de_eigen_bijdrage_terug(self) -> None:
        self._voorbeeld()
        self.assertEqual(self._vrij(VRIJDAG), 8)  # eerste lezer legt vast
        self._bestel(VRIJDAG, 8)
        self.assertEqual(self._vrij(VRIJDAG), 0)
        self.assertEqual(
            get_effective_available(
                self.brood, VRIJDAG, self.tenant, exclude_qty=8, exclude_date=VRIJDAG
            ),
            8,
        )
