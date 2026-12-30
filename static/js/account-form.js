/**
 * Account Form Controller — Alpine.js component
 *
 * Provides customer autocomplete search and prefills contact, company,
 * and address fields when a customer is selected.
 *
 * Usage: <form x-data="accountForm()"> ... </form>
 */
document.addEventListener('alpine:init', function () {
    Alpine.data('accountForm', function () {
        return {
            sameAsBilling: true,

            searchQuery: '',
            searchResults: [],
            recentCustomers: [],
            selectedCustomerId: null,
            showDropdown: false,

            init: function () {
                var self = this;
                fetch('/customers/api/search/?q=')
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        self.recentCustomers = data.results || [];
                    })
                    .catch(function (e) {
                        console.error('Failed to load recent customers:', e);
                    });
            },

            onFocus: function () {
                if (!this.searchQuery && this.recentCustomers.length > 0) {
                    this.searchResults = this.recentCustomers;
                    this.showDropdown = true;
                }
            },

            searchCustomers: function (query) {
                this.searchQuery = query;

                // Typing resets previous selection
                if (this.selectedCustomerId) {
                    this.selectedCustomerId = null;
                }

                if (query.length === 0) {
                    this.searchResults = this.recentCustomers;
                    this.showDropdown = this.recentCustomers.length > 0;
                    return;
                }
                if (query.length < 2) {
                    this.searchResults = [];
                    this.showDropdown = false;
                    return;
                }

                var self = this;
                fetch('/customers/api/search/?q=' + encodeURIComponent(query))
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        self.searchResults = data.results || [];
                        self.showDropdown = self.searchResults.length > 0 || query.length >= 2;
                    })
                    .catch(function (e) {
                        console.error('Search failed:', e);
                    });
            },

            selectCustomer: function (customer) {
                this.selectedCustomerId = customer.id;
                this.searchQuery = customer.company_name
                    ? customer.name + ' - ' + customer.company_name
                    : customer.name;
                this.showDropdown = false;
                this.searchResults = [];
                this.loadAddresses(customer.id);
            },

            loadAddresses: function (customerId) {
                if (!customerId) return;
                var self = this;
                fetch('/customers/api/' + customerId + '/detail/')
                    .then(function (r) {
                        if (!r.ok) return;
                        return r.json();
                    })
                    .then(function (data) {
                        if (!data) return;

                        // Contact
                        self.setField('customer_name', data.name || '');
                        self.setField('customer_email', data.email || '');
                        self.setField('customer_phone', data.phone || '');

                        // Company
                        self.setField('company_name', data.company_name || '');
                        self.setField('vat_id', data.vat_id || '');
                        self.setField('kvk_number', data.kvk_number || '');

                        // Billing address
                        var b = data.billing_address || {};
                        self.setField('billing_address_1', b.address_1 || '');
                        self.setField('billing_postcode', b.postcode || '');
                        self.setField('billing_city', b.city || '');

                        // Shipping address
                        var s = data.shipping_address;
                        if (s) {
                            self.sameAsBilling = false;
                            self.setField('shipping_address_1', s.address_1 || '');
                            self.setField('shipping_postcode', s.postcode || '');
                            self.setField('shipping_city', s.city || '');
                        } else {
                            self.sameAsBilling = true;
                            self.setField('shipping_address_1', '');
                            self.setField('shipping_postcode', '');
                            self.setField('shipping_city', '');
                        }
                    })
                    .catch(function (e) {
                        console.error('Prefill failed:', e);
                    });
            },

            setField: function (name, value) {
                var el = this.$root.querySelector('[name="' + name + '"]');
                if (el) el.value = value;
            }
        };
    });
});
