// static/js/places-autocomplete.js
//
// Herbruikbare Google Places autocomplete utility.
// Werkt op elk formulier met naam, adres en telefoon velden.
// Graceful degradation: als Google Maps JS API niet geladen is,
// werken de velden gewoon als normale tekstvelden.

/**
 * Initialiseer Google Places Autocomplete op een formulier.
 *
 * Wacht automatisch tot de Google Maps JS API beschikbaar is (max 10s).
 * Als de API niet beschikbaar is, werken de velden als normale tekstvelden.
 *
 * @param {Object} options
 * @param {HTMLInputElement|HTMLTextAreaElement} options.nameInput - Invoerveld voor de naam (type: establishment)
 * @param {HTMLInputElement|HTMLTextAreaElement} options.addressInput - Invoerveld voor het adres (type: address)
 * @param {HTMLInputElement|null} [options.phoneInput] - Invoerveld voor telefoon (optioneel)
 * @param {Function|null} [options.onPlaceSelected] - Callback na selectie (ontvangt {name, address, phone, placeId})
 * @param {string|string[]} [options.country] - Land(en) voor componentRestrictions (default: ['nl', 'be', 'de'])
 * @returns {{ nameAutocomplete: google.maps.places.Autocomplete|null, addressAutocomplete: google.maps.places.Autocomplete|null, destroy: Function }|null}
 */
function initPlacesAutocomplete(options) {
    var nameInput = options.nameInput;
    var addressInput = options.addressInput;
    var phoneInput = options.phoneInput || null;
    var onPlaceSelected = options.onPlaceSelected || null;
    var country = options.country || ['nl', 'be', 'de'];

    var nameAc = null;
    var addrAc = null;
    var nameKeydown = null;
    var addrKeydown = null;
    var pollTimer = null;
    var pollTimeout = null;

    function stripCountry(addr) {
        return addr
            .replace(/, Nederland$/, '')
            .replace(/, Belgium$/, '')
            .replace(/, Germany$/, '')
            .replace(/, Netherlands$/, '');
    }

    function preventEnterSubmit(e) {
        if (e.key === 'Enter') {
            var pac = document.querySelector('.pac-container');
            if (pac && pac.style.display !== 'none') e.preventDefault();
        }
    }

    function setup() {
        if (typeof google === 'undefined' || !google.maps || !google.maps.places) return false;

        if (nameInput) {
            nameAc = new google.maps.places.Autocomplete(nameInput, {
                types: ['establishment'],
                componentRestrictions: { country: country },
                fields: ['formatted_address', 'name', 'formatted_phone_number', 'place_id']
            });
            nameAc.addListener('place_changed', function () {
                var place = nameAc.getPlace();
                if (!place) return;
                var data = {
                    name: place.name || '',
                    address: '',
                    phone: place.formatted_phone_number || '',
                    placeId: place.place_id || ''
                };
                if (place.formatted_address) {
                    data.address = stripCountry(place.formatted_address);
                }
                if (onPlaceSelected) {
                    onPlaceSelected(data);
                } else {
                    if (data.name) nameInput.value = data.name;
                    if (data.address && addressInput) addressInput.value = data.address;
                    if (data.phone && phoneInput && !phoneInput.value.trim()) phoneInput.value = data.phone;
                }
            });
            nameKeydown = preventEnterSubmit;
            nameInput.addEventListener('keydown', nameKeydown);
        }

        if (addressInput) {
            addrAc = new google.maps.places.Autocomplete(addressInput, {
                types: ['address'],
                componentRestrictions: { country: country },
                fields: ['formatted_address', 'name', 'address_components', 'place_id']
            });
            addrAc.addListener('place_changed', function () {
                var place = addrAc.getPlace();
                if (!place || !place.formatted_address) return;
                var addr = stripCountry(place.formatted_address);
                var data = {
                    name: place.name || '',
                    address: addr,
                    phone: '',
                    placeId: place.place_id || ''
                };
                // Alleen naam voorstellen als die verschilt van het eerste deel van het adres
                if (nameInput && !nameInput.value.trim() && place.name && place.name !== addr.split(',')[0]) {
                    data._suggestName = true;
                }
                if (onPlaceSelected) {
                    onPlaceSelected(data);
                } else {
                    if (addressInput) addressInput.value = addr;
                    if (data._suggestName && nameInput) nameInput.value = data.name;
                }
            });
            addrKeydown = preventEnterSubmit;
            addressInput.addEventListener('keydown', addrKeydown);
        }

        return true;
    }

    // Probeer direct, anders poll tot API beschikbaar is
    if (!setup()) {
        pollTimer = setInterval(function () {
            if (setup()) {
                clearInterval(pollTimer);
                clearTimeout(pollTimeout);
            }
        }, 100);
        pollTimeout = setTimeout(function () {
            clearInterval(pollTimer);
            console.warn('initPlacesAutocomplete: Google Maps JS API niet beschikbaar na 10s');
        }, 10000);
    }

    return {
        nameAutocomplete: nameAc,
        addressAutocomplete: addrAc,
        destroy: function () {
            if (pollTimer) clearInterval(pollTimer);
            if (pollTimeout) clearTimeout(pollTimeout);
            if (nameInput && nameKeydown) nameInput.removeEventListener('keydown', nameKeydown);
            if (addressInput && addrKeydown) addressInput.removeEventListener('keydown', addrKeydown);
            if (nameAc) google.maps.event.clearInstanceListeners(nameAc);
            if (addrAc) google.maps.event.clearInstanceListeners(addrAc);
            nameAc = null;
            addrAc = null;
        }
    };
}
