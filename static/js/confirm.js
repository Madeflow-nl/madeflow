/**
 * Confirm Dialog — Alpine.js store
 *
 * Usage: showConfirm({ title, desc, confirmText, onConfirm })
 * Optional: cancelText (default: "Annuleren"), danger (default: false)
 *
 * The dialog markup is rendered in base.html via Alpine directives.
 * Supports focus trap, Escape key, overlay click, and focus restore.
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  Alpine.store('confirm', {
    open: false,
    title: '',
    desc: '',
    confirmText: gettext('Bevestigen'),
    cancelText: gettext('Annuleren'),
    danger: false,
    inputLabel: '',
    inputPlaceholder: '',
    inputValue: '',
    _onConfirm: null,
    _triggerElement: null,

    show: function (opts) {
      if (!opts || typeof opts !== 'object') return;
      // Require at least a title or onConfirm to prevent empty dialogs
      if (!opts.title && !opts.onConfirm) return;
      this._triggerElement = document.activeElement;
      this.title = opts.title || gettext('Weet je het zeker?');
      this.desc = opts.desc || '';
      this.confirmText = opts.confirmText || gettext('Bevestigen');
      this.cancelText = opts.cancelText || gettext('Annuleren');
      this.danger = opts.danger || false;
      this.inputLabel = opts.inputLabel || '';
      this.inputPlaceholder = opts.inputPlaceholder || '';
      this.inputValue = '';
      this._onConfirm = opts.onConfirm || null;
      this.open = true;
    },

    confirm: function () {
      var callback = this._onConfirm;
      var value = this.inputValue;
      this.close();
      if (typeof callback === 'function') callback(value);
    },

    close: function () {
      this.open = false;
      this.title = '';
      this.desc = '';
      this.inputLabel = '';
      this.inputPlaceholder = '';
      this.inputValue = '';
      this._onConfirm = null;
      // Focus restore
      if (this._triggerElement && this._triggerElement.focus) {
        this._triggerElement.focus();
      }
      this._triggerElement = null;
    },
  });
});

// Backward compatibility
window.showConfirm = function (opts) {
  Alpine.store('confirm').show(opts);
};
