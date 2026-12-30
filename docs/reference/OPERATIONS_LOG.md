
## 2026-02-14 — platform v1.0.0 deploy fix

Wat: Na deploy failde migrate door gesquashte migraties (0001_initial probeerde bestaande tabellen aan te maken). Fix: `migrate --fake` + handmatige SQL voor ontbrekende kolommen (`order_prefix`, `is_split_parent`, `orders_orderstatuslog` tabel) en verwijdering woo-velden.
Waarom: Migratie squash (83→11) hield geen rekening met bestaande productiedatabase.
Les: Bij migratie squash altijd checken of er een productiedatabase is die de oude migratienamen kent. Zo ja: eerst `migrate --fake` plannen als onderdeel van de deploy, niet achteraf.
Rollback: N/A (forward fix).
