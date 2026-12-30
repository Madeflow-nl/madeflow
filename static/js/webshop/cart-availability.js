/**
 * Cart Availability — spil-module voor productbeschikbaarheid van het mandje (#19).
 *
 * Verantwoordelijkheden:
 *  - mandje-product-ids uit localStorage (`cart`) lezen;
 *  - de `products`-querystring bouwen voor de date-/checkout-endpoints;
 *  - de gedeelde dag-formatter ("&" + volle namen, bv. "woensdag & vrijdag");
 *  - backend `product_blocks` omzetten naar de bestaande `closedDates`-vorm
 *    ({date, reason}) zodat CalendarUtils.buildCalendarMonth ze als rode dag
 *    met reden rendert (geen aparte render-tak nodig);
 *  - gedeelde client-state (cart_conflict + per-product samenvatting) publiceren
 *    via een window-event, zodat datumpicker, checkout en mandje meelezen.
 *
 * Safari 14 / iOS 14 baseline: geen moderne API's zonder fallback. Pure helpers,
 * geen Alpine, geen DOM behalve het publish-event.
 *
 * Paginataal (49T030): redenzinnen, conflictbanner en terugvalnamen als hele zinnen uit de
 * JS-catalogus; zonder catalogus of in NL woordelijk de vaste Nederlandse tekst.
 */
window.CartAvailability = (function () {
  'use strict';

  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }
  function vul(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  // ISO weekday 1..7 (1=ma ... 7=zo). Index 0 = zondag (JS getDay-conventie),
  // dus ISO 7 -> 7 % 7 = 0 = zondag, ISO 1 -> maandag, ISO 6 -> zaterdag.
  var DAY_NAMES_LONG = [
    'zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'
  ];

  var CONFLICT_BANNER = gettext(
    'Deze producten kunnen niet op dezelfde dag worden afgehaald. Plaats ze als aparte bestellingen of haal een product weg.');

  // Gedeelde client-state, herbruikbaar door meerdere componenten.
  var _state = { cartConflict: false, cartProducts: [], productBlocks: [] };
  var _volSet = {};  // laatste `vol_voor_mandje`, voor `isMandjeVol`

  /**
   * Formatteer ISO-weekdagen naar volle namen met een koppelwoord voor de laatste.
   * Default koppelwoord "&" (compacte tooltip/badge); "en" voor lopende zinnen.
   * [3,5] -> "woensdag & vrijdag"; [3,5,6] -> "woensdag, vrijdag & zaterdag".
   * @param {number[]} days  ISO weekdays (1=ma ... 7=zo)
   * @param {string} [conjunction]  koppelwoord voor de laatste dag, default "&"
   * @returns {string}
   */
  function formatDays(days, conjunction) {
    if (!days || days.length === 0) return '';
    var sep = conjunction || '&';
    var sorted = days.slice().sort(function (a, b) { return a - b; });
    var names = sorted.map(function (d) { return DAY_NAMES_LONG[d % 7]; });
    if (names.length === 1) return names[0];
    return names.slice(0, -1).join(', ') + ' ' + sep + ' ' + names[names.length - 1];
  }

  // Paginataal en dagnamen in die taal (46T006). NL blijft woordelijk formatDays; andere
  // talen via Intl, zonder Intl of bij een fout de NL-naam (Safari 14 kent weekday wel).
  var DAY_NAMES_SHORT = ['zo', 'ma', 'di', 'wo', 'do', 'vr', 'za'];

  function paginaTaal() {
    return (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
  }

  function pgettext(context, s) {
    return window.django && typeof django.pgettext === 'function' ? django.pgettext(context, s) : s;
  }

  /**
   * "1 artikel" / "3 artikelen" in de paginataal (49T003), met echt meervoud uit de catalogus.
   * Zonder catalogus woordelijk de NL-vorm.
   * @param {number} n
   * @returns {string}
   */
  function aantalArtikelen(n) {
    var fmt = window.django && typeof django.ngettext === 'function'
      ? django.ngettext('%(aantal)s artikel', '%(aantal)s artikelen', n)
      : (n === 1 ? '%(aantal)s artikel' : '%(aantal)s artikelen');
    return fmt.replace('%(aantal)s', String(n));
  }

  /**
   * Naam van een ISO-weekdag (1=ma ... 7=zo) in de paginataal.
   * @param {number} iso
   * @param {string} [vorm]  "long" (default) of "short"
   * @returns {string}
   */
  function dagNaam(iso, vorm) {
    var n = Number(iso) % 7;
    var taal = paginaTaal();
    if (taal.indexOf('nl') !== 0 && window.Intl) {
      try {
        // 7 januari 2024 is een zondag; +n geeft de gevraagde weekdag.
        return new Date(2024, 0, 7 + n).toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { weekday: vorm === 'short' ? 'short' : 'long' });
      } catch (e) { /* onbekende taal: NL-naam */ }
    }
    return (vorm === 'short' ? DAY_NAMES_SHORT : DAY_NAMES_LONG)[n];
  }

  /**
   * Als formatDays, maar in de paginataal. NL geeft exact formatDays; "&" blijft "&",
   * "en" komt uit de catalogus (context "dagen").
   * @param {number[]} days
   * @param {string} [conjunction]
   * @returns {string}
   */
  function formatDaysTaal(days, conjunction) {
    if (paginaTaal().indexOf('nl') === 0) return formatDays(days, conjunction);
    if (!days || days.length === 0) return '';
    var sep = conjunction === 'en' ? pgettext('dagen', 'en')
      : conjunction === 'of' ? pgettext('dagen', 'of') : (conjunction || '&');
    var names = days.slice().sort(function (a, b) { return a - b; }).map(function (d) { return dagNaam(d); });
    if (names.length === 1) return names[0];
    return names.slice(0, -1).join(', ') + ' ' + sep + ' ' + names[names.length - 1];
  }

  var MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli',
    'augustus', 'september', 'oktober', 'november', 'december'];

  /**
   * "1 december" in de paginataal (NL woordelijk, anders Intl). Ongeldig -> de invoer.
   * @param {string} iso  YYYY-MM-DD
   * @returns {string}
   */
  function datumDagMaand(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    if (!m) return iso || '';
    var taal = paginaTaal();
    if (taal.indexOf('nl') !== 0 && window.Intl) {
      try {
        return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
          .toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { day: 'numeric', month: 'long' });
      } catch (e) { /* onbekende taal: NL */ }
    }
    return Number(m[3]) + ' ' + MAANDEN[Number(m[2]) - 1];
  }

  /** Vandaag als YYYY-MM-DD in de lokale tijd van de bezoeker. */
  function vandaagIso() {
    var d = new Date();
    var mm = String(d.getMonth() + 1);
    var dd = String(d.getDate());
    return d.getFullYear() + '-' + (mm.length < 2 ? '0' + mm : mm) + '-' + (dd.length < 2 ? '0' + dd : dd);
  }

  /**
   * Ligt de eerste besteldag van dit product (catalogus- of mandjeregel met
   * `available_from`) na de gegeven dag? Zonder dag: na vandaag; dan opent een
   * link er eerst de dagkiezer (voordeur.js). Met de gekozen dag: de kaart toont
   * "Beschikbaar vanaf" alleen als het juist dáárdoor niet kan.
   * @param {object} p
   * @param {string} [dagIso]  YYYY-MM-DD, de gekozen dag
   */
  function nogNietBestelbaar(p, dagIso) {
    var dag = /^\d{4}-\d{2}-\d{2}$/.test(dagIso || '') ? dagIso : vandaagIso();
    return !!(p && p.available_from && p.available_from > dag);
  }

  /**
   * Reden-zin voor één blokkerend product, bv. "Krentenbol: alleen op zaterdag".
   * Valt de dag vóór de eerste besteldag: "Kerststol: te bestellen vanaf 1 december".
   * Zonder available_days (bv. een te-vroeg-blokkade) een neutrale fallback.
   * @param {{name:string, available_days:number[], available_from:(string|null)}} block
   * @param {string} [dateStr]  de geblokkeerde dag (YYYY-MM-DD)
   * @returns {string}
   */
  function blockReason(block, dateStr) {
    if (block && block.available_from && dateStr && dateStr < block.available_from) {
      return vul(gettext('%(naam)s: te bestellen vanaf %(datum)s'),
        { naam: block.name, datum: datumDagMaand(block.available_from) });
    }
    var days = block && block.available_days ? block.available_days : [];
    if (days.length === 0) {
      return vul(gettext('%(naam)s: niet beschikbaar op deze dag'),
        { naam: block && block.name ? block.name : gettext('Product') });
    }
    return vul(gettext('%(naam)s: alleen op %(dagen)s'), { naam: block.name, dagen: formatDaysTaal(days) });
  }

  /**
   * Het actiecode-cadeau uit de deeplink (promo-link.js) telt mee voor de dagkeuze,
   * net als een product in het mandje (docs/features/actiecodes.md). Anders null.
   */
  function promoGift() {
    try {
      var s = window.Alpine && typeof Alpine.store === 'function' ? Alpine.store('promoLink') : null;
      if (s && s.inCart && s.quote && s.quote.product_id) {
        return { product_id: s.quote.product_id, name: s.productName || gettext('Cadeau'), quantity: s.quote.quantity || 1 };
      }
    } catch (e) { /* geen store: geen cadeau */ }
    return null;
  }

  /** Lees de mandje-product-ids uit localStorage (`cart`), plus het cadeau. Fail-safe -> []. */
  function cartProductIds() {
    try {
      var cart = JSON.parse(localStorage.getItem('cart') || '[]');
      if (!Array.isArray(cart)) return [];
      var ids = [];
      for (var i = 0; i < cart.length; i++) {
        if (cart[i] && cart[i].product_id != null) ids.push(cart[i].product_id);
      }
      var gift = promoGift();
      if (gift && ids.indexOf(gift.product_id) === -1) ids.push(gift.product_id);
      // Het product dat in de dagkiezer op een dag wacht (voordeur.js) telt mee,
      // zodat dagen waarop het niet kan (kerststol voor 1 dec) niet kiesbaar zijn.
      var wacht = window.Voordeur && typeof Voordeur.wachtendId === 'function' ? Voordeur.wachtendId() : null;
      if (wacht != null && ids.indexOf(wacht) === -1) ids.push(wacht);
      return ids;
    } catch (e) {
      return [];
    }
  }

  /**
   * Alleen recepten (digitale producten) in het mandje? Die hebben geen dag nodig
   * (docs/features/digitale-download.md). Leeg of onleesbaar mandje -> false.
   */
  function alleenRecepten() {
    try {
      var cart = JSON.parse(localStorage.getItem('cart') || '[]');
      if (!Array.isArray(cart) || cart.length === 0) return false;
      for (var i = 0; i < cart.length; i++) {
        if (!cart[i] || !cart[i].is_digitaal) return false;
      }
      return true;
    } catch (e) {
      return false;
    }
  }

  /** Comma-separated `products`-param, of '' bij een lege kar. */
  function productsParam() {
    var ids = cartProductIds();
    return ids.length ? ids.join(',') : '';
  }

  /**
   * Zet backend `product_blocks` ([{date, products:[{name, available_days}]}])
   * om naar de bestaande closedDates-vorm ([{date, reason}]) voor buildCalendarMonth.
   * Meerdere producten op één dag worden met "; " samengevoegd.
   * @param {Array} productBlocks
   * @returns {Array<{date:string, reason:string}>}
   */
  function blocksToClosedDates(productBlocks) {
    var out = [];
    if (!productBlocks) return out;
    for (var i = 0; i < productBlocks.length; i++) {
      var pb = productBlocks[i];
      var reasons = [];
      for (var j = 0; j < pb.products.length; j++) {
        reasons.push(blockReason(pb.products[j], pb.date));
      }
      out.push({ date: pb.date, reason: reasons.join('; ') });
    }
    return out;
  }

  /**
   * Plak de mandje-`products`-param aan een endpoint-URL als de kar niet leeg is.
   * Kiest zelf ? of & afhankelijk van of de URL al een querystring heeft.
   * @param {string} url
   * @returns {string}
   */
  function appendProducts(url) {
    var p = productsParam();
    if (!p) return url;
    var aantallen = aantallenParam();
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'products=' + encodeURIComponent(p) +
      (aantallen ? '&aantallen=' + encodeURIComponent(aantallen) : '');
  }

  /** `id:aantal`-paren van de mand (per product opgeteld), voor "vol voor dit mandje". */
  function aantallenParam() {
    var totals = cartTotalsPerProduct();
    var paren = [];
    for (var i = 0; i < totals.length; i++) {
      if (totals[i].quantity > 0) paren.push(totals[i].product_id + ':' + totals[i].quantity);
    }
    return paren.join(',');
  }

  /**
   * Volle dagen voor dit mandje (`vol_voor_mandje`) worden niet kiesbaar: weg uit
   * de groene dagen, met `mandje_vol` in de gesloten dagen (de kalender toont
   * "vol"; los van `vol`, dat buiten de boekmodus bewust rood blijft).
   * Zo slaat ook de stille dagkeuze (eerste groene dag) ze over. Uitzondering: de
   * dag die al gekozen is blijft staan, zodat de kaart bij de dag (COMMIT_4) kan
   * zeggen wat er op is en welke dag wel past. Oude respons zonder veld: niets.
   * Zonder `voorstel_dag` past het mandje op geen enkele getoetste dag: dan blijft
   * alles staan, anders kiest de stille keuze een ongetoetste dag weken verder.
   * De kaart bij de dag zegt dan wat er op is.
   *
   * `kiesbaar` (de datumbalk op de productpagina): niets valt weg, de dagen krijgen
   * alleen "vol". Kiezen kort dan het mandje, met de melding en "Toch liever"
   * (mandje-gekort.js); zo kan de klant ook naar een dag waar een deel past.
   */
  function markeerVolleDagen(target, data, kiesbaar) {
    var vol = (data && data.vol_voor_mandje) || [];
    var volSet = {};
    for (var i = 0; i < vol.length; i++) volSet[vol[i]] = true;
    _volSet = volSet;
    if (vol.length === 0 || (!kiesbaar && !data.voorstel_dag)) return;
    var houd = kiesbaar ? '' : (target.selectedDate || '');
    if (!kiesbaar) {
      target.availableDates = target.availableDates.filter(function (x) {
        var d = typeof x === 'string' ? x : x.date;
        return !volSet[d] || d === houd;
      });
    }
    var bekend = {};
    for (var j = 0; j < target.closedDates.length; j++) {
      var c = target.closedDates[j];
      bekend[typeof c === 'string' ? c : c.date] = true;
    }
    for (var k = 0; k < vol.length; k++) {
      if (!bekend[vol[k]] && vol[k] !== houd) {
        target.closedDates.push({ date: vol[k], reason: pgettext('dag', 'Vol'), mandje_vol: true });
      }
    }
  }

  /**
   * Pas een availability-/checkout-config-respons toe op een Alpine-component:
   * zet de datum-velden en de gedeelde state in één keer. Gedeeld door de
   * datumpicker-stijl consumers zodat de logica niet per component drift.
   * @param {Object} target  het Alpine-component (this)
   * @param {Object} data  respons van available_dates / checkout_config
   */
  function applyDatesResponse(target, data) {
    target.availableDates = data.available_dates || [];
    target.closedDates = data.closed_dates || [];
    target.productBlocks = data.product_blocks || [];
    target.cartConflict = !!(data && data.cart_conflict);
    markeerVolleDagen(target, data);
    setStateFromResponse(data);
  }

  /** Past het mandje volgens de laatste datumcheck niet op *dag*? */
  function isMandjeVol(dag) {
    return !!_volSet[dag];
  }

  /** Huidige gedeelde state (referentie, niet kopiëren). */
  function getState() {
    return _state;
  }

  /**
   * Werk de gedeelde state bij uit een availability-respons en publiceer een
   * `cart-availability-updated`-event. Een respons zonder product-velden (lege
   * kar of mislukte filtering) reset naar "geen conflict" (fail-open).
   * @param {Object} data  respons van available_dates / checkout_config
   */
  function setStateFromResponse(data) {
    _state = {
      cartConflict: !!(data && data.cart_conflict),
      cartProducts: (data && data.cart_products) || [],
      productBlocks: (data && data.product_blocks) || []
    };
    try {
      window.dispatchEvent(new CustomEvent('cart-availability-updated', { detail: _state }));
    } catch (e) { /* CustomEvent niet beschikbaar: state blijft leesbaar via getState() */ }
  }

  /**
   * Lees de mand als [{product_id, name, quantity}], gesommeerd per product.
   * Varianten/opties van hetzelfde product tellen op tot één regel, net als de
   * aantal-badge op de productenpagina. Fail-safe -> [].
   * @returns {Array<{product_id:number, name:string, quantity:number}>}
   */
  function cartTotalsPerProduct() {
    var totals = {};
    var order = [];
    try {
      var cart = JSON.parse(localStorage.getItem('cart') || '[]');
      if (!Array.isArray(cart)) return [];
      for (var i = 0; i < cart.length; i++) {
        var item = cart[i];
        if (!item || item.product_id == null) continue;
        var pid = item.product_id;
        if (!totals[pid]) {
          totals[pid] = { product_id: pid, name: item.name || gettext('Product'), quantity: 0 };
          order.push(pid);
        }
        totals[pid].quantity += item.quantity || 0;
      }
    } catch (e) {
      return [];
    }
    var gift = promoGift();
    if (gift) {
      if (!totals[gift.product_id]) {
        totals[gift.product_id] = { product_id: gift.product_id, name: gift.name, quantity: 0 };
        order.push(gift.product_id);
      }
      totals[gift.product_id].quantity += gift.quantity;
    }
    return order.map(function (pid) { return totals[pid]; });
  }

  /**
   * Haal het cap-restant voor één datum op bij het date-endpoint.
   *
   * Fail-open: een lege kar, een mislukte call of een respons zonder
   * `cart_capacity` levert null op. De klant wordt dan niet gewaarschuwd, maar de
   * server weigert bij het indienen alsnog - dat blijft de harde muur.
   * @param {string} dateStr  YYYY-MM-DD
   * @param {string|number} [locationId]
   * @returns {Promise<Object|null>}
   */
  function fetchCartCapacity(dateStr, locationId) {
    var products = productsParam();
    if (!dateStr || !products) return Promise.resolve(null);
    var url = '/api/available-dates/?date=' + encodeURIComponent(dateStr) +
      '&products=' + encodeURIComponent(products);
    if (locationId) url += '&location=' + encodeURIComponent(locationId);
    return fetch(url, { credentials: 'same-origin' })
      .then(function (resp) { return resp.ok ? resp.json() : null; })
      .then(function (data) { return (data && data.cart_capacity) || null; })
      .catch(function () { return null; });
  }

  /**
   * Vergelijk de mand met een `cart_capacity`-payload.
   *
   * Geeft per product dat niet past {product_id, name, wanted, available} terug;
   * een passende mand geeft []. Producten zonder cap staan niet in de payload en
   * kunnen dus nooit een tekort geven.
   *
   * Grens: varianten van hetzelfde cap-product delen de planningslagen (die
   * zitten op de capacity_root); alleen de voorraad is per variant. Twee zulke
   * producten die apart wél passen maar samen niet door een gedeelde laag,
   * glippen hier dus doorheen; de server-muur bij het indienen vangt dat.
   * @param {Object|null} cartCapacity  het `cart_capacity`-blok uit de respons
   * @returns {Array<{product_id:number, name:string, wanted:number, available:number}>}
   */
  function cartShortfall(cartCapacity) {
    var rows = (cartCapacity && cartCapacity.products) || [];
    if (rows.length === 0) return [];
    var availableByProduct = {};
    for (var i = 0; i < rows.length; i++) {
      availableByProduct[rows[i].product_id] = rows[i];
    }
    var shortfall = [];
    var totals = cartTotalsPerProduct();
    for (var j = 0; j < totals.length; j++) {
      var wanted = totals[j];
      var info = availableByProduct[wanted.product_id];
      if (!info) continue;
      if (wanted.quantity > info.available) {
        shortfall.push({
          product_id: wanted.product_id,
          name: info.name || wanted.name,
          wanted: wanted.quantity,
          available: info.available
        });
      }
    }
    return shortfall;
  }

  return {
    formatDays: formatDays,
    formatDaysTaal: formatDaysTaal,
    dagNaam: dagNaam,
    blockReason: blockReason,
    datumDagMaand: datumDagMaand,
    nogNietBestelbaar: nogNietBestelbaar,
    cartProductIds: cartProductIds,
    alleenRecepten: alleenRecepten,
    cartTotalsPerProduct: cartTotalsPerProduct,
    productsParam: productsParam,
    appendProducts: appendProducts,
    aantallenParam: aantallenParam,
    markeerVolleDagen: markeerVolleDagen,
    isMandjeVol: isMandjeVol,
    blocksToClosedDates: blocksToClosedDates,
    applyDatesResponse: applyDatesResponse,
    fetchCartCapacity: fetchCartCapacity,
    cartShortfall: cartShortfall,
    getState: getState,
    aantalArtikelen: aantalArtikelen,
    setStateFromResponse: setStateFromResponse,
    CONFLICT_BANNER: CONFLICT_BANNER
  };
})();
