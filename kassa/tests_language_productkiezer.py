"""Gedeelde productkiezer (orders/_product_picker.html) in vier talen (BO02T060 e.v.)."""

from __future__ import annotations

import re

from django.test import override_settings

from kassa.tests_language_kastelling import TaalPaginaTests

# Kop, categorieen, zoeken, tegels en uitklap (BO02T060).
TEGELS = {
    "nl": [
        "x-cloak>Assortiment</span>",
        "@click=\"selectCategory('all')\">Alles</button>",
        '<span x-show="!activeOutsideQuick">Meer</span>',
        "<span>Alle categorieën</span>",
        'aria-label="Sluiten"',
        '<span class="pos-cat-trigger-label">Categorie: <span x-text="activeCategoryName">',
        'aria-label="Zoeken"',
        'placeholder="Zoek op naam of SKU..."',
        '<span class="pos-spinner"></span> Producten laden...',
        '<span class="pos-tile-diversen-label">Losse verkoop</span>',
        'data-t-vast="%(aantal)s vast voor online, nog %(minuten)s min"',
        '<span class="pos-expanded-label">Variant:</span>',
        '<span class="pos-expanded-label">Opties:</span>',
        '<span class="pos-expanded-label">Persoonlijke tekst</span>',
        'placeholder="Persoonlijke tekst (optioneel)"',
        ":aria-label=\"'Persoonlijke tekst voor %(naam)s'.split('%(naam)s').join(p.name)\"",
        "x-text=\"'nog %(aantal)s tekens'.split('%(aantal)s')",
        "x-text=\"'+%(bedrag)s per stuk'.split('%(bedrag)s')",
        '@click.stop="addFromExpanded(p)">Toevoegen</button>',
        'class="pos-empty">Geen producten gevonden.</div>',
    ],
    "en": [
        "x-cloak>Products</span>",
        "@click=\"selectCategory('all')\">All</button>",
        '<span x-show="!activeOutsideQuick">More</span>',
        "<span>All categories</span>",
        'aria-label="Close"',
        '<span class="pos-cat-trigger-label">Category: <span x-text="activeCategoryName">',
        'aria-label="Search"',
        'placeholder="Search by name or SKU..."',
        '<span class="pos-spinner"></span> Loading products...',
        '<span class="pos-tile-diversen-label">Open sale</span>',
        'data-t-vast="%(aantal)s held for online, %(minuten)s min left"',
        '<span class="pos-expanded-label">Variant:</span>',
        '<span class="pos-expanded-label">Options:</span>',
        '<span class="pos-expanded-label">Personal text</span>',
        'placeholder="Personal text (optional)"',
        ":aria-label=\"'Personal text for %(naam)s'.split('%(naam)s').join(p.name)\"",
        "x-text=\"'%(aantal)s characters left'.split('%(aantal)s')",
        "x-text=\"'+%(bedrag)s each'.split('%(bedrag)s')",
        '@click.stop="addFromExpanded(p)">Add</button>',
        'class="pos-empty">No products found.</div>',
    ],
    "de": [
        "x-cloak>Sortiment</span>",
        "@click=\"selectCategory('all')\">Alle</button>",
        '<span x-show="!activeOutsideQuick">Mehr</span>',
        "<span>Alle Kategorien</span>",
        'aria-label="Schließen"',
        '<span class="pos-cat-trigger-label">Kategorie: <span x-text="activeCategoryName">',
        'aria-label="Suchen"',
        'placeholder="Suche nach Name oder SKU..."',
        '<span class="pos-spinner"></span> Produkte werden geladen...',
        '<span class="pos-tile-diversen-label">Freier Verkauf</span>',
        'data-t-vast="%(aantal)s für Online reserviert, noch %(minuten)s Min."',
        '<span class="pos-expanded-label">Variante:</span>',
        '<span class="pos-expanded-label">Optionen:</span>',
        '<span class="pos-expanded-label">Persönlicher Text</span>',
        'placeholder="Persönlicher Text (optional)"',
        ":aria-label=\"'Persönlicher Text für %(naam)s'.split('%(naam)s').join(p.name)\"",
        "x-text=\"'noch %(aantal)s Zeichen'.split('%(aantal)s')",
        "x-text=\"'+%(bedrag)s pro Stück'.split('%(bedrag)s')",
        '@click.stop="addFromExpanded(p)">Hinzufügen</button>',
        'class="pos-empty">Keine Produkte gefunden.</div>',
    ],
    "fr": [
        "x-cloak>Produits</span>",
        "@click=\"selectCategory('all')\">Tout</button>",
        '<span x-show="!activeOutsideQuick">Plus</span>',
        "<span>Toutes les catégories</span>",
        'aria-label="Fermer"',
        '<span class="pos-cat-trigger-label">Catégorie : <span x-text="activeCategoryName">',
        'aria-label="Rechercher"',
        'placeholder="Rechercher par nom ou SKU..."',
        '<span class="pos-spinner"></span> Chargement des produits...',
        '<span class="pos-tile-diversen-label">Vente libre</span>',
        'data-t-vast="%(aantal)s réservé(s) pour la boutique en ligne, encore %(minuten)s min"',
        '<span class="pos-expanded-label">Variante :</span>',
        '<span class="pos-expanded-label">Options :</span>',
        '<span class="pos-expanded-label">Texte personnalisé</span>',
        'placeholder="Texte personnalisé (facultatif)"',
        ":aria-label=\"'Texte personnalisé pour %(naam)s'.split('%(naam)s').join(p.name)\"",
        "x-text=\"'encore %(aantal)s caractères'.split('%(aantal)s')",
        "x-text=\"'+%(bedrag)s par pièce'.split('%(bedrag)s')",
        '@click.stop="addFromExpanded(p)">Ajouter</button>',
        'class="pos-empty">Aucun produit trouvé.</div>',
    ],
}

# Lijstweergave en de modal Losse verkoop (BO02T061).
LIJST_EN_LOSSE_VERKOOP = {
    "nl": [
        '<span class="pos-product-name">Losse verkoop</span>',
        'aria-label="Losse verkoop toevoegen">+</button>',
        "x-text=\"'%(aantal)s varianten'.split('%(aantal)s').join(p.variants.length)\"",
        "x-text=\"'%(aantal)s optie(s)'.split('%(aantal)s').join(p.options.length)\"",
        'aria-label="Toevoegen">+</button>',
        '<span class="pos-expanded-label">Variant:</span>',
        '<span class="pos-expanded-label">Opties:</span>',
        '<span class="pos-expanded-label">Persoonlijke tekst</span>',
        '@click="addFromExpanded(p)">Toevoegen</button>',
        'class="pos-empty">Geen producten gevonden.</div>',
        'aria-label="Sluiten">&times;</button><h2 class="pos-free-modal-title">Losse verkoop</h2>',
        "x-text=\"'Boven het maximum van %(bedrag)s'.split('%(bedrag)s').join('€ ' + freeAmountCap.toFixed(2))\"",
        'aria-label="Wissen">&#9003;</button>',
        'aria-label="Bedrag">',
        "x-text=\"freeInclVat ? 'Bedrag incl. btw' : 'Bedrag excl. btw'\"",
        '<span class="pos-free-qty-label">Aantal</span>',
        '@click="freeDecQty()" :disabled="freeQty <= 1" aria-label="Minder">',
        '@click="freeIncQty()" aria-label="Meer">',
        "<small>BTW</small>",
        'placeholder="Omschrijving (optioneel)">',
        '@click="addFreeLine()">Toevoegen</button>',
    ],
    "en": [
        '<span class="pos-product-name">Open sale</span>',
        'aria-label="Add open sale">+</button>',
        "x-text=\"'%(aantal)s variants'.split('%(aantal)s').join(p.variants.length)\"",
        "x-text=\"'%(aantal)s option(s)'.split('%(aantal)s').join(p.options.length)\"",
        'aria-label="Add">+</button>',
        '<span class="pos-expanded-label">Variant:</span>',
        '<span class="pos-expanded-label">Options:</span>',
        '<span class="pos-expanded-label">Personal text</span>',
        '@click="addFromExpanded(p)">Add</button>',
        'class="pos-empty">No products found.</div>',
        'aria-label="Close">&times;</button><h2 class="pos-free-modal-title">Open sale</h2>',
        "x-text=\"'Above the maximum of %(bedrag)s'.split('%(bedrag)s').join('€ ' + freeAmountCap.toFixed(2))\"",
        'aria-label="Delete">&#9003;</button>',
        'aria-label="Amount">',
        "x-text=\"freeInclVat ? 'Amount including VAT' : 'Amount excluding VAT'\"",
        '<span class="pos-free-qty-label">Quantity</span>',
        '@click="freeDecQty()" :disabled="freeQty <= 1" aria-label="Fewer">',
        '@click="freeIncQty()" aria-label="More">',
        "<small>VAT</small>",
        'placeholder="Description (optional)">',
        '@click="addFreeLine()">Add</button>',
    ],
    "de": [
        '<span class="pos-product-name">Freier Verkauf</span>',
        'aria-label="Freien Verkauf hinzufügen">+</button>',
        "x-text=\"'%(aantal)s Varianten'.split('%(aantal)s').join(p.variants.length)\"",
        "x-text=\"'%(aantal)s Option(en)'.split('%(aantal)s').join(p.options.length)\"",
        'aria-label="Hinzufügen">+</button>',
        '<span class="pos-expanded-label">Variante:</span>',
        '<span class="pos-expanded-label">Optionen:</span>',
        '<span class="pos-expanded-label">Persönlicher Text</span>',
        '@click="addFromExpanded(p)">Hinzufügen</button>',
        'class="pos-empty">Keine Produkte gefunden.</div>',
        'aria-label="Schließen">&times;</button><h2 class="pos-free-modal-title">Freier Verkauf</h2>',
        "x-text=\"'Über dem Höchstbetrag von %(bedrag)s'.split('%(bedrag)s').join('€ ' + freeAmountCap.toFixed(2))\"",
        'aria-label="Löschen">&#9003;</button>',
        'aria-label="Betrag">',
        "x-text=\"freeInclVat ? 'Betrag inkl. MwSt.' : 'Betrag ohne MwSt.'\"",
        '<span class="pos-free-qty-label">Anzahl</span>',
        '@click="freeDecQty()" :disabled="freeQty <= 1" aria-label="Weniger">',
        '@click="freeIncQty()" aria-label="Mehr">',
        "<small>MwSt.</small>",
        'placeholder="Beschreibung (optional)">',
        '@click="addFreeLine()">Hinzufügen</button>',
    ],
    "fr": [
        '<span class="pos-product-name">Vente libre</span>',
        'aria-label="Ajouter une vente libre">+</button>',
        "x-text=\"'%(aantal)s variantes'.split('%(aantal)s').join(p.variants.length)\"",
        "x-text=\"'%(aantal)s option(s)'.split('%(aantal)s').join(p.options.length)\"",
        'aria-label="Ajouter">+</button>',
        '<span class="pos-expanded-label">Variante :</span>',
        '<span class="pos-expanded-label">Options :</span>',
        '<span class="pos-expanded-label">Texte personnalisé</span>',
        '@click="addFromExpanded(p)">Ajouter</button>',
        'class="pos-empty">Aucun produit trouvé.</div>',
        'aria-label="Fermer">&times;</button><h2 class="pos-free-modal-title">Vente libre</h2>',
        "x-text=\"'Au\\u002Ddessus du maximum de %(bedrag)s'.split('%(bedrag)s').join('€ ' + freeAmountCap.toFixed(2))\"",
        'aria-label="Effacer">&#9003;</button>',
        'aria-label="Montant">',
        "x-text=\"freeInclVat ? 'Montant TVA comprise' : 'Montant hors TVA'\"",
        '<span class="pos-free-qty-label">Quantité</span>',
        '@click="freeDecQty()" :disabled="freeQty <= 1" aria-label="Moins">',
        '@click="freeIncQty()" aria-label="Plus">',
        "<small>TVA</small>",
        'placeholder="Description (facultatif)">',
        '@click="addFreeLine()">Ajouter</button>',
    ],
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductkiezerLanguageTests(TaalPaginaTests):
    """De kiezer staat op het verkoopscherm van de kassa (/); daar zijn alle blokken zichtbaar."""

    def kiezer(self, taal: str, deel: str) -> str:
        """Eerste kiezer van de pagina: ``tegels`` (tot de lijstweergave) of ``lijst`` (rest)."""
        html = self.pagina(taal, "/")
        begin = html.index('class="pos-product-picker"')
        lijst = html.index("data-product-list", html.index("data-product-list", begin) + 1)
        einde = html.index('@click="addFreeLine()">', lijst) + 60
        stuk = html[begin:lijst] if deel == "tegels" else html[lijst:einde]
        return self.compact(stuk)

    @staticmethod
    def compact(tekst: str) -> str:
        """Spaties rond tags weg: de opmaak van de hooks verschuift regeleinden."""
        return re.sub(r"\s*([<>])\s*", r"\1", " ".join(tekst.split()))

    def controleer_kiezer(self, pagina: dict[str, list[str]], deel: str) -> None:
        for taal, teksten in pagina.items():
            stuk = self.kiezer(taal, deel)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(self.compact(tekst), stuk)
                    if taal != "nl" and tekst not in pagina["nl"]:
                        for nl in pagina["nl"]:
                            if nl not in teksten:
                                self.assertNotIn(self.compact(nl), stuk)

    def test_tegels_in_vier_talen(self) -> None:
        self.controleer_kiezer(TEGELS, "tegels")

    def test_lijst_en_losse_verkoop_in_vier_talen(self) -> None:
        self.controleer_kiezer(LIJST_EN_LOSSE_VERKOOP, "lijst")
