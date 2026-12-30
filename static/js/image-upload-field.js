// Alpine-component voor de gedeelde foto-upload-partial (niveau 1, familie B).
//
// Beheert filename + preview en de 90-graden draai-balk. Bij draaien wordt de
// huidige foto (net geupload OF de bestaande same-origin /media-URL) door
// rotateBlob gehaald en via DataTransfer terug in de klassieke file-input gezet,
// zodat het bestaande form de gedraaide bytes post (geen view-wijziging nodig).
//
// Classic script (geen ES-module): zo registreert de Alpine.data-component zich
// tijdens parsing, vóór Alpine's deferred init, net als de andere settings-JS.
// De rotate-helpers komen via de module-bridge op window.imageRotate (zie de
// inline module in settings.html). Zie docs/features/foto-rotatie.md.

document.addEventListener('alpine:init', function () {
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

  Alpine.data('imageUploadField', function (currentUrl) {
    return {
      filename: '',
      // preview start op de bestaande foto (indien aanwezig); leeg = geen balk.
      preview: currentUrl || '',
      _existing: currentUrl || '',

      onFileChange: function (event) {
        var file = event.target.files[0];
        var self = this;
        this.filename = file ? file.name : '';
        if (file && file.type.indexOf('image/') === 0) {
          var reader = new FileReader();
          reader.onload = function (ev) {
            self.preview = ev.target.result;
          };
          reader.readAsDataURL(file);
        } else {
          this.preview = this._existing;
        }
      },

      rotate: function (direction) {
        var self = this;
        var helper = window.imageRotate;
        if (!helper) return; // bridge nog niet geladen: niets stukmaken
        var input = this.$refs.input;
        var current = input.files && input.files[0];
        // Geen verse upload? Dan de bestaande same-origin /media-foto ophalen.
        var source = current
          ? Promise.resolve(current)
          : fetch(this.preview).then(function (r) { return r.blob(); });

        source
          .then(function (blob) { return helper.rotateBlob(blob, direction); })
          .then(function (rotated) {
            var name = (current && current.name) || 'foto';
            var file = helper.fileFromBlob(rotated, name);
            // DataTransfer kan ontbreken op oude browsers: fail-closed, originele
            // (server-side ge-transpose'de) foto blijft staan, preview ongewijzigd.
            var dt;
            try {
              dt = new DataTransfer();
            } catch (e) {
              return;
            }
            dt.items.add(file);
            input.files = dt.files;
            self.filename = file.name;

            // data:-URL (niet blob:): het CSP img-src staat blob: niet toe.
            helper.blobToDataUrl(rotated).then(function (dataUrl) {
              if (dataUrl) self.preview = dataUrl;
            });
          })
          .catch(function () {
            if (window.showToast) showToast('error', gettext('Afbeelding kon niet worden bewerkt'));
          });
      },
    };
  });
});
