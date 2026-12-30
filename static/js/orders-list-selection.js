/**
 * Orders List — selectie + bulk-acties
 *
 * Wordt via Object.assign in ordersListController (orders-list.js) gemengd; elke
 * methode draait met de controller als `this` (deelt selectedIds/items/...).
 * Bulk-status loopt via /orders/api/bulk-status/; de buitendeur-guards
 * (selectedHasTerminal e.d.) staan in orders-list.js, de transition-guard in
 * de API is het vangnet.
 */
(function () {
// Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
window.ordersListSelection = {
  // ═══════════════════════════════════════════════════════════════
  // SELECTION
  // ═══════════════════════════════════════════════════════════════

  isSelected: function (id) {
    return this.selectedIds.indexOf(id) !== -1;
  },

  toggleSelect: function (id) {
    var idx = this.selectedIds.indexOf(id);
    if (idx === -1) {
      this.selectedIds.push(id);
    } else {
      this.selectedIds.splice(idx, 1);
    }
  },

  selectableItems: function () {
    return this.items ? this.items.filter(function (item) { return item.can_select; }) : [];
  },

  allSelected: function () {
    var selectable = this.selectableItems();
    return selectable.length > 0 && selectable.every(function (item) {
      return this.selectedIds.indexOf(item.id) !== -1;
    }.bind(this));
  },

  toggleSelectAll: function () {
    if (this.allSelected()) {
      this.selectedIds = [];
    } else {
      this.selectedIds = this.selectableItems().map(function (item) { return item.id; });
    }
  },

  clearSelection: function () {
    this.selectedIds = [];
  },

  // ═══════════════════════════════════════════════════════════════
  // BULK ACTIONS via /orders/api/bulk-status/
  // ═══════════════════════════════════════════════════════════════

  _callBulkStatus: function (orderIds, action, successMsg) {
    var self = this;
    if (this.bulkLoading) return;
    this.bulkLoading = true;

    fetch('/orders/api/bulk-status/', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': this._getCsrfToken(),
        'X-Requested-With': 'XMLHttpRequest'
      },
      credentials: 'same-origin',
      body: JSON.stringify({ order_ids: orderIds, action: action })
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (data.updated > 0) {
          var msg = zin(successMsg, { aantal: data.updated });
          if (data.emails_sent > 0) msg += ' — ' + zin(gettext('%(aantal)s mail(s) verstuurd'), { aantal: data.emails_sent });
          showToast('success', msg);
        }
        if (data.errors && data.errors.length > 0) {
          showToast('warning', zin(gettext('%(aantal)s order(s) konden niet worden bijgewerkt'), { aantal: data.errors.length }));
        }
        if (data.needs_settlement && data.needs_settlement.length > 0) {
          self.settleOptions = data.settlement_options || [];
          self.settleRows = data.needs_settlement.map(function (rij) {
            return Object.assign({ keuze: '', busy: false }, rij);
          });
        }
        self.selectedIds = [];
        self._suppressPush = true;
        self.offset = 0;
        self.fetchItems();
      })
      .catch(function () {
        showToast('error', gettext('Verbinding mislukt'));
      })
      .finally(function () {
        self.bulkLoading = false;
      });
  },

  bulkKlaar: function () {
    var ids = this.selectedIds.slice();
    if (ids.length === 0) return;
    var self = this;
    var items = this.items;
    var post = ids.map(function (id) {
      return items.find(function (i) { return i.id === id; });
    }).filter(function (item) { return item && item.is_post; });
    // Alleen wat nu echt als ingepakt gemeld wordt (open en nog niet ingepakt) telt mee.
    var teMelden = post.filter(function (item) {
      return item.verzend && item.verzend.acties.indexOf('ingepakt') !== -1;
    });
    var perPost = teMelden.length;
    var metMail = teMelden.filter(function (item) { return item.verzend.ingepakt_mail; }).length;
    var overig = ids.length - post.length;
    var desc = overig > 0
      ? zin(gettext('%(aantal)s bestelling(en) als klaar markeren? Klanten ontvangen een bevestigingsmail.'), { aantal: overig })
      : '';
    if (perPost > 0) {
      desc += (desc ? ' ' : '') + (metMail
        ? zin(gettext('%(aantal)s bestelling(en) per post worden gemeld als ingepakt; %(mail)s daarvan krijgen de ingepakt-mail.'), { aantal: perPost, mail: metMail })
        : zin(gettext('%(aantal)s bestelling(en) per post worden gemeld als ingepakt, zonder mail.'), { aantal: perPost }));
    }
    showConfirm({
      title: gettext('Klaar melden'),
      desc: desc,
      confirmText: gettext('Ja, klaar melden'),
      onConfirm: function () {
        self._callBulkStatus(ids, 'klaar', gettext('%(aantal)s bestelling(en) op klaar gezet'));
      }
    });
  },

  bulkVerzenden: function () {
    var ids = this.selectedIds.slice();
    var shippingIds = [];
    var items = this.items;
    ids.forEach(function (id) {
      var item = items.find(function (i) { return i.id === id; });
      if (item && item.status === 'ready_shipping' && !item.is_post) shippingIds.push(id);
    });
    if (shippingIds.length === 0) return;
    var self = this;
    showConfirm({
      title: gettext('Verzenden'),
      desc: zin(gettext('%(aantal)s bestelling(en) als verzonden markeren?'), { aantal: shippingIds.length }),
      confirmText: gettext('Ja, verzenden'),
      onConfirm: function () {
        self._callBulkStatus(shippingIds, 'verzenden', gettext('%(aantal)s bestelling(en) als verzonden gemarkeerd'));
      }
    });
  },

  singleKlaar: function (orderId) {
    var self = this;
    showConfirm({
      title: gettext('Klaar melden'),
      desc: gettext('Bestelling als klaar markeren? De klant ontvangt een bevestigingsmail.'),
      confirmText: gettext('Ja, klaar melden'),
      onConfirm: function () {
        self._callBulkStatus([orderId], 'klaar', gettext('Bestelling op klaar gezet'));
      }
    });
  },

  singleVerzenden: function (orderId) {
    var self = this;
    showConfirm({
      title: gettext('Verzenden'),
      desc: gettext('Bestelling als verzonden markeren?'),
      confirmText: gettext('Ja, verzenden'),
      onConfirm: function () {
        self._callBulkStatus([orderId], 'verzenden', gettext('Bestelling als verzonden gemarkeerd'));
      }
    });
  },

  bulkVoltooien: function () {
    var ids = this.selectedIds.slice();
    var completableIds = [];
    var items = this.items;
    ids.forEach(function (id) {
      var item = items.find(function (i) { return i.id === id; });
      if (item && (item.status === 'processing' || item.status === 'ready_pickup' || item.status === 'ready_shipping')) {
        completableIds.push(id);
      }
    });
    if (completableIds.length === 0) return;
    var self = this;
    showConfirm({
      title: gettext('Voltooien'),
      desc: zin(gettext('%(aantal)s bestelling(en) als afgerond markeren?'), { aantal: completableIds.length }),
      confirmText: gettext('Ja, voltooien'),
      onConfirm: function () {
        self._callBulkStatus(completableIds, 'voltooien', gettext('%(aantal)s bestelling(en) afgerond'));
      }
    });
  },

  // Afrekenkeuze voor één rij uit het lijstje onder 'Voltooien'
  // (docs/features/afrekenkeuze-bij-afronden.md). De server legt vast en rondt af.
  settleRow: function (rij) {
    if (!rij.keuze || rij.busy) return;
    var self = this;
    rij.busy = true;
    fetch('/orders/api/settle/', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': this._getCsrfToken(),
        'X-Requested-With': 'XMLHttpRequest'
      },
      credentials: 'same-origin',
      body: JSON.stringify({ order_id: rij.id, choice: rij.keuze })
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) {
          showToast('error', data.error || gettext('Verbinding mislukt'));
          return;
        }
        self.settleRows = self.settleRows.filter(function (r) { return r.id !== rij.id; });
        showToast('success', zin(gettext('%(aantal)s bestelling(en) afgerond'), { aantal: 1 }));
        self._suppressPush = true;
        self.fetchItems();
      })
      .catch(function () {
        showToast('error', gettext('Verbinding mislukt'));
      })
      .finally(function () {
        rij.busy = false;
      });
  },

  bulkPakbon: function () {
    var ids = this.selectedIds.slice();
    if (ids.length === 0) return;
    var url = '/orders/packing-slips/batch/?order_ids=' + encodeURIComponent(ids.join(',')) + '&format=pdf';
    window.open(url, '_blank', 'noopener,noreferrer');
  },

  _getCsrfToken: function () {
    var el = document.querySelector('[name=csrfmiddlewaretoken]');
    if (el) return el.value;
    var match = document.cookie.match(/csrftoken=([^;]+)/);
    return match ? match[1] : '';
  }
};
})();
