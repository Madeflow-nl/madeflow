// Browser-unit-test voor de leesbaarheidsmeldingen in static/js/settings-branding.js (BO08T028).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  'Deze kleur is lastig leesbaar; de tekst kan flets ogen.': 'Diese Farbe ist schwer lesbar; der Text kann blass wirken.',
  'Achtergrond en tile lijken sterk op elkaar; de kaarten vallen visueel weg.':
    'Hintergrund und Kachel sehen sich sehr ähnlich; die Karten gehen optisch unter.',
};

async function hints(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { data: (naam, fn) => { window.__component = fn; } };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings-branding.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(() => {
    const c = window.__component();
    const pal = { text: '#000', text_accent: '#000' };
    const uit = [];
    window.Palette = { contrastRatio: () => 2 };
    uit.push(c._shopHint(pal, '#aaa', '#bbb'));
    window.Palette = { contrastRatio: (a, b) => (a === '#000' ? 9 : a === '#ffffff' ? 9 : 1) };
    uit.push(c._shopHint(pal, '#aaa', '#aab'));
    window.Palette = { contrastRatio: (a, b) => (a === '#aaa' || a === '#bbb' ? 1.1 : 9) };
    uit.push(c._shopHint(pal, '#aaa', '#bbb'));
    return uit;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  const t = await hints(page, 'nl', null);
  expect(t[0]).toBe('Deze kleur is lastig leesbaar; de tekst kan flets ogen.');
  expect(t[1]).toBe('Achtergrond en tile lijken sterk op elkaar; de kaarten vallen visueel weg.');
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  const t = await hints(page, 'de', DE);
  expect(t[0]).toBe('Diese Farbe ist schwer lesbar; der Text kann blass wirken.');
  expect(t[1]).toBe('Hintergrund und Kachel sehen sich sehr ähnlich; die Karten gehen optisch unter.');
});
