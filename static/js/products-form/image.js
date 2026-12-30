// @ts-nocheck
/* image mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { rotateBlob, blobToDataUrl } from '../image-rotate.js';

import { gettext } from './taal.js';

var ImageMixin = {
      handleImageUpload: function (event) {
        var file = event.target.files[0];
        if (!file) return;
        if (file.size > 5 * 1024 * 1024) {
          showToast('error', gettext('Afbeelding mag maximaal 5 MB zijn'));
          return;
        }
        var self = this;
        self.imageBlob = file;
        self.imageRemoved = false;
        var reader = new FileReader();
        reader.onload = function (e) {
          self.imagePreview = e.target.result;
        };
        reader.readAsDataURL(file);
      },

      removeImage: function () {
        this.imagePreview = null;
        this.imageBlob = null;
        this.imageRemoved = true;
      },

      rotateImage: function (direction) {
        this._rotateImageField('imageBlob', 'imagePreview', direction);
      },

      // ── Secondary image handling ────────────────────────

      handleSecondImageUpload: function (event) {
        var file = event.target.files[0];
        if (!file) return;
        if (file.size > 5 * 1024 * 1024) {
          showToast('error', gettext('Afbeelding mag maximaal 5 MB zijn'));
          return;
        }
        var self = this;
        self.imageSecondaryBlob = file;
        self.imageSecondaryRemoved = false;
        var reader = new FileReader();
        reader.onload = function (e) {
          self.imageSecondaryPreview = e.target.result;
        };
        reader.readAsDataURL(file);
      },

      removeSecondImage: function () {
        this.imageSecondaryPreview = null;
        this.imageSecondaryBlob = null;
        this.imageSecondaryRemoved = true;
      },

      rotateSecondImage: function (direction) {
        this._rotateImageField('imageSecondaryBlob', 'imageSecondaryPreview', direction);
      },

      // ── Rotatie (niveau 1, familie A) ────────────────────

      // Draait de huidige foto van een veld 90 graden en vervangt de upload-blob.
      // Heeft het veld nog geen blob (bestaande foto in edit-modus), dan wordt de
      // huidige preview-URL eerst als blob opgehaald (same-origin /media, geen CORS).
      // De helper is fail-closed: bij een decode-fout blijft de originele blob staan.
      _rotateImageField: function (blobKey, previewKey, direction) {
        var self = this;
        var source = self[blobKey]
          ? Promise.resolve(self[blobKey])
          : fetch(self[previewKey]).then(function (r) { return r.blob(); });
        source
          .then(function (blob) { return rotateBlob(blob, direction); })
          .then(function (rotated) {
            self[blobKey] = rotated;
            return blobToDataUrl(rotated);
          })
          .then(function (dataUrl) {
            // data:-URL (niet blob:): het CSP img-src staat blob: niet toe.
            if (dataUrl) self[previewKey] = dataUrl;
          })
          .catch(function () {
            showToast('error', gettext('Afbeelding kon niet worden bewerkt'));
          });
      },
};

export { ImageMixin };
