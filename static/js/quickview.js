/**
 * QuickView — Alpine.js store
 *
 * Manages the slide-in QuickView panel for order summaries.
 * Provides prev/next navigation, focus management, and keyboard shortcuts.
 *
 * The panel markup is in base.html (Alpine-driven via $store.quickview).
 * Content is loaded via AJAX from /orders/<id>/quickview/.
 * Header is parsed from server HTML to populate the shell's title + badge.
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
  Alpine.store('quickview', {
    isOpen: false,
    html: '',
    title: '',
    badgeClass: '',
    badgeText: '',
    orderId: null,
    orderIds: [],
    currentIndex: -1,
    _previousActiveElement: null,

    get hasPrev() {
      return this.currentIndex > 0;
    },

    get hasNext() {
      return this.currentIndex < this.orderIds.length - 1;
    },

    get counter() {
      if (this.orderIds.length <= 1) return '';
      return (this.currentIndex + 1) + ' / ' + this.orderIds.length;
    },

    show: function (orderId, orderIds) {
      this.orderIds = orderIds || [orderId];
      this.currentIndex = this.orderIds.indexOf(orderId);
      if (this.currentIndex === -1) {
        this.currentIndex = 0;
        this.orderIds = [orderId];
      }
      this._previousActiveElement = document.activeElement;
      this.isOpen = true;
      this._loadOrder(orderId);
    },

    close: function () {
      this.isOpen = false;
      this.html = '';
      this.title = '';
      this.badgeClass = '';
      this.badgeText = '';
      this.orderId = null;
      if (this._previousActiveElement && this._previousActiveElement.focus) {
        this._previousActiveElement.focus();
      }
      this._previousActiveElement = null;
    },

    next: function () {
      if (this.currentIndex < this.orderIds.length - 1) {
        this.currentIndex++;
        this._loadOrder(this.orderIds[this.currentIndex]);
      }
    },

    prev: function () {
      if (this.currentIndex > 0) {
        this.currentIndex--;
        this._loadOrder(this.orderIds[this.currentIndex]);
      }
    },

    handlePanelClick: function (e) {
      if (e.target.closest('.quickview-close')) {
        this.close();
      } else if (e.target.closest('.quickview-prev')) {
        this.prev();
      } else if (e.target.closest('.quickview-next')) {
        this.next();
      } else if (e.target.closest('.qv-ready-btn')) {
        var btn = e.target.closest('.qv-ready-btn');
        this._confirmMarkReady(btn.dataset.orderId, btn.dataset.newStatus);
      }
    },

    // Verzendformulieren in de snelweergave (kaart Verzending, data-qv-ajax): via AJAX, daarna
    // snelweergave en lijst verversen. Een inline bevestiging die "Annuleren" krijgt, zet
    // defaultPrevented; dan doen we niets.
    handlePanelSubmit: function (e) {
      var form = e.target.closest('form[data-qv-ajax]');
      if (!form || e.defaultPrevented) return;
      e.preventDefault();
      var self = this;
      fetch(form.action, {
        method: 'POST',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin',
        body: new FormData(form)
      })
        .then(function (r) { return r.json(); })
        .then(function (result) {
          var reden = '';
          Object.keys(result.rijen || {}).forEach(function (id) { reden = reden || result.rijen[id].reden; });
          var melding = reden || result.message || (result.success ? gettext('Bijgewerkt.') : gettext('Dat lukte niet.'));
          showToast(result.success && !reden ? 'success' : 'error', melding);
          self._loadOrder(self.orderId);
          window.dispatchEvent(new CustomEvent('verzend:bijgewerkt'));
        })
        .catch(function () { showToast('error', gettext('Verbinding mislukt')); });
    },

    _confirmMarkReady: function (orderId, newStatus) {
      var self = this;
      var isPickup = newStatus === 'ready_pickup';
      showConfirm({
        title: isPickup ? gettext('Klaar voor afhaal') : gettext('Klaar voor verzending'),
        desc: isPickup
          ? gettext('Weet je zeker dat je deze bestelling als klaar wilt markeren? De klant ontvangt een email.')
          : gettext('Weet je zeker dat je deze bestelling als verzonden wilt markeren? De klant ontvangt een email.'),
        confirmText: gettext('Ja, markeren'),
        onConfirm: function () {
          self._postStatusUpdate(orderId, newStatus);
        }
      });
    },

    _postStatusUpdate: function (orderId, newStatus) {
      var self = this;
      var csrfToken = document.querySelector('[name=csrfmiddlewaretoken]');
      if (!csrfToken) csrfToken = document.querySelector('meta[name="csrf-token"]');
      var token = csrfToken ? (csrfToken.value || csrfToken.content) : '';

      var data = new URLSearchParams();
      data.append('order_ids', orderId);
      data.append('new_status', newStatus);

      fetch('/orders/bulk-update-status/', {
        method: 'POST',
        headers: {
          'X-Requested-With': 'XMLHttpRequest',
          'Content-Type': 'application/x-www-form-urlencoded',
          'X-CSRFToken': token
        },
        credentials: 'same-origin',
        body: data.toString()
      })
        .then(function (r) { return r.json(); })
        .then(function (result) {
          if (result.success) {
            showToast('success', result.message || gettext('Status bijgewerkt'));
            self._loadOrder(orderId);
          } else {
            showToast('error', result.message || gettext('Er ging iets mis'));
          }
        })
        .catch(function () {
          showToast('error', gettext('Verbinding mislukt'));
        });
    },

    _loadOrder: function (orderId) {
      var self = this;
      self.orderId = orderId;
      fetch('/orders/' + orderId + '/quickview/')
        .then(function (resp) {
          if (!resp.ok) throw new Error('HTTP ' + resp.status);
          return resp.text();
        })
        .then(function (html) {
          self._parseAndSetContent(html, orderId);
          self._focusCloseButton();
        })
        .catch(function (err) {
          self.title = '';
          self.badgeClass = '';
          self.badgeText = '';
          self.orderId = null;
          self.html =
            '<div class="quickview-error">' +
            zin(gettext('Kon order niet laden: %(fout)s'), { fout: err.message }) +
            '</div>';
        });
    },

    _parseAndSetContent: function (html, orderId) {
      var temp = document.createElement('div');
      temp.innerHTML = html;

      // Extract title + badge from .quickview-header
      var header = temp.querySelector('.quickview-header');
      if (header) {
        var strong = header.querySelector('strong');
        this.title = strong ? strong.textContent.trim() : zin(gettext('Order #%(nummer)s'), { nummer: orderId });
        var badge = header.querySelector('[class*="badge"]');
        if (badge) {
          this.badgeText = badge.textContent.trim();
          var cls = badge.className;
          var m = cls.match(/badge-([\w-]+)/);
          if (m) {
            // Map status to badge class — moet syncen met core/constants.py STATUS_BADGE_CLASSES
            var map = {
              pending: 'accent', processing: 'warning',
              ready_pickup: 'success-light', ready_shipping: 'success-light',
              completed: 'success', cancelled: 'danger'
            };
            this.badgeClass = map[m[1]] || m[1];
          }
        } else {
          this.badgeClass = '';
          this.badgeText = '';
        }
        header.remove();
      }

      // Remove nav placeholder (shell has its own nav)
      var nav = temp.querySelector('.quickview-nav');
      if (nav) nav.remove();

      this.html = temp.innerHTML;
    },

    _focusCloseButton: function () {
      requestAnimationFrame(function () {
        var panel = document.querySelector('.quickview-panel');
        if (!panel) return;
        var closeBtn = panel.querySelector('.quickview-close');
        if (closeBtn) closeBtn.focus();
      });
    },
  });
});

// Backward compat: orders-list.js and dashboard.js call window.quickview.open()
window.quickview = {
  open: function (orderId, orderIds) {
    Alpine.store('quickview').show(orderId, orderIds);
  },
  close: function () {
    Alpine.store('quickview').close();
  },
  isOpen: function () {
    return Alpine.store('quickview').isOpen;
  },
};
