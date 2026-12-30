/**
 * Cadeaulink uit de mail (docs/features/broodje-als-cadeautje.md).
 *
 * De knop "Bestel mijn cadeaubroodje" opent de gewone bestelflow met het cadeau
 * in het fragment: /bestellen/start/#cadeau=<checkouttoken>[&bevestig=<token>].
 * Dit script staat synchroon bovenin elke webshoppagina (vóór telemetrie):
 *
 * - Het leest het fragment één keer, bewaart beide tokens alleen in
 *   sessionStorage van dit tabblad en haalt het fragment meteen uit de
 *   adresbalk. Nooit querystring, localStorage, console of telemetrie.
 *   checkout-gift-state.js pakt het cadeau daarna op (mandje en checkout).
 *
 * - Bevestigen (alleen bij een eigen aanmelding, dus alleen als `bevestig`
 *   meekomt): nooit op de GET van de link, want mailscanners openen links
 *   vooraf. Pas bij de eerste echte handeling van een mens in een zichtbare
 *   pagina (tik, klik of toets, `isTrusted`) volgt één POST naar
 *   /cadeau/bevestig/ met CSRF. Lukt die niet zeker (netwerk, 5xx, 429), dan
 *   blijft het token bewaard voor de volgende handeling of pagina; bij een
 *   definitief antwoord (2xx of andere 4xx) wordt het gewist. De server is
 *   idempotent en fail-closed.
 *
 * - Bedankpagina uit de bevestigmail (sep 2026): /cadeau/aangemeld/#bevestig=<token>.
 *   Ook daar gaat het fragment meteen uit de adresbalk, maar dit script
 *   bevestigt er niet zelf: gift-confirm-page.js haalt het token op via
 *   pageConfirmToken() en doet de POST. Geen opslag in gift_confirm, dus geen
 *   tweede POST via armConfirm.
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
window.GiftLink = (function () {
  'use strict';

  var GIFT_KEY = 'checkout_gift';
  var CONFIRM_KEY = 'gift_confirm';
  var CONFIRM_URL = '/cadeau/bevestig/';
  var CONFIRM_PAGE = '/cadeau/aangemeld/';
  var EVENTS = ['pointerdown', 'touchstart', 'keydown'];
  var MAX_ATTEMPTS = 3;  // per pagina; daarna probeert de volgende pagina het opnieuw

  function sessionStore() {
    try { return window.sessionStorage; } catch (e) { return null; }
  }

  function read(storage, key) {
    if (!storage) return '';
    try { return storage.getItem(key) || ''; } catch (e) { return ''; }
  }

  function write(storage, key, value) {
    if (!storage) return;
    try {
      if (value) storage.setItem(key, value);
      else storage.removeItem(key);
    } catch (e) { /* opslag geblokkeerd: dan alleen in dit scherm */ }
  }

  /**
   * Lees `#cadeau=...&bevestig=...`, bewaar per tabblad en haal het uit de URL.
   * Op de bedankpagina alleen `#bevestig=...`: uit de URL, terug als `page`.
   */
  function take(loc, hist, storage) {
    var hash = (loc && loc.hash) || '';
    var onPage = !!loc && loc.pathname === CONFIRM_PAGE && hash.indexOf('bevestig=') !== -1;
    if (hash.indexOf('cadeau=') === -1 && !onPage) return { token: '', confirm: '', page: '' };
    var params = null;
    try { params = new URLSearchParams(hash.slice(1)); } catch (e) { params = null; }
    var token = params ? (params.get('cadeau') || '').trim() : '';
    var confirm = params ? (params.get('bevestig') || '').trim() : '';
    try { hist.replaceState(hist.state, '', loc.pathname + loc.search); } catch (e) { /* oude browser */ }
    if (onPage && !token) return { token: '', confirm: '', page: confirm };
    if (token) write(storage, GIFT_KEY, JSON.stringify({ gift_token: token }));
    if (confirm) write(storage, CONFIRM_KEY, confirm);
    return { token: token, confirm: confirm, page: '' };
  }

  function csrfToken(doc) {
    var match = (doc.cookie || '').match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  /**
   * Eén bevestigingspoging. Resultaat: 'done' (definitief, token gewist) of
   * 'retry' (onzeker, token blijft voor een volgende handeling).
   */
  function confirmOnce(token, deps) {
    var doFetch = deps.fetch;
    var doc = deps.document;
    var ensureCookie = csrfToken(doc)
      ? Promise.resolve()
      : doFetch(CONFIRM_URL, { method: 'GET', credentials: 'same-origin' });
    return ensureCookie
      .then(function () {
        return doFetch(CONFIRM_URL, {
          method: 'POST',
          credentials: 'same-origin',
          keepalive: true,
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken(doc) },
          body: JSON.stringify({ token: token })
        });
      })
      .then(function (res) {
        var definitive = (res.status >= 200 && res.status < 300) ||
          (res.status >= 400 && res.status < 500 && res.status !== 429);
        return definitive ? 'done' : 'retry';
      }, function () { return 'retry'; });
  }

  /**
   * Wacht op de eerste echte handeling in een zichtbare pagina en bevestig dan.
   * Geeft een functie terug die het wachten stopt (voor tests).
   */
  function armConfirm(deps) {
    deps = deps || {};
    var win = deps.window || window;
    var doc = deps.document || document;
    var storage = deps.storage !== undefined ? deps.storage : sessionStore();
    var fetchFn = deps.fetch || function (url, opts) { return win.fetch(url, opts); };
    var memory = deps.token || '';
    var busy = false;
    var attempts = 0;

    function pending() { return read(storage, CONFIRM_KEY) || memory; }

    function stop() {
      EVENTS.forEach(function (name) { doc.removeEventListener(name, onAct, true); });
    }

    function onAct(event) {
      if (busy || attempts >= MAX_ATTEMPTS || !event || event.isTrusted !== true) return;
      if (doc.visibilityState && doc.visibilityState !== 'visible') return;
      var token = pending();
      if (!token) { stop(); return; }
      busy = true;
      attempts += 1;
      confirmOnce(token, { fetch: fetchFn, document: doc }).then(function (outcome) {
        busy = false;
        if (outcome === 'done') {
          memory = '';
          write(storage, CONFIRM_KEY, '');
          stop();
        }
        if (deps.onResult) deps.onResult(outcome);
      });
    }

    if (!pending() || (!win.fetch && !deps.fetch)) return stop;
    EVENTS.forEach(function (name) { doc.addEventListener(name, onAct, true); });
    return stop;
  }

  // Direct bij het laden: vóór telemetrie de URL kan vastleggen.
  var taken = take(window.location, window.history, sessionStore());

  /** checkout-gift-state.js: vers token uit deze pageload (ook zonder opslag). */
  function initialToken() {
    var token = taken.token;
    taken.token = '';
    return token;
  }

  /** gift-confirm-page.js: het token van de bedankpagina, één keer. */
  function pageConfirmToken() {
    var token = taken.page;
    taken.page = '';
    return token;
  }

  armConfirm({ token: taken.confirm });

  return {
    take: take,
    armConfirm: armConfirm,
    confirmOnce: confirmOnce,
    initialToken: initialToken,
    pageConfirmToken: pageConfirmToken,
    csrfToken: csrfToken,
    CONFIRM_URL: CONFIRM_URL,
    CONFIRM_KEY: CONFIRM_KEY,
    GIFT_KEY: GIFT_KEY
  };
})();
