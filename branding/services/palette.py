"""HSL-conversies en kleurenpalet-afleiding uit een enkele accent-kleur.

Gebruikt low-level helpers uit colors.py. Wordt geimporteerd door brandkit.py
voor token-aggregatie.
"""

from __future__ import annotations

from .colors import contrast_ratio, hex_to_rgb, relative_luminance


def _hex_to_hsl(hex_color: str) -> tuple[float, float, float]:
    """
    Convert hex color to HSL (Hue, Saturation, Lightness).

    Args:
        hex_color: Hex color string (e.g., "#c9a961" or "#fff")

    Returns:
        Tuple of (H: 0-360, S: 0-100, L: 0-100)
    """
    r, g, b = hex_to_rgb(hex_color)
    r_norm = r / 255.0
    g_norm = g / 255.0
    b_norm = b / 255.0

    max_c = max(r_norm, g_norm, b_norm)
    min_c = min(r_norm, g_norm, b_norm)
    delta = max_c - min_c

    # Lightness
    lightness = (max_c + min_c) / 2.0

    if delta == 0:
        h = 0.0
        s = 0.0
    else:
        # Saturation
        if lightness < 0.5:
            s = delta / (max_c + min_c)
        else:
            s = delta / (2.0 - max_c - min_c)

        # Hue
        if max_c == r_norm:
            h = ((g_norm - b_norm) / delta) % 6
        elif max_c == g_norm:
            h = (b_norm - r_norm) / delta + 2
        else:
            h = (r_norm - g_norm) / delta + 4

        h = h * 60

    # Normalize hue to 0-360
    if h < 0:
        h += 360

    return (h, s * 100, lightness * 100)


def _hsl_to_hex(h: float, s: float, lightness: float) -> str:
    """
    Convert HSL to hex color.

    Args:
        h: Hue (0-360)
        s: Saturation (0-100)
        lightness: Lightness (0-100)

    Returns:
        Hex color string (e.g., "#c9a961")
    """
    s_norm = s / 100.0
    l_norm = lightness / 100.0

    c = (1 - abs(2 * l_norm - 1)) * s_norm
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l_norm - c / 2

    if h < 60:
        r_prime, g_prime, b_prime = c, x, 0.0
    elif h < 120:
        r_prime, g_prime, b_prime = x, c, 0.0
    elif h < 180:
        r_prime, g_prime, b_prime = 0.0, c, x
    elif h < 240:
        r_prime, g_prime, b_prime = 0.0, x, c
    elif h < 300:
        r_prime, g_prime, b_prime = x, 0.0, c
    else:
        r_prime, g_prime, b_prime = c, 0.0, x

    r = int(round((r_prime + m) * 255))
    g = int(round((g_prime + m) * 255))
    b = int(round((b_prime + m) * 255))

    # Clamp to 0-255
    r = max(0, min(255, r))
    g = max(0, min(255, g))
    b = max(0, min(255, b))

    return f"#{r:02x}{g:02x}{b:02x}"


def _relative_luminance(hex_color: str) -> float:
    """
    Calculate WCAG relative luminance of a hex color.

    Args:
        hex_color: Hex color string (e.g., "#c9a961")

    Returns:
        Relative luminance value (0.0 to 1.0)
    """
    return relative_luminance(hex_to_rgb(hex_color))


def _contrast_ratio(fg: str, bg: str) -> float:
    """
    Calculate WCAG contrast ratio between two hex colors.

    Args:
        fg: Foreground hex color string
        bg: Background hex color string

    Returns:
        Contrast ratio (1.0 to 21.0)
    """
    return contrast_ratio(fg, bg)


def _ensure_contrast(fg_hex: str, bg_hex: str, target: float, h: float, s: float) -> str:
    """
    Iteratively lower lightness until contrast >= target.

    Args:
        fg_hex: Foreground hex color to adjust
        bg_hex: Background hex color
        target: Target contrast ratio (e.g., 4.5)
        h: Hue to use for adjustments (0-360)
        s: Saturation to use for adjustments (0-100)

    Returns:
        Adjusted foreground hex color meeting contrast requirements
    """
    current_ratio = contrast_ratio(fg_hex, bg_hex)
    if current_ratio >= target:
        return fg_hex

    # Get current lightness
    _, _, lightness = _hex_to_hsl(fg_hex)

    for _ in range(100):
        lightness -= 1
        if lightness < 0:
            lightness = 0
        adjusted = _hsl_to_hex(h, s, lightness)
        current_ratio = contrast_ratio(adjusted, bg_hex)
        if current_ratio >= target:
            return adjusted

    # Return best effort
    return _hsl_to_hex(h, s, lightness)


def pick_readable_text(background_hex: str, dark_option: str, light_option: str = "#ffffff") -> str:
    """Kies de best leesbare tekstkleur tegen background_hex.

    Contract: geeft dark_option terug als die >=4.5:1 contrast haalt;
    anders light_option als die hoger scoort; haalt geen van beide 4.5:1
    (mid-toon) dan de optie met het hoogste contrast. Nooit een
    onleesbaardere keuze dan de andere optie. dark_option wordt door de
    caller gevoed met palette["text"] (NIET hardcoded #000).
    """
    dark_ratio = _contrast_ratio(dark_option, background_hex)
    light_ratio = _contrast_ratio(light_option, background_hex)
    if dark_ratio >= 4.5:
        return dark_option
    return dark_option if dark_ratio >= light_ratio else light_option


def _clamp(value: float, min_val: float, max_val: float) -> float:
    """Clamp a value between min and max."""
    return max(min_val, min(max_val, value))


def derive_palette(accent_hex: str) -> dict[str, str]:
    """
    Derive a complete 16-token color palette from a single accent color.

    Takes one hex color and generates all 16 K5 color tokens with proper
    contrast guarantees for WCAG AA compliance.

    Args:
        accent_hex: Accent hex color (e.g., "#c9a961")

    Returns:
        Dict with 18 token keys matching get_color_tokens() output:
        accent, accent_light, background, background_light, background_dark,
        text_accent, text, text_light, border, border_light, success, warning,
        danger, warning_bg, warning_text, text_button, button, button_hover

        warning_bg/warning_text are a fixed warning-callout pair (outside the
        K5 A-P ladder), platform-wide and accent-independent.
    """
    h, s, accent_l = _hex_to_hsl(accent_hex)

    # Four saturation levels
    bg_sat = _clamp(s * 0.25, 3, 20)
    border_sat = _clamp(s * 0.35, 5, 30)
    text_sat = _clamp(s * 0.60, 10, 50)

    # Derive tokens
    accent = accent_hex  # A
    accent_light = _hsl_to_hex(h, _clamp(s * 0.5, 10, 40), 90)  # B
    background = _hsl_to_hex(h, bg_sat, 97)  # C
    background_light = _hsl_to_hex(h, _clamp(bg_sat * 0.5, 0, 8), 99)  # D
    background_dark = _hsl_to_hex(h, bg_sat, 94)  # E

    # F: text_accent with contrast check
    text_accent_l = _clamp(accent_l * 0.55, 25, 45)
    text_accent = _hsl_to_hex(h, _clamp(s * 0.8, 20, 70), text_accent_l)
    text_accent = _ensure_contrast(text_accent, background, 4.5, h, _clamp(s * 0.8, 20, 70))

    text = _hsl_to_hex(h, text_sat, 18)  # G

    # H: text_light with contrast check
    text_light_s = _clamp(text_sat * 0.7, 8, 30)
    text_light = _hsl_to_hex(h, text_light_s, 40)
    text_light = _ensure_contrast(text_light, background, 4.5, h, text_light_s)

    border = _hsl_to_hex(h, border_sat, 78)  # I
    border_light = _hsl_to_hex(h, _clamp(border_sat * 0.7, 3, 18), 87)  # J

    # Fixed tokens (K-M)
    success = "#6b8e5a"  # K
    warning = "#d4a574"  # L
    danger = "#c17a6b"  # M

    # Warning-callout pair (vaste semantiek, platformbreed; los van het accent
    # zodat de 4.5:1-tekst/achtergrond-contrast op elke tenant-kleur gegarandeerd
    # blijft - afgeleide tinten kunnen bij donkere accenten onder de eis zakken).
    warning_bg = "#fef3c7"
    warning_text = "#92400e"

    # O: button - prefer keeping accent color (brand identity)
    # N: text_button - adaptive: white or dark based on contrast
    white = "#ffffff"
    dark = "#1a1a1a"
    cr_white = contrast_ratio(accent_hex, white)
    cr_dark = contrast_ratio(accent_hex, dark)

    if cr_white >= 4.5:
        # White text readable on accent → use accent as-is
        button = accent_hex
        text_button = white
    elif cr_dark >= 4.5:
        # Dark text readable on accent → keep accent, use dark text
        button = accent_hex
        text_button = dark
    else:
        # Neither works → darken accent minimally for white text
        button = _ensure_contrast(accent_hex, white, 4.5, h, s)
        text_button = white

    button_h, button_s, button_l = _hex_to_hsl(button)

    # Lift very dark buttons to preserve color character
    if button_l < 28:
        lifted = _hsl_to_hex(button_h, button_s, 35)
        if contrast_ratio(lifted, text_button) >= 4.5:
            button = lifted
            button_h, button_s, button_l = _hex_to_hsl(button)

    # P: button_hover - always darker than button, minimum 6pt difference
    hover_s = _clamp(button_s * 1.1, button_s, 95)
    hover_l = _clamp(button_l - 8, 10, 60)
    if hover_l >= button_l:
        hover_l = max(8, button_l - 6)
    button_hover = _hsl_to_hex(button_h, hover_s, hover_l)

    return {
        "accent": accent,
        "accent_light": accent_light,
        "background": background,
        "background_light": background_light,
        "background_dark": background_dark,
        "text_accent": text_accent,
        "text": text,
        "text_light": text_light,
        "border": border,
        "border_light": border_light,
        "success": success,
        "warning": warning,
        "danger": danger,
        "warning_bg": warning_bg,
        "warning_text": warning_text,
        "text_button": text_button,
        "button": button,
        "button_hover": button_hover,
    }
