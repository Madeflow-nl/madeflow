/**
 * Toast Notifications — Alpine.js store
 *
 * Usage:
 *   showToast('success', 'Order opgeslagen')
 *   showToast('success', 'Verwijderd', { undo: function() { restore(id); } })
 *   showToast('error', 'Mislukt', { duration: 8000 })
 *
 * Types: success, error, warning, info
 *
 * The toast container is rendered in base.html via x-for over $store.toast.items.
 * Each toast auto-dismisses after its type-specific duration, with hover pause support.
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroep voor de extractie; zonder catalogus blijft het Nederlands.
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  var DURATIONS = {
    success: 3000,
    error: 5000,
    warning: 4000,
    info: 3000,
  };
  var UNDO_DURATION = 5000;
  var DISMISS_TRANSITION = 300;

  Alpine.store('toast', {
    items: [],
    _timers: {},

    show: function (type, message, options) {
      var opts = options || {};
      var id = Date.now() + Math.random();
      var hasUndo = typeof opts.undo === 'function';
      var duration = opts.duration || (hasUndo ? UNDO_DURATION : DURATIONS[type] || 3000);

      this.items.push({
        id: id,
        type: type,
        message: message,
        visible: false,
        dismissing: false,
        hasUndo: hasUndo,
        _undoFn: hasUndo ? opts.undo : null,
      });

      // Trigger enter animation on next tick (after DOM render)
      var self = this;
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          var item = self.items.find(function (t) {
            return t.id === id;
          });
          if (item) item.visible = true;
          self._startTimer(id, duration);
        });
      });
    },

    undo: function (id) {
      var item = this.items.find(function (t) {
        return t.id === id;
      });
      if (!item || !item._undoFn) return;

      var callback = item._undoFn;
      this.dismiss(id);

      try {
        callback();
      } catch (e) {
        // silently ignore undo errors
      }

      var self = this;
      // Small delay so dismiss animation plays before new toast
      setTimeout(function () {
        self.show('success', gettext('Ongedaan gemaakt'));
      }, DISMISS_TRANSITION + 50);
    },

    dismiss: function (id) {
      var item = this.items.find(function (t) {
        return t.id === id;
      });
      if (!item || item.dismissing) return;
      item.dismissing = true;
      item.visible = false;
      this._clearTimer(id);

      var self = this;
      setTimeout(function () {
        self.items = self.items.filter(function (t) {
          return t.id !== id;
        });
      }, DISMISS_TRANSITION);
    },

    pauseTimer: function (id) {
      this._clearTimer(id);
    },

    resumeTimer: function (id) {
      var item = this.items.find(function (t) {
        return t.id === id;
      });
      if (!item) return;
      var hasUndo = item.hasUndo;
      var duration = hasUndo ? UNDO_DURATION : DURATIONS[item.type] || 3000;
      this._startTimer(id, duration);
    },

    _startTimer: function (id, duration) {
      this._clearTimer(id);
      var self = this;
      this._timers[id] = setTimeout(function () {
        self.dismiss(id);
      }, duration);
    },

    _clearTimer: function (id) {
      if (this._timers[id]) {
        clearTimeout(this._timers[id]);
        delete this._timers[id];
      }
    },
  });
});

// Backward compatibility
window.showToast = function (type, message, options) {
  Alpine.store('toast').show(type, message, options);
};
