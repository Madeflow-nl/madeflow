// Vertaal een checkoutantwoord; transport, answered-status en retry-sleutel blijven bij submit.
// Paginataal (49T027): veldlabels en terugvalmelding uit de JS-catalogus; zonder catalogus NL.
(function () {
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  function appendRecurringMessages(state, nested, messages) {
    if (nested.direct_debit_consent && state.recurring) {
        state.recurring.consentError = [].concat(nested.direct_debit_consent).join(', ');
    }
    for (var sub in nested) {
        messages.push([].concat(nested[sub]).join(', '));
    }
  }

  function fieldMessages(state, data) {
    var fieldMap = {
        customer_email: 'customerEmail',
        customer_name: 'customerName',
        customer_phone: 'customerPhone',
        pickup_date: 'selectedDate',
        delivery_date: 'selectedDate',
        pickup_location_id: 'selectedLocationId',
        pickup_time_start: 'selectedSlot'
    };
    var fieldLabels = {
        customer_email: gettext('E-mailadres'),
        customer_name: gettext('Naam'),
        customer_phone: gettext('Telefoonnummer'),
        pickup_date: gettext('Afhaaldatum'),
        delivery_date: gettext('Bezorgdatum'),
        pickup_location_id: gettext('Afhaallocatie'),
        pickup_time_start: gettext('Afhaaltijd'),
        payment_method: gettext('Betaalwijze'),
        lines: gettext('Winkelwagen'),
        gift_code: gettext('Cadeaucode'),
        gift_token: gettext('Cadeaucode'),
        promo_code: gettext('Actiecode')
    };
    var messages = [];
    for (var key in data) {
        if (key === 'recurring_intent' && data[key] && typeof data[key] === 'object' && !Array.isArray(data[key])) {
            appendRecurringMessages(state, data[key], messages);
            continue;
        }
        var errs = Array.isArray(data[key]) ? data[key].join(', ') : String(data[key]);
        // Mark the field as invalid so the red indicator shows
        if (fieldMap[key]) {
            state.touched[fieldMap[key]] = true;
            state.errors[fieldMap[key]] = errs;
        }
        messages.push(zin(gettext('%(veld)s: %(melding)s'), { veld: fieldLabels[key] || key, melding: errs }));
    }
    return messages;
  }

  function errorMessage(state, data) {
    // Getoonde omschrijving gewijzigd (409): bijwerken en opnieuw laten bevestigen (COMMIT_49C002).
    if (data && data.code === 'shown_text_changed' && window.CheckoutContentVersion) return CheckoutContentVersion.herstel(state, data.lines);
    // Adres-navraag (checkout-verzenden.js): vraag onder de adresregel, geen foutregel.
    if (state.handleVerzendFout?.(data) || (state.handleAdresFout && state.handleAdresFout(data)) || (state.toonWeigering && state.toonWeigering(data))) return '';
    var msg = data.error || data.detail;
    if (!msg && typeof data === 'object') {
      var messages = fieldMessages(state, data);
      if (messages.length > 0) msg = messages.join('. ');
    }
    return msg || gettext('Er ging iets mis bij het plaatsen van je bestelling');
  }

  function applySuccess(state, data) {
    state._stopSlotHeartbeat(); state._stopDoughHeartbeat();
    // Online betalen: mandje blijft tot betaald (checkout-open-order.js); anders nu leeg.
    if (window.CheckoutOpenOrder) CheckoutOpenOrder.naBestelling(state, data); else localStorage.removeItem('cart');
    var link = state.$store.promoLink;
    if (link && (link.inCart || link.pendingDiscount)) link.clear();  // deeplink-code is gebruikt

    if (data.checkout_url) {
        window.location.href = data.checkout_url;
        return;
    }

    // COD / on_account: redirect to confirmation page
    if (data.tracking_token) {
        window.location.href = `/bevestiging/${data.tracking_token}/`;
        return;
    }

    state.orderResult = data;
  }

  /** Geen antwoord van de server: misschien is de bestelling wel aangekomen (49T033). */
  function onbekendMessage() {
    return gettext('We weten niet zeker of je bestelling is aangekomen. Probeer het nog eens, dan plaatsen we hem niet dubbel.');
  }

  window.CheckoutSubmitResult = { errorMessage: errorMessage, applySuccess: applySuccess, onbekendMessage: onbekendMessage };
})();
