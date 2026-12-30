# ADR-0011: Secret-management met SOPS + age

- **Status**: Geaccepteerd
- **Datum**: 2026-06-20
- **Context**: Gesprek 2026-06-20 ("niet meer houtje-touwtje de .env op de server inregelen") + /newresearch recon + plan `docs/plans/PLAN_SOPS_AGE_SECRETS.md`.

## Context

Platform-secrets (Django `SECRET_KEY`, `DATABASE_URL`, `POSTGRES_PASSWORD`, de
`FIELD_ENCRYPTION_KEY` voor `EncryptedCharField`, Mailgun-, Mollie-, Moneybird-keys) stonden als platte
`.env` op de prod-VPS (`/srv/bakery-platform/.env`), handmatig via SSH bewerkt. Dat heeft reele nadelen:
geen versiehistorie, geen audit, handmatig editen met de bekende valkuil dat `docker recreate` nodig is
(restart herleest `.env` niet), en het bestand stond zelfs `world-readable` (644, rechtgezet naar 600 op
2026-06-20). De per-tenant-secrets (Mollie-key per bakkerij) zaten al versleuteld in de DB via
`EncryptedCharField` (`core/model_fields.py`); dit ADR gaat over de **platform**-secrets in `.env`.

De eis: secrets versleuteld-at-rest, met versiehistorie en een bron van waarheid, zonder een externe
dienst die bij boot bereikbaar moet zijn (fail-closed default uit `CLAUDE.md`). Een single VPS, solo
beheerder.

De recon legde een scharnierpunt bloot: `docker-compose.prod.yml` voert secrets via `env_file:`, dat
alleen een plat KEY=VALUE-bestand leest. Een versleuteld bestand kan er niet direct in; er moet een
decrypt-stap vóór `docker compose up`. En `deploy-prod` (`Makefile`) draaide `docker compose up` zonder
`--env-file`, dus prod laadde de default `.env` in de repo-root (niet het `/etc/...`-pad dat de
beheertargets gebruiken).

## Beslissing

SOPS met age-encryptie. Secrets versleuteld in git (`secrets/*.env.sops`), lokaal bewerkt, server
ontsleutelt bij deploy.

### Regel 1: Host-decrypt bij deploy, niet in de container

De deploy ontsleutelt op de host (via `sops exec-file`, RAM-achtig tijdelijk bestand met auto-cleanup)
en voert dat via `--env-file` aan `docker compose up`. Niet in een container-entrypoint (dat zou de
age-key in meer containers brengen).

### Regel 2: age-key op de server, gescheiden per omgeving

Elke server heeft zijn eigen age-private-key (`~/.config/sops/age/keys.txt`). `.sops.yaml` scopet per
bestand: `secrets/<prod>.env.sops` voor Mac + backup + prod-server; `secrets/feature.env.sops` voor Mac +
backup + feature-server. Een gekraakte test-server kan zo geen prod-secrets ontsleutelen.

### Regel 3: Drie soorten recipients, backup offline

Vier keys totaal: Mac (bewerken), prod- en feature-server (deploy-decrypt), en een offline backup-key in
de password-manager (noodsleutel). Backup-private nooit in git, nooit op een server.

### Regel 4: Interface = make-targets, geen webscherm

Beheer via `make secret-edit` / `make secret-edit-feature` / `make secret-check` + een pre-commit guard
tegen plat-committen. Geen webscherm in de backoffice.

### Regel 5: Fail-closed bij deploy

Vóór `docker compose up` controleert de deploy dat de ontsleutelde env de vier verplichte keys bevat
(`SECRET_KEY`, `DATABASE_URL`, `FIELD_ENCRYPTION_KEY`, `POSTGRES_PASSWORD`); ontbreekt er een, stop vóór
de container-start. Bovenop de bestaande preflight in `settings/deploy.py` en de healthcheck-loop.

## Alternatieven overwogen

1. **Plat `.env` op de server houden (status quo)**. Afgewezen omdat: geen versiehistorie, geen audit,
   handmatig SSH-editen met de recreate-valkuil, en plaintext-at-rest.
2. **Hosted secret-manager (Doppler / Infisical / Vault)**. Mooiste UX (web-UI, rotatie, audit), maar
   voegt een netwerk-afhankelijkheid toe bij boot/deploy: is de kluis-API traag of down, dan start de app
   niet. Botst met de fail-closed-eis en de waarde van de huidige eenvoud. Afgewezen voor een single VPS.
3. **Webscherm in de backoffice om secrets te beheren**. Afgewezen omdat het een veiligheids-stap terug
   is: de ontsleutel-sleutel moet server-side, de geheimen gaan door de browser, en het aanvalsoppervlak
   groeit; veel bouwwerk voor iets dat ~3x per jaar gebeurt.
4. **Decrypt in de container-entrypoint**. Niet gekozen omdat de age-key dan in elke container moet en de
   cron-whitelist-export complexer wordt; host-decrypt is eenvoudiger en houdt de sleutel op een plek.

## Gevolgen

**Positief**
- Secrets versleuteld-at-rest, met versiehistorie en een bron van waarheid.
- Lokaal bewerken (`make secret-edit`), geen SSH-edit meer; geen recreate-valkuil.
- Backup/recovery van de encryptiesleutel ingebakken; rotatie mogelijk (`sops updatekeys`).
- Geen externe dienst die bij boot kan omvallen.

**Negatief / risico**
- De hele beveiliging hangt aan de age-private-keys; verlies van alle keys = onleesbare secrets.
- De `.env.sops`-extensie vraagt bij elke sops-call `--input-type/--output-type dotenv`; op macOS moet
  `SOPS_AGE_KEY_FILE` expliciet. Verstopt in de make-targets, maar een valkuil bij losse calls.
- De deploy-omschakeling (COMMIT_4) is het enige punt met outage-risico; fail-safe by design (decrypt
  faalt -> deploy stopt, oude containers blijven draaien) en eerst-op-feature-bewezen.

**Mitigaties**
- Drie recipients incl. offline backup; verplichte recovery-drill vóór de oude plaintext weg mag.
- Fail-closed verplichte-keys-guard vóór `docker compose up`.
- Pre-commit guard + `.gitignore` weren platte secrets uit git.

**Open**
- Server-bootstrap (`sops`-binary + key) moet op feature en prod gebeuren vóór de deploy-omschakeling.
- Rotatie van `FIELD_ENCRYPTION_KEY` zelf en per-tenant-sleutels blijven buiten scope (apart traject).

## Bronnen

- `docs/plans/PLAN_SOPS_AGE_SECRETS.md` - plan + keuzes (A+A+A+A+ja, optie B gescheiden recipients)
- een intern runbook (niet in de open-source-uitgave) - bedien-runbook
- `docs/mockups/sops_age_secret_flow_recon.html` - visueel anker
- `.sops.yaml`, `Makefile` (secret-targets + deploy), `scripts/check_no_plaintext_secrets.sh`
- `core/model_fields.py` - de bestaande `EncryptedCharField` (per-tenant-secrets, los hiervan)
- ADR-0002 (twee-lagen), `settings/deploy.py` (preflight fail-closed)
