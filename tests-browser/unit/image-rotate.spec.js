// Browser-unit-test voor de kern van static/js/image-rotate.js (besluit 2A).
//
// Draait lokaal via playwright.unit.config.js (geen server/auth). De test laadt
// de ES-module in de browser, maakt een bekende asymmetrische test-afbeelding
// (breed: links rood, rechts blauw), draait die en controleert dat de
// dimensies omwisselen en de orientatie klopt.

const { test, expect } = require('@playwright/test');

// Bouwt in de browser een 40x20 PNG (links rood, rechts blauw), draait die met
// `degrees` en geeft de output-dimensies + een paar steekproef-pixels terug.
async function rotateAndMeasure(page, degrees) {
  return page.evaluate(async (deg) => {
    const mod = await import('/static/js/image-rotate.js');

    const canvas = document.createElement('canvas');
    canvas.width = 40;
    canvas.height = 20;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = 'rgb(255,0,0)';
    ctx.fillRect(0, 0, 20, 20);
    ctx.fillStyle = 'rgb(0,0,255)';
    ctx.fillRect(20, 0, 20, 20);

    const srcBlob = await new Promise((res) => canvas.toBlob(res, 'image/png'));
    const rotated = await mod.rotateBlob(srcBlob, deg);

    const url = URL.createObjectURL(rotated);
    const img = new Image();
    await new Promise((res, rej) => {
      img.onload = res;
      img.onerror = rej;
      img.src = url;
    });

    const out = document.createElement('canvas');
    out.width = img.naturalWidth;
    out.height = img.naturalHeight;
    const octx = out.getContext('2d');
    octx.drawImage(img, 0, 0);

    function colorAt(x, y) {
      const d = octx.getImageData(x, y, 1, 1).data;
      if (d[0] > 150 && d[2] < 100) return 'red';
      if (d[2] > 150 && d[0] < 100) return 'blue';
      return 'other';
    }

    URL.revokeObjectURL(url);
    return {
      type: rotated.type,
      width: img.naturalWidth,
      height: img.naturalHeight,
      topCenter: colorAt(Math.floor(out.width / 2), 3),
      bottomCenter: colorAt(Math.floor(out.width / 2), out.height - 4),
      leftCenter: colorAt(3, Math.floor(out.height / 2)),
      rightCenter: colorAt(out.width - 4, Math.floor(out.height / 2)),
    };
  }, degrees);
}

test.describe('image-rotate kern', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
  });

  test('rotateBlob 90 graden wisselt breedte en hoogte om', async ({ page }) => {
    const r = await rotateAndMeasure(page, 90);
    expect(r.width).toBe(20);
    expect(r.height).toBe(40);
    expect(r.type).toBe('image/png');
    // 90 rechtsom: de linker (rode) helft komt bovenaan, blauw onder.
    expect(r.topCenter).toBe('red');
    expect(r.bottomCenter).toBe('blue');
  });

  test('rotateBlob 270 graden draait de andere kant op', async ({ page }) => {
    const r = await rotateAndMeasure(page, 270);
    expect(r.width).toBe(20);
    expect(r.height).toBe(40);
    // 270 (90 linksom): rood komt onderaan, blauw boven.
    expect(r.topCenter).toBe('blue');
    expect(r.bottomCenter).toBe('red');
  });

  test('rotateBlob 180 graden behoudt de dimensies', async ({ page }) => {
    const r = await rotateAndMeasure(page, 180);
    expect(r.width).toBe(40);
    expect(r.height).toBe(20);
    // 180: links<->rechts wisselen, rood staat nu rechts.
    expect(r.leftCenter).toBe('blue');
    expect(r.rightCenter).toBe('red');
  });

  test('rotateBlob 0 graden geeft dezelfde blob ongewijzigd terug', async ({ page }) => {
    const same = await page.evaluate(async () => {
      const mod = await import('/static/js/image-rotate.js');
      const canvas = document.createElement('canvas');
      canvas.width = 10;
      canvas.height = 10;
      const srcBlob = await new Promise((res) => canvas.toBlob(res, 'image/png'));
      const out = await mod.rotateBlob(srcBlob, 0);
      return out === srcBlob;
    });
    expect(same).toBe(true);
  });

  test('rotateBlob geeft fail-closed de originele blob terug bij een kapotte blob', async ({
    page,
  }) => {
    const same = await page.evaluate(async () => {
      const mod = await import('/static/js/image-rotate.js');
      // Geen geldige afbeelding: decode mislukt, fail-closed pad.
      const broken = new Blob(['dit is geen afbeelding'], { type: 'image/png' });
      const out = await mod.rotateBlob(broken, 90);
      return out === broken;
    });
    expect(same).toBe(true);
  });

  test('fileFromBlob maakt een File met de juiste naam en type', async ({ page }) => {
    const meta = await page.evaluate(async () => {
      const mod = await import('/static/js/image-rotate.js');
      const blob = new Blob(['x'], { type: 'image/webp' });
      const file = mod.fileFromBlob(blob, 'foto.webp');
      return { isFile: file instanceof File, name: file.name, type: file.type };
    });
    expect(meta.isFile).toBe(true);
    expect(meta.name).toBe('foto.webp');
    expect(meta.type).toBe('image/webp');
  });

  test('blobToDataUrl geeft een data:-URL terug, nooit een blob:', async ({ page }) => {
    // Regressie-guard: de gedraaide preview moet een data:-URL zijn, want het CSP
    // (img-src ... data: ...) blokkeert blob:-URLs en geeft anders een broken image.
    const result = await page.evaluate(async () => {
      const mod = await import('/static/js/image-rotate.js');
      const canvas = document.createElement('canvas');
      canvas.width = 8;
      canvas.height = 8;
      const blob = await new Promise((res) => canvas.toBlob(res, 'image/png'));
      const url = await mod.blobToDataUrl(blob);
      return { startsData: url.indexOf('data:') === 0, startsBlob: url.indexOf('blob:') === 0 };
    });
    expect(result.startsData).toBe(true);
    expect(result.startsBlob).toBe(false);
  });

  test('rotateBlob roteert echt onder een CSP zonder blob: (data:-pad)', async ({ page }) => {
    // Regressie-guard voor de deploy-only bug: rotateBlob laadt de bronfoto intern.
    // Deed het dat via een blob:-URL, dan blokkeert het CSP de load en valt het
    // fail-closed terug op de ongedraaide blob. We dwingen hier een CSP zonder
    // blob: af via een response-header en eisen dat de rotatie tóch gebeurt.
    await page.route('**/*', async (route) => {
      const resp = await route.fetch();
      await route.fulfill({
        response: resp,
        headers: { ...resp.headers(), 'content-security-policy': "img-src 'self' data: https:" },
      });
    });
    await page.goto('/');

    const r = await page.evaluate(async () => {
      const mod = await import('/static/js/image-rotate.js');
      const canvas = document.createElement('canvas');
      canvas.width = 40;
      canvas.height = 20;
      const src = await new Promise((res) => canvas.toBlob(res, 'image/png'));
      const rotated = await mod.rotateBlob(src, 90);
      // Meten via data:-URL (blob: zou hier ook door het CSP geblokkeerd worden).
      const dataUrl = await mod.blobToDataUrl(rotated);
      const img = new Image();
      await new Promise((res, rej) => {
        img.onload = res;
        img.onerror = rej;
        img.src = dataUrl;
      });
      return { sameAsSrc: rotated === src, width: img.naturalWidth, height: img.naturalHeight };
    });

    // Niet fail-closed teruggevallen op de bron, en dimensies omgewisseld = echt geroteerd.
    expect(r.sameAsSrc).toBe(false);
    expect(r.width).toBe(20);
    expect(r.height).toBe(40);
  });
});
