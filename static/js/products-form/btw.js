// @ts-nocheck
/* btw mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

var BtwMixin = {
      // btwRate getter zit in state.js (Object.assign ondersteunt geen getter-mixing)

      calcFromIncl: function (idx) {
        // Werk alleen het excl-veld bij (komma-notatie); laat het getypte incl-veld staan.
        var rate = this.btwRate;
        var incl = parseFloat(String(this.prices[idx].price_incl || '').replace(',', '.')) || 0;
        var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
        this.prices[idx].price_excl = excl.toFixed(2).replace('.', ',');
      },

      calcFromExcl: function (idx) {
        var rate = this.btwRate;
        var excl = parseFloat(String(this.prices[idx].price_excl || '').replace(',', '.')) || 0;
        this.prices[idx].price_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace('.', ',');
      },

      recalcAllPrices: function () {
        for (var i = 0; i < this.prices.length; i++) {
          if (this.prices[i].price_incl) {
            this.calcFromIncl(i);
          }
        }
      },

      /** Auto-calc option excl from incl input. */
      calcOptionFromIncl: function (idx) {
        var opt = this.options[idx];
        opt.price_adjustment_incl = String(opt.price_adjustment_incl || '').replace(',', '.');
        var rate = this.btwRate;
        var incl = parseFloat(opt.price_adjustment_incl) || 0;
        opt.price_adjustment = rate > 0
          ? (Math.round(incl / (1 + rate) * 100) / 100).toFixed(2).replace('.', ',')
          : incl.toFixed(2).replace('.', ',');
      },

      /** Auto-calc option incl from excl input. */
      calcOptionFromExcl: function (idx) {
        var opt = this.options[idx];
        opt.price_adjustment = String(opt.price_adjustment || '').replace(',', '.');
        var rate = this.btwRate;
        var excl = parseFloat(opt.price_adjustment) || 0;
        opt.price_adjustment_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace('.', ',');
        opt.price_adjustment = excl.toFixed(2).replace('.', ',');
      },
};

export { BtwMixin };
