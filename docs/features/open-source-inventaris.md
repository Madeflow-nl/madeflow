# Interne broninventaris voor open-sourcevoorbereiding

De CLI `python -m audit_checks.open_source_inventory --repo . --commit <volledige-ID>
--output <nieuw-bestand.json>` inventariseert uitsluitend de metadata van een bestaande
commit. Geen Django, database, netwerk, decryptie of bronexport.

Alle entries blijven `review` of `exclude`. Bekende interne documenten, secrets,
runtimebestanden en persoonlijke tooling worden uitgesloten. Andere bestanden krijgen
een beoordelingsgroep: code, migraties/data, assets, documentatie, build/config of onbekend.
Ook code met status review kan persoonsgegevens of operationele aannames bevatten.
Het manifest heeft altijd `publishable: false` en bevat geen inhoudelijke goedkeuring.

Het interne manifest bevat paden, Git-object-ID, mode, grootte, commit/tree en hash van
de gebruikte tool. Paden kunnen gevoelig zijn: bewaar het onder `audit_results/`.
Het nieuwe uitvoerbestand krijgt alleen lees-/schrijfrechten voor de eigenaar.
Stdout toont uitsluitend aantallen. Bestaande uitvoer wordt nooit overschreven.

## Invarianten

- Exacte commit, geen werkmapinhoud: `test_dirty_untracked_and_later_commits_do_not_change_inventory`.
- Lokale vervangrefs veranderen de bron niet: `test_local_replace_refs_do_not_change_the_pinned_source`.
- Ontbrekende partial-clone-objecten stoppen zonder fetch: `test_partial_clone_does_not_fetch_missing_blobs`.
- Herhaling heeft identieke bytes: `test_same_commit_has_identical_manifest_bytes`.
- Onbekende paden blijven review: `test_unknown_path_never_becomes_approved`.
- Symlinks/gitlinks en onveilige paden uitgesloten: `test_nonregular_entries_and_unsafe_paths_are_excluded`.
- Submodules worden niet doorlopen: `test_real_gitlink_is_excluded_without_traversing_submodule`.
- Geen branch/tree/blob als bron: `test_only_full_commit_ids_are_accepted`.
- Geen blobinhoud in uitvoer: `test_cli_prints_counts_and_writes_private_metadata_only`.
- Geen overschrijven of symlink volgen: `test_existing_output_and_symlink_are_preserved`.

Tests: `python -m django test tests.test_open_source_inventory
--settings=bakery_backoffice.settings.test --noinput`.
Een groene test bewijst geen privacyvrijgave, licentie, veilige defaults of werkende publieke installatie.
