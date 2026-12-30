"""Kleur- en typografietokens voor het website-thema.

Het K5-palet (``palette.py``, ``brandkit.py``) leidt alles af uit een enkele
accent-kleur en voedt backoffice, kassa en webshop. Het website-thema heeft
daarbovenop twee kleuren nodig die K5 niet kent:

- **warm**: de toon voor kickers, prijzen en links in de lopende tekst.
- **highlight**: de goudtoon voor cursieve accenten op donkere vlakken
  (hero-tekst, footer-koppen, sterren bij een recensie).

Die worden hier afgeleid in plaats van aan ``derive_palette()`` toegevoegd,
zodat het K5-palet dat de rest van het platform voedt ongemoeid blijft.

Beide tonen liggen op een vaste warme hue met de verzadiging van het accent,
zodat ze bij het merk passen zonder dat elke bakker kleuren hoeft te kiezen.
Wie ze wel zelf wil zetten, vult ze op de BrandKit (zie ``get_theme_tokens``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .brandkit import get_brandkit, get_color_tokens, is_brandkit_enabled
from .colors import _hex_to_rgba, contrast_ratio
from .fonts import get_font_family, get_font_family_heading, get_font_family_ui
from .palette import _clamp, _ensure_contrast, _hex_to_hsl, _hsl_to_hex

if TYPE_CHECKING:
    from core.models import Tenant

# Vaste warme hoeken op de kleurcirkel: brood-bruin en goud. Bewust vast en
# niet meegedraaid met het accent: een groen accent hoort geen groene "warme"
# toon te krijgen, dat is precies de toon die het ontwerp warm maakt.
WARM_HUE = 32.0
HIGHLIGHT_HUE = 41.0

# Lichtheid van de twee tonen. warm staat op een lichte achtergrond en moet
# leesbaar zijn; highlight staat op donkere vlakken en mag lichter.
WARM_LIGHTNESS = 42.0
WARM_DEEP_LIGHTNESS = 32.0
HIGHLIGHT_LIGHTNESS = 57.0

# Papier van het thema. Het K5-palet leidt de achtergrond af uit het accent, en
# dat geeft een groene bakkerij koel grijs papier. Voor dit ontwerp is dat
# verkeerd: de warmte is er de kern van. Wie zelf een achtergrond invult wint,
# maar wie niets kiest begint warm. Besloten 29 aug 2026.
PAPIER_CANVAS = "#f6f1e8"
PAPIER_SURFACE = "#fffdf9"
PAPIER_MUTED = "#ebe3d4"

# De diepe variant van de merkkleur: de kleur van de koppen en van het
# footer-vlak. Nooit lichter dan dit, ook niet bij een licht accent, want er
# staat lichte tekst op.
PRIMARY_DEEP_FACTOR = 0.7
PRIMARY_DEEP_MAX_LIGHTNESS = 22.0

# Lichtheid van de tekst op donkere vlakken (footer, hero, donkere sectie).
ON_DARK_LIGHTNESS = 92.0
ON_DARK_SOFT_LIGHTNESS = 82.0


def _warm_saturation(accent_hex: str) -> float:
    """Verzadiging voor de warme tonen, afgeleid van het accent.

    Een bleek accent geeft ingetogen warm, een fel accent een sprekender warm,
    met een bodem zodat de toon nooit grijs wordt en een plafond zodat hij
    nooit knalt.
    """
    _, accent_saturation, _ = _hex_to_hsl(accent_hex)
    return _clamp(accent_saturation * 1.4, 52.0, 66.0)


def derive_warm(accent_hex: str, background_hex: str) -> tuple[str, str]:
    """Leid de warme toon en zijn donkere variant af.

    Waarheids-contract: de eerste waarde haalt ten minste 4.5:1 contrast op
    ``background_hex``, want hij draagt leesbare tekst (kickers, prijzen). De
    tweede is dezelfde toon, donkerder, voor hover en nadruk; die is per
    definitie donkerder en haalt het contrast dus ook.

    Returns:
        (warm, warm_deep) als hex-strings.
    """
    saturation = _warm_saturation(accent_hex)
    warm = _hsl_to_hex(WARM_HUE, saturation, WARM_LIGHTNESS)
    warm = _ensure_contrast(warm, background_hex, 4.5, WARM_HUE, saturation)
    warm_deep = _hsl_to_hex(WARM_HUE, saturation, WARM_DEEP_LIGHTNESS)
    return warm, warm_deep


def derive_highlight(accent_hex: str) -> str:
    """Leid de goudtoon af voor accenten op donkere vlakken.

    Waarheids-contract: geen contrasteis tegen de paginakleur, want deze toon
    staat per definitie op een donker vlak. Wel altijd lichter dan de warme
    toon, zodat de twee naast elkaar te onderscheiden zijn.
    """
    return _hsl_to_hex(HIGHLIGHT_HUE, _warm_saturation(accent_hex), HIGHLIGHT_LIGHTNESS)


def derive_ink(canvas_hex: str) -> tuple[str, str]:
    """De tekstkleur en de gedempte variant, afgeleid uit het papier.

    Waarheids-contract: beide houden de tint van het papier en halen ruim het
    leescontrast erop; de gedempte variant is lichter dan de gewone.

    Niet uit het accent, zoals het K5-palet doet: op warm papier krijgt de tekst
    dan een groenzweem als het logo groen is, en dat maakt de pagina vuil. De
    tekst volgt het papier, net zoals in de bron waar het ontwerp vandaan komt.
    """
    hue, saturation, _ = _hex_to_hsl(canvas_hex)
    saturation = _clamp(saturation * 0.15, 3.0, 10.0)
    return _hsl_to_hex(hue, saturation, 16.0), _hsl_to_hex(hue, saturation, 36.0)


def derive_primary_deep(accent_hex: str) -> str:
    """De diepe variant van de merkkleur, voor koppen en het footer-vlak.

    Waarheids-contract: altijd donkerder dan het accent zelf, en nooit lichter
    dan PRIMARY_DEEP_MAX_LIGHTNESS, zodat er lichte tekst op kan staan.

    Niet uit ``button_hover`` van het K5-palet: die is de hover-staat van een
    knop en in de praktijk juist lichter dan het accent. Daarmee werd de footer
    lichter dan de knoppen erboven, terwijl het ontwerp er juist de diepste
    kleur van de pagina wil.
    """
    hue, saturation, lightness = _hex_to_hsl(accent_hex)
    return _hsl_to_hex(
        hue, saturation, min(lightness * PRIMARY_DEEP_FACTOR, PRIMARY_DEEP_MAX_LIGHTNESS)
    )


def derive_on_dark(canvas_hex: str, dark_hex: str) -> tuple[str, str]:
    """Leid de tekstkleuren af voor gebruik op een donker vlak.

    Waarheids-contract: de eerste waarde haalt ten minste 4.5:1 op
    ``dark_hex``, de tweede ten minste 3:1 (die draagt alleen bijtekst). Beide
    houden de tint van de paginakleur, zodat de footer bij het merk past in
    plaats van kil wit te worden. Is het "donkere" vlak in werkelijkheid licht,
    dan wordt er verdonkerd in plaats van opgelicht, zodat de tekst hoe dan ook
    leesbaar blijft.
    """
    hue, saturation, _ = _hex_to_hsl(canvas_hex)
    saturation = _clamp(saturation, 4.0, 22.0)

    def _stel_bij(start: float, doel: float) -> str:
        kandidaat = _hsl_to_hex(hue, saturation, start)
        if contrast_ratio(kandidaat, dark_hex) >= doel:
            return kandidaat
        # Eerst lichter proberen, dan donkerder: welke kant het op moet hangt
        # af van het vlak, en dat kunnen we niet vooraf weten.
        for richting in (1, -1):
            lichtheid = start
            for _ in range(100):
                lichtheid += richting
                if not 0 <= lichtheid <= 100:
                    break
                kandidaat = _hsl_to_hex(hue, saturation, lichtheid)
                if contrast_ratio(kandidaat, dark_hex) >= doel:
                    return kandidaat
        return _hsl_to_hex(hue, saturation, start)

    return _stel_bij(ON_DARK_LIGHTNESS, 4.5), _stel_bij(ON_DARK_SOFT_LIGHTNESS, 3.0)


def get_theme_tokens(tenant: Tenant | None = None) -> dict[str, str]:
    """Alle tokens die het website-thema nodig heeft, voor deze tenant.

    Waarheids-contract: geeft altijd een volledig ingevuld palet terug, ook
    zonder BrandKit; er blijft nooit een token leeg, want een lege
    CSS-variabele laat het thema kleurloos vallen. De sleutels zijn de
    variabelenamen zonder het ``--thema-``-voorvoegsel.

    De basis komt uit het K5-palet, zodat het thema meebeweegt met wat de
    bakker onder Uitstraling al heeft ingesteld. Alleen ``warm`` en
    ``highlight`` worden hier afgeleid; staan ze als veld op de BrandKit
    ingevuld, dan wint dat veld.
    """
    colors = get_color_tokens(tenant)
    brandkit = get_brandkit(tenant) if is_brandkit_enabled() else None

    # Alleen een zelf ingevulde achtergrond wint van het warme papier; een lege
    # waarde betekent "niet gekozen", en dan is de afleiding uit het accent niet
    # wat dit ontwerp wil.
    eigen_papier = bool(getattr(brandkit, "color_background", "") or "") if brandkit else False
    canvas = colors["background"] if eigen_papier else PAPIER_CANVAS
    surface = colors["background_light"] if eigen_papier else PAPIER_SURFACE
    muted = colors["background_dark"] if eigen_papier else PAPIER_MUTED

    # Tegen het papier dat werkelijk gebruikt wordt, niet tegen de afgeleide
    # achtergrond: crème is donkerder dan bijna-wit, en daar zakt het contrast
    # net onder de grens.
    warm, warm_deep = derive_warm(colors["accent"], canvas)
    highlight = derive_highlight(colors["accent"])

    override_warm = (getattr(brandkit, "theme_color_warm", "") or "") if brandkit else ""
    override_highlight = (getattr(brandkit, "theme_color_highlight", "") or "") if brandkit else ""
    if override_warm:
        warm = override_warm
        hue, saturation, _ = _hex_to_hsl(override_warm)
        warm_deep = _hsl_to_hex(hue, saturation, WARM_DEEP_LIGHTNESS)
    if override_highlight:
        highlight = override_highlight

    primary_deep = derive_primary_deep(colors["accent"])
    # Een zelf ingevulde tekstkleur wint, net als bij het papier.
    eigen_tekst = bool(getattr(brandkit, "color_text", "") or "") if brandkit else False
    ink, ink_soft = (colors["text"], colors["text_light"]) if eigen_tekst else derive_ink(canvas)
    on_dark, on_dark_soft = derive_on_dark(canvas, primary_deep)

    return {
        # Vlakken
        "canvas": canvas,
        "surface": surface,
        "muted": muted,
        # Tekst en lijnen
        "ink": ink,
        "ink-soft": ink_soft,
        "line": colors["border"],
        # Primair (knoppen, koppen, actieve navigatie)
        "primary": colors["accent"],
        "primary-deep": primary_deep,
        "on-primary": colors["text_button"],
        # Warm en goud
        "warm": warm,
        "warm-deep": warm_deep,
        "highlight": highlight,
        # Tekst op donkere vlakken (footer, hero, donkere sectie)
        "on-dark": on_dark,
        "on-dark-soft": on_dark_soft,
        # Fout, voor formuliermeldingen
        "danger": colors["danger"],
        # Doorschijnende tinten. In Python berekend en niet met color-mix,
        # want de webshop moet het op Safari 14 doen.
        "shadow": _hex_to_rgba(ink, 0.10),
        "shadow-soft": _hex_to_rgba(ink, 0.06),
        "header-bg": _hex_to_rgba(canvas, 0.86),
        "veil-strong": _hex_to_rgba(primary_deep, 0.78),
        "veil-mid": _hex_to_rgba(primary_deep, 0.35),
        "veil-soft": _hex_to_rgba(primary_deep, 0.08),
        "focus-ring": _hex_to_rgba(colors["accent"], 0.15),
        "on-primary-soft": _hex_to_rgba(colors["text_button"], 0.85),
        "on-primary-faint": _hex_to_rgba(colors["text_button"], 0.20),
        "on-dark-faint": _hex_to_rgba(on_dark, 0.20),
        # Typografie
        "font-display": get_font_family_heading(tenant),
        "font-text": get_font_family(tenant),
        "font-ui": get_font_family_ui(tenant),
    }
