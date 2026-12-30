/**
 * Order Create Controller — Alpine.js component
 *
 * Manages the POS/kassa page: product picker with variants & options,
 * customer autocomplete, order lines, and form submission.
 *
 * Fetches product and category data from POS API endpoints on init.
 * Submit goes via the existing form POST mechanism with order_lines_json
 * hidden field — now including selected_option_ids.
 *
 * Usage: <div x-data="orderCreate"> ... </div>
 */

/**
 * Format a number as EUR currency string. Wordt gebruikt door de
 * order-summary in order_create.html voor `line.lineTotal`. De
 * gedeelde productPicker heeft een eigen formatPrice; beide geven in de
 * backoffice de notatie van het filter `bedrag` (NL-23a). Alleen weergave.
 */
function formatPrice(amount) {
    return window.BoBedrag.bedrag(amount);
}

document.addEventListener('alpine:init', function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands (BO04T068).
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

    Alpine.data('orderCreate', function () {
        return {
            // ── Products & filtering ──────────────────────────────
            // R5c: state verhuisd naar productPicker() Alpine factory in
            // static/js/product-picker.js. De picker dispatcht
            // 'product-picker:add' bij Toevoegen-klik; deze caller vangt
            // dat op met addToCart(detail).

            // ── Order lines ───────────────────────────────────────
            orderLines: [],

            // ── Customer ──────────────────────────────────────────
            customer: null,
            customerQuery: '',
            customerResults: [],
            customerLoading: false,
            showNewCustomer: false,
            newCustomer: { name: '', email: '', phone: '' },
            existingMatches: [],

            // ── Order meta ────────────────────────────────────────
            customerType: 'existing',
            pickupDate: '',
            pickupLocation: '',
            fulfilmentType: 'pickup',
            paymentMethod: 'not_paid',
            wantsInvoice: false,
            // Stil invoeren: bestelling die al geleverd is, de klant hoeft geen
            // bevestiging meer. Default false = wel mailen.
            suppressConfirmation: false,
            notes: '',

            // ── Eigen verkooppunt (customerType 'intern') ─────────
            // Bestellen voor de eigen markt of tweede winkel: geen geld, het
            // voorstel van vorige week vult de regels, de ruimte per product
            // geeft de oranje regel. Zie docs/features/eigen-verkooppunten.md.
            eigenVerkooppunt: '',
            voorstelGevuld: false,
            _voorstelSpoor: '',
            interneRuimte: {},
            _internVraag: 0,
            _ruimteTimer: null,
            _eigenVerkooppunten: [],

            // ── Server-provided data (from json_script tags) ──────
            _pickupLocations: [],
            _paymentMethods: [],

            // ── Vrije regel: incl/excl-btw van de prijscategorie voor de modal-hint ──
            _priceCategoryIncl: {},

            // ── UI state ──────────────────────────────────────────
            submitting: false,
            // Cap-overschrijding: de server-gerenderde modal zet dit bij een
            // geweigerde POST op true (x-init in de partial). Hoort bewust bij
            // dit component en niet bij een geneste x-data, anders wijst $root
            // niet meer naar de pagina.
            capacityModalOpen: false,

            // ═══════════════════════════════════════════════════════
            // GETTERS
            // ═══════════════════════════════════════════════════════

            _isProductAvailable: function (product, dateStr) {
                var d = new Date(dateStr);
                // JS getDay: 0=Sun, convert to ISO: 1=Mon..7=Sun
                var isoDay = d.getDay() === 0 ? 7 : d.getDay();

                if (product.available_from && dateStr < product.available_from) return false;
                if (product.available_until && dateStr > product.available_until) return false;
                if (product.available_days && product.available_days.length > 0) {
                    if (product.available_days.indexOf(isoDay) === -1) return false;
                }
                return true;
            },

            /** Sum of all order line totals. */
            get orderTotal() {
                var sum = 0;
                for (var i = 0; i < this.orderLines.length; i++) {
                    sum += this.orderLines[i].lineTotal;
                }
                return sum;
            },

            /** Number of order lines. */
            get orderLineCount() {
                return this.orderLines.length;
            },

            /** Active price category slug based on selected customer. */
            get activePriceCategory() {
                if (this.customer && this.customer.price_category_slug) {
                    return this.customer.price_category_slug;
                }
                return 'retail';
            },

            /**
             * Of de actieve prijscategorie incl. btw toont (B2C). Stuurt het
             * bedrag-label van de vrije regel; default true (retail/B2C).
             */
            get activeInclVat() {
                return this._priceCategoryIncl[this.activePriceCategory] !== false;
            },

            /** E-mailadres waar het betaalverzoek heen gaat (voor het contextblok). */
            get paymentTargetEmail() {
                if (this.customerType === 'new') return this.newCustomer.email || '';
                return this.customer ? (this.customer.email || '') : '';
            },

            /**
             * Zin van het betaalverzoek-contextblok met het e-mailadres in een span.
             * `fmt` is de vertaalde zin met %(email)s; het adres gaat via textContent
             * (dus geescaped) in de span.
             */
            betaalverzoekHtml: function (fmt, vervanging) {
                var span = document.createElement('span');
                span.className = 'to';
                span.textContent = this.paymentTargetEmail || vervanging;
                return fmt.replace('%(email)s', span.outerHTML);
            },

            /** Naam van het gekozen eigen verkooppunt ('' als er geen is). */
            get puntNaam() {
                var id = String(this.eigenVerkooppunt);
                var punt = this._eigenVerkooppunten.find(function (p) { return String(p.id) === id; });
                return punt ? punt.name : '';
            },

            /** Aantal stuks in de bestelling (de interne bestelling kent geen geld). */
            get aantalStuks() {
                return this.orderLines.reduce(function (som, l) { return som + l.qty; }, 0);
            },

            /** Whether the form can be submitted. */
            get canSubmit() {
                if (this.orderLines.length === 0 || this.submitting) return false;
                if (this.customerType === 'intern') return !!this.eigenVerkooppunt && !!this.pickupDate;
                if (this.customerType === 'new') {
                    return !!this.newCustomer.name && !!this.newCustomer.email;
                }
                // Counter orders: customer is optional (system customer used as fallback)
                if (this.fulfilmentType === 'counter') return true;
                return !!this.customer;
            },

            // ═══════════════════════════════════════════════════════
            // LIFECYCLE
            // ═══════════════════════════════════════════════════════

            init: function () {
                var self = this;

                // Read server-provided data from window globals (set in template)
                if (window.POS_PICKUP_LOCATIONS) this._pickupLocations = window.POS_PICKUP_LOCATIONS;
                if (window.POS_PAYMENT_METHODS) this._paymentMethods = window.POS_PAYMENT_METHODS;
                if (window.POS_PRICE_CATEGORY_INCL) this._priceCategoryIncl = window.POS_PRICE_CATEGORY_INCL;
                if (window.POS_EIGEN_VERKOOPPUNTEN) this._eigenVerkooppunten = window.POS_EIGEN_VERKOOPPUNTEN;

                // Initialize pickup date from date input min attribute
                var dateInput = this.$root.querySelector('input[type="date"]');
                if (dateInput && dateInput.value) this.pickupDate = dateInput.value;

                // Watch orderLines for changes and sync hidden field
                this.$watch('orderLines', function () {
                    self.updateOrderLinesJson();
                });

                // Herstel ingevoerde state na een afgewezen POST (server
                // re-render). De server geeft de snapshot terug via json_script;
                // bij een lege/kapotte blob gebeurt er niets (fail-safe).
                this._restoreSubmittedState();

                // Eigen verkooppunt: pas na het herstel kijken, zodat een
                // teruggekaatste bestelling niet door het voorstel wordt overschreven.
                ['customerType', 'eigenVerkooppunt', 'pickupDate'].forEach(function (veld) {
                    self.$watch(veld, function () { self._haalVoorstel(true); });
                });
                this.$watch('orderLines', function () { self._ruimteLater(); });
                if (this.customerType === 'intern') this._haalVoorstel(false);

                // Geweigerd omdat de nieuwe klant al bestaat: toon direct de
                // "Deze klant bestaat al"-suggestie, zodat "Gebruik deze klant"
                // de bestelling (mandje blijft staan) in één klik afmaakt.
                if (this.customerType === 'new' && (this.newCustomer.email || '').trim()) {
                    this.checkExisting('email');
                }

                // R5c: bij customer-wissel verandert activePriceCategory
                // automatisch (getter) en de productPicker leest dat
                // reactief via priceCategoryFn. Nieuwe toevoegingen
                // krijgen direct de juiste prijs. Bestaande orderLines
                // behouden hun stored unitPrice (geen automatische
                // herberekening meer — als dat nodig is, regel verwijderen
                // en opnieuw toevoegen).
            },

            // ═══════════════════════════════════════════════════════
            // CATEGORY & PRODUCT PICKER
            // ═══════════════════════════════════════════════════════

            /**
             * Handler voor `product-picker:add` event uit de gedeelde
             * productPicker (R5c). Payload:
             *   { productId, qty, variantId, optionIds,
             *     product, variant, options, unitPrice }
             *
             * Names/prices uit het event-detail; geen lookup nodig in deze
             * scope (productPicker heeft al alle product-data).
             */
            addToCart: function (detail) {
                if (!detail) return;
                // Vrije verkoop (Diversen-modal): product-loze regel, eigen pad.
                if (detail.isFree) { this._addFreeToCart(detail); return; }
                if (!detail.productId || !detail.qty) return;
                var qty = detail.qty;
                var variantId = detail.variantId || null;
                var variantName = (detail.variant && detail.variant.name) || '';
                var optionIds = detail.optionIds || [];
                var optionNames = (detail.options || []).map(function (o) { return o.name; });
                var unitPrice = detail.unitPrice || 0;
                var productName = (detail.product && detail.product.name) || '';
                var customText = (detail.customText || '').trim();
                var imageUrl = detail.imageUrl || null;

                // Merge-sleutel bevat custom_text: dezelfde taart met een andere
                // tekst is een aparte regel (anders zou de tweede tekst verdwijnen).
                var existingIdx = this._findMatchingLineIndex(detail.productId, variantId, optionIds, customText);
                if (existingIdx !== -1) {
                    var existing = this.orderLines[existingIdx];
                    existing.qty += qty;
                    existing.lineTotal = existing.unitPrice * existing.qty;
                } else {
                    this.orderLines.push({
                        productId: detail.productId,
                        productName: productName,
                        variantId: variantId,
                        variantName: variantName,
                        optionIds: optionIds.slice(),
                        optionNames: optionNames,
                        customText: customText,
                        imageUrl: imageUrl,
                        qty: qty,
                        unitPrice: unitPrice,
                        lineTotal: unitPrice * qty
                    });
                }
                showToast('success', zin(gettext('%(aantal)sx %(product)s toegevoegd'), { aantal: qty, product: productName }));
            },

            /** Gedeelde %(naam)s-vervanging, ook voor de template. */
            zin: zin,

            // ═══════════════════════════════════════════════════════
            // EIGEN VERKOOPPUNT
            // ═══════════════════════════════════════════════════════

            /** Derde Klant-knop: bestellen voor een eigen verkooppunt. */
            kiesIntern: function () {
                if (!this.eigenVerkooppunt && this._eigenVerkooppunten.length) {
                    this.eigenVerkooppunt = String(this._eigenVerkooppunten[0].id);
                }
                // Een interne bestelling is altijd afhalen op het punt; zo blijft
                // ook de datum zichtbaar (die verdwijnt bij Toonbank).
                this.fulfilmentType = 'pickup';
                this.customerType = 'intern';
            },

            /** Regel −/+ in de rechterkolom; op nul gaat de regel weg. */
            wijzigAantal: function (index, delta) {
                var line = this.orderLines[index];
                if (!line) return;
                line.qty += delta;
                if (line.qty <= 0) { this.orderLines.splice(index, 1); return; }
                line.lineTotal = line.unitPrice * line.qty;
            },

            /** "Leegmaken": het voorstel weg, zelf invullen. */
            leegmaken: function () {
                this.orderLines = [];
                this.voorstelGevuld = false;
            },

            /**
             * Haal voorstel en ruimte op. Met ``vul`` worden de regels vervangen
             * door het voorstel, maar alleen als ze leeg zijn of nog precies zo
             * uit een voorstel kwamen: eigen invoer blijft staan. Een trager antwoord op
             * een oudere vraag telt niet.
             */
            _haalVoorstel: function (vul) {
                var self = this;
                if (this.customerType !== 'intern' || !this.eigenVerkooppunt || !this.pickupDate) return;
                var vraag = ++this._internVraag;
                var params = new URLSearchParams({ punt: this.eigenVerkooppunt, datum: this.pickupDate });
                this.orderLines.forEach(function (l) {
                    if (!l.isFree) params.append('product', l.variantId || l.productId);
                });
                fetch('/orders/api/interne-voorstel/?' + params.toString(), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) {
                        if (!r.ok) throw new Error('HTTP ' + r.status);
                        return r.json();
                    })
                    .then(function (data) {
                        if (vraag !== self._internVraag) return;
                        self.interneRuimte = data.ruimte || {};
                        if (vul && (self.orderLines.length === 0 || self._nogHetVoorstel())) {
                            self._vulVoorstel(data.voorstel || []);
                        }
                    })
                    .catch(function () {
                        showToast('danger', gettext('Voorstel van vorige week ophalen mislukt'));
                    });
            },

            _vulVoorstel: function (voorstel) {
                this.orderLines = voorstel.map(function (v) {
                    return {
                        productId: v.product_id, productName: v.naam, variantId: null, variantName: '',
                        optionIds: [], optionNames: [], customText: '', imageUrl: null,
                        qty: v.aantal, unitPrice: 0, lineTotal: 0
                    };
                });
                this.voorstelGevuld = voorstel.length > 0;
                this._voorstelSpoor = this._spoor();
            },

            /**
             * Staan de regels nog precies zoals het voorstel ze invulde? Dan mag
             * een andere dag of punt ze vervangen; na een eigen wijziging (-/+,
             * tegel, weghalen) niet meer.
             */
            _nogHetVoorstel: function () {
                return this.voorstelGevuld && this._spoor() === this._voorstelSpoor;
            },

            _spoor: function () {
                return JSON.stringify(this.orderLines.map(function (l) {
                    return [l.productId, l.variantId, l.qty, !!l.isFree];
                }));
            },

            /** Ruimte opnieuw na een wijziging in de regels (kort uitgesteld). */
            _ruimteLater: function () {
                var self = this;
                if (this.customerType !== 'intern') return;
                clearTimeout(this._ruimteTimer);
                this._ruimteTimer = setTimeout(function () { self._haalVoorstel(false); }, 300);
            },

            /** Oranje regel: hoeveel er boven het deeg of het maximum uitkomt. */
            teVeelTekst: function (line) {
                var id = line.variantId || line.productId;
                var r = this.interneRuimte[String(id)];
                if (!r || r.nog === null || r.nog === undefined) return '';
                var totaal = 0;
                this.orderLines.forEach(function (l) {
                    if ((l.variantId || l.productId) === id) totaal += l.qty;
                });
                var teveel = totaal - r.nog;
                if (teveel <= 0) return '';
                if (r.deeg_vast) {
                    return zin(gettext('Het deeg ligt vast: %(aantal)s %(product)s moet je er zelf nog bij bakken.'),
                        { aantal: teveel, product: line.productName });
                }
                if (r.deegpot) {
                    return zin(gettext('%(aantal)s meer dan er in het deeg past; mag wel, de webshop verkoopt dan niets meer'),
                        { aantal: teveel });
                }
                return zin(gettext('%(aantal)s meer dan je maximum; mag wel, de webshop verkoopt dan niets meer'),
                    { aantal: teveel });
            },

            /** Remove an order line by index. */
            removeOrderLine: function (index) {
                this.orderLines.splice(index, 1);
            },

            /**
             * Sync order lines to the hidden form field.
             * Called via $watch on orderLines.
             */
            updateOrderLinesJson: function () {
                var el = this.$root.querySelector('[name="order_lines_json"]');
                if (!el) return;

                el.value = JSON.stringify(this.orderLines.map(function (l) {
                    if (l.isFree) {
                        // Vrije regel: bedrag + aantal + tarief-bron (preset OF vat).
                        // De ontbrekende sleutel valt weg via JSON.stringify; de
                        // server leest preset_id/vat_category_id + quantity los.
                        return {
                            free_amount: l.freeAmount,
                            quantity: l.qty,
                            preset_id: l.presetId || undefined,
                            vat_category_id: l.vatCategoryId || undefined,
                            description: l.description || ''
                        };
                    }
                    return {
                        product_id: l.variantId || l.productId,
                        quantity: l.qty,
                        selected_option_ids: l.optionIds,
                        // Lege tekst valt weg via JSON.stringify (undefined-sleutel);
                        // de service is het cap-vangnet, de fee snapshot server-side.
                        custom_text: (l.customText && l.customText.trim()) || undefined
                    };
                }));
            },

            /**
             * Vrije regel uit de Diversen-modal in het mandje. Payload-detail:
             *   { isFree, freeAmount, qty, presetId, vatCategoryId, description, productName }
             * Het bedrag volgt de order incl/excl (de server interpreteert het zo);
             * `lineTotal` is het ingevoerde bedrag x aantal (client-preview).
             * Lege optie-velden: de mandje-template doet line.optionNames.join().
             */
            _addFreeToCart: function (detail) {
                var amount = parseFloat(detail.freeAmount) || 0;
                var qty = detail.qty || 1;
                if (amount <= 0) return;
                var label = detail.productName || gettext('Losse verkoop');
                this.orderLines.push({
                    isFree: true,
                    productId: null,
                    productName: label,
                    description: detail.description || '',
                    freeAmount: amount.toFixed(2),
                    presetId: detail.presetId != null ? detail.presetId : null,
                    vatCategoryId: detail.vatCategoryId != null ? detail.vatCategoryId : null,
                    optionNames: [],
                    qty: qty,
                    unitPrice: amount,
                    lineTotal: amount * qty
                });
                showToast('success', zin(gettext('%(product)s toegevoegd'), { product: label }));
            },

            // ═══════════════════════════════════════════════════════
            // CUSTOMER AUTOCOMPLETE
            // ═══════════════════════════════════════════════════════

            /** Search customers via API (debounce handled by Alpine @input.debounce). */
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
                    .then(function (r) {
                        if (!r.ok) throw new Error('HTTP ' + r.status);
                        return r.json();
                    })
                    .then(function (data) {
                        self.customerResults = data.results || [];
                    })
                    .catch(function () {
                        showToast('danger', gettext('Klant zoeken mislukt'));
                    })
                    .finally(function () {
                        self.customerLoading = false;
                    });
            },

            /**
             * Select a customer from search results.
             * @param {Object} c - Customer object from API
             */
            selectCustomer: function (c) {
                this.customer = c;
                this.customerResults = [];
                this.customerQuery = '';

                // Set hidden field for form POST
                var el = this.$root.querySelector('[name="existing_customer"]');
                if (el) el.value = c.id;
            },

            /** Clear selected customer. */
            clearCustomer: function () {
                this.customer = null;
                this.customerQuery = '';

                var el = this.$root.querySelector('[name="existing_customer"]');
                if (el) el.value = '';
            },

            /** Kaal abonnee-nummer (cijfers na 06/+31/0031), spiegel van
             *  core/phone.py::normalize_phone, zodat 06.../+31.../0031... matchen. */
            _phoneDigits: function (v) {
                var d = (v || '').replace(/\D/g, '');
                if (d.indexOf('0031') === 0) return d.slice(4);
                if (d.indexOf('31') === 0 && d.length >= 11) return d.slice(2);
                if (d.indexOf('0') === 0) return d.slice(1);
                return d;
            },

            /**
             * Live check of het ingetypte nieuwe-klant-e-mailadres OF telefoon al
             * bestaat. Hergebruikt de zoek-API en toont de bestaande klant(en)
             * waarvan dit veld het BEGIN is (prefix): e-mail case-insensitief,
             * telefoon op het kale abonnee-nummer. Eén nummer/e-mail kan bij
             * meerdere klanten horen (gezin, zaak) -> dan tonen we ze allemaal als
             * lijst zodat de bakker de juiste kiest (max 5). Raakt customerResults
             * niet (dat voedt de zoek-dropdown). De server-voordeur weigert apart op
             * het VOLLEDIGE e-mailadres (DB-constraint), die blijft exact.
             * @param {'email'|'phone'} kind
             */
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
                    .then(function (r) {
                        if (!r.ok) throw new Error('HTTP ' + r.status);
                        return r.json();
                    })
                    .then(function (data) {
                        var matches = (data.results || []).filter(function (c) {
                            if (kind === 'phone') {
                                return self._phoneDigits(c.phone).indexOf(needle) === 0;
                            }
                            return (c.email || '').toLowerCase().indexOf(needle) === 0;
                        });
                        self.existingMatches = matches.slice(0, 5);
                    })
                    .catch(function () {
                        // Stil: de server-voordeur blijft de dubbele e-mail alsnog
                        // netjes afvangen bij verzenden.
                        self.existingMatches = [];
                    });
            },

            /**
             * Schakel over naar de bestaande klant uit de live-suggestie.
             * @param {Object} c - Customer object van de zoek-API
             */
            useExistingCustomer: function (c) {
                this.customerType = 'existing';
                this.selectCustomer(c);
                this.newCustomer = { name: '', email: '', phone: '' };
                this.existingMatches = [];
            },

            // ═══════════════════════════════════════════════════════
            // FORM SUBMIT
            // ═══════════════════════════════════════════════════════

            /** Submit the order via existing form POST. */
            submitOrder: function () {
                this.submitting = true;
                this.updateOrderLinesJson();
                this._serializeRestoreState();

                var form = this.$root.querySelector('form');
                if (form) form.submit();
            },

            /**
             * "Toch doorzetten" uit de capacity-modal: zet de override-vlag en
             * stuur exact dezelfde bestelling nog een keer in. De cart staat op
             * dat moment al hersteld uit pos_restore_state, dus submitOrder()
             * heeft verder niets extra's nodig.
             *
             * De vlag gaat rechtstreeks in het verborgen veld (niet via een
             * Alpine-binding): form.submit() volgt direct, en die mag niet op een
             * volgende render wachten. Zelfde patroon als order_lines_json.
             */
            confirmCapacityOverride: function () {
                var el = this.$root.querySelector('[name="allow_capacity_override"]');
                if (el) el.value = '1';
                this.submitOrder();
            },

            /**
             * Snapshot de volledige invoer-state naar het hidden veld
             * pos_restore_state, zodat de server hem bij een aanmaak-fout kan
             * terugkaatsen voor herstel. Re-display only; create_order gebruikt
             * alleen order_lines_json (ids+aantallen).
             */
            _serializeRestoreState: function () {
                var el = this.$root.querySelector('[name="pos_restore_state"]');
                if (!el) return;
                el.value = JSON.stringify({
                    orderLines: this.orderLines,
                    customer: this.customer,
                    customerType: this.customerType,
                    newCustomer: this.newCustomer,
                    fulfilmentType: this.fulfilmentType,
                    pickupDate: this.pickupDate,
                    pickupLocation: this.pickupLocation,
                    paymentMethod: this.paymentMethod,
                    wantsInvoice: this.wantsInvoice,
                    suppressConfirmation: this.suppressConfirmation,
                    notes: this.notes,
                    eigenVerkooppunt: this.eigenVerkooppunt,
                    voorstelGevuld: this.voorstelGevuld
                });
            },

            /** Herstel de state uit de json_script-blob (na afgewezen POST). */
            _restoreSubmittedState: function () {
                var node = document.getElementById('pos-restore-state');
                if (!node) return;
                var r;
                try {
                    r = JSON.parse(node.textContent);
                } catch (e) {
                    return;
                }
                if (!r || typeof r !== 'object') return;

                if (Array.isArray(r.orderLines)) this.orderLines = r.orderLines;
                if (r.customer) this.customer = r.customer;
                if (r.customerType) this.customerType = r.customerType;
                if (r.newCustomer) this.newCustomer = r.newCustomer;
                if (r.fulfilmentType) this.fulfilmentType = r.fulfilmentType;
                if (r.pickupDate) this.pickupDate = r.pickupDate;
                if (r.pickupLocation) this.pickupLocation = r.pickupLocation;
                if (r.paymentMethod) this.paymentMethod = r.paymentMethod;
                if (typeof r.wantsInvoice === 'boolean') this.wantsInvoice = r.wantsInvoice;
                if (typeof r.suppressConfirmation === 'boolean') {
                    this.suppressConfirmation = r.suppressConfirmation;
                }
                if (typeof r.notes === 'string') this.notes = r.notes;
                if (r.eigenVerkooppunt) this.eigenVerkooppunt = String(r.eigenVerkooppunt);
                if (typeof r.voorstelGevuld === 'boolean') this.voorstelGevuld = r.voorstelGevuld;

                // Sync het ids+aantallen-veld zodat een volgende submit klopt.
                this.updateOrderLinesJson();
            },

            // ═══════════════════════════════════════════════════════
            // OPTION TOGGLE HELPER
            // ═══════════════════════════════════════════════════════

            /** Toggle an option id in selectedOptions array. */
            toggleOption: function (optionId) {
                var idx = this.selectedOptions.indexOf(optionId);
                if (idx === -1) {
                    this.selectedOptions.push(optionId);
                } else {
                    this.selectedOptions.splice(idx, 1);
                }
            },

            // ═══════════════════════════════════════════════════════
            // PRICE HELPERS (PRIVATE)
            // ═══════════════════════════════════════════════════════

            /**
             * Totaal aantal van productId in de cart (alle varianten +
             * opties samen). Door productPicker aangeroepen voor de
             * "aantal × "-badge rechtsboven in de tile.
             */
            qtyInCart: function (productId) {
                var total = 0;
                for (var i = 0; i < this.orderLines.length; i++) {
                    if (this.orderLines[i].productId === productId) {
                        total += this.orderLines[i].qty;
                    }
                }
                return total;
            },

            /**
             * Find an existing order line with identical product, variant and option set.
             * Option comparison is order-independent.
             */
            _findMatchingLineIndex: function (productId, variantId, optionIds, customText) {
                var targetOpts = (optionIds || []).slice().sort().join(',');
                var targetText = (customText || '').trim();
                for (var i = 0; i < this.orderLines.length; i++) {
                    var line = this.orderLines[i];
                    if (line.productId !== productId) continue;
                    if ((line.variantId || null) !== (variantId || null)) continue;
                    if ((line.customText || '') !== targetText) continue;
                    var lineOpts = (line.optionIds || []).slice().sort().join(',');
                    if (lineOpts === targetOpts) return i;
                }
                return -1;
            },

            // ═══════════════════════════════════════════════════════
            // CSRF HELPER
            // ═══════════════════════════════════════════════════════

            _getCsrfToken: function () {
                var el = this.$root.querySelector('[name=csrfmiddlewaretoken]');
                if (el) return el.value;
                var match = document.cookie.match(/csrftoken=([^;]+)/);
                return match ? match[1] : '';
            }
        };
    });
});
