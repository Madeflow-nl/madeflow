/**
 * Kassa "Nieuwe bestelling"-controller — Alpine factory.
 *
 * Order voor LATER (afhalen/bezorgen + datum + klant). Bouwt op dezelfde
 * gedeelde mandje-kern (`window.kassaCartMixin`) als Verkoop — geen
 * duplicatie. Voegt klant-keuze (zoek/nieuw/anoniem), leverings-keuze
 * (afhalen/bezorgen) en de bestel-submit toe.
 *
 * Betaling nu (contant/pin) of later (cod = betaalt bij afhalen). Roept
 * `/api/place-order/` aan, dat `create_order` hergebruikt.
 *
 * Browser-baseline: Safari 14.
 */

window.kassaBestelling = function () {
    var cart = window.kassaCartMixin();
    // Letterlijke gettext-aanroep voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    var ctrl = {
        cartStorageKey: 'kassa_bestelling_cart',

        // ── Klant ─────────────────────────────────────────────
        customerType: 'existing', // existing | new | anonymous
        customerQuery: '',
        customerResults: [],
        customerLoading: false,
        selectedCustomer: null,
        newCustomer: { name: '', email: '', phone: '' },
        existingMatches: [],

        // ── Levering ──────────────────────────────────────────
        fulfilmentType: 'pickup', // pickup | delivery
        pickupDate: '',
        pickupLocation: '',
        pickupTimeStart: '',
        deliveryDate: '',
        address: { address_1: '', postcode: '', city: '' },
        _pickupLocations: [],
        slotOptions: [],
        slotsLoading: false,

        // ── Opmerkingen ───────────────────────────────────────
        notes: '',

        // ── Submit ────────────────────────────────────────────
        payment: 'later', // contant | pin | later
        placing: false,
        placeError: '',
        placed: null, // { order_number }
        _idempotencyKey: null,

        // Bestelling gebruikt de prijscategorie van de gekozen klant.
        get activePriceCategory() {
            if (this.selectedCustomer && this.selectedCustomer.price_category_slug) {
                return this.selectedCustomer.price_category_slug;
            }
            return 'retail';
        },

        get canPlace() {
            if (this.orderLines.length === 0) return false;
            if (this.customerType === 'existing' && !this.selectedCustomer) return false;
            if (this.customerType === 'new' && !(this.newCustomer.name && this.newCustomer.email)) {
                return false;
            }
            if (this.fulfilmentType === 'pickup' && !(this.pickupDate && this.pickupLocation)) {
                return false;
            }
            if (this.fulfilmentType === 'pickup' && this.slotOptions.length > 0 && !this.pickupTimeStart) {
                return false;
            }
            if (this.fulfilmentType === 'delivery') {
                if (!this.deliveryDate) return false;
                if (!(this.address.address_1 && this.address.postcode && this.address.city)) {
                    return false;
                }
            }
            return true;
        },

        init: function () {
            this.loadCart(); // mandje herstellen uit localStorage (overleeft refresh/swipe)
            if (this.initKorting) this.initKorting(); // korting.js: herstellen, mandje volgen
            var node = document.getElementById('kassa-pickup-locations');
            if (node) {
                try {
                    this._pickupLocations = JSON.parse(node.textContent) || [];
                } catch (e) {
                    this._pickupLocations = [];
                }
            }
        },

        // ── Klant zoeken ──────────────────────────────────────
        searchCustomers: function () {
            var self = this;
            if (this.customerQuery.length < 2) {
                this.customerResults = [];
                return;
            }
            this.customerLoading = true;
            fetch('/customers/api/search/?q=' + encodeURIComponent(this.customerQuery), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : { results: [] }; })
                .then(function (data) { self.customerResults = data.results || []; })
                .catch(function () { self.customerResults = []; })
                .finally(function () { self.customerLoading = false; });
        },

        selectCustomer: function (c) {
            this.selectedCustomer = c;
            this.customerResults = [];
            this.customerQuery = '';
        },

        clearCustomer: function () {
            this.selectedCustomer = null;
            this.customerQuery = '';
        },

        // Kaal abonnee-nummer (cijfers na 06/+31/0031), spiegel van
        // core/phone.py::normalize_phone, zodat 06.../+31.../0031... matchen.
        _phoneDigits: function (v) {
            var d = (v || '').replace(/\D/g, '');
            if (d.indexOf('0031') === 0) return d.slice(4);
            if (d.indexOf('31') === 0 && d.length >= 11) return d.slice(2);
            if (d.indexOf('0') === 0) return d.slice(1);
            return d;
        },

        // Live check of het nieuwe-klant-e-mailadres OF telefoon al bestaat.
        // Hergebruikt de zoek-API en toont de bestaande klant(en) waarvan dit veld
        // het BEGIN is (prefix): e-mail case-insensitief, telefoon op het kale
        // abonnee-nummer. Eén nummer/e-mail kan bij meerdere klanten horen ->
        // dan tonen we ze allemaal als lijst (max 5) zodat de cashier de juiste
        // kiest. Raakt customerResults niet. De serializer-voordeur weigert apart
        // op het VOLLEDIGE e-mailadres (DB-constraint), die blijft exact.
        checkExisting: function (kind) {
            var self = this;
            var raw = (kind === 'phone' ? this.newCustomer.phone : this.newCustomer.email) || '';
            var query = raw.trim();
            var needle = kind === 'phone' ? this._phoneDigits(query) : query.toLowerCase();
            if (!needle || (kind === 'phone' && needle.length < 3)) {
                this.existingMatches = [];
                return;
            }
            fetch('/customers/api/search/?q=' + encodeURIComponent(query), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : { results: [] }; })
                .then(function (data) {
                    var matches = (data.results || []).filter(function (c) {
                        if (kind === 'phone') {
                            return self._phoneDigits(c.phone).indexOf(needle) === 0;
                        }
                        return (c.email || '').toLowerCase().indexOf(needle) === 0;
                    });
                    self.existingMatches = matches.slice(0, 5);
                })
                .catch(function () { self.existingMatches = []; });
        },

        // Schakel over naar de bestaande klant uit de live-suggestie.
        useExistingCustomer: function (c) {
            this.customerType = 'existing';
            this.selectCustomer(c);
            this.newCustomer = { name: '', email: '', phone: '' };
            this.existingMatches = [];
        },

        // ── Tijdslot (alleen bij tijdsblokken-aan) ─────────────
        // Haalt de beschikbare sloten op zodra datum + locatie gekozen zijn.
        // Lege lijst (feature uit of geen sloten) -> het tijdslot-veld blijft weg.
        loadSlots: function () {
            this.pickupTimeStart = '';
            this.slotOptions = [];
            if (this.fulfilmentType !== 'pickup' || !this.pickupDate || !this.pickupLocation) {
                return;
            }
            var self = this;
            this.slotsLoading = true;
            fetch('/api/checkout-config/slots/?location_id=' + encodeURIComponent(this.pickupLocation) +
                  '&date=' + encodeURIComponent(this.pickupDate), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : []; })
                .then(function (data) { self.slotOptions = Array.isArray(data) ? data : []; })
                .catch(function () { self.slotOptions = []; })
                .finally(function () { self.slotsLoading = false; });
        },

        // ── Datumkiezer (kassaDatePicker-event) ────────────────
        // De kalender-component (afhaal/bezorg) meldt een gekozen datum; spiegel
        // die naar pickupDate/deliveryDate en herlaad bij afhalen de tijdslots,
        // precies zoals de native <input @change="loadSlots()"> dat deed.
        onDateSelected: function (detail) {
            if (!detail) return;
            if (detail.field === 'delivery') {
                this.deliveryDate = detail.dateStr;
            } else {
                this.pickupDate = detail.dateStr;
                this.loadSlots();
            }
        },

        // ── Bestelling plaatsen ───────────────────────────────
        placeOrder: function () {
            if (this.placing || !this.canPlace) return;
            this.placing = true;
            this.placeError = '';
            if (!this._idempotencyKey) this._idempotencyKey = this._genUuid();
            var self = this;
            var payload = {
                customer_type: this.customerType,
                existing_customer: this.selectedCustomer ? this.selectedCustomer.id : null,
                new_customer_name: this.newCustomer.name,
                new_customer_email: this.newCustomer.email,
                new_customer_phone: this.newCustomer.phone,
                fulfilment_type: this.fulfilmentType,
                pickup_date: this.fulfilmentType === 'pickup' ? this.pickupDate : null,
                pickup_location: this.fulfilmentType === 'pickup' ? this.pickupLocation : null,
                pickup_time_start: this.pickupTimeStart || '',
                delivery_date: this.fulfilmentType === 'delivery' ? this.deliveryDate : null,
                address_1: this.address.address_1,
                postcode: this.address.postcode,
                city: this.address.city,
                notes: this.notes,
                lines: this.cartLinesPayload(),
                payment: this.payment,
                idempotency_key: this._idempotencyKey
            };
            if (this.metKorting) payload = this.metKorting(payload);
            fetch('/api/place-order/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            })
                .then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!res.ok) {
                        self.placeError = self._errText(res.data);
                        // Klant bestaat al: toon de echte reden plus direct de
                        // suggestie met "Gebruik deze klant"; het mandje blijft
                        // staan. De view nest veldfouten onder "detail".
                        var fout = res.data && res.data.detail;
                        if (fout && typeof fout === 'object' && fout.new_customer_email &&
                                self.customerType === 'new') {
                            self.placeError = String([].concat(fout.new_customer_email)[0]);
                            self.checkExisting('email');
                        }
                        return;
                    }
                    self.placed = res.data;
                    self.clearCart(); // mandje + localStorage leeg na geplaatste bestelling
                })
                .catch(function () { self.placeError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.placing = false; });
        },

        newOrder: function () {
            this.clearCart();
            this.customerType = 'existing';
            this.customerQuery = '';
            this.customerResults = [];
            this.selectedCustomer = null;
            this.newCustomer = { name: '', email: '', phone: '' };
            this.existingMatches = [];
            this.fulfilmentType = 'pickup';
            this.pickupDate = '';
            this.pickupLocation = '';
            this.pickupTimeStart = '';
            this.slotOptions = [];
            this.deliveryDate = '';
            this.address = { address_1: '', postcode: '', city: '' };
            this.notes = '';
            this.payment = 'later';
            this.placeError = '';
            this.placed = null;
            this._idempotencyKey = null;
            // De datumkiezer-componenten hebben hun eigen Alpine-scope; reset ze mee.
            window.dispatchEvent(new CustomEvent('kassa-bestelling-reset'));
        },

        /** Begin een schone bestelling als de vorige net is geplaatst (succes-vinkje weg). */
        _resetIfDone: function () {
            if (this.placed) this.newOrder();
        }
    };

    Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl));
    // Korting en actiecode (korting.js): dezelfde tegels en modal als Verkoop.
    if (window.kassaKortingMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaKortingMixin()));
    }
    return cart;
};
