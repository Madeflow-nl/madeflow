// Bouw de aanvraag uit de checkout-state; transport en antwoordafhandeling blijven bij submit.
(function () {
  function addBilling(state, payload) {
    payload.billing_name = state.billingName;
    payload.billing_company = state.billingCompany;
    payload.billing_address_1 = state.billingAddress;
    payload.billing_postcode = state.billingPostcode;
    payload.billing_city = state.billingCity;
    payload.billing_country = 'NL';
    payload.billing_vat_id = state.billingVatId;
    payload.billing_kvk_number = state.billingKvkNumber;
  }

  function addPickup(state, payload) {
    payload.pickup_date = state.selectedDate;
    payload.pickup_location_id = state.selectedLocationId;
    if (state.recurring && typeof state.recurring.buildIntentPayload === 'function') {
        const recurringIntent = state.recurring.buildIntentPayload();
        if (recurringIntent) payload.recurring_intent = recurringIntent;
    }
    if (state.selectedSlot) payload.pickup_time_start = state.selectedSlot;
    payload.billing_company = state.companyName || '';
    if (state.wantInvoice) addBilling(state, payload);
  }

  function build(state, root) {
    const payload = {
        customer_name: state.fulfilmentType === 'delivery' ? state.shippingName : state.customerName,
        customer_email: state.customerEmail,
        customer_phone: state.customerPhone,
        lines: state.items.map(item => Object.assign({
            product_id: item.product_id,
            quantity: item.quantity,
            selected_option_ids: item.selected_option_ids || [],
            custom_text: item.custom_text || null
        }, window.CheckoutContentVersion ? CheckoutContentVersion.lineFields(item) : {})),
        fulfilment_type: state.fulfilmentType,
        payment_method: state.giftFree ? '' : state.paymentMethod,
        notes: state.notes,
        wants_invoice: state.wantInvoice,
        turnstile_token: (root.querySelector('input[name="turnstile_token"]') || {}).value || '',
        idempotency_key: state._idempotencyKey
    };
    if (state.$store && state.$store.gift) Object.assign(payload, state.$store.gift.payloadFields());
    // Alleen recepten: een eerder toegepaste actiecode gaat niet mee (veld is dan verborgen).
    if (state.$store && state.$store.promo && !state.alleenRecepten) Object.assign(payload, state.$store.promo.payloadFields());

    if (state.fulfilmentType === 'pickup') {
      addPickup(state, payload);
    } else if (state.fulfilmentType !== 'digital') {  // recepten per mail: geen adres
      state.vulBezorgPayload(payload);  // checkout-verzenden.js: datum, adres, bevestiging
      if (state.differentBilling) addBilling(state, payload);
    }
    return payload;
  }

  window.CheckoutSubmitPayload = { build: build };
})();
