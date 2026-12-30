/**
 * Alpine-component voor "Eenmalig toevoegen" op een kaart in Mijn herhalingen.
 *
 * Zet een product één keer klaar bij de eerstvolgende afhaal, zonder de vaste
 * afspraak te wijzigen. Hergebruikt de gedeelde productkiezer
 * (`window.addProductMixin`) in eenmalig-modus: een klik in de kiezer stuurt
 * meteen `POST /api/order-schedules/<id>/extra-lines/` en herlaadt de pagina,
 * zodat de kaart (bedragen, blok) uit de server komt en niet uit twee waarheden.
 *
 * Safari 14 baseline: geen optional chaining, geen Array.at(), geen
 * crypto.randomUUID(), geen structuredClone().
 */

// Vertaalde melding als de catalogus geladen is, anders de NL-bron (61T027).
var _recExtra = {
  gettext: function (s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  },
};

window.recurringExtra = function (scheduleId) {
  return Object.assign(window.addProductMixin(), {
    scheduleId: scheduleId,
    // De mixin verwacht een `lines`-array voor de "in mandje"-badge. In
    // eenmalig-modus houden we niets lokaal bij: elke keuze gaat direct naar de
    // server, dus de lijst blijft leeg.
    lines: [],
    extraError: '',
    extraBusy: false,

    openExtraPicker: function () {
      this.extraError = '';
      this.loadCatalog();
      this.openAddModal();
    },

    // Overschrijft de mixin: geen lokale regel, maar meteen klaarzetten.
    addProductToLines: function (productId) {
      var self = this;
      if (self.extraBusy) return;
      self.extraBusy = true;
      self.extraError = '';
      window
        .recurringApiCall('POST', '/api/order-schedules/' + self.scheduleId + '/extra-lines/', {
          product_id: parseInt(productId, 10),
          quantity: 1,
        })
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return window.recurringFormatError(response).then(function (msg) {
            self.extraBusy = false;
            self.extraError = msg;
          });
        })
        .catch(function () {
          self.extraBusy = false;
          self.extraError = _recExtra.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    removeExtra: function (extraId) {
      var self = this;
      if (self.extraBusy) return;
      self.extraBusy = true;
      self.extraError = '';
      window
        .recurringApiCall(
          'DELETE',
          '/api/order-schedules/' + self.scheduleId + '/extra-lines/' + extraId + '/',
          null
        )
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return window.recurringFormatError(response).then(function (msg) {
            self.extraBusy = false;
            self.extraError = msg;
          });
        })
        .catch(function () {
          self.extraBusy = false;
          self.extraError = _recExtra.gettext('Geen verbinding met server. Check je internet.');
        });
    },
  });
};
