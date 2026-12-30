// =============================================================
// Webshop products page Alpine component
//
// Moved from inline <script> in templates/webshop/products.html
// (regels 891-1342) als onderdeel van PLAN_FRONTEND_GODFILES COMMIT_14a.
//
// Geladen via <script src> in templates/webshop/products.html
// {% block extra_js %}. Safari 14 baseline.
// =============================================================

        document.addEventListener('alpine:init', () => {
            // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus NL (46T006).
            const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
            const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (a, b, n) { return n === 1 ? a : b; };
            const pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
            const winkelZin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);

            Alpine.data('webshop', () => ({
                products: [],
                categories: [],
                allesOrder: 0,
                selectedCategory: null,
                loading: true,
                // De dag waarvoor /api/products/ is opgehaald ('' = geen keuze).
                gekozenDag: '',
                error: null,
                selectedProduct: null,
                detailQty: 1,
                detailCustomTextEnabled: false,
                detailCustomText: '',
                detailImage: null,
                detailVariant: null,
                // Maling x gewicht (variant-assen.js); null = gewone knoppen.
                detailAssen: null,
                detailMaling: '',
                detailGewicht: '',
                detailOptions: [],
                toastMessage: '',
                toastVisible: false,
                toastTimer: null,
                cartQuantities: {},
                searchQuery: '',
                searchOpen: false,
                panelDragY: 0,
                panelTouchStartY: 0,

                // Combineer categorie-tabs met de "Alles"-pseudo-tab op zijn
                // ingestelde positie (gedeelde display_order-schaal). Alles-eerst
                // bij gelijke volgorde; default (alles_order 0) = Alles vooraan.
                tabItems() {
                    var items = this.categories.slice();
                    items.push({ id: 'all', is_alles: true, name: gettext('Alles'), display_order: this.allesOrder });
                    items.sort(function (a, b) {
                        var ao = (a.display_order != null) ? a.display_order : 0;
                        var bo = (b.display_order != null) ? b.display_order : 0;
                        if (ao !== bo) return ao - bo;
                        if (a.is_alles) return -1;
                        if (b.is_alles) return 1;
                        return (a.name || '').localeCompare(b.name || '');
                    });
                    return items;
                },

                async init() {
                    try {
                        const urlDate = new URLSearchParams(window.location.search).get('date') || '';
                        this.gekozenDag = urlDate;
                        const productsUrl = urlDate ? '/api/products/?date=' + encodeURIComponent(urlDate) : '/api/products/';
                        const [productsRes, categoriesRes] = await Promise.all([
                            fetch(productsUrl),
                            fetch('/api/categories/')
                        ]);
                        if (!productsRes.ok || !categoriesRes.ok) {
                            throw new Error(gettext('Kon producten niet laden'));
                        }
                        this.products = await productsRes.json();
                        // Respons is een envelope {categories, alles_order}; val terug
                        // op de oude platte lijst voor robuustheid (oude server/cache).
                        const catData = await categoriesRes.json();
                        this.categories = (catData && catData.categories) ? catData.categories : catData;
                        this.allesOrder = (catData && catData.alles_order != null) ? catData.alles_order : 0;
                        // Land on "Alles" (selectedCategory = null shows all products)
                        this.loadCartQuantities();
                        // Handle reorder from email link
                        this.handleReorder();
                        // Handle deep link to a category via ?categorie=slug (zoals de rijenweergave)
                        this.handleCategoryDeepLink();
                        // Handle deep link to product via ?product=id
                        this.handleProductDeepLink();
                        // Handle pickup preselection from homepage
                        this.handlePickupPreselect();
                        this.$watch('searchOpen', (val) => {
                            if (val) {
                                this.$nextTick(() => this.$refs.searchInput.focus());
                            }
                        });
                    } catch (e) {
                        this.error = e.message || gettext('Er ging iets mis bij het laden');
                    } finally {
                        this.loading = false;
                    }
                },

                async reloadProducts(detail) {
                    const dateStr = detail && detail.date ? detail.date : '';
                    const url = dateStr ? '/api/products/?date=' + encodeURIComponent(dateStr) : '/api/products/';
                    try {
                        const resp = await fetch(url);
                        if (resp.ok) {
                            this.products = await resp.json();
                            this.gekozenDag = dateStr;
                            this._validateCartAfterDateSwitch();
                            if (window.Voordeur) Voordeur.naHerladen(this, dateStr);
                        }
                    } catch (e) { /* ignore */ }
                },

                _validateCartAfterDateSwitch() {
                    try {
                        const ruw = localStorage.getItem('cart') || '[]';
                        let cart = JSON.parse(ruw);
                        let adjusted = false;
                        cart.forEach(item => {
                            // Ook variant-regels: het mandje bewaart het variant-id.
                            const product = this._vindInCatalogus(item.product_id);
                            if (!product || !product.availability) {
                                item.max_available = null;
                                return;
                            }
                            item.max_available = product.availability.available;
                            if (product.availability.sold_out) {
                                // Aantal naar 0 (UI-anker koffie): een lege zak blijft
                                // anders in het mandje staan tot de checkout weigert.
                                item.quantity = 0;
                                adjusted = true;
                            } else if (item.quantity > product.availability.available) {
                                item.quantity = Math.max(0, product.availability.available);
                                adjusted = true;
                            }
                        });
                        cart = cart.filter(item => item.quantity > 0);
                        if (adjusted) {
                            localStorage.setItem('cart', JSON.stringify(cart));
                            window.dispatchEvent(new CustomEvent('cart-updated'));
                            this.loadCartQuantities();
                            // Melding boven het mandje met terugknop (mandje-gekort.js).
                            if (window.MandjeGekort) window.MandjeGekort.meld(JSON.parse(ruw), cart);
                        } else if (window.MandjeGekort) window.MandjeGekort.meldVol(cart);  // samen te veel
                    } catch (e) { /* ignore */ }
                },

                loadCartQuantities() {
                    try {
                        const cart = JSON.parse(localStorage.getItem('cart') || '[]');
                        this.cartQuantities = {};
                        cart.forEach(item => {
                            // Sum quantities for all variants/options of same base product
                            const pid = item.product_id;
                            this.cartQuantities[pid] = (this.cartQuantities[pid] || 0) + item.quantity;
                        });
                    } catch (e) {
                        this.cartQuantities = {};
                    }
                },

                handleReorder() {
                    if (!document.getElementById('reorder-items-products')) return;
                    var skippedEl = document.getElementById('reorder-skipped-count');
                    var skipped = skippedEl ? parseInt(JSON.parse(skippedEl.textContent), 10) || 0 : 0;
                    reorderFromOrder('reorder-items-products', skipped);
                },

                handlePickupPreselect() {
                    const params = new URLSearchParams(window.location.search);
                    const pickupId = params.get('pickup');
                    const pickupName = params.get('pickup_name');
                    if (pickupId) {
                        localStorage.setItem('preselected_pickup', pickupId);
                        if (pickupName) {
                            this.showToast(winkelZin(gettext('Afhalen bij %(naam)s'), { naam: decodeURIComponent(pickupName) }));
                        }
                        // Clean up URL
                        const url = new URL(window.location);
                        url.searchParams.delete('pickup');
                        url.searchParams.delete('pickup_name');
                        window.history.replaceState({}, '', url);
                    }
                },

                // ?categorie=<slug>: begin op die categorie. Alleen een categorie die deze winkel
                // echt toont; anders blijft het "Alles". Een productlink (?product=) gaat erna en wint.
                handleCategoryDeepLink() {
                    const slug = new URLSearchParams(window.location.search).get('categorie');
                    if (!slug) return;
                    const categorie = (this.categories || []).find(c => c.slug === slug);
                    if (categorie) this.selectedCategory = categorie.id;
                },

                handleProductDeepLink() {
                    const params = new URLSearchParams(window.location.search);
                    const productId = params.get('product');
                    if (productId) {
                        const product = this.products.find(p => p.id === parseInt(productId, 10));
                        if (product) {
                            // Switch to the product's category
                            if (product.category_id) {
                                this.selectedCategory = product.category_id;
                            }
                            // Open the detail panel, met de zak die op de winkelpagina gekozen was
                            const variantId = parseInt(params.get('variant'), 10);
                            // Nog niet te bestellen (kerststol vanaf 1 dec): eerst de dag
                            // vragen, het paneel opent daarna voor die dag (voordeur.js).
                            const eerstDag = window.Voordeur && Voordeur.linkVraagtDag(product, variantId);
                            if (!eerstDag) {
                                this.$nextTick(() => {
                                    this.openDetailPanel(product);
                                    this._kiesVariant(product, variantId);
                                });
                            }
                            // Clean up URL
                            const url = new URL(window.location);
                            url.searchParams.delete('product');
                            url.searchParams.delete('variant');
                            window.history.replaceState({}, '', url);
                        } else {
                            this._nietOpDezeDag(parseInt(productId, 10));
                        }
                    }
                },

                // Het product staat niet in de lijst van deze dag: niet stil niets doen, maar
                // zeggen wanneer het wel kan (mandje-gekort.js). Alleen dan een extra ophaalbeurt.
                async _nietOpDezeDag(id) {
                    if (!window.MandjeGekort || !new URLSearchParams(window.location.search).get('date')) return;
                    try {
                        const resp = await fetch('/api/products/');
                        if (!resp.ok) return;
                        const alle = await resp.json();
                        MandjeGekort.nietOpDag(alle.find(p => p.id === id));
                    } catch (e) {
                        // geen melding is beter dan een kapotte pagina
                    }
                },

                get filteredProducts() {
                    let results = this.products;
                    if (this.selectedCategory) {
                        // Per-categorie volgorde uit category_orders (PCO); valt terug op
                        // webshop_order voor producten zonder rij in deze categorie (lazy).
                        // Geen ?? / ?. om Safari 14 te respecteren en 0-orders te sparen.
                        const catId = String(this.selectedCategory);
                        const orderInCat = (p) => {
                            const co = p.category_orders;
                            if (co && co[catId] != null) return co[catId];
                            return p.webshop_order != null ? p.webshop_order : 999999;
                        };
                        results = results
                            .filter(p =>
                                p.categories.some(c => c.id === this.selectedCategory)
                            )
                            .sort((a, b) => {
                                const oa = orderInCat(a);
                                const ob = orderInCat(b);
                                if (oa !== ob) return oa - ob;
                                return (a.name || '').localeCompare(b.name || '');
                            });
                    }
                    return results;
                },

                get searchSuggestions() {
                    if (!this.searchQuery.trim()) return [];
                    const q = this.searchQuery.toLowerCase().trim();
                    return this.products
                        .filter(p => p.name.toLowerCase().includes(q))
                        .slice(0, 5);
                },

                openFromSearch(product) {
                    this.searchQuery = '';
                    this.searchOpen = false;
                    // Switch naar de juiste categorie als het product er een heeft
                    if (product.categories && product.categories.length > 0) {
                        this.selectedCategory = product.categories[0].id;
                    }
                    this.$nextTick(() => this.openDetailPanel(product));
                },

                formatPrice(price) {
                    if (!price) return null;
                    const num = parseFloat(price);
                    const vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(num));
                    if (vreemd) return vreemd;
                    return new Intl.NumberFormat('nl-NL', {
                        style: 'currency',
                        currency: 'EUR'
                    }).format(num);
                },

                availDaysLabel(product, verbose) {
                    const shortNames = ['', 'ma', 'di', 'wo', 'do', 'vr', 'za', 'zo'];
                    const longNames = ['', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag', 'zondag'];
                    if (!product.available_days || product.available_days.length === 0) return '';
                    // Dagnamen in de paginataal via CartAvailability; zonder die module NL (46T006).
                    const ca = window.CartAvailability && CartAvailability.dagNaam ? CartAvailability : null;
                    if (verbose) {
                        const days = product.available_days.map(d => (ca ? ca.dagNaam(d) : longNames[d]));
                        const dagen = days.length === 1
                            ? days[0]
                            : days.slice(0, -1).join(', ') + ' ' + (window.django && django.pgettext ? django.pgettext('dagen', 'en') : 'en') + ' ' + days[days.length - 1];
                        return winkelZin(gettext('Beschikbaar op %(dagen)s'), { dagen: dagen });
                    }
                    // "zo" alleen las niet als beperking: zeg het voluit.
                    if (product.available_days.length === 1 && Number(product.available_days[0]) === 7) {
                        return gettext('Alleen op zondag');
                    }
                    return product.available_days.map(d => (ca ? ca.dagNaam(d, 'short') : shortNames[d])).join(' + ');
                },

                availDaysBadgeDays(product) {
                    // Gedeelde dag-formatter (#19): "&" + volle namen, één bron (cart-availability.js).
                    var d = product.available_days;
                    return (d && d.length) ? CartAvailability.formatDaysTaal(d) : '';
                },

                // Boeking (workshop): geen "In mandje" maar een knop naar de boeklink
                // /boek/<id>/ (docs/features/boeking-product.md). De dag kiest de
                // klant bij het afrekenen; de server toetst dag en capaciteit.
                isBoeking(product) {
                    return !!(product && product.is_boeking === true);
                },

                /** "Kies je zondag" bij één vaste weekdag, anders "Kies je datum". */
                boekKnopTekst(product) {
                    var d = (product && product.available_days) || [];
                    if (d.length !== 1) return gettext('Kies je datum');
                    return winkelZin(gettext('Kies je %(dag)s'), { dag: CartAvailability.formatDaysTaal(d) });
                },

                /** Met opties of varianten eerst het paneel (de keuze), anders direct de boeklink. */
                boekViaPaneel(product) {
                    if (!product) return false;
                    var opties = product.options && product.options.length > 0;
                    var varianten = product.variants && product.variants.length > 0;
                    return !!(opties || varianten);
                },

                /** Handmatige badge "Uitverkocht" zet een boeking dicht, net als elk product. */
                boekUitverkocht(product) {
                    return !!(product && product.badge_type === 'soldout');
                },

                /** Paneelknop dicht: uitverkocht, of varianten zonder gekozen variant. */
                boekGeblokkeerd(product, variant) {
                    if (this.boekUitverkocht(product)) return true;
                    var varianten = product && product.variants && product.variants.length > 0;
                    return !!(varianten && !variant);
                },

                boekPaneelTekst(product) {
                    return this.boekUitverkocht(product) ? gettext('Uitverkocht') : this.boekKnopTekst(product);
                },

                /** Boeklink uit het paneel: naar de gekozen variant als die er is. */
                boekPaneelLink(product, variant, opties) {
                    return this.boekLinkVoor(variant || product, opties);
                },

                /** Boeklink met de aangevinkte opties als gesorteerde ids (alleen cijfers). */
                boekLinkVoor(product, opties) {
                    var ids = (opties || [])
                        .map(function (o) { return String(o.id); })
                        .filter(function (id) { return /^[0-9]+$/.test(id); })
                        .map(Number)
                        .sort(function (a, b) { return a - b; });
                    var basis = '/boek/' + Number(product.id) + '/';
                    return ids.length ? basis + '?opties=' + ids.join(',') : basis;
                },

                handleCardClick(product) {
                    this.openDetailPanel(product);
                },

                openDetailPanel(product) {
                    this.selectedProduct = product;
                    this.detailQty = 1;
                    this.detailImage = product.image;
                    this.detailOptions = [];
                    this.detailCustomTextEnabled = false;
                    this.detailCustomText = '';
                    // Auto-select if single variant (en alleen als die te kiezen is)
                    if (product.variants && product.variants.length === 1 && this.variantKiesbaar(product.variants[0])) {
                        this.detailVariant = product.variants[0];
                    } else {
                        this.detailVariant = null;
                    }
                    this._initAssen(product);
                    document.body.style.overflow = 'hidden';
                },

                /** Een variant uit de deeplink voorselecteren (ook op de assen maling x gewicht). */
                _kiesVariant(product, variantId) {
                    if (!variantId || !product.variants) return;
                    const variant = product.variants.find(v => v.id === variantId);
                    if (!variant || !this.variantKiesbaar(variant)) return;
                    this.detailVariant = variant;
                    if (!this.detailAssen) return;
                    for (const m of this.detailAssen.malingen) {
                        for (const g of this.detailAssen.gewichten) {
                            if (this.detailAssen.vind(m, g) === variant) {
                                this.detailMaling = m;
                                this.detailGewicht = g;
                                return;
                            }
                        }
                    }
                },

                // Twee keuzes (maling, gewicht) in plaats van een blok per variant.
                // Bij openen staat de eerste combinatie die er is al gekozen.
                _initAssen(product) {
                    this.detailAssen = window.VariantAssen ? window.VariantAssen.splits(product.variants) : null;
                    if (!this.detailAssen) return;
                    for (var i = 0; i < this.detailAssen.malingen.length; i++) {
                        for (var j = 0; j < this.detailAssen.gewichten.length; j++) {
                            var m = this.detailAssen.malingen[i], g = this.detailAssen.gewichten[j];
                            if (this.assenKiesbaar(m, g)) {
                                this.detailMaling = m;
                                this.detailGewicht = g;
                                this.detailVariant = this.detailAssen.vind(m, g);
                                return;
                            }
                        }
                    }
                    this.detailMaling = '';
                    this.detailGewicht = '';
                },

                assenKiesbaar(maling, gewicht) {
                    var v = this.detailAssen ? this.detailAssen.vind(maling, gewicht) : null;
                    return !!v && this.variantKiesbaar(v);
                },

                malingKiesbaar(maling) {
                    var self = this;
                    return this.detailAssen.gewichten.some(function (g) { return self.assenKiesbaar(maling, g); });
                },

                kiesMaling(maling) {
                    if (!this.malingKiesbaar(maling)) return;
                    this.detailMaling = maling;
                    if (!this.assenKiesbaar(maling, this.detailGewicht)) {
                        var self = this;
                        this.detailGewicht = this.detailAssen.gewichten.filter(function (g) {
                            return self.assenKiesbaar(maling, g);
                        })[0];
                    }
                    this.detailVariant = this.detailAssen.vind(this.detailMaling, this.detailGewicht);
                },

                kiesGewicht(gewicht) {
                    if (!this.assenKiesbaar(this.detailMaling, gewicht)) return;
                    this.detailGewicht = gewicht;
                    this.detailVariant = this.detailAssen.vind(this.detailMaling, gewicht);
                },

                // De ene regel onder de keuzes: "Op voorraad", "Nog 2", "Op bestelling, 7 dagen".
                variantStatusTekst(v) {
                    if (!v) return '';
                    if (v.availability && v.availability.sold_out) return gettext('Uitverkocht');
                    if (v.is_available === false) return gettext('Niet op deze datum');
                    const n = v.on_order ? v.levertijd_dagen : (v.availability && v.availability.available);
                    if (v.on_order) return n ? winkelZin(ngettext('Op bestelling, %(aantal)s dag', 'Op bestelling, %(aantal)s dagen', n), { aantal: n }) : gettext('Op bestelling');
                    if (v.availability) return v.availability.low_stock ? winkelZin(gettext('Nog %(aantal)s'), { aantal: n }) : gettext('Op voorraad');
                    return '';
                },

                selectDetailVariant(v) {
                    if (!this.variantKiesbaar(v)) return;
                    this.detailVariant = v;
                },

                // Product of variant bij een mandje-id: het mandje bewaart het
                // variant-id, de catalogus heeft varianten onder hun hoofdproduct.
                _vindInCatalogus(productId) {
                    for (var i = 0; i < this.products.length; i++) {
                        var p = this.products[i];
                        if (p.id === productId) return p;
                        var varianten = p.variants || [];
                        for (var j = 0; j < varianten.length; j++) {
                            if (varianten[j].id === productId) return varianten[j];
                        }
                    }
                    return null;
                },

                // Het mandje-id achter de kaart: bij precies één variant is dat de
                // variant (daar gaat de kaartknop mee het mandje in), anders het product.
                kaartId(product) {
                    return (product.variants && product.variants.length === 1)
                        ? product.variants[0].id : product.id;
                },

                // 2+ varianten: de klant moet eerst kiezen, dus de kaart opent het paneel.
                heeftKeuze(product) {
                    return !!(product && product.variants && product.variants.length > 1);
                },

                // Voorraad per variant (28 sep 2026): een lege zak kan niet gekozen
                // worden, net als een zak die op deze datum nog niet kan (levertijd).
                variantKiesbaar(v) {
                    if (v.availability && v.availability.sold_out) return false;
                    return v.is_available !== false;
                },

                // Kaartprijs: met varianten van verschillende prijs "Vanaf" + de
                // laagste, zodat de klant niet denkt dat 1 kg ook 10,50 kost. Ook
                // bij een variant telt de variant: die legt de kaartknop in het
                // mandje (kaartId), niet het hoofdproduct.
                kaartPrijs(product) {
                    if (product.is_digitaal) return pgettext('prijs', 'Gratis'); // recept per mail
                    const eenVariant = product.variants && product.variants.length === 1;
                    if (!product.price && !eenVariant) return gettext('Prijs op aanvraag');
                    const prijzen = (product.variants || [])
                        .map(v => parseFloat(v.price))
                        .filter(p => !isNaN(p));
                    if (prijzen.length === 0) return this.formatPrice(product.price);
                    const laagste = Math.min.apply(null, prijzen);
                    if (laagste === Math.max.apply(null, prijzen)) return this.formatPrice(laagste);
                    return winkelZin(gettext('Vanaf %(prijs)s'), { prijs: this.formatPrice(laagste) });
                },

                variantPrijsregel(v) {
                    if (v.availability && v.availability.sold_out) return gettext('Uitverkocht');
                    if (v.is_available === false) return gettext('Niet beschikbaar');
                    return v.price ? this.formatPrice(v.price) : '';
                },

                toggleDetailOption(opt) {
                    const idx = this.detailOptions.findIndex(o => o.id === opt.id);
                    if (idx >= 0) {
                        this.detailOptions.splice(idx, 1);
                    } else {
                        this.detailOptions.push(opt);
                    }
                },

                get detailBasePrice() {
                    if (this.detailVariant) {
                        return parseFloat(this.detailVariant.price) || 0;
                    }
                    return this.selectedProduct ? (parseFloat(this.selectedProduct.price) || 0) : 0;
                },

                get detailOptionsTotal() {
                    return this.detailOptions.reduce(
                        (sum, o) => sum + (parseFloat(o.price_adjustment) || 0), 0
                    );
                },

                get detailCustomTextActiveFee() {
                    if (!this.selectedProduct || !this.selectedProduct.allows_custom_text) return 0;
                    // Een boeking neemt geen eigen tekst mee (boeklink), dus ook geen meerprijs.
                    if (this.isBoeking(this.selectedProduct)) return 0;
                    if (!this.detailCustomTextEnabled) return 0;
                    if (!this.detailCustomText || !this.detailCustomText.trim()) return 0;
                    return parseFloat(this.selectedProduct.custom_text_fee) || 0;
                },

                get detailTotalPrice() {
                    const hasVariants = this.selectedProduct && this.selectedProduct.variants && this.selectedProduct.variants.length > 0;
                    if (hasVariants && !this.detailVariant) {
                        return gettext('Kies een formaat');
                    }
                    return this.formatPrice(
                        this.detailBasePrice + this.detailOptionsTotal + this.detailCustomTextActiveFee
                    );
                },

                closeDetail() {
                    this.panelDragY = 0;
                    this.selectedProduct = null;
                    // Geen keuzes laten hangen: de kaartknop gebruikt addToCart ook,
                    // en een oude variant of optie belandde zo in het verkeerde mandje.
                    this.detailVariant = null;
                    this.detailOptions = [];
                    this.detailAssen = null;
                    document.body.style.overflow = '';
                },

                panelTouchStart(e) {
                    this.panelTouchStartY = e.touches[0].clientY;
                },

                panelTouchMove(e) {
                    const deltaY = e.touches[0].clientY - this.panelTouchStartY;
                    if (deltaY > 0) {
                        e.preventDefault();
                        this.panelDragY = deltaY;
                    }
                },

                panelTouchEnd() {
                    if (this.panelDragY > 80) {
                        this.closeDetail();
                    } else {
                        this.panelDragY = 0;
                    }
                },

                // Wat er nog over is voor DEZE klant: de winkelvoorraad min wat hij
                // zelf al in zijn mandje heeft. Bij een product uit een deegpot telt
                // ook mee wat er van de ANDERE producten uit diezelfde bak in het
                // mandje ligt: die delen een plafond in kilo's, dus zes broden
                // verlagen het aantal pistolets. Zonder dat belooft de teller iets
                // wat het eigen mandje al heeft opgemaakt, en loopt de klant pas bij
                // het afrekenen tegen de muur.
                remainingForCustomer(product) {
                    if (!product || !product.availability) return null;
                    // Bewust cartQuantities en niet localStorage: dit is reactief, dus
                    // de teller zakt meteen als er iets in het mandje gaat. Rauw uit
                    // localStorage lezen zou pas bij de volgende paginalading kloppen.
                    var eigen = this.cartQuantities[product.id] || 0;
                    var rest = Math.max(0, product.availability.available - eigen);

                    var pool = product.availability.pool;
                    if (!pool) return rest;

                    // De bak rekent in grammen; elk product weegt anders.
                    var perStuk = parseFloat(pool.grams_per_piece);
                    if (!(perStuk > 0)) return rest;
                    var gebruikt = 0;
                    for (var i = 0; i < this.products.length; i++) {
                        var ander = this.products[i];
                        var anderPool = ander.availability ? ander.availability.pool : null;
                        if (!anderPool || anderPool.id !== pool.id) continue;
                        var aantal = this.cartQuantities[ander.id] || 0;
                        if (aantal) gebruikt += aantal * parseFloat(anderPool.grams_per_piece);
                    }
                    var vrij = Math.max(0, parseFloat(pool.free_grams) - gebruikt);
                    return Math.min(rest, Math.floor(vrij / perStuk));
                },

                // De tekst rechtsboven op de foto. Null betekent: geen teller tonen.
                availabilityLabel(product) {
                    var rest = this.remainingForCustomer(product);
                    if (rest === null) return null;
                    if (rest > 0) return winkelZin(gettext('Nog %(aantal)s beschikbaar'), { aantal: rest });
                    // Op door je eigen mandje is iets anders dan op doordat de bak
                    // leeg is geraakt aan een ANDER product uit dezelfde bak. Zeg
                    // niet "alles in je mandje" bij iemand met een leeg mandje.
                    return (this.cartQuantities[product.id] || 0) > 0
                        ? gettext('Alles in je mandje')
                        : gettext('Niet meer beschikbaar');
                },

                getRemainingCapacity(productId) {
                    const product = this._vindInCatalogus(productId);
                    if (!product || !product.availability) return 20;
                    const rest = this.remainingForCustomer(product);
                    return rest === null ? 20 : rest;
                },

                changeDetailQty(delta) {
                    const pid = this.detailVariant ? this.detailVariant.id : (this.selectedProduct ? this.selectedProduct.id : null);
                    const maxQty = pid ? Math.min(999, this.getRemainingCapacity(pid) + this.detailQty) : 999;
                    this.detailQty = Math.max(1, Math.min(maxQty, this.detailQty + delta));
                },

                addDetailToCart() {
                    if (!this.selectedProduct) return;
                    // Block if variants exist but none selected
                    if (this.selectedProduct.variants && this.selectedProduct.variants.length > 0 && !this.detailVariant) return;
                    // Custom text: strikt -- alleen niet-lege tekst telt mee, geen fee bij leeg.
                    const customText = (
                        this.selectedProduct.allows_custom_text
                        && this.detailCustomTextEnabled
                        && this.detailCustomText.trim().length > 0
                    ) ? this.detailCustomText.trim() : null;
                    const customTextFee = customText
                        ? (parseFloat(this.selectedProduct.custom_text_fee) || 0)
                        : 0;
                    this.addToCart(this.selectedProduct, this.detailQty, customText, customTextFee);
                    this.detailQty = 1;
                    this.detailCustomTextEnabled = false;
                    this.detailCustomText = '';
                    this.closeDetail();
                },

                renderStars(score) {
                    const full = Math.round(parseFloat(score));
                    let html = '';
                    for (let i = 1; i <= 5; i++) {
                        html += i <= full ? '\u2605' : '<span class="empty">\u2605</span>';
                    }
                    return html;
                },

                addToCart(product, qty, customText, customTextFee) {
                    if (!qty) qty = 1;
                    if (customText === undefined) customText = null;
                    if (customTextFee === undefined) customTextFee = 0;
                    // Een product met varianten gaat altijd als variant het mandje in:
                    // bij één variant die, bij meer eerst kiezen in het paneel.
                    var variant = this.detailVariant;
                    if (!variant && product.variants && product.variants.length === 1) {
                        // Die ene variant moet wel te kiezen zijn (niet op, levertijd
                        // haalbaar); anders het paneel, dat de staat laat zien.
                        if (!this.variantKiesbaar(product.variants[0])) {
                            this.openDetailPanel(product);
                            return;
                        }
                        variant = product.variants[0];
                    }
                    if (!variant && this.heeftKeuze(product)) {
                        this.openDetailPanel(product);
                        return;
                    }
                    // Nog geen dag: eerst de dag vragen, daarna gaat het erin (voordeur.js).
                    if (window.Voordeur && Voordeur.wachtOpDag(this, product, variant, qty, customText, customTextFee)) return;
                    try {
                        // Mandjesregel en wegschrijven: mandje-toevoegen.js (gedeeld met de productpagina).
                        const item = MandjeToevoegen.regel(product, variant, qty, this.detailOptions, customText, customTextFee);
                        if (MandjeToevoegen.zet(item, qty) !== 'erin') return;
                        this.loadCartQuantities();
                        MandjeToevoegen.laatZien(qty, item.name, (n, naam) => this.showToast(n, naam));
                    } catch (e) {
                        console.error('Kon product niet toevoegen aan winkelwagen', e);
                    }
                },

                updateCartQty(productId, delta) {
                    try {
                        let cart = JSON.parse(localStorage.getItem('cart') || '[]');
                        const item = cart.find(i => i.product_id === productId);
                        if (!item) return;
                        // Een boeking telt niet op (boeking-los.js); weghalen mag wel.
                        if ((item.is_boeking || item.is_digitaal) && delta > 0) return;
                        const remaining = this.getRemainingCapacity(productId);
                        const maxQty = Math.min(999, item.quantity + remaining);
                        item.quantity = Math.max(0, Math.min(maxQty, item.quantity + delta));
                        if (item.quantity <= 0) {
                            cart = cart.filter(i => i.product_id !== productId);
                        }
                        localStorage.setItem('cart', JSON.stringify(cart));
                        window.dispatchEvent(new CustomEvent('cart-updated'));
                        this.loadCartQuantities();
                    } catch (e) {
                        console.error('Kon winkelwagen niet updaten', e);
                    }
                },

                // Hele zinnen met meervoud en bedrag (46T009); zonder catalogus NL.
                beoordelingenTekst(aantal) {
                    var n = Number(aantal) || 0;
                    return winkelZin(ngettext('%(aantal)s beoordeling', '%(aantal)s beoordelingen', n), { aantal: n });
                },
                perStukTekst(prijs) {
                    return winkelZin(gettext('+%(prijs)s per stuk'), { prijs: this.formatPrice(prijs) });
                },

                showToast(qtyOrMessage, name) {
                    if (typeof qtyOrMessage === 'string' && !name) {
                        this.toastMessage = qtyOrMessage;
                    } else {
                        this.toastMessage = qtyOrMessage > 1
                            ? winkelZin(gettext('%(aantal)s\u00d7 %(naam)s in je mandje'), { aantal: qtyOrMessage, naam: name })
                            : winkelZin(gettext('%(naam)s in je mandje'), { naam: name });
                    }
                    this.toastVisible = true;
                    clearTimeout(this.toastTimer);
                    this.toastTimer = setTimeout(() => {
                        this.toastVisible = false;
                    }, 4000);
                }
            }));

        });
