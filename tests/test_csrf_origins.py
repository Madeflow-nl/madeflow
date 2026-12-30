"""Unit-test voor de kassa-CSRF-origin-afleiding (``settings/csrf.py``).

Achtergrond: een medewerker kreeg op de kassa (``kassa.<domein>``) een CSRF-403
bij inloggen terwijl de backoffice op hetzelfde custom domein wel werkte. Oorzaak:
de kassa-host stond in ALLOWED_HOSTS (de pagina laadde) maar niet in
CSRF_TRUSTED_ORIGINS, en de ``*.madeflow.nl``-wildcard dekt een custom domein niet.

Deze test borgt dat de afleiding precies de ontbrekende ``kassa.*``-origins
oplevert - niet meer (geen backoffice/shop-hosts, geen wildcards) en niet minder.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from bakery_backoffice.settings.csrf import derive_kassa_csrf_origins


class DeriveKassaCsrfOriginsTest(SimpleTestCase):
    def test_custom_domain_kassa_host_wordt_trusted_origin(self) -> None:
        allowed = [
            "bestellen.korenschoof.example",
            "backoffice-kern.korenschoof.example",
            "kassa.korenschoof.example",
        ]
        result = derive_kassa_csrf_origins(allowed, existing_origins=[])
        self.assertEqual(result, ["https://kassa.korenschoof.example"])

    def test_alleen_kassa_hosts_tellen_mee(self) -> None:
        # Backoffice/shop-hosts mogen geen extra origin krijgen.
        allowed = ["bestellen.korenschoof.example", "backoffice-kern.korenschoof.example"]
        self.assertEqual(derive_kassa_csrf_origins(allowed, existing_origins=[]), [])

    def test_leading_dot_wildcard_telt_niet_mee(self) -> None:
        # ".madeflow.nl" is een Django subdomein-wildcard, geen concrete kassa-host.
        self.assertEqual(derive_kassa_csrf_origins([".madeflow.nl"], existing_origins=[]), [])

    def test_idempotent_bij_al_aanwezige_origin(self) -> None:
        allowed = ["kassa.korenschoof.example"]
        existing = ["https://kassa.korenschoof.example"]
        self.assertEqual(derive_kassa_csrf_origins(allowed, existing), [])

    def test_dubbele_host_levert_geen_dubbele_origin(self) -> None:
        allowed = ["kassa.korenschoof.example", "kassa.korenschoof.example"]
        self.assertEqual(
            derive_kassa_csrf_origins(allowed, existing_origins=[]),
            ["https://kassa.korenschoof.example"],
        )

    def test_meerdere_tenants(self) -> None:
        allowed = [
            "kassa.korenschoof.example",
            "kassa.molenhoek.example",
            "backoffice.molenhoek.example",
        ]
        self.assertEqual(
            derive_kassa_csrf_origins(allowed, existing_origins=[]),
            ["https://kassa.korenschoof.example", "https://kassa.molenhoek.example"],
        )
