/**
 * settings-branding.js - Alpine.js component for Uitstraling settings tab
 *
 * Handles live preview of color and font changes using Palette functions.
 * Register via Alpine.data('brandingSettings').
 * Template: templates/settings/_tab_uitstraling.html
 */
document.addEventListener('alpine:init', function () {
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

  // Font preset mapping (matches Python FONT_PRESET_MAP)
  var FONT_PRESETS = {
    artisan: {
      heading: 'Caveat, cursive',
      body: "'Libre Baskerville', serif",
    },
    classic: {
      heading: 'Fraunces, Georgia, serif',
      body: "'Source Serif 4', Georgia, serif",
    },
    modern: {
      heading: "'DM Sans', sans-serif",
      body: "'DM Sans', sans-serif",
    },
    playful: {
      heading: "'Baloo 2', sans-serif",
      body: 'Quicksand, sans-serif',
    },
  };

  Alpine.data('brandingSettings', function () {
    return {
      color: '',
      fontPreset: '',
      savedColor: '',
      savedFontPreset: '',
      hexError: false,
      _debounce: null,
      // Webshop-scoped kleuren (los van het globale accent)
      shopBg: '',
      shopTile: '',
      shopBgError: false,
      shopTileError: false,
      shopHint: '',

      init: function () {
        var colorInput = this.$root.querySelector('#color_accent');
        var fontInput = this.$root.querySelector('#font_preset');
        this.color = (colorInput && colorInput.value) || '';
        this.fontPreset = (fontInput && fontInput.value) || '';
        this.savedColor = this.color;
        this.savedFontPreset = this.fontPreset;

        var shopBgInput = this.$root.querySelector('#shop_color_background');
        var shopTileInput = this.$root.querySelector('#shop_color_tile');
        this.shopBg = (shopBgInput && shopBgInput.value) || '';
        this.shopTile = (shopTileInput && shopTileInput.value) || '';
        this._updateShopPreview();
      },

      selectColorPreset: function (hex) {
        if (!hex) return;
        this.color = hex.toLowerCase();
        this.hexError = false;
        this._syncColorUI();
        this._applyColor(this.color);
      },

      onColorPickerInput: function (e) {
        var hex = e.target.value;
        var self = this;
        if (this._debounce) clearTimeout(this._debounce);
        this._debounce = setTimeout(function () {
          self.color = hex.toLowerCase();
          self.hexError = false;
          self._syncColorUI();
          self._applyColor(self.color);
        }, 50);
      },

      onHexInput: function (value) {
        var val = (value || '').trim();
        if (val === '') {
          this.hexError = false;
          return;
        }
        var normalized = this._normalizeHex(val);
        if (normalized) {
          this.hexError = false;
          this.color = normalized;
          this._syncColorUI();
          this._applyColor(this.color);
        } else {
          this.hexError = true;
        }
      },

      selectFontPreset: function (preset) {
        if (!preset || !FONT_PRESETS[preset]) return;
        this.fontPreset = preset;
        var fontInput = this.$root.querySelector('#font_preset');
        if (fontInput) fontInput.value = preset;
        this._applyFont(preset);
      },

      openColorPicker: function () {
        var colorInput = this.$root.querySelector('#color_accent');
        if (colorInput) colorInput.click();
      },

      reset: function () {
        this.color = this.savedColor;
        this.fontPreset = this.savedFontPreset;
        this.hexError = false;
        this._syncColorUI();
        var fontInput = this.$root.querySelector('#font_preset');
        if (fontInput) fontInput.value = this.savedFontPreset;
        if (this.savedColor) this._applyColor(this.savedColor);
        if (this.savedFontPreset) this._applyFont(this.savedFontPreset);
      },

      get hasChanges() {
        return (
          this.color !== this.savedColor ||
          this.fontPreset !== this.savedFontPreset
        );
      },

      isPresetActive: function (presetColor) {
        return (
          presetColor &&
          this.color &&
          presetColor.toLowerCase() === this.color.toLowerCase()
        );
      },

      _syncColorUI: function () {
        // Update hidden color input
        var colorInput = this.$root.querySelector('#color_accent');
        if (colorInput) colorInput.value = this.color;
        // Update hex text input
        var hexInput = this.$root.querySelector('#color_accent_hex');
        if (hexInput) hexInput.value = this.color;
      },

      _applyColor: function (color) {
        if (!color || typeof Palette === 'undefined') return;
        var palette = Palette.derivePalette(color);
        Palette.applyPalette(palette);
        // Het accent voedt de afgeleide shop-fallbacks; preview meelopen.
        this._updateShopPreview();
      },

      _applyFont: function (preset) {
        if (!preset || !FONT_PRESETS[preset] || typeof Palette === 'undefined')
          return;
        var fonts = FONT_PRESETS[preset];
        Palette.applyFonts(fonts.heading, fonts.body);
      },

      // --- Webshop-kleuren -------------------------------------------------

      onShopBgPicker: function (e) {
        this.shopBg = (e.target.value || '').toLowerCase();
        this.shopBgError = false;
        this._setInputValue('#shop_color_background', this.shopBg);
        this._updateShopPreview();
      },

      onShopBgHex: function (value) {
        var res = this._readHex(value);
        if (res.error) {
          this.shopBgError = true;
          return;
        }
        this.shopBgError = false;
        this.shopBg = res.value;
        this._updateShopPreview();
      },

      onShopTilePicker: function (e) {
        this.shopTile = (e.target.value || '').toLowerCase();
        this.shopTileError = false;
        this._setInputValue('#shop_color_tile', this.shopTile);
        this._updateShopPreview();
      },

      onShopTileHex: function (value) {
        var res = this._readHex(value);
        if (res.error) {
          this.shopTileError = true;
          return;
        }
        this.shopTileError = false;
        this.shopTile = res.value;
        this._updateShopPreview();
      },

      /**
       * Tweeling van pick_readable_text (branding/services/palette.py):
       * donker zodra dat >=4.5:1 haalt, anders de hoogste van donker/wit.
       * Eén contract met de server zodat de preview niet liegt.
       */
      pickReadableText: function (bg, dark) {
        if (typeof Palette === 'undefined') return dark;
        var light = '#ffffff';
        var darkRatio = Palette.contrastRatio(dark, bg);
        var lightRatio = Palette.contrastRatio(light, bg);
        if (darkRatio >= 4.5) return dark;
        return darkRatio >= lightRatio ? dark : light;
      },

      _updateShopPreview: function () {
        if (typeof Palette === 'undefined') return;
        var pal = Palette.derivePalette(this.color || '#c9a961');
        // Lege velden -> afgeleid (zelfde fallbacks als get_derived_color_tokens).
        var bg = this.shopBg || pal.background;
        var tile = this.shopTile || pal.background_light;
        // Kleur-vars op de form-root; de CSS (.shop-preview*) leest var(--sp-*).
        var root = this.$root;
        root.style.setProperty('--sp-bg', bg);
        root.style.setProperty('--sp-tile', tile);
        root.style.setProperty('--sp-text', this.pickReadableText(bg, pal.text));
        root.style.setProperty('--sp-card-text', this.pickReadableText(tile, pal.text_accent));
        root.style.setProperty('--sp-card-muted', this.pickReadableText(tile, pal.text_light));
        // Kiezer start op de effectieve (evt. afgeleide) kleur als hint.
        this._setInputValue('#shop_color_background_picker', bg);
        this._setInputValue('#shop_color_tile_picker', tile);
        this.shopHint = this._shopHint(pal, bg, tile);
      },

      _shopHint: function (pal, bg, tile) {
        var white = '#ffffff';
        var bgBest = Math.max(
          Palette.contrastRatio(pal.text, bg),
          Palette.contrastRatio(white, bg)
        );
        var tileBest = Math.max(
          Palette.contrastRatio(pal.text_accent, tile),
          Palette.contrastRatio(white, tile)
        );
        if (bgBest < 4.5 || tileBest < 4.5) {
          return gettext('Deze kleur is lastig leesbaar; de tekst kan flets ogen.');
        }
        if (Palette.contrastRatio(bg, tile) < 1.2) {
          return gettext('Achtergrond en tile lijken sterk op elkaar; de kaarten vallen visueel weg.');
        }
        return '';
      },

      _setInputValue: function (selector, value) {
        var el = this.$root.querySelector(selector);
        if (el) el.value = value;
      },

      /** Leeg = "" (afgeleid), geldig = genormaliseerd, anders {error:true}. */
      _readHex: function (value) {
        var val = (value || '').trim();
        if (val === '') return { value: '', error: false };
        var normalized = this._normalizeHex(val);
        return normalized
          ? { value: normalized, error: false }
          : { value: '', error: true };
      },

      _normalizeHex: function (hex) {
        hex = hex.trim();
        if (hex.charAt(0) !== '#') hex = '#' + hex;
        // Expand shorthand (#abc -> #aabbcc)
        if (/^#[0-9A-Fa-f]{3}$/.test(hex)) {
          hex = '#' + hex[1] + hex[1] + hex[2] + hex[2] + hex[3] + hex[3];
        }
        if (/^#[0-9A-Fa-f]{6}$/.test(hex)) {
          return hex.toLowerCase();
        }
        return null;
      },
    };
  });
});
