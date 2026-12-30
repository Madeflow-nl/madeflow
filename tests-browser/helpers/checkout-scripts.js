// De verplichte checkout-kern in dezelfde volgorde als templates/webshop/checkout.html.
// Optionele featuremodules en Alpine blijven bewust bij de bestaande fixtures.
async function loadCheckoutScripts(page) {
  for (const file of ['turnstile-retry.js', 'checkout-submit-payload.js', 'checkout-submit-result.js', 'checkout-validation.js', 'checkout-format.js', 'checkout.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + file });
  }
}

module.exports = { loadCheckoutScripts };
