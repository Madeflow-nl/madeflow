// @ts-nocheck
/**
 * Dependency-vrije canvas-rotate-helper voor foto-uploads (niveau 1).
 *
 * Draait een afbeelding-blob in stappen van 90 graden via een offscreen canvas
 * en geeft een nieuwe blob terug. Werkt op blob-data, NIET op een DOM-ref binnen
 * een Alpine `x-if`-blok (Cropper.js-valkuil, zie docs/features/foto-rotatie.md).
 *
 * Backoffice-JS: deze module wordt in de esbuild-bundles meegenomen (Safari 14
 * target). De gebruikte API's zijn allemaal Safari-14-veilig:
 *   - canvas.toBlob              : Safari 11+
 *   - FileReader.readAsDataURL  : Safari 6+
 *   - new Image()               : universeel
 *   - DataTransfer (fileFromBlob-gebruik) : Safari 14.1+
 * Geen externe library, geen CDN-dependency.
 */

/**
 * Normaliseer een hoek naar 0/90/180/270. Niet-veelvouden van 90 worden naar
 * de dichtstbijzijnde 90-stap afgerond zodat er nooit een scheve canvas ontstaat.
 *
 * @param {number} degrees
 * @returns {number} 0, 90, 180 of 270
 */
function normalizeDegrees(degrees) {
  var n = Math.round((Number(degrees) || 0) / 90) * 90;
  return ((n % 360) + 360) % 360;
}

/**
 * Roteer een blob/file met een veelvoud van 90 graden (rechtsom positief).
 *
 * Fail-closed: bij een decode- of teken-fout wordt de ORIGINELE blob
 * teruggegeven, nooit een kapotte of lege blob. De pagina crasht niet.
 * Output-MIME volgt de input zodat de server-pipeline niet verrast wordt.
 *
 * @param {Blob} blobOrFile
 * @param {number} degrees
 * @returns {Promise<Blob>}
 */
function rotateBlob(blobOrFile, degrees) {
  return new Promise(function (resolve) {
    var deg = normalizeDegrees(degrees);
    if (deg === 0) {
      resolve(blobOrFile);
      return;
    }

    // data:-URL ipv blob:: het CSP (img-src 'self' data: https:) blokkeert
    // blob:-URLs, ook voor een offscreen Image() die alleen voor de canvas-
    // rotatie wordt gebruikt. Met een blob:-bron faalt de load op deploy en
    // valt rotateBlob fail-closed terug op de ongedraaide blob. Zie
    // docs/features/foto-rotatie.md.
    blobToDataUrl(blobOrFile).then(function (dataUrl) {
      if (!dataUrl) {
        resolve(blobOrFile);
        return;
      }

      var img = new Image();

      img.onload = function () {
        try {
          var swap = deg === 90 || deg === 270;
          var canvas = document.createElement('canvas');
          canvas.width = swap ? img.naturalHeight : img.naturalWidth;
          canvas.height = swap ? img.naturalWidth : img.naturalHeight;

          var ctx = canvas.getContext('2d');
          ctx.translate(canvas.width / 2, canvas.height / 2);
          ctx.rotate((deg * Math.PI) / 180);
          ctx.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);

          var type = blobOrFile.type || 'image/png';
          var quality = type === 'image/jpeg' || type === 'image/webp' ? 0.92 : undefined;

          canvas.toBlob(
            function (out) {
              resolve(out || blobOrFile);
            },
            type,
            quality
          );
        } catch (e) {
          resolve(blobOrFile);
        }
      };

      img.onerror = function () {
        resolve(blobOrFile);
      };

      img.src = dataUrl;
    });
  });
}

/**
 * Wikkel een blob in een File zodat hij via DataTransfer in een file-input
 * kan worden teruggezet (familie B, COMMIT_6).
 *
 * @param {Blob} blob
 * @param {string} name
 * @returns {File}
 */
function fileFromBlob(blob, name) {
  return new File([blob], name, { type: blob.type || 'application/octet-stream' });
}

/**
 * Zet een blob om naar een data:-URL (base64).
 *
 * Voor de foto-preview in de backoffice: een data:-URL mag onder het CSP
 * (img-src ... data: ...), een blob:-URL niet. Gebruik dit dus voor preview-
 * weergave, nooit URL.createObjectURL. Zie docs/features/foto-rotatie.md.
 *
 * Fail-closed zoals rotateBlob: bij een leesfout resolve met een lege string,
 * nooit een reject, zodat de caller de bestaande preview kan laten staan en er
 * geen broken <img> ontstaat.
 *
 * @param {Blob} blob
 * @returns {Promise<string>}
 */
function blobToDataUrl(blob) {
  return new Promise(function (resolve) {
    var reader = new FileReader();
    reader.onload = function () { resolve(reader.result); };
    reader.onerror = function () { resolve(''); };
    try {
      reader.readAsDataURL(blob);
    } catch (e) {
      resolve('');
    }
  });
}

export { rotateBlob, fileFromBlob, normalizeDegrees, blobToDataUrl };
