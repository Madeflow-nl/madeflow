"""Tests voor gekozen_tegels: welke categorieën het categorieblok als tegel toont.

Wat hier vastligt: zonder items de eerste vier op volgorde; met items precies wat de bakker
noemde, in haar volgorde en met haar uitleg; een onbekende of dubbele categorie valt weg.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from pages.services import gekozen_tegels


def _tegel(naam: str, slug: str) -> dict[str, str]:
    return {"name": naam, "slug": slug, "foto": ""}


class _Item:
    def __init__(self, title: str, body: str = "") -> None:
        self.title = title
        self.body = body


class GekozenTegelsTest(SimpleTestCase):
    TEGELS = [
        _tegel(n, s)
        for n, s in [
            ("Meel", "meel"),
            ("Noten", "noten"),
            ("Koffie", "koffie"),
            ("Kommen", "kommen"),
            ("Pakketten", "pakketten"),
        ]
    ]

    def test_zonder_items_de_eerste_vier_zonder_uitleg(self) -> None:
        tegels = gekozen_tegels(self.TEGELS, [])

        self.assertEqual([t["slug"] for t in tegels], ["meel", "noten", "koffie", "kommen"])
        self.assertEqual({t["uitleg"] for t in tegels}, {""})

    def test_items_kiezen_volgorde_en_uitleg(self) -> None:
        tegels = gekozen_tegels(
            self.TEGELS, [_Item("koffie", "<p>Van BOOT.</p>"), _Item("MEEL", "Tarwe en rogge.")]
        )

        self.assertEqual([t["slug"] for t in tegels], ["koffie", "meel"])
        self.assertEqual(tegels[0]["uitleg"], "Van BOOT.")

    def test_onbekend_of_dubbel_valt_weg(self) -> None:
        tegels = gekozen_tegels(self.TEGELS, [_Item("Gereedschap"), _Item("Noten"), _Item("noten")])

        self.assertEqual([t["slug"] for t in tegels], ["noten"])

    def test_uitleg_zonder_dubbele_escape(self) -> None:
        tegels = gekozen_tegels(self.TEGELS, [_Item("Meel", "<p>Zo&#x27;n zak &amp; meer</p>")])

        self.assertEqual(tegels[0]["uitleg"], "Zo'n zak & meer")
