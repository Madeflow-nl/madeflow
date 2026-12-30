// @ts-nocheck
/* menu mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

var MenuMixin = {
      openMenu: function (id) {
        this.openMenuId = this.openMenuId === id ? null : id;
      },

      closeMenu: function () {
        this.openMenuId = null;
      },

      // ── Action sheet (mobile) ────────────────────────────

      openActionSheet: function (product) {
        this.asProduct = product;
        this.asOpen = true;
      },

      closeActionSheet: function () {
        this.asOpen = false;
        this.asProduct = null;
      },
};

export { MenuMixin };
