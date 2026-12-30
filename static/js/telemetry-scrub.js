/**
 * Geheimen uit browsertelemetrie (Sentry en PostHog), vóór verzending.
 *
 * Eén bron voor de webshop- en backoffice-snippets; zelfde regels als de server
 * (core/sentry_filter.py, core/tests_gift_token_redaction.py bewaakt de pariteit):
 *
 * - token-URL's (login-, afmeld-, activatie- en cadeaulinks, ook `#cadeau=`),
 *   ook URL-gecodeerd (`?next=%2Fcadeau%2Fbevestigen%2F...`);
 * - querywaarden die een code of token dragen (`?gift_code=`, `&token=`, ...);
 * - een cadeaucode in het uitgifteformaat `<PREFIX>-XXXX-XXXX` of `XXXX-XXXX`
 *   (hoofdletters, tekens zonder 0/1/I/L/O; kleine letters bewust niet, zodat
 *   productslugs niet vals geraakt worden);
 * - sleutels die altijd een geheim dragen (`gift_code`, `gift_token`, ...).
 *
 * `isTokenPage` markeert pagina's met een token in pad of DOM (formulier-action,
 * links), `isPiiPage` backofficepagina's met klantgegevens in attributen
 * (`mailto:`, `tel:`): daar start Session Replay niet, want DOM-attributen
 * worden niet gemaskeerd. Zie docs/features/observability.md.
 *
 * Safari 14 / iOS 14 baseline: ES5, geen lookbehind.
 */
window.MadeFlowScrub = (function () {
  'use strict';

  var PREFIXES = [
    '/account/auto-login/',
    '/account/mail/afmelden/',
    '/account/herinnering/',
    '/account/wachtwoord-instellen/',
    '/vaste-bestelling/activeren/',
    '/cadeau/bevestigen/',
    '/cadeau/doorgeven/',
    '/bestelling/',
    '/webhooks/vervoerder/',
    '/winkel-voorbeeld/',
    '/account/inloglink/',
    '/account/activeren/',
    '/account/aanmaken/',
    '/demo-login/',
    '/onderteken/',
    '/ophaalpunt/bedankt/',
    '/betaling/terug/',
    '/vandaag/reserveer/terug/',
    '/vandaag/reserveer/status/',
    '/betaling/mislukt/',
    '/betaling/opnieuw/',
    '/bevestiging/',
    '/betaal/f/',
    '/herhaling/bevestigen/',
    '/herhaling/bevestigd/',
    '/api/open-order/',
    '/wachtwoord-instellen/',
    '/betaald/',
    '/orders/boekhouder/',
    '/api/orders/',
    '#cadeau='
  ];
  var PARAMS = [
    'gift_code', 'gift_token', 'cadeau', 'bevestig', 'code', 'token',
    'confirm_token', 'share_token', 'checkout_token'
  ];
  // 'token' niet als sleutel: PostHog stuurt zijn publieke projectkey als `token`.
  var SECRET_KEYS = [
    'gift_code', 'gift_token', 'cadeau', 'bevestig', 'confirm_token', 'share_token',
    'checkout_token', 'raw_code'
  ];
  var ENCODED = { '/': '(?:/|%(?:25)?2[Ff])', '#': '(?:#|%(?:25)?23)', '=': '(?:=|%(?:25)?3[Dd])' };
  var MAX_DEPTH = 20;

  function prefixPattern(prefix) {
    var out = '';
    for (var i = 0; i < prefix.length; i++) {
      var ch = prefix.charAt(i);
      out += ENCODED[ch] || ch.replace(/[.*+?^${}()|[\]\\-]/g, '\\$&');
    }
    return out;
  }

  var TOKEN_RE = new RegExp('(' + PREFIXES.map(prefixPattern).join('|') + ')[^\\s"\'<>]*', 'g');
  var QUERY_RE = new RegExp(
    '((?:^|[?&;#]|%(?:25)?(?:3[Ff]|26|23))(?:' + PARAMS.join('|') + ')(?:=|%(?:25)?3[Dd]))' +
      '(?:[^&#\\s"\'<>%]|%(?!(?:25)?(?:26|23)))*',
    'g'
  );
  var CODE_RE = /(^|[^A-Za-z0-9-])(?:[A-Z0-9]{1,12}-)?[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}(?![A-Za-z0-9-])/g;
  var SIGNATURE_RE = /Signature "[^"]*"/g;

  function text(value) {
    if (typeof value !== 'string') return value;
    return value
      .replace(TOKEN_RE, '$1[token]')
      .replace(QUERY_RE, '$1[token]')
      .replace(CODE_RE, '$1[code]')
      .replace(SIGNATURE_RE, 'Signature "[token]"');
  }

  /** Scrub elke string in een event in-place; geeft hetzelfde object terug. */
  function deep(value, depth) {
    depth = depth || 0;
    if (typeof value === 'string') return text(value);
    if (!value || typeof value !== 'object' || depth > MAX_DEPTH) return value;
    var keys = Object.keys(value);
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      if (!Array.isArray(value) && SECRET_KEYS.indexOf(String(key).toLowerCase()) !== -1) {
        value[key] = '[redacted]';
      } else {
        value[key] = deep(value[key], depth + 1);
      }
    }
    return value;
  }

  /** Pagina met een token in pad of fragment (vóór gift-link.js het wist). */
  function isTokenPage(loc) {
    var where = ((loc && loc.pathname) || '') + ((loc && loc.hash) || '');
    for (var i = 0; i < PREFIXES.length; i++) {
      if (where.indexOf(PREFIXES[i]) !== -1) return true;
    }
    return where.indexOf('/cadeau/') === 0;
  }

  // Backofficepagina's met klantgegevens in DOM-attributen (mailto:, tel:). Replay
  // maskeert tekst, geen attributen: daar start Replay niet (BakteamROOD okt 2026, B4).
  var PII_PREFIXES = ['/customers/', '/klanten/accounts/', '/orders/mislukte-pogingen/'];

  /** Pagina met klantgegevens (e-mail, telefoon) in de DOM. */
  function isPiiPage(loc) {
    var path = (loc && loc.pathname) || '';
    for (var i = 0; i < PII_PREFIXES.length; i++) {
      if (path.indexOf(PII_PREFIXES[i]) === 0) return true;
    }
    return false;
  }

  return {
    text: text,
    deep: deep,
    isTokenPage: isTokenPage,
    isPiiPage: isPiiPage,
    PREFIXES: PREFIXES,
    PARAMS: PARAMS
  };
})();
