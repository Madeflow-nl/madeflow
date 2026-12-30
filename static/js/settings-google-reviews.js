/**
 * settings-google-reviews.js - Alpine.js component for Google Place search & link
 *
 * Handles auto-suggest, manual search, and linking/unlinking
 * a Google Place ID for the tenant's Google Reviews.
 *
 * Register via Alpine.data('googleReviews').
 * Template: templates/settings/_google_reviews_card.html
 */
document.addEventListener('alpine:init', function () {
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

  Alpine.data('googleReviews', function () {
    return {
      state: 'loading', // 'linked' | 'suggest' | 'search' | 'skipped' | 'loading'
      placeId: '',
      searchUrl: '',
      companyName: '',
      companyAddress: '',
      tenantName: '',

      // Linked state
      linkedName: '',
      linkedAddress: '',
      linkedRating: null,
      linkedReviewCount: 0,

      // Suggest state
      suggestLoading: false,
      suggestions: [],

      // Search state
      searchQuery: '',
      searchResults: [],
      searching: false,
      searchError: '',

      init: function () {
        this.placeId = this.$el.dataset.placeId || '';
        this.searchUrl = this.$el.dataset.searchUrl || '';
        this.companyName = this.$el.dataset.companyName || '';
        this.companyAddress = this.$el.dataset.companyAddress || '';
        this.tenantName = this.$el.dataset.tenantName || '';

        if (this.placeId) {
          this.linkedName = zin(gettext('Google Place ID: %(id)s'), { id: this.placeId });
          this.linkedAddress =
            gettext('Klik op Opslaan om reviews op je webshop te tonen');
          this.linkedRating = null;
          this.state = 'linked';
        } else {
          this.state = 'suggest';
          this.autoSuggest();
        }
      },

      autoSuggest: function () {
        var query = [this.companyName, this.companyAddress]
          .filter(Boolean)
          .join(' ') || this.tenantName;
        if (!query.trim()) {
          this.suggestLoading = false;
          this.suggestions = [];
          this.state = 'suggest';
          return;
        }

        this.suggestLoading = true;
        this.suggestions = [];
        var self = this;

        this._fetchPlaces(query, function (results) {
          self.suggestLoading = false;
          self.suggestions = results;
        });
      },

      doSearch: function () {
        var query = this.searchQuery.trim();
        if (!query) return;

        this.searching = true;
        this.searchResults = [];
        var self = this;

        this._fetchPlaces(query, function (results) {
          self.searching = false;
          self.searchResults = results;
        });
      },

      selectPlace: function (place) {
        this.placeId = place.place_id;
        this.linkedName = place.name;
        this.linkedAddress = place.address;
        this.linkedRating = place.rating || null;
        this.linkedReviewCount = place.review_count || 0;
        this.state = 'linked';
      },

      unlink: function () {
        this.placeId = '';
        this.linkedName = '';
        this.linkedAddress = '';
        this.linkedRating = null;
        this.linkedReviewCount = 0;
        this.state = 'suggest';
        this.autoSuggest();
      },

      openSearch: function () {
        this.state = 'search';
        this.searchQuery = '';
        this.searchResults = [];
        var self = this;
        this.$nextTick(function () {
          var input = self.$el.querySelector('#gpr-search-input');
          if (input) input.focus();
        });
      },

      cancelSearch: function () {
        if (this.placeId) {
          this.state = 'linked';
        } else {
          this.state = 'suggest';
        }
      },

      skip: function () {
        this.state = 'skipped';
      },

      _fetchPlaces: function (query, callback) {
        if (!query.trim() || !this.searchUrl) {
          callback([]);
          return;
        }
        var self = this;
        fetch(this.searchUrl + '?q=' + encodeURIComponent(query))
          .then(function (resp) {
            return resp.json();
          })
          .then(function (data) {
            if (data.error) {
              self.searchError = data.message || gettext('Er ging iets mis.');
              callback([]);
              return;
            }
            self.searchError = '';
            callback(data.results || []);
          })
          .catch(function () {
            self.searchError = '';
            callback([]);
          });
      },
    };
  });
});
