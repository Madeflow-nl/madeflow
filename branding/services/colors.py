"""Pure kleur-math: hex/RGB conversies, WCAG-contrast, K5-validate.

Geen brandkit-deps. Wordt geimporteerd door palette.py en brandkit.py.
"""

from __future__ import annotations

WCAG_AA_CONTRAST_RATIO = 4.5


def _hex_to_rgba(hex_color: str, opacity: float) -> str:
    """
    Convert hex color to rgba() string with given opacity.

    Args:
        hex_color: Hex color string (e.g., "#c9a961" or "#fff")
        opacity: Opacity value between 0 and 1

    Returns:
        rgba() CSS string (e.g., "rgba(201, 169, 97, 0.08)")
    """
    hex_color = hex_color.lstrip("#")

    # Handle 3-char hex (e.g., "#fff" -> "#ffffff")
    if len(hex_color) == 3:
        hex_color = "".join(c * 2 for c in hex_color)

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    return f"rgba({r}, {g}, {b}, {opacity})"


def _hex_darken(hex_color: str, factor: float) -> str:
    """
    Darken a hex color by mixing with black.

    Args:
        hex_color: Hex color string (e.g., "#6b8e5a")
        factor: Darkening factor between 0 and 1 (0.15 = 15% darker)

    Returns:
        Darkened hex color string (e.g., "#5b7a4d")
    """
    hex_color = hex_color.lstrip("#")

    # Handle 3-char hex
    if len(hex_color) == 3:
        hex_color = "".join(c * 2 for c in hex_color)

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    # Mix with black (0, 0, 0) by factor
    r = int(r * (1 - factor))
    g = int(g * (1 - factor))
    b = int(b * (1 - factor))

    return f"#{r:02x}{g:02x}{b:02x}"


def _hex_lighten(hex_color: str, factor: float) -> str:
    """
    Lighten a hex color by mixing with white.

    Args:
        hex_color: Hex color string (e.g., "#6b8e5a")
        factor: Lightening factor between 0 and 1 (0.15 = 15% lighter)

    Returns:
        Lightened hex color string
    """
    hex_color = hex_color.lstrip("#")

    # Handle 3-char hex
    if len(hex_color) == 3:
        hex_color = "".join(c * 2 for c in hex_color)

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    # Mix with white (255, 255, 255) by factor
    r = int(r + (255 - r) * factor)
    g = int(g + (255 - g) * factor)
    b = int(b + (255 - b) * factor)

    return f"#{r:02x}{g:02x}{b:02x}"


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """
    Convert hex color to RGB tuple.

    Args:
        hex_color: Hex color string (e.g., "#c9a961" or "#fff")

    Returns:
        Tuple of (R, G, B) values (0-255)
    """
    hex_color = hex_color.lstrip("#")

    # Handle 3-char hex (e.g., "#fff" -> "#ffffff")
    if len(hex_color) == 3:
        hex_color = "".join(c * 2 for c in hex_color)

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    return (r, g, b)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """
    Calculate relative luminance of an RGB color per WCAG 2.1.

    Formula: L = 0.2126 * R + 0.7152 * G + 0.0722 * B
    where R, G, B are linearized sRGB values.

    Args:
        rgb: Tuple of (R, G, B) values (0-255)

    Returns:
        Relative luminance value (0.0 to 1.0)
    """

    def linearize(channel: int) -> float:
        """Linearize an sRGB channel value."""
        c = channel / 255.0
        if c <= 0.04045:
            return c / 12.92
        return float(((c + 0.055) / 1.055) ** 2.4)

    r_lin = linearize(rgb[0])
    g_lin = linearize(rgb[1])
    b_lin = linearize(rgb[2])

    return 0.2126 * r_lin + 0.7152 * g_lin + 0.0722 * b_lin


def contrast_ratio(color1: str, color2: str) -> float:
    """
    Calculate WCAG contrast ratio between two hex colors.

    Formula: (L1 + 0.05) / (L2 + 0.05) where L1 >= L2

    Args:
        color1: First hex color string
        color2: Second hex color string

    Returns:
        Contrast ratio (1.0 to 21.0)
    """
    l1 = relative_luminance(hex_to_rgb(color1))
    l2 = relative_luminance(hex_to_rgb(color2))

    # Ensure L1 is the lighter color
    if l1 < l2:
        l1, l2 = l2, l1

    return (l1 + 0.05) / (l2 + 0.05)


def adjust_color_for_contrast(
    foreground: str,
    background: str,
    target_ratio: float = WCAG_AA_CONTRAST_RATIO,
    max_iterations: int = 50,
) -> str:
    """
    Adjust foreground color to meet target contrast ratio against background.

    Determines whether to lighten or darken based on which direction
    yields better results faster. Iteratively adjusts until target is met.

    Args:
        foreground: Hex color to adjust
        background: Hex color for background (not modified)
        target_ratio: Minimum contrast ratio to achieve (default 4.5:1 for AA)
        max_iterations: Maximum adjustment iterations

    Returns:
        Adjusted foreground hex color meeting contrast requirements
    """
    current_ratio = contrast_ratio(foreground, background)

    if current_ratio >= target_ratio:
        return foreground

    # Determine if background is light or dark
    bg_luminance = relative_luminance(hex_to_rgb(background))

    # If background is light, darken foreground; if dark, lighten foreground
    should_darken = bg_luminance > 0.5

    adjusted = foreground
    step = 0.05

    for _ in range(max_iterations):
        if should_darken:
            adjusted = _hex_darken(adjusted, step)
        else:
            adjusted = _hex_lighten(adjusted, step)

        current_ratio = contrast_ratio(adjusted, background)
        if current_ratio >= target_ratio:
            return adjusted

    # Return best effort (maxed out at black or white)
    return adjusted


def derive_button_text_color(button_color: str) -> str:
    """
    Derive optimal button text color based on button background.

    Returns white if it provides sufficient contrast (>= 4.5:1),
    otherwise returns a dark color.

    Args:
        button_color: Button background hex color

    Returns:
        "#ffffff" or "#1a1a1a" depending on contrast
    """
    white = "#ffffff"
    dark = "#1a1a1a"

    white_contrast = contrast_ratio(white, button_color)

    if white_contrast >= WCAG_AA_CONTRAST_RATIO:
        return white
    return dark


def validate_and_correct_k5_colors(
    accent: str,
    background: str,
    text: str,
    text_accent: str,
    button: str,
) -> dict[str, str]:
    """
    Validate and auto-correct K5 colors for WCAG AA compliance.

    Checks contrast ratios and adjusts colors as needed:
    - text_accent on background >= 4.5:1
    - text on background >= 4.5:1
    - button_text on button >= 4.5:1

    Args:
        accent: Primary accent color
        background: Background color
        text: Main text color
        text_accent: Accent text color
        button: Button background color

    Returns:
        Dict with potentially corrected colors:
        - text_accent: Corrected accent text color
        - text: Corrected main text color
        - button_text: Derived button text color (white or dark)
    """
    corrected_text_accent = adjust_color_for_contrast(text_accent, background)
    corrected_text = adjust_color_for_contrast(text, background)
    button_text = derive_button_text_color(button)

    return {
        "text_accent": corrected_text_accent,
        "text": corrected_text,
        "button_text": button_text,
    }
