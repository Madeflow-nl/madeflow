// Getoonde taal en versie van gekozen opties bewaren, meesturen en herstellen (COMMIT_49C002).
// Het mandje bewaart alleen wat de catalogus gaf (taal, versie), nooit tekst als bewijs.
// Weigert de server met 409 shown_text_changed, dan haalt dit de actuele tekst opnieuw op,
// werkt het mandje bij (aantallen, datum en invoer blijven staan) en vraagt de checkout de
// klant opnieuw te bevestigen. Safari 14: geen optional chaining of nieuwere API's.
(function () {
  // Letterlijke gettext-aanroepen, zodat de extractie ze vindt; zonder catalogus NL.
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  function changedMessage() {
    return gettext('De omschrijving van een product in je mandje is net gewijzigd. Controleer je mandje en bevestig je bestelling opnieuw.');
  }
  function reloadMessage() {
    return gettext('De omschrijving van een product in je mandje is gewijzigd. Vernieuw de pagina en bevestig je bestelling opnieuw.');
  }

  /** Uit catalogusopties: [{option_id, language, version}]. */
  function shownOptions(options) {
    return (options || []).map(function (o) {
      return { option_id: o.id, language: o.text_language || 'nl', version: o.text_version == null ? null : o.text_version };
    });
  }

  /** Extra velden voor een orderregel; zonder bewaarde versie het oude protocol. */
  function lineFields(item) {
    return item && item.shown_options ? { shown_options: item.shown_options } : {};
  }

  function optionIndex(products) {
    var index = {};
    (products || []).forEach(function (p) {
      [p].concat(p.variants || []).forEach(function (bron) {
        (bron.options || []).forEach(function (o) { index[o.id] = o; });
      });
    });
    return index;
  }

  /** Werk de genoemde regels bij uit de actuele catalogus; true als alles gevonden is. */
  function applyCatalog(items, lines, products) {
    var index = optionIndex(products);
    var complete = true;
    (lines || []).forEach(function (i) {
      var item = items[i];
      if (!item) return;
      var opties = (item.selected_option_ids || []).map(function (id) { return index[id]; });
      if (opties.some(function (o) { return !o; })) { complete = false; return; }
      item.shown_options = shownOptions(opties);
      item.options_display = opties.map(function (o) { return { name: o.name, price: o.price_adjustment }; });
    });
    return complete;
  }

  /** 409 shown_text_changed: melding nu, mandje bijwerken op de achtergrond. */
  function herstel(state, lines) {
    fetch('/api/products/', { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('catalog'); return r.json(); })
      .then(function (data) {
        var products = Array.isArray(data) ? data : (data.results || []);
        var items = state.items.slice();
        if (!applyCatalog(items, lines, products)) throw new Error('missing');
        state.items = items;
        try { localStorage.setItem('cart', JSON.stringify(items)); } catch (e) { /* privémodus */ }
      })
      .catch(function () { state.error = reloadMessage(); });
    return changedMessage();
  }

  window.CheckoutContentVersion = {
    shownOptions: shownOptions,
    lineFields: lineFields,
    applyCatalog: applyCatalog,
    herstel: herstel
  };
})();
