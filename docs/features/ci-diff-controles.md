# CI-controles op de echte wijziging

CI maakt de `.venv` die lokale hooks gebruiken en installeert de gelockte dependencies.
De volledige pre-commit-scan blijft actief. Voor raw-input, service-/serializer-tests
en activity-logging krijgt `audit_checks/git_diff.py` daarnaast expliciete begin- en
eindrefs. Zonder refs blijft lokaal `git diff --cached` gelden. Een gedeeltelijk of
ongeldig bereik faalt; het levert nooit stil een lege diff op.

PR: base-SHA tot de uitgecheckte merge-HEAD. Push: vorige SHA tot HEAD. Nieuwe branch:
merge-base met de defaultbranch. Per-commit procesregels (commitgrootte, co-commit
documentatie) blijven lokaal, zodat een volledige PR niet als een enkele commit telt.
Tests: `tests.test_hook_diff_context` plus de bestaande coverage-parsertests.
