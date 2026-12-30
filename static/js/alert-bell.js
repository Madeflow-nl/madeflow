/**
 * Alert Bell — Alpine.js component
 *
 * Bell icon with badge + dropdown for unread alerts.
 *
 * Usage: <div x-data="alertBell" data-alert-count="3"> ... </div>
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (a, b, n) { return n === 1 ? a : b; };
  const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
  const DATUMTAAL = { nl: 'nl-NL', en: 'en-GB', de: 'de-DE', fr: 'fr-FR' };

  Alpine.data('alertBell', function () {
    return {
      alerts: [],
      open: false,
      loading: false,
      count: 0,
      _fetched: false,

      init: function () {
        this.count = parseInt(this.$el.dataset.alertCount || '0', 10);
      },

      toggle: function () {
        if (!this.open && !this._fetched) {
          this._fetch();
        }
        this.open = !this.open;
      },

      close: function () {
        this.open = false;
      },

      markRead: function (alert) {
        var self = this;
        // Systeem-gestuurde alerts (dismissible === false) sluiten alleen wanneer
        // hun onderliggende toestand is opgelost. Wegklikken zou de melding
        // verbergen terwijl de actie nog openstaat: dus wel doorklikken naar de
        // herstel-pagina, niet als gelezen markeren. (Backend weigert het ook.)
        if (alert.dismissible === false) {
          if (alert.link) {
            window.location.href = alert.link;
          }
          return;
        }
        fetch('/api/alerts/' + alert.id + '/read/', {
          method: 'POST',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin'
        }).then(function () {
          self.alerts = self.alerts.filter(function (a) { return a.id !== alert.id; });
          self.count = Math.max(0, self.count - 1);
          if (alert.link) {
            window.location.href = alert.link;
          }
        });
      },

      syncAll: function (alert) {
        var self = this;
        if (!alert.related_object_id) return;
        var btn = event.currentTarget;
        btn.disabled = true;
        btn.textContent = gettext('Bezig…');
        fetch('/recipes/api/recipes/' + alert.related_object_id + '/sync-all-products/', {
          method: 'POST',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin'
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data.error) {
              btn.textContent = gettext('Fout');
              return;
            }
            self.alerts = self.alerts.filter(function (a) { return a.id !== alert.id; });
            self.count = Math.max(0, self.count - 1);
            btn.textContent = zin(
              ngettext('%(aantal)s product(en) gesynchroniseerd', '%(aantal)s product(en) gesynchroniseerd', data.synced_count),
              { aantal: data.synced_count }
            );
          })
          .catch(function () {
            btn.textContent = gettext('Fout');
          });
      },

      markAllRead: function () {
        var self = this;
        fetch('/api/alerts/read-all/', {
          method: 'POST',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin'
        }).then(function () {
          self.alerts = [];
          self.count = 0;
        });
      },

      timeAgo: function (isoString) {
        var diff = (Date.now() - new Date(isoString).getTime()) / 1000;
        if (diff < 60) return gettext('zojuist');
        if (diff < 3600) {
          var minuten = Math.floor(diff / 60);
          return zin(ngettext('%(aantal)s min geleden', '%(aantal)s min geleden', minuten), { aantal: minuten });
        }
        if (diff < 86400) {
          var uren = Math.floor(diff / 3600);
          return zin(ngettext('%(aantal)s uur geleden', '%(aantal)s uur geleden', uren), { aantal: uren });
        }
        if (diff < 604800) {
          var dagen = Math.floor(diff / 86400);
          return zin(ngettext('%(aantal)s dag(en) geleden', '%(aantal)s dag(en) geleden', dagen), { aantal: dagen });
        }
        var taal = (document.documentElement.getAttribute('lang') || 'nl').slice(0, 2);
        return new Date(isoString).toLocaleDateString(DATUMTAAL[taal] || 'nl-NL');
      },

      _fetch: function () {
        var self = this;
        this.loading = true;
        fetch('/api/alerts/unread/', { credentials: 'same-origin' })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            self.alerts = data;
            self.count = data.length;
            self._fetched = true;
          })
          .finally(function () { self.loading = false; });
      },

      _csrfToken: function () {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? match[1] : '';
      }
    };
  });
});
