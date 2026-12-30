// Validatie op dezelfde checkout-state; feature-extensies en bestaande foutfocus blijven actief.
(function () {
  // Veldfouten in de paginataal (49T009); zonder catalogus woordelijk NL.
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  function validateField(state, field) {
    var emailRegex = /^[a-zA-Z0-9.!#$%&'*+\/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$/;
    const needsBilling = (state.fulfilmentType === 'pickup' && state.wantInvoice) || (state.fulfilmentType === 'delivery' && state.differentBilling);
    const rules = {
        customerName: () => ['pickup', 'digital'].includes(state.fulfilmentType) && !state.customerName.trim() ? gettext('Vul je naam in') : '',
        customerEmail: () => {
            var email = state.customerEmail.trim();
            if (!email) return gettext('Vul je e-mailadres in');
            if (!emailRegex.test(email)) return gettext('Vul een geldig e-mailadres in');
            if (email !== state.customerEmail) state.customerEmail = email;
            return '';
        },
        customerPhone: () => {
            if (!state.customerPhone.trim()) return gettext('Vul je telefoonnummer in');
            if (state.customerPhone.replace(/[\s\-\(\)]/g, '').length < 8) return gettext('Vul een geldig telefoonnummer in');
            return '';
        },
        selectedDate: () => {
            if (state.fulfilmentType === 'counter' || state.fulfilmentType === 'digital') return '';
            if (state.verzendtZonderDag) return state.shipError || '';
            if (!state.selectedDate) {
                return state.fulfilmentType === 'delivery' ? gettext('Kies een bezorgdatum') : gettext('Kies een afhaaldatum');
            }
            return '';
        },
        selectedLocationId: () => state.fulfilmentType === 'pickup' && !state.selectedLocationId ? gettext('Kies een afhaallocatie') : '',
        selectedSlot: () => state.fulfilmentType === 'pickup' && state.availableSlots.length > 0 && !state.selectedSlot ? gettext('Kies een afhaaltijd') : '',
        shippingName: () => state.fulfilmentType === 'delivery' && !state.shippingName.trim() ? gettext('Vul je naam in') : '',
        shippingAddress: () => state.fulfilmentType === 'delivery' && !state.shippingAddress.trim() ? gettext('Vul je bezorgadres in') : '',
        shippingPostcode: () => state.fulfilmentType === 'delivery' && !state.shippingPostcode.trim() ? gettext('Vul je postcode in') : '',
        shippingCity: () => state.fulfilmentType === 'delivery' && !state.shippingCity.trim() ? gettext('Vul je plaats in') : '',
        billingName: () => needsBilling && !state.billingName.trim() ? gettext('Vul de naam op het factuuradres in') : '',
        billingAddress: () => needsBilling && !state.billingAddress.trim() ? gettext('Vul het factuuradres in') : '',
        billingPostcode: () => needsBilling && !state.billingPostcode.trim() ? gettext('Vul de postcode in') : '',
        billingCity: () => needsBilling && !state.billingCity.trim() ? gettext('Vul de plaats in') : '',
        ...(state.adresRegels ? state.adresRegels() : {})  // huisnummer bij post (checkout-adres.js)
    };
    if (rules[field]) {
        const error = rules[field]();
        if (error) {
            state.errors[field] = error;
        } else {
            delete state.errors[field];
        }
    }
  }

  function validateForm(state) {
    state.errors = {};
    const fields = [];
    if (state.fulfilmentType === 'pickup') {
        fields.push('selectedLocationId', 'selectedDate', 'selectedSlot', 'customerName', 'customerPhone', 'customerEmail');
        if (state.wantInvoice) {
            fields.push('billingName', 'billingAddress', 'billingPostcode', 'billingCity');
        }
    } else if (state.fulfilmentType === 'digital') {
        fields.push('customerName', 'customerPhone', 'customerEmail');
    } else {
        fields.push('selectedDate', 'shippingName', 'customerPhone', 'customerEmail', 'shippingAddress', 'shippingPostcode', 'shippingCity', 'shippingHouseNumber');
        if (state.differentBilling) {
            fields.push('billingName', 'billingAddress', 'billingPostcode', 'billingCity');
        }
    }
    fields.forEach(f => {
        state.touched[f] = true;
        state.validateField(f);
    });
    return Object.keys(state.errors).length === 0;
  }

  function fieldError(state, field) {
    return state.touched[field] && state.errors[field] ? state.errors[field] : '';
  }

  function fieldValid(state, field) {
    return state.touched[field] && !state.errors[field];
  }

  function reportValidationErrors(state, root) {
    const formOk = state.validateForm();
    // Incasso-toestemming bij een vaste bestelling; de melding staat bij het vinkje.
    // Alleen bij afhalen: alleen daar gaat de herhaalwens mee in de payload.
    const consentOk = state.fulfilmentType !== 'pickup' || !state.recurring
        || typeof state.recurring.checkConsent !== 'function' || state.recurring.checkConsent();
    const ok = formOk && consentOk;
    state.formError = ok ? '' : gettext('Vul de gemarkeerde velden in');
    if (ok && state.dagPastNiet) { state.focusUitverkocht(); return false; }  // kaart bij de dag
    if (!ok) {
        state.$nextTick(() => {
            if (!state.formError) return;  // inmiddels geldig: geen verouderde foutfocus
            const firstError = root.querySelector('.has-error');
            if (firstError) firstError.scrollIntoView({ behavior: 'smooth', block: 'center' });
        });
    }
    return ok;
  }

  window.CheckoutValidation = {
    validateField: validateField,
    validateForm: validateForm,
    fieldError: fieldError,
    fieldValid: fieldValid,
    reportValidationErrors: reportValidationErrors,
  };
})();
