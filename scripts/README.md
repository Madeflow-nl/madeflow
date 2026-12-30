# scripts/

Developer utilities (niet voor productie). Draai altijd vanaf repo-root.

Tip: als je `ModuleNotFoundError` krijgt, gebruik dan `PYTHONPATH=.` zoals hieronder.

- check_imports.py — sanity check voor Django imports / app loading.
  - Run: PYTHONPATH=. python scripts/check_imports.py

- check_payment_methods.py — audit van payment-methods / mapping (dev/diagnose).
  - Run: PYTHONPATH=. python scripts/check_payment_methods.py

- create_test_data.py — genereert lokale dev/test data (alleen lokaal gebruiken).
  - Run: PYTHONPATH=. python scripts/create_test_data.py

## print_agent/ (host-script, wel voor productie)

- print_agent/pakbon_print_agent.py — de pakbon-print-agent die op `feature-server` (buiten
  Docker) om 05:00 de pakbonnen ophaalt en print; alleen standaardbibliotheek, Python 3.12.
  Zie docs/features/pakbon-autoprint.md en docs/runbooks/pakbon-printer-agent.md.
  - Run: python3 scripts/print_agent/pakbon_print_agent.py print --help
  - Tests: python -m unittest scripts.print_agent.test_pakbon_print_agent
