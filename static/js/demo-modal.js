/**
 * Demo Modal — Alpine.js store
 *
 * Two modes:
 *   Text:  Alpine.store('demoModal').open({ title, body, buttons })
 *   PDF:   Alpine.store('demoModal').openPdf({ title, pdfUrl, body, buttons })
 *
 * buttons: array of { label, href?, action?, style: 'primary'|'secondary' }
 *   - href  : navigates to URL
 *   - action: callback function
 *   - if neither: closes modal
 *
 * Markup is rendered in base.html via Alpine directives.
 */
document.addEventListener('alpine:init', function () {
  Alpine.store('demoModal', {
    open: false,
    mode: 'text',       // 'text' | 'pdf'
    title: '',
    body: '',
    pdfUrl: '',
    buttons: [],
    _triggerElement: null,
    _onClose: null,

    /**
     * Open modal in text mode.
     */
    show: function (opts) {
      if (!opts || typeof opts !== 'object') return;
      this._triggerElement = document.activeElement;
      this._onClose = opts.onClose || null;
      this.mode = 'text';
      this.title = opts.title || '';
      this.body = opts.body || '';
      this.pdfUrl = '';
      this.buttons = opts.buttons || [];
      this.open = true;
    },

    /**
     * Open modal in PDF mode.
     */
    showPdf: function (opts) {
      if (!opts || typeof opts !== 'object') return;
      if (!opts.pdfUrl) return;
      this._triggerElement = document.activeElement;
      this._onClose = opts.onClose || null;
      this.mode = 'pdf';
      this.title = opts.title || '';
      this.body = opts.body || '';
      var url = opts.pdfUrl;
      this.pdfUrl = url + (url.indexOf('#') === -1 ? '#toolbar=0' : '&toolbar=0');
      this.buttons = opts.buttons || [];
      this.open = true;
    },

    /**
     * Print the embedded PDF via the iframe.
     */
    printPdf: function () {
      var iframe = document.getElementById('demo-modal-pdf');
      if (iframe && iframe.contentWindow) {
        try {
          iframe.contentWindow.print();
        } catch (e) {
          // Cross-origin or PDF plugin restriction — open in new tab instead
          window.open(this.pdfUrl, '_blank');
        }
      }
    },

    /**
     * Handle button click.
     */
    handleButton: function (btn) {
      if (btn.href) {
        if (btn.target === '_self' || btn.href.startsWith('/')) {
          window.location.href = btn.href;
        } else {
          window.open(btn.href, '_blank', 'noopener,noreferrer');
        }
        return;
      }
      if (typeof btn.action === 'function') {
        btn.action();
        return;
      }
      this.close();
    },

    /**
     * Close modal and restore focus.
     */
    close: function () {
      var cb = this._onClose;
      this.open = false;
      this.title = '';
      this.body = '';
      this.pdfUrl = '';
      this.buttons = [];
      this.mode = 'text';
      this._onClose = null;
      if (this._triggerElement && this._triggerElement.focus) {
        this._triggerElement.focus();
      }
      this._triggerElement = null;
      if (typeof cb === 'function') cb();
    },
  });
});

/* Global helpers for convenience */
window.demoModal = function (opts) {
  Alpine.store('demoModal').show(opts);
};
window.demoModalPdf = function (opts) {
  Alpine.store('demoModal').showPdf(opts);
};
