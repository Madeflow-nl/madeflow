/**
 * Django Admin Changelist: Make entire table rows clickable and accessible
 *
 * Makes clicking anywhere on a changelist row navigate to the change view,
 * except when clicking on interactive elements (links, buttons, checkboxes, selects).
 * Also adds keyboard support (Enter/Space) for accessibility.
 */
(function() {
    'use strict';

    document.addEventListener('DOMContentLoaded', function() {
        // Only run on changelist pages
        const changelistForm = document.querySelector('#changelist-form');
        if (!changelistForm) {
            return;
        }

        // Find all data rows in the results table
        // Exclude header row and empty row if present
        const resultList = changelistForm.querySelector('#result_list');
        if (!resultList) {
            return;
        }

        const rows = resultList.querySelectorAll('tbody tr');

        rows.forEach(function(row) {
            // Find the row link with data-row-link attribute
            const rowLink = row.querySelector('a[data-row-link]');

            // Skip if no row link found
            if (!rowLink || !rowLink.href) {
                return;
            }

            // Store the href for navigation
            const targetUrl = rowLink.href;

            // Make row focusable for keyboard navigation
            row.setAttribute('tabindex', '0');
            row.setAttribute('role', 'button');
            row.setAttribute('aria-label', 'View details');

            // Helper function to check if target is an interactive element
            function isInteractiveElement(target) {
                const isLink = target.tagName === 'A' || target.closest('a') !== null;
                const isButton = target.tagName === 'BUTTON' || target.closest('button') !== null;
                const isInput = target.tagName === 'INPUT' || target.closest('input') !== null;
                const isSelect = target.tagName === 'SELECT' || target.closest('select') !== null;
                const isTextarea = target.tagName === 'TEXTAREA' || target.closest('textarea') !== null;
                const isLabel = target.tagName === 'LABEL' || target.closest('label') !== null;

                return isLink || isButton || isInput || isSelect || isTextarea || isLabel;
            }

            // Mouse click handler
            row.addEventListener('click', function(event) {
                // Don't trigger row navigation if clicking on interactive elements
                if (isInteractiveElement(event.target)) {
                    return;
                }

                // Navigate to the change view
                window.location.href = targetUrl;
            });

            // Keyboard handler (Enter and Space)
            row.addEventListener('keydown', function(event) {
                // Only handle Enter and Space keys
                if (event.key !== 'Enter' && event.key !== ' ') {
                    return;
                }

                // Don't trigger if focus is on an interactive element
                const activeElement = document.activeElement;
                if (isInteractiveElement(activeElement)) {
                    return;
                }

                // Prevent default behavior (scroll for Space)
                event.preventDefault();

                // Navigate to the change view
                window.location.href = targetUrl;
            });
        });
    });
})();
