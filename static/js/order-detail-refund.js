/**
 * Verschil terugstorten op de backoffice-orderdetail
 * (docs/features/mollie-refund.md, "Verschil terugstorten na verlagen").
 *
 * Wordt geinstalleerd op het `orderDetail` Alpine-component via
 * `window.installRefundDifferenceState(this)` in `order-detail.js::init()`, zoals
 * de split-state. Na een geslaagde regel-save geeft de server `terug_te_storten`
 * en `kan_via_mollie` mee; is er via Mollie iets terug te storten, dan vraagt de
 * modal `_modal_refund_difference.html` het de bakker. Het bedrag komt altijd van
 * de server; de server rekent bij het terugstorten opnieuw en weigert bij afwijking.
 *
 * Koos de bakker "Opslaan + klant mailen", dan gaat die mail pas na het antwoord
 * in deze modal uit, zodat de mail de lopende terugstorting kan noemen.
 *
 * ES5, zoals de rest van de backoffice-JS.
 */
(function () {
  'use strict';
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

  function installRefundDifferenceState(self, data) {
    data = data || {};
    self.verschilBedrag = parseFloat(data.verschilBedrag || '0') || 0;
    self.verschilViaMollie = !!data.verschilViaMollie;
    self.verschilModal = { open: false, bezig: false, fout: '', mailNaAfloop: false };

    /** Bedrag als "7,00"-achtige tekst met twee decimalen (punt, zoals de rest van de kaart). */
    self.verschilTekst = function () {
      return self.verschilBedrag.toFixed(2);
    };

    /** Aangeroepen na een geslaagde save. Geeft true als de modal opengaat. */
    self.naOpslaanVerschil = function (result, notify) {
      self.verschilBedrag = parseFloat(result.terug_te_storten || '0') || 0;
      self.verschilViaMollie = !!result.kan_via_mollie;
      if (self.verschilBedrag > 0 && self.verschilViaMollie) {
        self.openVerschilModal(notify);
        return true;
      }
      return false;
    };

    self.openVerschilModal = function (mailNaAfloop) {
      self.verschilModal = { open: true, bezig: false, fout: '', mailNaAfloop: !!mailNaAfloop };
    };

    self._sluitVerschilModal = function () {
      var mailen = self.verschilModal.mailNaAfloop;
      self.verschilModal = { open: false, bezig: false, fout: '', mailNaAfloop: false };
      if (mailen) self._notifyOrderModified();
    };

    self.verschilNuNiet = function () {
      if (self.verschilModal.bezig) return;
      self._sluitVerschilModal();
    };

    self.verschilTerugstorten = function () {
      if (self.verschilModal.bezig) return;
      self.verschilModal.bezig = true;
      self.verschilModal.fout = '';
      var body = new URLSearchParams();
      body.append('bedrag', self.verschilTekst());
      fetch('/orders/' + self.orderId + '/refund/verschil/', {
        method: 'POST',
        headers: { 'X-CSRFToken': self._getCsrfToken() },
        credentials: 'same-origin',
        body: body
      })
        .then(function (response) {
          return response.json().then(function (result) {
            return { status: response.status, body: result };
          });
        })
        .then(function (resp) {
          var result = resp.body;
          if (!result.ok) {
            self.verschilModal.bezig = false;
            self.verschilModal.fout = result.error || gettext('Terugstorten is niet gelukt.');
            return;
          }
          var mislukt = parseFloat(result.mislukt || '0') || 0;
          self.verschilBedrag = mislukt;
          self._sluitVerschilModal();
          if (mislukt > 0) {
            self._toast('error', zin(gettext('€%(bedrag)s is niet teruggestort. Probeer het opnieuw.'), { bedrag: result.mislukt }));
          } else {
            self._toast('success', zin(gettext('€%(bedrag)s wordt teruggestort via Mollie.'), { bedrag: result.gestart }));
          }
          // Het refund-blok is server-rendered; even wachten zodat toast en mail-call vertrekken.
          window.setTimeout(function () { window.location.reload(); }, 1500);
        })
        .catch(function () {
          self.verschilModal.bezig = false;
          self.verschilModal.fout = gettext('Netwerkfout. Probeer het opnieuw.');
        });
    };
  }

  window.installRefundDifferenceState = installRefundDifferenceState;
})();
