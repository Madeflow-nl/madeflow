document.addEventListener('alpine:init', () => {

    // Boekmodus (checkout-boeking.js); zonder dat script blijft de gewone checkout.
    const withBoeking = window.CheckoutBoeking ? window.CheckoutBoeking.extend : (o) => o;
    // Cadeaucode (checkout-gift-state.js): totaal, knop en payload uit de serverquote.
    const withGift = window.CheckoutGift ? window.CheckoutGift.extendCheckout : (o) => o;
    const withPromo = window.CheckoutPromo ? window.CheckoutPromo.extendCheckout : (o) => o;  // actiecode
    const withPromoCadeau = window.CheckoutPromoCadeau ? window.CheckoutPromoCadeau.extendCheckout : (o) => o;  // deeplink
    const withVerzenden = window.CheckoutVerzenden ? window.CheckoutVerzenden.extend : (o) => o;
    const withUitverkocht = window.CheckoutUitverkocht ? window.CheckoutUitverkocht.extend : (o) => o;  // kaart bij de dag
    const withOpenOrder = window.CheckoutOpenOrder ? window.CheckoutOpenOrder.extend : (o) => o;  // terug uit Mollie
    const withAdres = window.CheckoutAdres ? window.CheckoutAdres.extend : (o) => o;  // postcode + huisnummer bij post
    const withDigitaal = window.CheckoutDigitaal ? window.CheckoutDigitaal.extendCheckout : (o) => o;  // recepten per mail
    const withToeslag = window.CheckoutToeslag ? window.CheckoutToeslag.extend : (o) => o;  // kleine bestelling

    Alpine.data('checkout', (fulfilmentMode, initialData = {}, allowsOnAccount = false, recurringOptions = {}) => withDigitaal(withAdres(withOpenOrder(withUitverkocht(withVerzenden(withBoeking(withPromo(withPromoCadeau(withGift(withToeslag({
        _fulfilmentMode: fulfilmentMode,
        items: [],
        mobileOverviewOpen: false,
        customerName: '',
        customerEmail: '',
        customerPhone: '',
        companyName: '',
        fulfilmentType: fulfilmentMode === 'delivery_only' || initialData.bezorgen_eerst ? 'delivery' : 'pickup',
        paymentMethod: 'mollie',
        paymentMethods: [],
        allPaymentMethods: [],
        paymentConfigLoaded: false,
        paymentEmptiedByRecurring: false,
        allowsOnAccount: allowsOnAccount,
        recurring: window.CheckoutRecurring ? window.CheckoutRecurring.createState(recurringOptions) : null,
        availableDates: [],
        closedDates: [],
        productBlocks: [],
        cartConflict: false,
        pickupLocations: [],
        selectedDate: '',
        selectedLocationId: null,
        availableSlots: [],
        selectedSlot: null,
        slotsLoading: false,
        shippingName: '',
        shippingCompany: '',
        shippingAddress: '',
        shippingPostcode: '',
        shippingCity: '',
        notes: '',
        submitting: false,
        error: null,
        orderResult: null,
        shippingFeePrice: 0,
        shippingFeeVatRate: 0,
        vatRates: {},
        freeShippingThreshold: null,
        minimumOrderAmount: null,
        errors: {},
        touched: {},
        calendarMonth: new Date().getMonth(),
        calendarYear: new Date().getFullYear(),
        monthNames: CalendarUtils.MONTH_NAMES,
        wantInvoice: false,
        differentBilling: false,
        billingName: '',
        billingCompany: '',
        billingAddress: '',
        billingPostcode: '',
        billingCity: '',
        billingVatId: '',
        billingKvkNumber: '',
        formError: '',
        preselected: false,
        // Dag-overdracht (optie A): markeer een expliciet gekozen dag (voorselectie
        // of klant-keuze) zodat die nooit stil door availableDates[0] wordt vervangen.
        dateExplicit: false,
        dateUnavailable: false,
        dateUnavailableLabel: '',
        // Bezorg+afhaal (optie A): een vastgezette geldige dag tonen we als compact
        // chipje met de kalender ingeklapt, terwijl de afhalen/bezorgen-toggle zichtbaar
        // blijft. Losgekoppeld van `preselected` (dat is de afhaal-only volledige
        // samenvatting). Valt de dag weg (dateUnavailable) -> dateLocked weer false.
        dateLocked: false,

        async init() {
            this._idempotencyKey = (crypto.randomUUID ? crypto.randomUUID() : '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, function(c) { return (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16); }));
            // De onthoudfunctie is weg (13 sep 2026); ruim de oude sleutel op zodat
            // een gedeeld apparaat geen gegevens van een vorige klant meer bewaart.
            try { localStorage.removeItem('checkout_remember'); } catch (e) { /* opslag geblokkeerd */ }
            this.applyInitialData(initialData);
            this.loadCart();
            const hasGift = this.initGift ? this.initGift() : false;
            if (this.items.length === 0 && !hasGift) {
                window.location.href = '/';
                return;
            }
            await Promise.all([this.initOpenOrder ? this.initOpenOrder() : null, this.loadPickupData()]);  // open order: checkout-open-order.js
            await this.handlePreselectedPickup();
            await this._applyUrlPreselection();
            // Een afhaalpunt-link zet hierboven afhalen; alleen recepten blijft digital.
            if (this.zetDigitaal) this.zetDigitaal();
            if (hasGift) this.$store.gift.requote(this.giftContext(), true);
            // Tijdsblokken (her)laden zodra locatie of datum wijzigt, ongeacht het
            // codepad (actieve keuze, preselect, of reset). Eerste run dekt preselect.
            this.$watch('selectedLocationId', () => this.fetchSlots());
            this.$watch('selectedDate', () => {
                this.fetchSlots();
                if (this.recurring) this.recurring.syncOrderDate(this.selectedDate);
            });
            // Ook herladen als de klant de picker (her)opent ('datum aanpassen')
            // of wisselt tussen afhalen/bezorgen, anders verdwijnt de slot-rij.
            this.$watch('preselected', () => this.fetchSlots());
            this.$watch('fulfilmentType', () => this.fetchSlots());
            // Fail-safe: zodra een vastgezette dag wegvalt (andere locatie, gewijzigd
            // mandje, cutoff, of switch afhalen<->bezorgen met ongeldige dag), klapt de
            // kalender weer open met de bestaande "kies opnieuw"-melding (optie A).
            this.$watch('dateUnavailable', (v) => { if (v) this.dateLocked = false; });
            // Deeg vasthouden zolang deze klant staat af te rekenen: producten uit
            // dezelfde bak delen kilo's, dus zonder claim kan iemand anders ze in de
            // tussentijd wegkopen. Volgt de gekozen dag en het mandje; falen
            // blokkeert niets (de hold is zacht, de muur staat bij het indienen).
            this.$watch('selectedDate', () => this._claimDough());
            this.$watch('items', () => this._claimDough());
            this._claimDough();
            this._startDoughHeartbeat();
            if (this.initUitverkocht) this.initUitverkocht();
            this.fetchSlots();
            this.$watch('fulfilmentType', () => this.updatePaymentMethods());
            if (this.recurring) {
                this.$watch('recurring.checked', () => this.updatePaymentMethods());
                this.$watch('recurring.paymentMethod', () => this.updatePaymentMethods());
            }
            this.$watch('paymentMethod', (val) => {
                window.dispatchEvent(new CustomEvent('payment-method-changed', { detail: { method: val } }));
            });
            this.$watch('paymentMethods', () => this._broadcastPaymentMethods());
            this.$watch('paymentConfigLoaded', () => this._broadcastPaymentMethods());
            this.$watch('submitting', (val) => {
                window.dispatchEvent(new CustomEvent('submitting-changed', { detail: { submitting: val } }));
            });
            this._broadcastPaymentMethods();
            // De enige eindactie staat in de betaalkeuze (mobileCartDrawer); die vraagt
            // via dit event om de bestelling. submitOrder houdt alle guards.
            window.addEventListener('checkout-confirm', () => this.submitOrder());
            // De mobiele onderbalk (aparte component) mag de betaalkeuze pas openen
            // als het formulier compleet is. Ze vraagt dit synchroon via dit event;
            // wij valideren en roepen proceed() alleen bij een valide formulier,
            // anders markeren we de lege velden en scrollen ernaartoe. Zo reageert
            // "Voltooien" identiek aan de desktop-knop op een onvolledig formulier.
            window.addEventListener('checkout-attempt-complete', (e) => {
                if (!(this.blokkeerOpOpenOrder && this.blokkeerOpOpenOrder()) && this.reportValidationErrors() && e.detail && typeof e.detail.proceed === 'function') {
                    e.detail.proceed();
                }
            });
            // Mandje wijzigt op checkout (drawer/stepper) -> her-valideer 1B-blokkade (#19), pas als het klikken 400 ms stopt.
            window.addEventListener('cart-updated', () => { this.loadCart(); clearTimeout(this._herlaadTimer); this._herlaadTimer = setTimeout(() => (this.selectedLocationId ? this.selectLocation(this.selectedLocationId, true) : this.loadPickupData()), 400); });
        },

        applyInitialData(data) {
            if (!data || Object.keys(data).length === 0) return;
            // Voorinvulling uit het account van de ingelogde klant
            if (data.customer_name) this.customerName = data.customer_name;
            if (data.customer_email) this.customerEmail = data.customer_email;
            if (data.customer_phone) this.customerPhone = data.customer_phone;
            if (data.company_name) this.companyName = data.company_name;
            if (this.applyAdresInitial) this.applyAdresInitial(data);  // bezorgadres: checkout-adres.js
            if (data.billing_name) this.billingName = data.billing_name;
            if (data.billing_company) this.billingCompany = data.billing_company;
            if (data.billing_address_1) this.billingAddress = data.billing_address_1;
            if (data.billing_postcode) this.billingPostcode = data.billing_postcode;
            if (data.billing_city) this.billingCity = data.billing_city;
            if (data.billing_vat_id) this.billingVatId = data.billing_vat_id;
            if (data.billing_kvk_number) this.billingKvkNumber = data.billing_kvk_number;
            if (data.want_invoice) this.wantInvoice = true;
            if (data.different_billing) this.differentBilling = true;

            // Mark prefilled fields as touched so validation indicators show
            this.$nextTick(() => {
                const fieldMap = {
                    customerName: this.customerName,
                    customerEmail: this.customerEmail,
                    customerPhone: this.customerPhone,
                    shippingName: this.shippingName,
                    shippingAddress: this.shippingAddress,
                    shippingPostcode: this.shippingPostcode,
                    shippingCity: this.shippingCity,
                    billingName: this.billingName,
                    billingAddress: this.billingAddress,
                    billingPostcode: this.billingPostcode,
                    billingCity: this.billingCity,
                };
                for (const [field, value] of Object.entries(fieldMap)) {
                    if (value && value.trim()) {
                        this.touched[field] = true;
                        this.validateField(field);
                    }
                }
            });
        },

        handlePreselectedPickup() {
            const preselectedId = localStorage.getItem('preselected_pickup');
            if (preselectedId) {
                localStorage.removeItem('preselected_pickup');
                const locId = parseInt(preselectedId, 10);
                if (this.pickupLocations.some(loc => loc.id === locId)) {
                    this.fulfilmentType = 'pickup';
                    this.selectLocation(locId, true);
                }
            }
        },

        async _applyUrlPreselection() {
            var params = new URLSearchParams(window.location.search);
            var date = params.get('date');
            var location = params.get('location');
            var fulfilment = params.get('fulfilment');

            // Fallback: localStorage (covers Cmd+click, Safari new-tab, lost params).
            // Alleen de dag is essentieel; locatie vullen we aan indien aanwezig.
            if (!date || !location) {
                try {
                    var saved = localStorage.getItem('checkout_preselect');
                    if (saved) {
                        var obj = JSON.parse(saved);
                        date = date || obj.date;
                        location = location || obj.location;
                    }
                } catch (e) { /* ignore */ }
            }

            // Optie A: de DAG is de enige harde eis. Locatie is optioneel en de keuze
            // afhalen/bezorgen blijft een checkout-keuze, dus fulfilment nemen we NIET
            // over uit de overdracht (de top-bar kan toch alleen 'pickup' meegeven).
            // Een boeking start zonder gekozen dag: de klant kiest zelf.
            if (!date || this.isBoeking) return;
            if (this.recurring && typeof this.recurring.applyRhythmFromUrl === 'function') {
                this.recurring.applyRhythmFromUrl(params.get('ritme'), date);
            }
            this.selectedDate = date;
            this.dateExplicit = true;
            this.touched.selectedDate = true;

            // Geldige afhaallocatie meegekregen -> locatie + dag voorvullen.
            var locId = parseInt(location, 10);
            if (location && this.pickupLocations.some(function(loc) { return loc.id === locId; })) {
                // Compacte samenvatting (preselected) alleen waar er geen bezorg-keuze is
                // (pickup-only). Bij pickup_and_delivery NIET inklappen, zodat de afhalen/
                // bezorgen-toggle zichtbaar blijft (optie A); locatie + dag staan al voor.
                if (fulfilmentMode !== 'pickup_and_delivery') {
                    this.preselected = true;
                }
                await this.selectLocation(locId, true);
            }

            // Bezorg+afhaal: de vastgezette dag tonen we als compact chipje met de
            // kalender ingeklapt, terwijl de afhalen/bezorgen-toggle zichtbaar blijft.
            // Alleen als de dag de locatie-validatie overleefde (selectLocation zet
            // anders dateUnavailable). Voor business (dag zonder locatie) is er geen
            // locatie-check; dan geldt de server-side fail-closed datum-vangrail.
            if (fulfilmentMode === 'pickup_and_delivery' && this.dateExplicit && this.selectedDate && !this.dateUnavailable) {
                this.dateLocked = true;
            }

            // Clean up fallback — used successfully
            try { localStorage.removeItem('checkout_preselect'); } catch (e) { /* ignore */ }
        },

        loadCart() {
            try {
                this.items = JSON.parse(localStorage.getItem('cart') || '[]');
            } catch (e) {
                this.items = [];
            }
            if (this.zetDigitaal) this.zetDigitaal();  // alleen recepten: digital (checkout-digitaal.js)
        },

        async loadPickupData() {
            try {
                const [configRes, locationsRes] = await Promise.all([
                    fetch(CartAvailability.appendProducts('/api/checkout-config/')),
                    // Mandje mee: in boekmodus vallen locaties weg waar de boeking niet kan.
                    fetch(CartAvailability.appendProducts('/api/pickup-locations/'))
                ]);
                if (configRes.ok) {
                    const config = await configRes.json();
                    CartAvailability.applyDatesResponse(this, config);
                    this.applyBoekingConfig?.(config);
                    this.applyVerzendConfig?.(config);
                    this.applyToeslagConfig?.(config);
                    if (config.shipping_fee) {
                        this.shippingFeePrice = parseFloat(config.shipping_fee.price) || 0;
                        this.shippingFeeVatRate = parseFloat(config.shipping_fee.vat_rate) || 0;
                    }
                    if (config.vat_rates) {
                        this.vatRates = {};
                        for (const [slug, rate] of Object.entries(config.vat_rates)) {
                            this.vatRates[slug] = parseFloat(rate) || 0;
                        }
                    }
                    this.freeShippingThreshold = config.free_shipping_threshold ? parseFloat(config.free_shipping_threshold) : null;
                    this.minimumOrderAmount = config.minimum_order_amount ? parseFloat(config.minimum_order_amount) : null;
                    if (config.allowed_payment_methods) {
                        this.paymentConfigLoaded = true;
                        this.allPaymentMethods = config.allowed_payment_methods.map(m => ({
                            value: m,
                            label: (config.payment_method_labels || {})[m] || m
                        }));
                        // Zelfde filter en keuze als bij elke wijziging (o.a. boekmodus: alleen vooraf).
                        this.updatePaymentMethods();
                    }
                }
                if (locationsRes.ok) {
                    this.pickupLocations = await locationsRes.json();
                    this.locationsLoaded = true;
                    if (this.pickupLocations.length === 1) {
                        await this.selectLocation(this.pickupLocations[0].id, true);
                    } else if (this.pickupLocations.length > 1) {
                        this.selectedLocationId = null;
                    }
                }
            } catch (e) {
                console.error('Kon afhaaldata niet laden', e);
            }
        },

        async selectLocation(locationId, skipScroll = false) {
            this.selectedLocationId = locationId;
            this.touched.selectedLocationId = true;
            this.validateField('selectedLocationId');
            this.updatePaymentMethods();
            try {
                const res = await fetch(CartAvailability.appendProducts(`/api/checkout-config/?location=${locationId}`));
                if (res.ok) {
                    const config = await res.json();
                    CartAvailability.applyDatesResponse(this, config);
                    this.applyBoekingConfig?.(config);
                    this.applyVerzendConfig?.(config);
                    const availDateStrs = this.availableDates.map(d => d.date);
                    if (availDateStrs.includes(this.selectedDate)) {
                        this.dateUnavailable = false;
                    } else if (this.dateExplicit && this.selectedDate) {
                        // Expliciet gekozen dag is hier niet beschikbaar (andere locatie,
                        // gewijzigd mandje of cutoff): niet stil wisselen, maar de klant
                        // zichtbaar laten herkiezen (optie A).
                        this.dateUnavailableLabel = CalendarUtils.formatDateLabelTaal(this.selectedDate);
                        this.dateUnavailable = true;
                        this.selectedDate = '';
                    } else {
                        // Verse keuze (geen expliciete dag): stil de eerstvolgende dag,
                        // behalve bij een boeking (de klant kiest zelf).
                        // Wis een eerdere "kies opnieuw"-melding nu er weer een dag staat.
                        this.dateUnavailable = false;
                        this.selectedDate = !this.isBoeking && this.availableDates.length > 0 ? this.availableDates[0].date : '';
                    }
                    if (config.allowed_payment_methods) {
                        this.paymentConfigLoaded = true;
                        this.allPaymentMethods = config.allowed_payment_methods.map(function(m) {
                            return {
                                value: m,
                                label: (config.payment_method_labels || {})[m] || m
                            };
                        });
                        this.updatePaymentMethods();
                    }
                    this.initCalendarMonth();
                    if (!skipScroll) {
                        this.$nextTick(() => window.CheckoutScroll && CheckoutScroll.naar('#pickup-location-section'));
                    }
                }
            } catch (e) {
                console.error('Kon beschikbare datums niet laden', e);
            }
        },

        updatePaymentMethods() {
            if (this.allPaymentMethods.length === 0) return;
            let methods = [...this.allPaymentMethods];
            if (this.fulfilmentType === 'pickup' && this.selectedLocationId) {
                const location = this.pickupLocations.find(l => l.id === this.selectedLocationId);
                if (location && location.excluded_payment_methods && location.excluded_payment_methods.length > 0) {
                    methods = methods.filter(m => !location.excluded_payment_methods.includes(m.value));
                }
            }
            if (this.wantInvoice || this.fulfilmentType === 'delivery') {
                // Betalen bij afhalen kan alleen bij afhalen; de server weigert het ook.
                methods = methods.filter(m => m.value !== 'cod');
            }
            // Een vaste bestelling met incasso kan nooit met afhalen of bitcoin (de server weigert het
            // ook). Op rekening maakt het niet uit: die klant krijgt toch een factuur.
            this.paymentEmptiedByRecurring = false;
            if (this.recurring && this.recurring.checked && this.recurring.available
                && this.recurring.paymentMethod === 'direct_debit') {
                const zonder = methods.filter(m => m.value !== 'cod' && m.value !== 'bitcoin');
                this.paymentEmptiedByRecurring = methods.length > 0 && zonder.length === 0;
                methods = zonder;
            }
            if (this.boekingBetaalwijzen) methods = this.boekingBetaalwijzen(methods);
            this.paymentMethods = methods;
            if (methods.length === 1) {
                this.paymentMethod = methods[0].value;
            } else if (methods.length > 0 && !methods.find(m => m.value === this.paymentMethod)) {
                this.paymentMethod = methods[0].value;
            }
        },

        _broadcastPaymentMethods() {
            window.dispatchEvent(new CustomEvent('payment-methods-list-updated', {
                detail: { methods: this.paymentMethods, loaded: this.paymentConfigLoaded }
            }));
        },

        // Fail-closed: zolang de toegestane methoden niet bekend zijn, of er geen
        // enkele over is (bv. factuur zonder rekening), gaat er geen bestelling uit.
        get noPaymentMethods() {
            return this.paymentConfigLoaded && this.paymentMethods.length === 0;
        },

        // Geen betaalwijze over juist omdat de vaste bestelling met incasso afhalen en
        // bitcoin wegfilterde (en niet door iets anders): zeg dan waarom.
        get noPaymentForRecurring() {
            return this.noPaymentMethods && this.paymentEmptiedByRecurring;
        },

        // Bitcoin staat in de lijst die overblijft na alle filters: dan vooraan in het betaalblok.
        get bitcoinAangeboden() {
            return this.paymentMethods.some(m => m.value === 'bitcoin');
        },

        get payButtonLabel() {
            if (this.paymentMethods.length > 1) return CheckoutPaymentLabel.kies();
            return CheckoutPaymentLabel.cta(this.paymentMethod, this.paymentMethods);
        },

        // Knoppen in het formulier openen dezelfde betaalkeuze als de onderbalk.
        requestPayment() {
            window.dispatchEvent(new CustomEvent('open-payment-choice'));
        },

        initCalendarMonth() {
            if (this.availableDates.length > 0) {
                const first = new Date(this.availableDates[0].date + 'T00:00:00');
                this.calendarMonth = first.getMonth();
                this.calendarYear = first.getFullYear();
            } else {
                const now = new Date();
                this.calendarMonth = now.getMonth();
                this.calendarYear = now.getFullYear();
            }
        },

        get calendarTitle() {
            return CalendarUtils.calendarTitle(this.calendarMonth, this.calendarYear);
        },

        get calendarDays() {
            const days = CalendarUtils.buildCalendarMonth(
                this.calendarYear,
                this.calendarMonth,
                this.availableDates,
                this.selectedDate,
                this.closedDates.concat(CartAvailability.blocksToClosedDates(this.productBlocks))
            );
            return this.boekingCalendar ? this.boekingCalendar(days) : days;
        },

        selectCalendarDate(dateStr) {
            this.selectedDate = dateStr;
            this.dateExplicit = true;
            this.dateUnavailable = false;
            this.touched.selectedDate = true;
            this.validateField('selectedDate');
            this.$nextTick(() => window.CheckoutScroll && CheckoutScroll.naar('#gegevens-section'));
        },

        // --- Tijdsblokken (afhaal) ---
        async fetchSlots() {
            // Alleen relevant voor afhaal met een gekozen locatie en datum.
            if (this.fulfilmentType !== 'pickup' || !this.selectedLocationId || !this.selectedDate) {
                this.availableSlots = [];
                this.selectedSlot = null;
                return;
            }
            this.slotsLoading = true;
            try {
                const url = '/api/checkout-config/slots/?location_id=' + encodeURIComponent(this.selectedLocationId) + '&date=' + encodeURIComponent(this.selectedDate);
                const res = await fetch(url);
                this.availableSlots = res.ok ? (await res.json()) : [];
            } catch (e) {
                this.availableSlots = [];
            } finally {
                this.slotsLoading = false;
            }
            // Reset een eerdere keuze als dat blok op de nieuwe datum niet (meer) bestaat.
            const stillExists = this.availableSlots.some(s => s.start === this.selectedSlot && !s.is_full);
            if (!stillExists) {
                this.selectedSlot = null;
                this._stopSlotHeartbeat();
            }
        },

        async selectSlot(start) {
            this.selectedSlot = start;
            this.touched.selectedSlot = true;
            this.validateField('selectedSlot');
            await this._claimHold(start);
            this._startSlotHeartbeat();
        },

        async _claimHold(start) {
            try {
                await fetch('/api/checkout-config/slot-hold/', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        location_id: this.selectedLocationId,
                        date: this.selectedDate,
                        slot_start: start
                    })
                });
            } catch (e) { /* hold is soft; falen blokkeert de checkout niet */ }
        },

        async _claimDough() {
            if (!this.selectedDate || !this.items || this.items.length === 0) return;
            var regels = [];
            for (var i = 0; i < this.items.length; i++) {
                var item = this.items[i];
                if (item.product_id && item.quantity > 0) {
                    regels.push({ product_id: item.product_id, quantity: item.quantity });
                }
            }
            if (!regels.length) return;
            try {
                await fetch('/api/checkout-config/dough-hold/', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ date: this.selectedDate, items: regels })
                });
            } catch (e) { /* hold is soft; falen blokkeert de checkout niet */ }
        },

        _startDoughHeartbeat() {
            this._stopDoughHeartbeat();
            // Zelfde ritme als het tijdsblok: elke 5 min verversen, zodat de tien
            // minuten niet aflopen terwijl de klant nog aan het invullen is.
            this._doughHeartbeat = setInterval(() => this._claimDough(), 5 * 60 * 1000);
        },

        _stopDoughHeartbeat() {
            if (this._doughHeartbeat) {
                clearInterval(this._doughHeartbeat);
                this._doughHeartbeat = null;
            }
        },

        _startSlotHeartbeat() {
            this._stopSlotHeartbeat();
            // Verleng de hold elke 5 min zolang er een blok gekozen is.
            this._slotHeartbeat = setInterval(() => {
                if (this.selectedSlot) this._claimHold(this.selectedSlot);
            }, 5 * 60 * 1000);
        },

        _stopSlotHeartbeat() {
            if (this._slotHeartbeat) {
                clearInterval(this._slotHeartbeat);
                this._slotHeartbeat = null;
            }
        },

        prevMonth() {
            const now = new Date();
            const currentMonthStart = new Date(now.getFullYear(), now.getMonth(), 1);
            const viewingMonthStart = new Date(this.calendarYear, this.calendarMonth, 1);
            if (viewingMonthStart <= currentMonthStart) return;
            this.calendarMonth--;
            if (this.calendarMonth < 0) {
                this.calendarMonth = 11;
                this.calendarYear--;
            }
        },

        nextMonth() {
            this.calendarMonth++;
            if (this.calendarMonth > 11) {
                this.calendarMonth = 0;
                this.calendarYear++;
            }
        },

        get canGoPrevMonth() {
            const now = new Date();
            const currentMonthStart = new Date(now.getFullYear(), now.getMonth(), 1);
            const viewingMonthStart = new Date(this.calendarYear, this.calendarMonth, 1);
            return viewingMonthStart > currentMonthStart;
        },

        get subtotal() {
            return this.items.reduce((sum, item) => {
                const price = parseFloat(item.price) || 0;
                const optTotal = parseFloat(item.options_total) || 0;
                const fee = parseFloat(item.custom_text_fee) || 0;
                return sum + ((price + optTotal + fee) * item.quantity);
            }, 0);
        },

        get freeShipping() {
            return this.postGratis ?? (this.freeShippingThreshold !== null && this.subtotal >= this.freeShippingThreshold);
        },

        get belowMinimum() {
            return this.minimumOrderAmount !== null && this.subtotal < this.minimumOrderAmount;
        },

        get shippingCost() {
            if (this.verzendtZonderDag) return this.postVerzendkosten;  // post: quote (checkout-verzenden.js)
            return this.fulfilmentType !== 'delivery' || this.freeShipping ? 0 : this.shippingFeePrice;
        },

        get vatAmount() {
            // INDICATIE: per-item btw uit de incl-prijs gehaald (geen afronding).
            // Het echte btw-bedrag rekent de server per tarief over het totaal
            // (pricing.vat); dat staat op de order-bevestiging/factuur. Het
            // eindtotaal (totalAmount) is de som van de incl-prijzen = het
            // servergetal, dus dat klopt wel exact - alleen deze btw-uitsplitsing
            // is een indicatie. Daarom toont de mand "Waarvan btw (indicatie)".
            let vatTotal = 0;
            this.items.forEach(item => {
                const price = parseFloat(item.price) || 0;
                const optTotal = parseFloat(item.options_total) || 0;
                const fee = parseFloat(item.custom_text_fee) || 0;
                const lineTotal = (price + optTotal + fee) * item.quantity;
                // Look up rate by item's vat_slug, fall back to 'laag' (9%).
                // ?? (niet ||) zodat een echt 0%-tarief 0 blijft en niet stil
                // op 9% valt (0 is falsy). Safari 13.1+/iOS 14 ondersteunt ??.
                const slug = item.vat_slug || 'laag';
                const rate = this.vatRates[slug] ?? this.vatRates['laag'] ?? 0;
                if (rate > 0) {
                    vatTotal += lineTotal * rate / (100 + rate);
                }
            });
            if (this.shippingCost > 0) {
                vatTotal += this.shippingCost * this.shippingFeeVatRate / (100 + this.shippingFeeVatRate);
            }
            return vatTotal;
        },

        get totalAmount() {
            return this.subtotal + this.shippingCost;
        },

        formatPrice: window.CheckoutFormat.formatPrice,

        lineTotal(item) {
            const price = parseFloat(item.price) || 0;
            const optTotal = parseFloat(item.options_total) || 0;
            const fee = parseFloat(item.custom_text_fee) || 0;
            return (price + optTotal + fee) * item.quantity;
        },

        saveCart() {
            try {
                localStorage.setItem('cart', JSON.stringify(this.items));
                window.dispatchEvent(new CustomEvent('cart-updated'));
            } catch (e) {
                console.error('Kon winkelwagen niet opslaan', e);
            }
        },

        updateQuantity(cartKey, delta) {
            const item = this.items.find(i => (i.cart_key || String(i.product_id)) === cartKey);
            if (!item) return;
            const maxQty = item.max_available != null ? Math.min(999, item.max_available) : 999;
            const newQuantity = item.quantity + delta;
            if (newQuantity <= 0) {
                this.removeItem(cartKey);
            } else if (newQuantity > maxQty) {
                // Do not exceed available capacity
            } else {
                item.quantity = newQuantity;
                this.saveCart();
            }
        },

        removeItem(cartKey) {
            this.items = this.items.filter(i => (i.cart_key || String(i.product_id)) !== cartKey);
            this.saveCart();
            if (this.items.length === 0 && !this.giftActive) {
                window.location.href = '/';
            }
        },

        validateField(field) {
            return CheckoutValidation.validateField(this, field);
        },

        validateForm() {
            return CheckoutValidation.validateForm(this);
        },

        fieldError(field) {
            return CheckoutValidation.fieldError(this, field);
        },

        fieldValid(field) {
            return CheckoutValidation.fieldValid(this, field);
        },

        get canSubmit() {
            if (this.belowMinimum) return false;
            if (!this.customerEmail.trim() || !this.customerPhone.trim()) return false;
            if (this.items.length === 0) return false;
            if (this.fulfilmentType === 'pickup') {
                if (!this.customerName.trim()) return false;
                if (!this.selectedDate || !this.selectedLocationId) return false;
                if (this.wantInvoice && (!this.billingName.trim() || !this.billingAddress.trim() || !this.billingPostcode.trim() || !this.billingCity.trim())) return false;
            }
            if (this.fulfilmentType === 'digital' && !this.customerName.trim()) return false;
            if (this.fulfilmentType === 'delivery') {
                if (this.bezorgdagOntbreekt ?? !this.selectedDate) return false;
                if (!this.shippingName.trim() || !this.shippingAddress.trim() || !this.shippingCity.trim()) return false;
                if (this.differentBilling && (!this.billingName.trim() || !this.billingAddress.trim() || !this.billingPostcode.trim() || !this.billingCity.trim())) return false;
            }
            return true;
        },

        // Valideer + toon fouten: markeer de lege velden, zet de foutregel en
        // scroll naar het eerste lege veld. Gedeeld door de desktop-submit en de
        // mobiele onderbalk zodat beide identiek reageren op een leeg formulier.
        // Retour: is het formulier valide.
        reportValidationErrors() {
            return CheckoutValidation.reportValidationErrors(this, document);
        },

        async submitOrder() {
            if (this.cartConflict) return;  // 1B fail-closed (#19); order_create blijft de vangrail
            if (this.giftBusy) return;  // quote loopt of cadeau ongeldig: melding staat bij de code
            if (this.verderOpOpenOrder && this.verderOpOpenOrder()) return;  // open order: verder met die order
            if (!this.paymentConfigLoaded || (this.paymentMethods.length === 0 && !this.giftFree)) return;
            if (!this.reportValidationErrors()) return;
            if (this.submitting) return;

            this.submitting = true;
            this.error = null;

            const payload = CheckoutSubmitPayload.build(this, document);

            // Zonder zeker antwoord (netwerk of 5xx) houden we dezelfde sleutel: een
            // nieuwe poging hervat dan de al geplaatste order in plaats van een tweede.
            let answered = false;
            try {
                const response = await TurnstileRetry.postJson('/api/orders/', payload);
                answered = response.status < 500;

                const data = await response.json();

                if (!response.ok) throw new Error(CheckoutSubmitResult.errorMessage(this, data));
                CheckoutSubmitResult.applySuccess(this, data);
            } catch (e) {
                this.error = answered ? e.message : CheckoutSubmitResult.onbekendMessage();
                // Een geweigerde bestelling mag nooit onopgemerkt blijven (5 okt 2026).
                // Pas een frame na $nextTick staat x-show echt op zichtbaar; eerder scrollt er niets.
                // Alleen de melding in het betaalblok (tot 1000 px); die onder het sticky mandje staat al in beeld.
                this.$nextTick(() => requestAnimationFrame(() => { const box = document.querySelector('.checkout-error-box--pay'); if (box && box.offsetParent) box.scrollIntoView({ behavior: 'smooth', block: 'center' }); }));
                if (answered) this._idempotencyKey = (crypto.randomUUID ? crypto.randomUUID() : '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, function(c) { return (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16); }));
            } finally {
                this.submitting = false;
            }
        }
    })))))))))));

});
