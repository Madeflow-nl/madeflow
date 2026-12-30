"""
Settings package.

Do not import a default settings module here.

Reason:
- Importing submodules like `bakery_backoffice.settings.test` will execute this
  package `__init__` first.
- Importing `.dev` here causes dev-only side effects (like startup prints) to
  appear during tests/CI.

Use DJANGO_SETTINGS_MODULE to select the desired settings module explicitly.
"""

# Intentionally empty: no wildcard imports here.
