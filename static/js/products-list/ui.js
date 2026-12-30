// @ts-nocheck
/* ui mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

var UiMixin = {
      switchTab: function (tab) {
        this.tab = tab;
        this.selectedIds = [];
        this.expandedParents = [];
        this.closeQuickView();
        window.location.hash = tab === 'active' ? '' : tab;
        if (tab === 'categorieen') {
          if (!this.catLoaded) this.fetchCategories();
        } else if (tab === 'keuzelijsten') {
          window.dispatchEvent(new CustomEvent('keuzelijsten-open'));
        } else {
          this.fetchProducts();
        }
      },

      // ── Search ───────────────────────────────────────────

      toggleSearch: function () {
        this.isSearching = !this.isSearching;
        this.showSortPopover = false;
        if (this.isSearching) {
          var self = this;
          this.$nextTick(function () {
            if (self.$refs.searchInput) self.$refs.searchInput.focus();
          });
        } else {
          this.search = '';
          this.fetchProducts();
        }
      },

      onSearch: function () {
        var self = this;
        clearTimeout(this._searchTimeout);
        this._searchTimeout = setTimeout(function () {
          self.fetchProducts();
        }, 300);
      },

      // ── Sort ─────────────────────────────────────────────

      sort: function (field, dir) {
        this.sortField = field;
        this.sortDir = dir;
        this.showSortPopover = false;
      },

      sortColumn: function (field) {
        if (this.sortField === field) {
          this.sortDir = this.sortDir === 'asc' ? 'desc' : 'asc';
        } else {
          this.sortField = field;
          this.sortDir = 'asc';
        }
      },
};

export { UiMixin };
