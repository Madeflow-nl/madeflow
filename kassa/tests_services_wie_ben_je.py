"""wie_tegels: de tegels voor "Wie ben je?" (PLAN_KEUZELIJSTEN COMMIT_24)."""

from __future__ import annotations

from django.contrib.auth.models import User

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.services.pin_auth import set_pin, wie_tegels


class WieTegelsTests(TwoTenantTestCase):
    def _met_pin(self, username: str, voornaam: str, achternaam: str, pin: str) -> TenantStaff:
        user = User.objects.create_user(
            username=username, first_name=voornaam, last_name=achternaam
        )
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(staff, pin)
        return staff

    def test_een_medewerker_geeft_geen_tegels(self) -> None:
        self._met_pin("a1", "Anna", "Bos", "111111")

        self.assertEqual(wie_tegels(self.tenant), [])

    def test_dubbele_voornaam_krijgt_de_achternaamletter(self) -> None:
        self._met_pin("a1", "Anna", "Bos", "111111")
        self._met_pin("a2", "Anna", "Visser", "222222")

        namen = sorted(str(t["naam"]) for t in wie_tegels(self.tenant))
        self.assertEqual(namen, ["Anna B.", "Anna V."])

    def test_oud_medewerker_valt_weg(self) -> None:
        self._met_pin("a1", "Anna", "Bos", "111111")
        weg = self._met_pin("a2", "Bram", "Eik", "222222")
        self._met_pin("a3", "Daan", "Vis", "333333")
        weg.is_active = False
        weg.save(update_fields=["is_active"])

        self.assertNotIn("Bram", [t["naam"] for t in wie_tegels(self.tenant)])

    def test_tegel_toont_de_rol_zonder_extra_query(self) -> None:
        self._met_pin("a1", "Anna", "Bos", "111111")
        eigenaar = self._met_pin("a2", "Bram", "Eik", "222222")
        eigenaar.role = TenantStaff.ROLE_OWNER
        eigenaar.save(update_fields=["role"])

        with self.assertNumQueries(1):
            rollen = {t["naam"]: t["rol"] for t in wie_tegels(self.tenant)}
        self.assertEqual(rollen, {"Anna": "Kassa", "Bram": "Eigenaar"})
