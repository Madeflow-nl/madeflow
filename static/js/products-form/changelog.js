// @ts-nocheck
/* changelog mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext, ngettext, zin, locale } from './taal.js';

var ChangelogMixin = {
      toggleChangelog: function () {
        this.changelogOpen = !this.changelogOpen;
        if (this.changelogOpen && !this.changelogLoaded) {
          this.loadChangelog();
        }
      },

      loadChangelog: function () {
        var self = this;
        var id = this.productId || this.product.id;
        if (!id) return;
        fetch('/api/products/manage/' + id + '/changelog/', {
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            self.changelog = data.slice(0, 10);
            self.changelogLoaded = true;
          })
          .catch(function () {
            showToast('error', gettext('Geschiedenis laden mislukt'));
          });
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
};

export { ChangelogMixin };
