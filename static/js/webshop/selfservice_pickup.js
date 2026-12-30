// =============================================================
// Self-service ophaalpunt-QR — grab-and-go tap-lijst Alpine-component
//
// Geladen via <script src> in templates/webshop/selfservice_pickup.html
// ({% block extra_js %}). Safari 14 baseline: geen optional chaining (?.) /
// nullish coalescing (??); crypto.randomUUID met fallback.
//
// Catalogus uit /ophaalpunt/producten/: de webshop-catalogus (prijs server-side,
// default-categorie voor een anonieme klant) minus de categorieen die de bakker
// van het ophaalpunt weert. Mandje in-memory (geen localStorage,
// geen botsing met de webshop-cart). Per afreken-poging een client-side
// idempotency_key (de statische QR draagt er geen). POST naar de COMMIT_4-view
// /ophaalpunt/afrekenen/, daarna redirect naar Mollie.
// =============================================================

document.addEventListener('alpine:init', function () {
    // Meldingen in de paginataal via de JS-catalogus (49T036); zonder catalogus NL.
    function gettext(s) {
        return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
    }

    Alpine.data('ophaalpunt', function () {
        return {
            products: [],
            qty: {},
            email: '',
            loading: true,
            error: false,
            submitting: false,
            idemKey: '',
            toastMessage: '',
            toastVisible: false,
            toastTimer: null,

            init: function () {
                this.load();
            },

            load: function () {
                var self = this;
                fetch('/ophaalpunt/producten/', { headers: { Accept: 'application/json' } })
                    .then(function (r) {
                        if (!r.ok) { throw new Error('catalog'); }
                        return r.json();
                    })
                    .then(function (data) {
                        var list = (data && data.products) ? data.products : data;
                        if (!Array.isArray(list)) { list = []; }
                        // Een regel per variant (per_variant.js): nooit het hoofdproduct sturen.
                        self.products = window.perVariantCatalogus(
                            list.filter(function (p) { return p && p.id; })
                        );
                        self.loading = false;
                    })
                    .catch(function () {
                        self.loading = false;
                        self.error = true;
                    });
            },

            count: function (id) {
                return this.qty[id] || 0;
            },

            // Toevoegen (rij-tik of de +): één erbij + een toast.
            add: function (p) {
                this.qty[p.id] = (this.qty[p.id] || 0) + 1;
                this.showToast(gettext('%(naam)s toegevoegd').replace('%(naam)s', function () { return p.name; }));
            },

            // Eraf halen met de min (geen toast).
            dec: function (id) {
                if ((this.qty[id] || 0) > 0) {
                    this.qty[id] = this.qty[id] - 1;
                }
            },

            showToast: function (msg) {
                this.toastMessage = msg;
                this.toastVisible = true;
                if (this.toastTimer) { clearTimeout(this.toastTimer); }
                var self = this;
                this.toastTimer = setTimeout(function () {
                    self.toastVisible = false;
                }, 1600);
            },

            get hasItems() {
                var ids = Object.keys(this.qty);
                for (var i = 0; i < ids.length; i++) {
                    if (this.qty[ids[i]] > 0) { return true; }
                }
                return false;
            },

            get total() {
                var sum = 0;
                for (var i = 0; i < this.products.length; i++) {
                    var p = this.products[i];
                    var n = this.qty[p.id] || 0;
                    if (n > 0) { sum += (parseFloat(p.price) || 0) * n; }
                }
                return sum;
            },

            formatPrice: function (v) {
                var vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(v || 0));
                if (vreemd) return vreemd;
                return new Intl.NumberFormat('nl-NL', {
                    style: 'currency',
                    currency: 'EUR'
                }).format(v || 0);
            },

            thumbLetter: function (name) {
                return (name || '?').slice(0, 2);
            },

            _newIdemKey: function () {
                if (window.crypto && typeof crypto.randomUUID === 'function') {
                    return crypto.randomUUID();
                }
                return 'osp-' + Date.now() + '-' + Math.round(Math.random() * 1e9);
            },

            checkout: function () {
                if (!this.hasItems || this.submitting) { return; }
                this.submitting = true;
                // Eén stabiele key per afreken-sessie: een retry hergebruikt dezelfde
                // order (idempotent), geen dubbele verkoop.
                if (!this.idemKey) { this.idemKey = this._newIdemKey(); }

                var lines = [];
                for (var i = 0; i < this.products.length; i++) {
                    var p = this.products[i];
                    var n = this.qty[p.id] || 0;
                    if (n > 0) { lines.push({ product_id: p.id, quantity: n }); }
                }

                var self = this;
                // TurnstileRetry wacht op het token van de botcontrole en herkanst één keer
                // bij een weigering. Zonder dat wachten ging een snelle klant zonder token
                // naar de server en kreeg zes keer 403 (Korenschoof, 21 nov 2026).
                window.TurnstileRetry.postJson('/ophaalpunt/afrekenen/', {
                    lines: lines,
                    receipt_email: this.email || '',
                    idempotency_key: this.idemKey
                })
                    .then(function (r) {
                        return r.json().then(function (d) {
                            return { ok: r.ok, data: d };
                        });
                    })
                    .then(function (res) {
                        if (res.ok && res.data && res.data.checkout_url) {
                            window.location.href = res.data.checkout_url;
                            return;
                        }
                        self.submitting = false;
                        var msg = (res.data && res.data.error)
                            ? res.data.error
                            : gettext('Afrekenen lukte niet. Probeer het opnieuw.');
                        window.alert(msg);
                    })
                    .catch(function () {
                        self.submitting = false;
                        window.alert(gettext('Afrekenen lukte niet. Probeer het opnieuw.'));
                    });
            }
        };
    });
});
