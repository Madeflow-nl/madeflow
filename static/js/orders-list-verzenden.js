/**
 * Orderlijst: bestellingen per post (docs/features/verzendkoppeling.md).
 *
 * Post-bestellingen staan gewoon tussen de andere bestellingen (besluit 7 okt 2026,
 * mockup lijst_v2.html): één rustige rij, de badge zegt de verzendstap, acties via het
 * rijmenu of de selectiebalk, details en formulieren in de snelweergave. Filter "Alleen per
 * post" staat in het filtermenu. De stap per rij komt kant-en-klaar van de API
 * (`item.verzend`, bron integrations/services/verzendstap.py).
 *
 * Ingemengd in ordersListController (zoals orders-list-filters.js); `this` = de controller.
 */
(function () {
// Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
window.ordersListVerzenden = {
  verzendMeldingen: {},
  verzendBezig: false,
  _pollTimer: null,

  isPerPost: function () {
    return this.actionFilter === 'per_post';
  },

  setPerPost: function (aan) {
    if (aan) {
      this.actionFilter = 'per_post';
      this.from = '';
      this.to = '';
      this.showAll = true;
      this.activePeriod = null;
      this.showCustomDates = false;
      this.offset = 0;
      this.fetchItems();
    } else if (this.startFilter === 'per_post') {
      // Op de tab Post betekent "niet alleen per post": terug naar het overzicht.
      window.location.href = this.lijstUrl;
    } else {
      this.actionFilter = '';
      this.showAll = false;
      this.setPeriod('week');
    }
  },

  // Badge en rijkleur: bij een post-bestelling de verzendstap, anders de orderstatus.
  rijKleur: function (item) {
    return item.verzend ? item.verzend.kleur : item.status_badge;
  },

  rijBadgeTekst: function (item) {
    if (item.verzend) return item.verzend.tekst;
    return item.status_display_short || item.status_display;
  },

  // "!" in de rij bij een probleem met de verzending (uitleg in de snelweergave).
  verzendProbleem: function (item) {
    if (!item.verzend) return '';
    if (this.verzendMeldingen[item.id]) return this.verzendMeldingen[item.id];
    if (item.verzend.fout) return item.verzend.fout;
    if (item.verzend.stap === 'adres') return gettext('Er mist een deel van het adres.');
    return '';
  },

  kan: function (item, actie) {
    return !!(item.verzend && item.verzend.acties.indexOf(actie) !== -1);
  },

  printTekst: function (item) {
    return item.verzend && item.verzend.gekoppeld ? gettext('Label en pakbon printen') : gettext('Pakbon printen');
  },

  // ── Rijmenu (•••) ──
  rijMenuActie: function (row, actie) {
    this.openMenuId = null;
    // Adres aanvullen en zelf Verzonden melden vragen invoer: dat gebeurt in de snelweergave.
    if (actie === 'adres' || actie === 'verzonden') return this.openQuickView(row.index);
    this._start(actie, [row.item.id]);
  },

  // ── Selectie (balk onderaan, alleen bij post-bestellingen in de selectie) ──
  _geselecteerdeItems: function () {
    var ids = this.selectedIds || [];
    return (this.items || []).filter(function (item) { return ids.indexOf(item.id) !== -1; });
  },

  heeftPostSelectie: function () {
    return this._geselecteerdeItems().some(function (item) { return !!item.verzend; });
  },

  aantalVoor: function (actie) {
    var self = this;
    return this._geselecteerdeItems().filter(function (item) { return self.kan(item, actie); }).length;
  },

  // Geselecteerde post-bestellingen waar nu geen van de balk-acties voor kan.
  aantalZonderActie: function () {
    var self = this;
    return this._geselecteerdeItems().filter(function (item) {
      return item.verzend && !self.kan(item, 'ingepakt') && !self.kan(item, 'label_maken') && !self.kan(item, 'printen');
    }).length;
  },

  perPostGekoppeld: function () {
    return this._geselecteerdeItems().some(function (i) { return i.verzend && i.verzend.gekoppeld; });
  },

  bulkVerzend: function (actie) {
    var self = this;
    var ids = this._geselecteerdeItems()
      .filter(function (item) { return self.kan(item, actie); })
      .map(function (item) { return item.id; });
    if (ids.length) this._start(actie, ids);
  },

  _start: function (actie, ids) {
    var self = this;
    if (actie === 'printen') return this._print(ids);
    if (actie === 'bezorgd') {
      return showConfirm({
        title: gettext('Bezorgd melden'),
        desc: gettext('Bestelling als bezorgd afronden? Zonder koppeling hoor je het niet van PostNL.'),
        confirmText: gettext('Ja, bezorgd'),
        onConfirm: function () { self._verzendPost('bezorgd', ids); }
      });
    }
    if (actie !== 'ingepakt') return this._verzendPost(actie, ids);
    var items = (this.items || []).filter(function (i) { return ids.indexOf(i.id) !== -1; });
    var metMail = items.filter(function (i) { return i.verzend && i.verzend.ingepakt_mail; }).length;
    var desc;
    if (ids.length === 1) {
      desc = metMail
        ? gettext('Bestelling als ingepakt melden? De klant krijgt een mail dat de bestelling is ingepakt.')
        : gettext('Bestelling als ingepakt melden? De klant krijgt hier geen mail over.');
    } else {
      desc = metMail
        ? zin(gettext('%(aantal)s bestellingen als ingepakt melden? %(mail)s van hen krijgen een mail dat hun bestelling is ingepakt.'), { aantal: ids.length, mail: metMail })
        : zin(gettext('%(aantal)s bestellingen als ingepakt melden? Niemand krijgt hier een mail over.'), { aantal: ids.length });
    }
    showConfirm({
      title: gettext('Ingepakt melden'),
      desc: desc,
      confirmText: gettext('Ja, ingepakt'),
      onConfirm: function () { self._verzendPost('ingepakt', ids); }
    });
  },

  _verzendPost: function (actie, ids) {
    var self = this;
    var data = new URLSearchParams();
    data.append('actie', actie);
    ids.forEach(function (id) { data.append('orders', id); });
    this.verzendBezig = true;
    fetch('/orders/verzenden/actie/', {
      method: 'POST',
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
        'Content-Type': 'application/x-www-form-urlencoded',
        'X-CSRFToken': this._getCsrfToken()
      },
      credentials: 'same-origin',
      body: data.toString()
    })
      .then(function (r) { return r.json(); })
      .then(function (result) { self._verwerkVerzend(result); })
      .catch(function () { showToast('error', gettext('Verbinding mislukt')); })
      .then(function () { self.verzendBezig = false; });
  },

  _verwerkVerzend: function (result) {
    var self = this;
    if (!result.rijen) {
      showToast('error', result.message || gettext('Er ging iets mis'));
      return;
    }
    var meldingen = Object.assign({}, this.verzendMeldingen);
    var redenen = [];
    Object.keys(result.rijen).forEach(function (id) {
      var rij = result.rijen[id];
      var item = self.items.find(function (i) { return String(i.id) === id; });
      if (item && rij.verzend) item.verzend = rij.verzend;
      meldingen[id] = rij.reden || '';
      if (rij.reden) redenen.push(rij.reden);
    });
    this.verzendMeldingen = meldingen;
    if (result.gelukt) showToast('success', result.gelukt === 1 ? gettext('Gelukt.') : zin(gettext('%(aantal)s bestellingen bijgewerkt.'), { aantal: result.gelukt }));
    if (redenen.length) showToast('error', redenen.length > 1 ? zin(gettext('%(reden)s (en %(aantal)s meer, zie "!")'), { reden: redenen[0], aantal: redenen.length - 1 }) : redenen[0]);
    this.startPolling();
  },

  _print: function (ids) {
    // Nieuw tabblad met de PDF (telefoon: systeemprintdialoog). Gewone form-POST, geen dialoog.
    var form = document.createElement('form');
    form.method = 'post';
    form.action = '/orders/verzenden/print/';
    form.target = '_blank';
    var velden = [['csrfmiddlewaretoken', this._getCsrfToken()], ['actie', 'printen']];
    ids.forEach(function (id) { velden.push(['orders', id]); });
    velden.forEach(function (paar) {
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = paar[0];
      input.value = paar[1];
      form.appendChild(input);
    });
    document.body.appendChild(form);
    form.submit();
    form.remove();
  },

  // ── Status werkt zichzelf bij zolang er een label in de maak is ──
  _bezigeIds: function () {
    return (this.items || [])
      .filter(function (item) { return item.verzend && item.verzend.stap === 'label_bezig' && !item._geenPoll; })
      .map(function (item) { return item.id; });
  },

  startPolling: function () {
    var self = this;
    if (this._pollTimer || !this._bezigeIds().length) return;
    this._pollTimer = setInterval(function () { self._poll(); }, 3000);
  },

  stopPolling: function () {
    if (this._pollTimer) clearInterval(this._pollTimer);
    this._pollTimer = null;
  },

  _poll: function () {
    var self = this;
    var ids = this._bezigeIds();
    if (!ids.length) return this.stopPolling();
    if (document.hidden) return;
    // Endpoint neemt er max 50; de rest komt de volgende ronde (bezige rijen schuiven door).
    ids = ids.slice(0, 50);
    var params = new URLSearchParams();
    ids.forEach(function (id) { params.append('ids', id); });
    fetch('/orders/verzenden/status/?' + params.toString(), {
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
      credentials: 'same-origin'
    })
      .then(function (r) {
        if (r.status === 403) return { geenRecht: true };
        return r.ok ? r.json() : null; // 500/502 (bv. tijdens een deploy): volgende ronde opnieuw
      })
      .then(function (data) {
        if (!data) return;
        if (data.geenRecht) return self.stopPolling();
        var rijen = data.rijen || {};
        ids.forEach(function (id) {
          var item = self.items.find(function (i) { return i.id === id; });
          if (!item) return;
          if (rijen[String(id)]) {
            item.verzend = rijen[String(id)];
          } else {
            // Opgevraagd maar geen antwoord (geannuleerd, andere status): niet blijven vragen.
            item._geenPoll = true;
          }
        });
        if (!self._bezigeIds().length) self.stopPolling();
      })
      .catch(function () { /* volgende ronde opnieuw */ });
  },

  // Een actie in de snelweergave ververst de lijst (quickview.js stuurt dit event).
  luisterNaarVerzend: function () {
    var self = this;
    window.addEventListener('verzend:bijgewerkt', function () { self.fetchItems(); });
  }
};
})();
