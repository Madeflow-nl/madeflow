/**
 * Stabilisatie-helpers voor visual regression.
 *
 * Roep `stabilizePage(page)` aan VOOR de navigatie en `awaitPageReady(page)`
 * NA de navigatie. Samen schakelen ze de bekende oorzaken van flakiness uit:
 * animaties, lopende fonts, tijd-afhankelijke widgets, en transient overlays
 * (toasts, autosave-indicators).
 *
 * Wat wel kan flakey blijven: lazy-loaded afbeeldingen, dynamische graphs,
 * en pages waar Alpine of htmx asynchroon data ophaalt. Voor die gevallen
 * voeg per-page een extra `await page.waitForFunction(...)` toe in de spec.
 */

const FROZEN_DATE_MS = Date.UTC(2026, 4, 17, 9, 0, 0); // 2026-05-17 09:00 UTC

async function stabilizePage(page) {
  // Reduced motion via OS-emulatie (dekt CSS prefers-reduced-motion queries).
  await page.emulateMedia({ reducedMotion: 'reduce' });

  // Bevries Date.now() en Math.random() voor deterministische renders.
  // addInitScript draait voor ELKE navigatie binnen deze page-instantie.
  await page.addInitScript(({ frozenMs }) => {
    const OriginalDate = Date;
    const Frozen = class extends OriginalDate {
      constructor(...args) {
        if (args.length === 0) {
          super(frozenMs);
        } else {
          super(...args);
        }
      }
      static now() { return frozenMs; }
    };
    // eslint-disable-next-line no-global-assign
    Date = Frozen;
    Math.random = () => 0.42;
  }, { frozenMs: FROZEN_DATE_MS });
}

async function awaitPageReady(page) {
  // Web-fonts moeten geladen zijn voor we screenshotten, anders pakt het
  // eerste schot een fallback-font + de volgende loop de echte font.
  await page.evaluate(() => document.fonts && document.fonts.ready);

  // Brute-force animations uit voor browsers die prefers-reduced-motion
  // niet 100% honoreren in alle CSS-rules.
  await page.addStyleTag({
    content: `
      *, *::before, *::after {
        animation-duration: 0s !important;
        animation-delay: 0s !important;
        transition-duration: 0s !important;
        transition-delay: 0s !important;
      }
      .toast, .toast-container, .autosave-indicator { display: none !important; }
    `,
  });

  // Geef de browser één frame om de extra style-tag te verwerken.
  await page.waitForTimeout(100);
}

// Webshop URL voor anonieme visual tests (geen auth). Toegevoegd voor
// COMMIT_1b PLAN_CSS_SHELL_OPRUIMEN.
const WEBSHOP_URL = process.env.VISUAL_WEBSHOP_URL || 'https://demobakker-feature.madeflow.nl';

module.exports = { stabilizePage, awaitPageReady, FROZEN_DATE_MS, WEBSHOP_URL };
