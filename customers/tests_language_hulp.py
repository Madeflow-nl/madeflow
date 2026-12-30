"""Gedeelde opzet voor de taaltests van de klantschermen (onderdeel 06)."""

from __future__ import annotations

from typing import Any

from customers.models import Customer
from orders.tests_language_hulp import BestellingTaalTestCase

__all__ = ["KlantTaalTestCase"]


class KlantTaalTestCase(BestellingTaalTestCase):
    """Tenant met vier talen en een verzonnen klant; pagina's per taal als eigenaar."""

    def maak_klant(self, **extra: Any) -> Customer:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "name": "Anna Proef",
            "email": "anna.proef@example.com",
            "phone": "0612345678",
        }
        velden.update(extra)
        return Customer.objects.create(**velden)
