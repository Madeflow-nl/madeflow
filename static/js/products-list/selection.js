// @ts-nocheck
/* selection mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

var SelectionMixin = {
      toggleSelect: function (id) {
        var idx = this.selectedIds.indexOf(id);
        if (idx === -1) {
          this.selectedIds.push(id);
        } else {
          this.selectedIds.splice(idx, 1);
        }
      },

      selectAll: function (event) {
        if (event.target.checked) {
          this.selectedIds = this.filteredProducts.map(function (p) { return p.id; });
        } else {
          this.selectedIds = [];
        }
      },

      isSelected: function (id) {
        return this.selectedIds.indexOf(id) !== -1;
      },

      // selectedCount getter zit in state.js (Object.assign ondersteunt geen getter-mixing)

      // ── Variant expand/collapse ──────────────────────────

      toggleExpand: function (productId) {
        var idx = this.expandedParents.indexOf(productId);
        if (idx === -1) {
          this.expandedParents.push(productId);
        } else {
          this.expandedParents.splice(idx, 1);
        }
      },

      isExpanded: function (productId) {
        return this.expandedParents.indexOf(productId) !== -1;
      },
};

export { SelectionMixin };
