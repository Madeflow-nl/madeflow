/**
 * palette.js - Color palette derivation for live branding preview
 *
 * Pure functions for HSL color manipulation and palette derivation.
 * These functions produce EXACT same output as Python derive_palette().
 */

(function (global) {
  "use strict";

  /**
   * Convert hex color to RGB tuple.
   * @param {string} hex - Hex color (e.g., "#c9a961" or "#fff")
   * @returns {number[]} [r, g, b] values 0-255
   */
  function hexToRgb(hex) {
    var h = hex.replace("#", "");
    if (h.length === 3) {
      h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    }
    var num = parseInt(h, 16);
    return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
  }

  /**
   * Convert hex color to HSL.
   * @param {string} hex - Hex color string
   * @returns {number[]} [h, s, l] where h=0-360, s=0-100, l=0-100
   */
  function hexToHsl(hex) {
    var rgb = hexToRgb(hex);
    var rNorm = rgb[0] / 255.0;
    var gNorm = rgb[1] / 255.0;
    var bNorm = rgb[2] / 255.0;

    var maxC = Math.max(rNorm, gNorm, bNorm);
    var minC = Math.min(rNorm, gNorm, bNorm);
    var delta = maxC - minC;

    // Lightness
    var l = (maxC + minC) / 2.0;

    var h, s;
    if (delta === 0) {
      h = 0.0;
      s = 0.0;
    } else {
      // Saturation
      if (l < 0.5) {
        s = delta / (maxC + minC);
      } else {
        s = delta / (2.0 - maxC - minC);
      }

      // Hue
      if (maxC === rNorm) {
        h = ((gNorm - bNorm) / delta) % 6;
      } else if (maxC === gNorm) {
        h = (bNorm - rNorm) / delta + 2;
      } else {
        h = (rNorm - gNorm) / delta + 4;
      }

      h = h * 60;
    }

    // Normalize hue to 0-360
    if (h < 0) {
      h += 360;
    }

    return [h, s * 100, l * 100];
  }

  /**
   * Convert HSL to hex color.
   * @param {number} h - Hue (0-360)
   * @param {number} s - Saturation (0-100)
   * @param {number} l - Lightness (0-100)
   * @returns {string} Hex color string
   */
  function hslToHex(h, s, l) {
    var sNorm = s / 100.0;
    var lNorm = l / 100.0;

    var c = (1 - Math.abs(2 * lNorm - 1)) * sNorm;
    var x = c * (1 - Math.abs(((h / 60) % 2) - 1));
    var m = lNorm - c / 2;

    var rPrime, gPrime, bPrime;
    if (h < 60) {
      rPrime = c;
      gPrime = x;
      bPrime = 0.0;
    } else if (h < 120) {
      rPrime = x;
      gPrime = c;
      bPrime = 0.0;
    } else if (h < 180) {
      rPrime = 0.0;
      gPrime = c;
      bPrime = x;
    } else if (h < 240) {
      rPrime = 0.0;
      gPrime = x;
      bPrime = c;
    } else if (h < 300) {
      rPrime = x;
      gPrime = 0.0;
      bPrime = c;
    } else {
      rPrime = c;
      gPrime = 0.0;
      bPrime = x;
    }

    var r = Math.round((rPrime + m) * 255);
    var g = Math.round((gPrime + m) * 255);
    var b = Math.round((bPrime + m) * 255);

    // Clamp to 0-255
    r = Math.max(0, Math.min(255, r));
    g = Math.max(0, Math.min(255, g));
    b = Math.max(0, Math.min(255, b));

    var toHex = function (n) {
      var hex = n.toString(16);
      return hex.length === 1 ? "0" + hex : hex;
    };

    return "#" + toHex(r) + toHex(g) + toHex(b);
  }

  /**
   * Calculate WCAG relative luminance.
   * @param {string} hex - Hex color string
   * @returns {number} Relative luminance (0.0 to 1.0)
   */
  function relativeLuminance(hex) {
    var rgb = hexToRgb(hex);

    function linearize(channel) {
      var c = channel / 255.0;
      if (c <= 0.04045) {
        return c / 12.92;
      }
      return Math.pow((c + 0.055) / 1.055, 2.4);
    }

    var rLin = linearize(rgb[0]);
    var gLin = linearize(rgb[1]);
    var bLin = linearize(rgb[2]);

    return 0.2126 * rLin + 0.7152 * gLin + 0.0722 * bLin;
  }

  /**
   * Calculate WCAG contrast ratio between two colors.
   * @param {string} fg - Foreground hex color
   * @param {string} bg - Background hex color
   * @returns {number} Contrast ratio (1.0 to 21.0)
   */
  function contrastRatio(fg, bg) {
    var l1 = relativeLuminance(fg);
    var l2 = relativeLuminance(bg);

    // Ensure l1 is the lighter color
    if (l1 < l2) {
      var temp = l1;
      l1 = l2;
      l2 = temp;
    }

    return (l1 + 0.05) / (l2 + 0.05);
  }

  /**
   * Clamp a value between min and max.
   */
  function clamp(value, minVal, maxVal) {
    return Math.max(minVal, Math.min(maxVal, value));
  }

  /**
   * Iteratively lower lightness until contrast >= target.
   * @param {string} fgHex - Foreground hex color to adjust
   * @param {string} bgHex - Background hex color
   * @param {number} target - Target contrast ratio
   * @param {number} h - Hue to use for adjustments
   * @param {number} s - Saturation to use for adjustments
   * @returns {string} Adjusted foreground hex color
   */
  function ensureContrast(fgHex, bgHex, target, h, s) {
    var currentRatio = contrastRatio(fgHex, bgHex);
    if (currentRatio >= target) {
      return fgHex;
    }

    // Get current lightness
    var hsl = hexToHsl(fgHex);
    var l = hsl[2];

    for (var i = 0; i < 100; i++) {
      l -= 1;
      if (l < 0) {
        l = 0;
      }
      var adjusted = hslToHex(h, s, l);
      currentRatio = contrastRatio(adjusted, bgHex);
      if (currentRatio >= target) {
        return adjusted;
      }
    }

    // Return best effort
    return hslToHex(h, s, l);
  }

  /**
   * Derive a complete 16-token color palette from a single accent color.
   * Output matches Python derive_palette() EXACTLY.
   *
   * @param {string} accentHex - Accent hex color (e.g., "#c9a961")
   * @returns {Object} Palette with 16 token keys
   */
  function derivePalette(accentHex) {
    var hsl = hexToHsl(accentHex);
    var h = hsl[0];
    var s = hsl[1];
    var accentL = hsl[2];

    // Four saturation levels
    var bgSat = clamp(s * 0.25, 3, 20);
    var borderSat = clamp(s * 0.35, 5, 30);
    var textSat = clamp(s * 0.6, 10, 50);

    // Derive tokens
    var accent = accentHex; // A
    var accentLight = hslToHex(h, clamp(s * 0.5, 10, 40), 90); // B
    var background = hslToHex(h, bgSat, 97); // C
    var backgroundLight = hslToHex(h, clamp(bgSat * 0.5, 0, 8), 99); // D
    var backgroundDark = hslToHex(h, bgSat, 94); // E

    // F: text_accent with contrast check
    var textAccentL = clamp(accentL * 0.55, 25, 45);
    var textAccentS = clamp(s * 0.8, 20, 70);
    var textAccent = hslToHex(h, textAccentS, textAccentL);
    textAccent = ensureContrast(textAccent, background, 4.5, h, textAccentS);

    var text = hslToHex(h, textSat, 18); // G

    // H: text_light with contrast check
    var textLightS = clamp(textSat * 0.7, 8, 30);
    var textLight = hslToHex(h, textLightS, 40);
    textLight = ensureContrast(textLight, background, 4.5, h, textLightS);

    var border = hslToHex(h, borderSat, 78); // I
    var borderLight = hslToHex(h, clamp(borderSat * 0.7, 3, 18), 87); // J

    // Fixed tokens (K-M)
    var success = "#6b8e5a"; // K
    var warning = "#d4a574"; // L
    var danger = "#c17a6b"; // M

    // Warning-callout pair (fixed, platform-wide; independent of accent so the
    // 4.5:1 text/background contrast holds on every tenant color).
    var warningBg = "#fef3c7";
    var warningText = "#92400e";

    // O: button - prefer keeping accent color (brand identity)
    // N: text_button - adaptive: white or dark based on contrast
    var white = "#ffffff";
    var dark = "#1a1a1a";
    var crWhite = contrastRatio(accentHex, white);
    var crDark = contrastRatio(accentHex, dark);

    var button, textButton;
    if (crWhite >= 4.5) {
      // White text readable on accent
      button = accentHex;
      textButton = white;
    } else if (crDark >= 4.5) {
      // Dark text readable on accent - keep accent, use dark text
      button = accentHex;
      textButton = dark;
    } else {
      // Neither works - darken accent minimally for white text
      button = ensureContrast(accentHex, white, 4.5, h, s);
      textButton = white;
    }

    // P: button_hover - derive from button's HSL
    var buttonHsl = hexToHsl(button);
    var buttonH = buttonHsl[0];
    var buttonS = buttonHsl[1];
    var buttonL = buttonHsl[2];

    // Lift very dark buttons to preserve color character
    if (buttonL < 28) {
      var lifted = hslToHex(buttonH, buttonS, 35);
      if (contrastRatio(lifted, textButton) >= 4.5) {
        button = lifted;
        buttonHsl = hexToHsl(button);
        buttonH = buttonHsl[0];
        buttonS = buttonHsl[1];
        buttonL = buttonHsl[2];
      }
    }

    var buttonHover = hslToHex(
      buttonH,
      clamp(buttonS * 1.1, buttonS, 95),
      clamp(buttonL - 8, 10, 60)
    );
    // Ensure hover is always darker than button
    if (clamp(buttonL - 8, 10, 60) >= buttonL) {
      buttonHover = hslToHex(buttonH, clamp(buttonS * 1.1, buttonS, 95), Math.max(8, buttonL - 6));
    }

    return {
      accent: accent,
      accent_light: accentLight,
      background: background,
      background_light: backgroundLight,
      background_dark: backgroundDark,
      text_accent: textAccent,
      text: text,
      text_light: textLight,
      border: border,
      border_light: borderLight,
      success: success,
      warning: warning,
      danger: danger,
      warning_bg: warningBg,
      warning_text: warningText,
      text_button: textButton,
      button: button,
      button_hover: buttonHover,
    };
  }

  /**
   * Convert hex color to rgba string.
   * @param {string} hex - Hex color string
   * @param {number} opacity - Opacity value (0-1)
   * @returns {string} rgba() CSS value
   */
  function hexToRgba(hex, opacity) {
    var rgb = hexToRgb(hex);
    return "rgba(" + rgb[0] + ", " + rgb[1] + ", " + rgb[2] + ", " + opacity + ")";
  }

  /**
   * Apply palette to CSS custom properties.
   * @param {Object} p - Palette object from derivePalette()
   */
  function applyPalette(p) {
    var r = document.documentElement.style;
    r.setProperty("--color-accent", p.accent);
    r.setProperty("--color-accent-light", p.accent_light);
    r.setProperty("--color-background", p.background);
    r.setProperty("--color-background-light", p.background_light);
    r.setProperty("--color-background-dark", p.background_dark);
    r.setProperty("--color-text-accent", p.text_accent);
    r.setProperty("--color-text", p.text);
    r.setProperty("--color-text-light", p.text_light);
    r.setProperty("--color-border", p.border);
    r.setProperty("--color-border-light", p.border_light);
    r.setProperty("--color-text-button", p.text_button);
    r.setProperty("--color-button", p.button);
    r.setProperty("--color-button-hover", p.button_hover);
    // Derived tokens
    r.setProperty("--color-shadow", hexToRgba(p.accent, 0.08));
    r.setProperty("--color-hover-tint", hexToRgba(p.accent, 0.06));
  }

  /**
   * Apply font tokens to CSS custom properties.
   * @param {string} heading - Heading font-family value
   * @param {string} body - Body font-family value
   */
  function applyFonts(heading, body) {
    var r = document.documentElement.style;
    r.setProperty("--font-heading", heading);
    r.setProperty("--font-body", body);
  }

  // Export to global scope
  global.Palette = {
    hexToHsl: hexToHsl,
    hslToHex: hslToHex,
    hexToRgb: hexToRgb,
    hexToRgba: hexToRgba,
    relativeLuminance: relativeLuminance,
    contrastRatio: contrastRatio,
    ensureContrast: ensureContrast,
    derivePalette: derivePalette,
    applyPalette: applyPalette,
    applyFonts: applyFonts,
  };
})(typeof window !== "undefined" ? window : this);
