/**
 * Zoeklogica van de winkelweergave "rijen" (docs/features/winkelweergave.md).
 *
 * DOM-vrij en puur: zoekt in de al geladen productlijst, zonder request.
 * Uit de proef (rekZoekHits, 5 okt 2026), met de synoniemen uit de
 * instelling van de bakker in plaats van een vaste lijst, en Product.tags.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var MIN_TEKENS = 2;
  var MAX_CATS = 3;
  // Alleen als vangnet (zonder andere treffers) telt een stuk midden in een woord:
  // "kaas" in boerenkaasstengel, maar nooit "rijst" in roestvrijstaal als er basmatirijst is.
  var middenToegestaan = false;
  var GENOEG_IN_NAAM = 3;
  // Stopwoorden en stamregels per taal (COMMIT_46): nooit Nederlandse regels op EN/DE/FR.
  var STOPWOORDEN = {
    nl: { voor: 1, met: 1, een: 1, de: 1, het: 1, en: 1, van: 1, ik: 1, mijn: 1, je: 1, wat: 1, om: 1, te: 1, in: 1 },
    en: { the: 1, a: 1, an: 1, and: 1, of: 1, with: 1, for: 1, my: 1, i: 1, to: 1, in: 1 },
    de: { der: 1, die: 1, das: 1, ein: 1, eine: 1, und: 1, mit: 1, von: 1, fur: 1, ich: 1, mein: 1, in: 1 },
    fr: { le: 1, la: 1, les: 1, un: 1, une: 1, et: 1, de: 1, du: 1, des: 1, avec: 1, pour: 1, je: 1, mon: 1, en: 1 },
  };
  var taal = 'nl';
  var STOP = STOPWOORDEN.nl;

  // Kleine letters, zonder accenten en leestekens: "Crème Brûlée!" -> "creme brulee".
  function norm(x) {
    return String(x || '')
      .toLowerCase()
      .normalize('NFD')
      .replace(/[̀-ͯ]/g, '')
      .replace(/[^a-z0-9 ]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function woordenVan(tekst) {
    var n = norm(tekst);
    return n ? n.split(' ') : [];
  }

  // Grove Nederlandse stam, zodat enkelvoud, meervoud en verkleinwoord elkaar vinden:
  // bonen/boon -> "bon", noten/noot -> "not", zaden/zaad -> "zad", pitten/pit -> "pit",
  // rijsmandje -> "rijsmand", mesjes -> "mes".
  function stam(w) {
    // Buiten het Nederlands: alleen een meervouds-s (EN/FR); Duits blijft heel.
    if (taal !== 'nl') return taal !== 'de' && w.length >= 5 && w.slice(-1) === 's' ? w.slice(0, -1) : w;
    var s = w.replace(/(tjes|jes|tje|je)$/, function (m) { return w.length - m.length >= 3 ? '' : m; });
    if (s.length >= 5 && s.slice(-2) === 'en') s = s.slice(0, -2);
    else if (s.length >= 5 && s.slice(-1) === 's') s = s.slice(0, -1);
    s = s.replace(/(aa|ee|oo|uu)/g, function (m) { return m[0]; });
    return s.replace(/([^aeiou])\1$/, '$1');
  }

  // Damerau-Levenshtein (met verwisseling van twee buren); > 2 verschil in lengte = ver weg.
  function afstand(a, b) {
    if (Math.abs(a.length - b.length) > 2) return 9;
    var d = [];
    var i;
    var j;
    for (i = 0; i <= a.length; i++) d[i] = [i];
    for (j = 1; j <= b.length; j++) d[0][j] = j;
    for (i = 1; i <= a.length; i++) {
      for (j = 1; j <= b.length; j++) {
        d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
        }
      }
    }
    return d[a.length][b.length];
  }

  // Eind van een samenstelling: basmatirijst op rijst, beslagkom op kom. Er moet een
  // echt woorddeel voor staan (3+ tekens), anders telt het niet.
  function eindigtOp(w, t) {
    return w.length >= t.length + 3 && w.slice(-t.length) === t;
  }

  // Score van één zoekwoord tegen een lijst woorden: exact 10, enkel/meervoud 9, eind van
  // een samenstelling 8 (het laatste deel zegt wat het is: tarwebloem is bloem), begin 7
  // (bloemenhoning is honing, maar wel handig tijdens het typen), tikfout 3-4. Letters
  // ergens middenin tellen niet: rijst zit niet in roestvrijstaal, bloem niet in zonnebloempitten.
  function woordScore(t, woorden) {
    var best = 0;
    var fuzzy = false;
    var st = stam(t);
    woorden.forEach(function (w) {
      if (w === t) best = Math.max(best, 10);
      else if (t.length >= 3 && stam(w) === st) best = Math.max(best, 9);
      else if (t.length >= 3 && (eindigtOp(w, t) || eindigtOp(stam(w), st))) best = Math.max(best, 8);
      else if (w.indexOf(t) === 0) best = Math.max(best, t.length >= 2 ? 7 : 3);
      else if (middenToegestaan && t.length >= 4 && w.indexOf(t) > 0) best = Math.max(best, 4);
      else if (t.length >= 4) {
        var dist = Math.min(
          afstand(t, w),
          afstand(t, w.slice(0, t.length)),
          afstand(t, w.slice(0, t.length + 1)),
          afstand(t, w.slice(0, t.length - 1))
        );
        var mag = t.length >= 7 ? 2 : 1;
        if (dist <= mag && 5 - dist > best) {
          best = 5 - dist;
          fuzzy = true;
        }
      }
    });
    return { s: best, fuzzy: fuzzy };
  }

  // De andere woorden uit de synoniemgroep(en) waar dit zoekwoord of de hele zoekterm in staat.
  function synoniemenVoor(t, heleTerm, groepen) {
    var uit = [];
    (groepen || []).forEach(function (groep) {
      var genormd = groep.map(norm);
      var st = stam(t);
      var raak = genormd.some(function (w) { return w === t || w === heleTerm || stam(w) === st; });
      if (!raak) return;
      genormd.forEach(function (w) {
        if (w && w !== t && uit.indexOf(w) === -1) uit.push(w);
      });
    });
    return uit;
  }

  // Staat een synoniem als heel woord (of woordgroep) in de tekst? Eén woord mag ook
  // het begin of eind van een samenstelling zijn, net als bij gewoon zoeken.
  function bevat(tekst, woorden, syn) {
    if (syn.indexOf(' ') >= 0) return (' ' + tekst + ' ').indexOf(' ' + syn + ' ') >= 0;
    return woordScore(syn, woorden).s >= 7;
  }

  // Het deel van de naam dat zegt wat het product ís: alles voor "voor", "met", een
  // komma of haakje. "Bakkerszeef voor bloem en meel" is een zeef, geen meel.
  var KENMERK = /\s(voor|met|van|uit|op|zonder)\s|[,(]/i;
  function kernVan(naam) {
    var deel = String(naam || '').split(KENMERK)[0];
    return woordenVan(deel);
  }

  // Treffer in de kern telt vol, daarbuiten 3 minder: wat het ís komt bovenaan.
  function naamScore(t, kernW, naamW) {
    var kern = woordScore(t, kernW);
    var heel = woordScore(t, naamW);
    if (kern.s >= heel.s) return { s: kern.s, fuzzy: kern.fuzzy, rauw: heel.s, rauwFuzzy: heel.fuzzy };
    return { s: Math.max(kern.s, heel.s - 3), fuzzy: heel.fuzzy, rauw: heel.s, rauwFuzzy: heel.fuzzy };
  }

  function scoreProduct(p, tokens, heleTerm, groepen, stand) {
    var naam = norm(p.name);
    var naamW = woordenVan(p.name);
    var kernW = kernVan(p.name);
    var tagW = woordenVan((p.tags || []).join(' '));
    var catW = woordenVan((p.categories || []).map(function (c) { return c.name; }).join(' '));
    var tekst = norm((p.short_description || '') + ' ' + (p.description || ''));
    var hooi = naam + ' ' + tagW.join(' ') + ' ' + catW.join(' ') + ' ' + tekst;
    var tekstW = tekst ? tekst.split(' ') : [];
    var hooiW = hooi.split(' ');
    var totaal = 0;
    var alle = true;
    var niveau = 3;
    var metTikfout = false;
    tokens.forEach(function (t) {
      var r = naamScore(t, kernW, naamW);
      var s = r.s;
      var tikfout = r.fuzzy;
      var rt = woordScore(t, tagW);
      if (rt.s - 1 > s) {
        s = rt.s - 1;
        tikfout = rt.fuzzy;
      }
      var inNaam = (r.rauw >= 7 && !r.rauwFuzzy) || (rt.s >= 7 && !rt.fuzzy);
      synoniemenVoor(t, heleTerm, groepen).forEach(function (syn) {
        // Via een synoniem onder een directe treffer: bij "noot" eerst Hazelnoten en Walnoten, dan Amandelen.
        var sv = bevat(naam, naamW, syn) ? 7 : bevat(hooi, hooiW, syn) ? 5 : 0;
        if (sv === 7) inNaam = true;
        if (sv > s || (sv === s && tikfout)) {
          s = sv;
          tikfout = false;
        }
      });
      // Categorie: precies het woord ("koffie" in "Koffie van BOOT") telt sterk, een begin zwak.
      var rc = woordScore(t, catW);
      var sc = rc.s >= 9 && !rc.fuzzy ? 6 : rc.s ? Math.max(3, rc.s - 4) : 0;
      if (sc > s) {
        s = sc;
        tikfout = rc.fuzzy;
      }
      // In de omschrijving alleen hele woorden (of enkel/meervoud): "rijst" telt niet in "rijstijd".
      if (!s && t.length >= 3 && woordScore(t, tekstW).s >= 9) s = 3;
      if (s && !tikfout) stand.alleenTikfout = false;
      if (!s) alle = false;
      // Niveau per woord: 3 = in naam, tag of synoniem; 2 = categorie of synoniem in de
      // tekst; 1 = alleen omschrijving of tikfout. Het product krijgt het laagste.
      var n = inNaam ? 3 : s >= 5 && !tikfout ? 2 : 1;
      if (n < niveau) niveau = n;
      if (tikfout) metTikfout = true;
      totaal += s;
    });
    // Kleine voorsprong als de naam met de hele zoekterm als losse woorden begint ("rode linzen").
    if ((naam + ' ').indexOf(heleTerm + ' ') === 0) totaal += 1;
    return { s: alle ? totaal : 0, niveau: niveau, tikfout: metTikfout };
  }

  /**
   * Zoek in producten en categorieën. Geeft { prods, cats, bedoeld }:
   * prods op rangorde, hooguit 3 categorieën met aantal, en "Bedoel je ...?"
   * als alle treffers op een tikfout leunen. Onder 2 tekens: niets.
   */
  function zoek(producten, tabs, query, groepen, paginaTaal) {
    taal = STOPWOORDEN[paginaTaal] ? paginaTaal : 'nl';
    STOP = STOPWOORDEN[taal];
    var heleTerm = norm(query);
    var leeg = { prods: [], cats: [], bedoeld: '' };
    if (heleTerm.replace(/ /g, '').length < MIN_TEKENS) return leeg;
    var tokens = heleTerm.split(' ').filter(function (t) { return t && !STOP[t]; });
    if (!tokens.length) return leeg;
    var stand = { alleenTikfout: true };
    function scoor() {
      return (producten || [])
        .map(function (p) {
          var r = scoreProduct(p, tokens, heleTerm, groepen, stand);
          return { p: p, s: r.s, niveau: r.niveau, tikfout: r.tikfout };
        })
        .filter(function (r) { return r.s >= 3; });
    }
    var scores = scoor();
    if (!scores.length) {
      middenToegestaan = true;
      scores = scoor();
      middenToegestaan = false;
    }
    // Ordenen, niet weggooien: eerst de naam (en tag of synoniem), dan de categorie, dan
    // de omschrijving ("glutenvrij" vindt ook een brood dat het alleen in de tekst heeft).
    // Alleen tikfouten vallen weg als er echte treffers zijn ("linzen" geen linnen).
    var echt = scores.some(function (r) { return !r.tikfout; });
    // Staan er genoeg in de naam (3+), dan alleen die: "meel" toont de meelsoorten en
    // niet de hele categorie Meel & bakken (die staat als tegel bovenaan).
    var inNaam = scores.filter(function (r) { return r.niveau === 3 && !r.tikfout; }).length;
    var prods = scores
      .filter(function (r) { return !echt || !r.tikfout; })
      .filter(function (r) { return inNaam < GENOEG_IN_NAAM || r.niveau === 3; })
      .sort(function (a, b) {
        return b.niveau - a.niveau || b.s - a.s || (a.p.name || '').localeCompare(b.p.name || '');
      })
      .map(function (r) { return r.p; });
    var cats = (tabs || [])
      .filter(function (c) {
        if (c.is_alles) return false;
        var w = woordenVan(c.name);
        return tokens.every(function (t) { return woordScore(t, w).s >= 5; });
      })
      .map(function (c) {
        var aantal = (producten || []).filter(function (p) {
          return (p.categories || []).some(function (x) { return x.id === c.id; });
        }).length;
        return { id: c.id, name: c.name, aantal: aantal };
      })
      .slice(0, MAX_CATS);
    var bedoeld = stand.alleenTikfout && prods.length ? prods[0].name : '';
    return { prods: prods, cats: cats, bedoeld: bedoeld };
  }

  window.WinkelZoeker = { zoek: zoek, norm: norm, afstand: afstand, stam: stam, MIN_TEKENS: MIN_TEKENS };
})();
