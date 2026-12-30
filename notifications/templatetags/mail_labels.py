"""Template-tags voor mail-historie rendering.

Gebruik:
    {% load mail_labels %}
    {{ event.email_type|email_type_label }}
"""

from __future__ import annotations

from django import template

from notifications.services.email_type_labels import label_for

register = template.Library()
register.filter("email_type_label", label_for)
