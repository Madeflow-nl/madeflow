// @ts-nocheck
/* fields mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

var FieldsMixin = {
      addTag: function () {
        var tag = this.tagInput.trim();
        if (tag && this.product.tags.indexOf(tag) === -1) {
          this.product.tags.push(tag);
        }
        this.tagInput = '';
      },

      removeTag: function (idx) {
        this.product.tags.splice(idx, 1);
      },

      // ── Beschikbaarheid ──────────────────────────────────────

      _initAvailabilityMode: function () {
        var hasFrom = !!this.product.available_from;
        var hasUntil = !!this.product.available_until;
        var hasDays = this.product.available_days.length > 0;

        if (hasFrom || hasUntil) {
          this.availabilityMode = 'season';
          this.seasonDaysEnabled = hasDays;
        } else if (hasDays) {
          this.availabilityMode = 'days';
        } else {
          this.availabilityMode = 'always';
        }
      },

      setAvailabilityMode: function (mode) {
        this.availabilityMode = mode;
        if (mode === 'always') {
          this.product.available_from = '';
          this.product.available_until = '';
          this.product.available_days = [];
          this.seasonDaysEnabled = false;
        } else if (mode === 'days') {
          this.product.available_from = '';
          this.product.available_until = '';
        } else if (mode === 'season') {
          if (!this.seasonDaysEnabled) {
            this.product.available_days = [];
          }
        }
      },

      toggleDay: function (dayNumber) {
        var idx = this.product.available_days.indexOf(dayNumber);
        if (idx === -1) {
          this.product.available_days.push(dayNumber);
          this.product.available_days.sort();
        } else {
          this.product.available_days.splice(idx, 1);
        }
      },

      // ── Eenmalige periode-limieten ─────────────────────────

      addPeriodLimit: function () {
        this.product.period_limits.push({ start_date: '', end_date: '', capacity: null });
      },

      removePeriodLimit: function (idx) {
        this.product.period_limits.splice(idx, 1);
      },

      // availabilityStatusText getter zit in state.js (Object.assign ondersteunt geen getter-mixing)


      // ── Categories ─────────────────────────────────────────

      toggleCategory: function (catId) {
        var idx = this.product.category_ids.indexOf(catId);
        if (idx === -1) {
          this.product.category_ids.push(catId);
        } else {
          this.product.category_ids.splice(idx, 1);
        }
      },

      isCategorySelected: function (catId) {
        return this.product.category_ids.indexOf(catId) !== -1;
      },
};

export { FieldsMixin };
