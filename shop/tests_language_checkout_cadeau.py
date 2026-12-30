"""Cadeaublok van de checkout in vier talen (tekstbatch 49T016).

De vervaldatum in de paginataal borgt `tests-browser/unit/checkout-cadeau-talen.spec.js`.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        ">Heb je een cadeaucode?</button>",
        'aria-label="Cadeaucode">',
        '<label class="field-label" for="gift-code-input">Cadeaucode</label>',
        "'Je cadeautje staat klaar' : 'Je cadeaucode'",
        '<span class="checkout-gift-free">Gratis</span>',
        "'Kies hieronder wanneer je het ophaalt. Je code is geldig tot en met %(datum)s.'"
        ".split('%(datum)s').join($store.gift.validUntilLabel)",
        'x-show="$store.gift.pending">We controleren je cadeaucode...</p>',
        'true)">Opnieuw proberen</button>',
        'aria-label="Cadeaucode verwijderen">Verwijderen</button>',
        '@click="applyGift()">Toepassen</button>',
        "'Cadeaucode wordt gecontroleerd' : ($store.gift.applied ? "
        "'Cadeaucode toegepast: 1 × %(product)s, gratis'.split('%(product)s')",
    ),
    "en": (
        ">Do you have a gift code?</button>",
        'aria-label="Gift code">',
        "'Your gift is ready' : 'Your gift code'",
        '<span class="checkout-gift-free">Free</span>',
        "'Choose below when you will collect it. Your code is valid up to and including %(datum)s.'",
        'x-show="$store.gift.pending">Checking your gift code...</p>',
        'true)">Try again</button>',
        'aria-label="Remove gift code">Remove</button>',
        '@click="applyGift()">Apply</button>',
        "'Gift code applied: 1 × %(product)s, free'",
    ),
    "de": (
        ">Hast du einen Gutscheincode?</button>",
        '@click="applyGift()">Anwenden</button>',
        "'Gutscheincode angewendet: 1 × %(product)s, kostenlos'",
    ),
    "fr": (
        ">Vous avez un code cadeau ?</button>",
        "'Choisissez ci-dessous quand vous le retirez. Votre code est valable jusqu’au %(datum)s inclus.'",
        '@click="applyGift()">Appliquer</button>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutCadeauLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
        return (
            html.replace("&#x27;", "'")
            .replace("\\u0027", "'")
            .replace("\\u00d7", "×")
            .replace("\\u002D", "-")
        )

    def test_cadeaublok_volgt_de_paginataal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_geen_nl_resten_in_het_engelse_cadeaublok(self) -> None:
        html = self.html("en")
        for nl in ("Heb je een cadeaucode?", "Toepassen</button>", "We controleren je"):
            self.assertNotIn(nl, html)
