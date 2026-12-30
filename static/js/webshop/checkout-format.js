// Presentatie van checkoutbedragen; laden vóór checkout.js. Safari 14.
window.CheckoutFormat = {
    formatPrice: function (amount) {
        var vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(amount));
        if (vreemd) return vreemd;
        return new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' }).format(amount);
    }
};
