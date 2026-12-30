"""Endpoint keuzes van een tafelregel (PLAN_KEUZELIJSTEN COMMIT_28)."""

from __future__ import annotations

import json
from uuid import uuid4

from kassa.tests_korting_verkooppaden import _kassier
from kassa.tests_services_tafel_keuzes import TafelKeuzesTests


class TafelKeuzesEndpointTests(TafelKeuzesTests):
    def test_endpoint(self) -> None:
        ijs = self.product
        kassa = _kassier(self, "kassatafel")  # zet self.product op een eigen testproduct
        self.product = ijs
        order = self._open()
        body = {
            "table_id": self.tafel.pk,
            "line_id": order.lines.get().pk,
            "keuzes": [{"keuze_id": self.pistache.pk, "aantal": 2}],
            "idempotency_key": str(uuid4()),
        }
        resp = kassa.post(
            "/api/tables/line-keuzes/",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,  # type: ignore[attr-defined]
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._namen(order), [[("Pistache", 2)]])
        body["idempotency_key"] = str(uuid4())
        self.assertEqual(
            kassa.post(
                "/api/tables/line-keuzes/",
                data=json.dumps(body),
                content_type="application/json",
                HTTP_HOST=self.kassa_host,  # type: ignore[attr-defined]
            ).status_code,
            409,
        )
