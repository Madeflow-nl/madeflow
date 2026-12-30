// @ts-nocheck
/* helpers mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { gettext, ngettext, zin, locale, weekdagKort, datumKort } from './taal.js';

var HelpersMixin = {
      _categoryName: function (product) {
        if (!product.category_ids || product.category_ids.length === 0) return '';
        var catId = product.category_ids[0];
        var cat = this.categories.find(function (c) { return c.id === catId; });
        return cat ? cat.name : '';
      },

      _defaultPrice: function (product) {
        return (product.prices || []).find(function (p) {
          return p.is_default === true;
        }) || null;
      },

      _defaultPriceNum: function (product) {
        var dp = this._defaultPrice(product);
        if (!dp) return null;
        var val = dp.display_incl_vat ? dp.price_incl : dp.price_excl;
        return parseFloat(val);
      },

      _formatPrice: function (product) {
        var price = this._defaultPriceNum(product);
        if (price == null) return '\u2014';
        // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
        return window.BoBedrag.bedrag(price);
      },

      _formatVariantPrice: function (variant) {
        var val = variant.display_incl_vat ? variant.default_price_incl : variant.default_price;
        if (!val) return '\u2014';
        return window.BoBedrag.bedrag(parseFloat(val));
      },

      _formatPriceValue: function (value) {
        if (!value) return '\u2014';
        return window.BoBedrag.bedrag(parseFloat(value));
      },

      _vatPercent: function (price) {
        var incl = parseFloat(price.price_incl);
        var excl = parseFloat(price.price_excl);
        if (!excl || excl === 0) return 0;
        return Math.round(((incl / excl) - 1) * 100);
      },

      _categoryNames: function (product) {
        if (!product.category_ids || product.category_ids.length === 0) return [];
        var cats = this.categories;
        return product.category_ids.map(function (catId) {
          var cat = cats.find(function (c) { return c.id === catId; });
          return cat ? cat.name : '';
        }).filter(function (n) { return n; });
      },

      _availabilityText: function (product) {
        var parts = [];
        // Weekday restriction
        if (product.available_days && product.available_days.length > 0 && product.available_days.length < 7) {
          var days = product.available_days.map(function (d) { return d >= 1 && d <= 7 ? weekdagKort(d % 7) : ''; });
          parts.push(days.join(' '));
        }
        // Seasonal restriction
        if (product.available_from || product.available_until) {
          var from = product.available_from ? this._formatDate(product.available_from) : '';
          var until = product.available_until ? this._formatDate(product.available_until) : '';
          if (from && until) {
            parts.push(from + ' – ' + until);
          } else if (from) {
            parts.push(zin(gettext('vanaf %(datum)s'), { datum: from }));
          } else if (until) {
            parts.push(zin(gettext('t/m %(datum)s'), { datum: until }));
          }
        }
        return parts.join(' · ');
      },

      // Verkooplimieten (cap-icoontje in de lijst). Nul is een aantal
      // (0 = uitverkocht), dus op null checken, nooit op falsy.
      _hasCapacityLimit: function (product) {
        if (product.daily_capacity != null || product.weekly_capacity != null) return true;
        if (product.period_limits && product.period_limits.length > 0) return true;
        return !!(product.capacity_overrides && product.capacity_overrides.length > 0);
      },

      _capacityTip: function (product) {
        var self = this;
        var parts = [];
        if (product.daily_capacity != null) parts.push(zin(gettext('Daglimiet %(aantal)s'), { aantal: product.daily_capacity }));
        if (product.weekly_capacity != null) parts.push(zin(gettext('Weeklimiet %(aantal)s'), { aantal: product.weekly_capacity }));
        (product.period_limits || []).forEach(function (pl) {
          parts.push(zin(gettext('Periode %(van)s t/m %(tot)s: %(aantal)s'), {
            van: self._formatDate(pl.start_date), tot: self._formatDate(pl.end_date), aantal: pl.capacity
          }));
        });
        (product.capacity_overrides || []).forEach(function (co) {
          parts.push(zin(gettext('%(dag)s %(datum)s: %(aantal)s'), {
            dag: self._weekdayShort(co.date), datum: self._formatDate(co.date), aantal: co.capacity
          }));
        });
        return parts.join(' - ');
      },

      _weekdayShort: function (dateStr) {
        return weekdagKort(new Date(dateStr).getDay());
      },

      // Eén status per product (de stip in de Status-kolom):
      // 'active' = te koop, online + balie | 'kassa' = alleen aan de balie |
      // 'unavailable' = actief maar geen enkele prijs te koop | 'inactive' = uit.
      _productStatus: function (product) {
        if (!product.is_active) return 'inactive';
        var prices = product.prices || [];
        if (!prices.some(function (p) { return p.is_available; })) return 'unavailable';
        if (product.kassa_only) return 'kassa';
        return 'active';
      },

      _statusClass: function (product) {
        var s = this._productStatus(product);
        return { 'is-live': s === 'active', 'is-kassa': s === 'kassa' };
      },

      _statusTip: function (product) {
        var s = this._productStatus(product);
        if (s === 'active') return gettext('Actief - online en aan de balie');
        if (s === 'kassa') return gettext('Alleen kassa - niet in de webshop');
        if (s === 'unavailable') return gettext('Niet te koop - geen enkele prijs te koop');
        return gettext('Inactief');
      },

      _statusRank: function (product) {
        var s = this._productStatus(product);
        if (s === 'active') return 0;
        if (s === 'kassa') return 1;
        if (s === 'unavailable') return 2;
        return 3;
      },

      _formatDate: function (dateStr) {
        if (!dateStr) return '';
        var d = new Date(dateStr);
        return datumKort(d);
      },

      _timeAgo: function (dateStr) {
        if (!dateStr) return '';
        var now = new Date();
        var date = new Date(dateStr);
        var diff = Math.floor((now - date) / 1000);
        if (diff < 60) return gettext('zojuist');
        if (diff < 3600) {
          var minuten = Math.floor(diff / 60);
          return zin(ngettext('%(aantal)s min geleden', '%(aantal)s min geleden', minuten), { aantal: minuten });
        }
        if (diff < 86400) {
          var uren = Math.floor(diff / 3600);
          return zin(ngettext('%(aantal)s uur geleden', '%(aantal)s uur geleden', uren), { aantal: uren });
        }
        var days = Math.floor(diff / 86400);
        if (days === 1) return gettext('gisteren');
        if (days < 30) return zin(ngettext('%(aantal)s dagen geleden', '%(aantal)s dagen geleden', days), { aantal: days });
        return date.toLocaleDateString(locale, { day: 'numeric', month: 'short' });
      },

      _changelogText: function (entry) {
        if (entry.action === 'created') return gettext('Aangemaakt');
        if (entry.action === 'archived') return gettext('Gearchiveerd');
        if (entry.action === 'restored') return gettext('Hersteld');
        if (entry.action === 'duplicated') return gettext('Gedupliceerd');
        if (entry.action === 'updated' && entry.changes) {
          var keys = Object.keys(entry.changes);
          if (keys.length === 0) return gettext('Bijgewerkt');
          var parts = [];
          for (var i = 0; i < keys.length && i < 2; i++) {
            var change = entry.changes[keys[i]];
            if (change && change.old !== undefined && change.new !== undefined) {
              parts.push(zin(gettext('%(sleutel)s: %(oud)s → %(nieuw)s'), { sleutel: keys[i], oud: change.old, nieuw: change.new }));
            } else {
              parts.push(zin(gettext('%(sleutel)s gewijzigd'), { sleutel: keys[i] }));
            }
          }
          if (keys.length > 2) parts.push(zin(gettext('+%(aantal)s meer'), { aantal: keys.length - 2 }));
          return parts.join(', ');
        }
        return gettext('Bijgewerkt');
      },

      _csrfToken: function () {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? match[1] : '';
      }
};

export { HelpersMixin };
