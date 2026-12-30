# Sleutelwissel: oude afmeld- en cadeaulinks

Bij het vervangen van `SECRET_KEY` (security-punt 11, 15 dec 2026) blijven langlevende links in al
verstuurde mails werken, zonder dat de oude sleutel iets anders opent. Geen `SECRET_KEY_FALLBACKS`:
die houdt ook sessies, inloglinks en wachtwoordlinks met de oude sleutel geldig.

- **Instelling:** `LEGACY_SIGNING_KEYS` (env, komma-gescheiden, standaard leeg).
- **Dienst:** `core/services/legacy_signing.py` `loads_met_oude_sleutels(token, salt=, max_age=)`: eerst de
  huidige sleutel, dan elke oude; dezelfde `BadSignature`/`SignatureExpired` als `signing.loads`.
- **Gebruikt door (alleen deze twee):** afmeldlinks (`customers/services/newsletter_links.py`, 365 dagen) en
  cadeaulinks (`gifts/services/credentials.py`, 90 dagen). Nieuwe tokens gebruiken altijd de nieuwe sleutel.
- **Niet gebruikt voor:** inloglinks, wachtwoord- en uitnodigingslinks, sessies, 2FA-vertrouwen.
- **Wissel en terugweg:** `docs/runbooks/secret-key-wissel-canary.md`.
- **Tests:** `core/tests_services_legacy_signing.py` (oude afmeld- en cadeaulink werken; oude inloglink, wachtwoordlink
  en sessie niet, ook niet met de oude sleutel opgegeven).
