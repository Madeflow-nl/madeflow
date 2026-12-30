"""Pure publicatievoorwaarden met synthetische bestanden; geen database."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any

from django.test import SimpleTestCase

from audit_checks.publication_review import check_catalog, parse_catalog

OID = "1" * 40


def entry(path: str = "app.py", **changes: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": path,
        "blob": OID,
        "mode": "100644",
        "review": "reviewed",
        "decision": "retain",
        "reason": "Synthetisch testbestand nodig.",
        "checks": {
            "privacy": "synthetische test",
            "rights": "testfixture",
            "configuration": "geen IO",
        },
    }
    result.update(changes)
    return result


class PublicationReviewTests(SimpleTestCase):
    def setUp(self) -> None:
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "project_license": "MIT",
            "entries": [entry(), entry("LICENSE")],
        }
        self.files = {"app.py": ("100644", OID), "LICENSE": ("100644", OID)}

    def check(self, *, release: bool = False, added: set[str] | None = None) -> list[str]:
        return check_catalog(
            parse_catalog(json.dumps(self.data).encode()),
            self.files,
            added or set(),
            release=release,
        )

    def test_complete_synthetic_selection_passes_mechanical_release_conditions(self) -> None:
        self.assertEqual(self.check(release=True), [])

    def test_retain_without_each_of_the_three_evidence_fields_blocks_release(self) -> None:
        for field in ("privacy", "rights", "configuration"):
            with self.subTest(field=field):
                self.data["entries"][0]["checks"][field] = ""
                self.assertEqual(self.check(), [])
                self.assertTrue(self.check(release=True))
                self.data["entries"][0]["checks"][field] = "synthetic evidence"

    def test_changed_deleted_and_mode_switched_review_is_rejected(self) -> None:
        for value in (None, ("100644", "2" * 40), ("100755", OID)):
            with self.subTest(value=value):
                if value is None:
                    self.files.pop("app.py", None)
                else:
                    self.files["app.py"] = value
                self.assertTrue(self.check())

    def test_pending_allows_private_changes_but_blocks_release(self) -> None:
        self.files["app.py"] = ("100644", "2" * 40)
        self.data["entries"][0]["review"] = "pending"
        self.assertEqual(self.check(), [])
        self.assertTrue(self.check(release=True))

    def test_adapt_cannot_pass_release(self) -> None:
        self.data["entries"][0]["decision"] = "adapt"
        self.assertEqual(self.check(), [])
        self.assertTrue(self.check(release=True))

    def test_unknown_legacy_is_allowed_privately_but_blocks_release(self) -> None:
        self.files["legacy.py"] = ("100644", OID)
        self.assertEqual(self.check(), [])
        self.assertTrue(self.check(release=True))

    def test_new_file_needs_at_least_pending_registration(self) -> None:
        self.files["new.bin"] = ("100644", OID)
        self.assertTrue(self.check(added={"new.bin"}))
        self.data["entries"].append(entry("new.bin", review="pending"))
        self.assertEqual(self.check(added={"new.bin"}), [])
        self.assertTrue(self.check(release=True))

    def test_internal_work_documents_do_not_require_public_registration(self) -> None:
        self.files["docs/plans/private.md"] = ("100644", OID)
        self.assertEqual(self.check(added={"docs/plans/private.md"}), [])

    def test_new_dangerous_artifacts_fail_even_if_registered(self) -> None:
        paths = (
            "customer.sqlite3",
            "snapshot.dump",
            "key.pem",
            "id_rsa",
            ".env",
            "secrets/plain.env",
            "tests-browser/.auth/user.json",
            "docs/juridisch/uitgaand/filled.pdf",
        )
        for path in paths:
            with self.subTest(path=path):
                self.files[path] = ("100644", OID)
                self.data["entries"].append(entry(path))
                self.assertTrue(self.check(added={path}))
                del self.files[path]
                self.data["entries"].pop()

    def test_existing_private_artifact_is_not_new_public_approval(self) -> None:
        self.files["old.sqlite3"] = ("100644", OID)
        self.assertEqual(self.check(), [])
        self.data["entries"].append(entry("old.sqlite3"))
        self.assertTrue(self.check())

    def test_example_env_requires_review_and_is_not_a_plaintext_env_exception(self) -> None:
        path = ".env.example"
        self.files[path] = ("100644", OID)
        self.data["entries"].append(entry(path, review="pending"))
        self.assertEqual(self.check(added={path}), [])

    def test_new_symlink_or_gitlink_is_not_allowed(self) -> None:
        for mode in ("120000", "160000"):
            self.files["link"] = (mode, OID)
            self.assertTrue(self.check(added={"link"}))

    def test_missing_license_choice_or_text_blocks_release(self) -> None:
        self.data["project_license"] = ""
        self.assertTrue(self.check(release=True))
        self.data["project_license"] = "MIT"
        del self.files["LICENSE"]
        self.data["entries"].pop()
        self.assertTrue(self.check(release=True))

    def test_bad_schema_status_hash_mode_and_duplicate_paths_fail_closed(self) -> None:
        mutations: tuple[Callable[[dict[str, Any]], None], ...] = (
            lambda d: d.update(schema_version=True),
            lambda d: d.update(extra="unknown"),
            lambda d: d["entries"].append(copy.deepcopy(d["entries"][0])),
            lambda d: d["entries"][0].update(review="approved"),
            lambda d: d["entries"][0].update(blob="bad"),
            lambda d: d["entries"][0].update(mode="120000"),
            lambda d: d["entries"][0].update(reason=""),
            lambda d: d["entries"][0].update(checks={"privacy": True}),
        )
        for mutate in mutations:
            data = copy.deepcopy(self.data)
            mutate(data)
            with self.assertRaises(ValueError):
                parse_catalog(json.dumps(data).encode())

    def test_unsafe_paths_and_unknown_json_keys_are_rejected(self) -> None:
        for path in ("../outside", "/abs", "a\nb", "a\\b", "a//b"):
            self.data["entries"][0]["path"] = path
            with self.assertRaises(ValueError):
                parse_catalog(json.dumps(self.data).encode())
        with self.assertRaises(ValueError):
            parse_catalog(b'{"schema_version": 1, "schema_version": 1}')

    def test_excluded_file_cannot_silently_become_selected(self) -> None:
        self.files["docs/audit/internal.md"] = ("100644", OID)
        self.data["entries"].append(entry("docs/audit/internal.md"))
        self.assertTrue(self.check())

    def test_error_messages_do_not_echo_review_content(self) -> None:
        self.data["entries"][0]["reason"] = "synthetic-content-must-not-be-printed"
        self.files["app.py"] = ("100644", "2" * 40)
        self.assertNotIn(self.data["entries"][0]["reason"], "\n".join(self.check()))

    def test_removing_previous_review_is_not_an_implicit_reset(self) -> None:
        previous = parse_catalog(json.dumps(self.data).encode())
        self.data["entries"].pop(0)
        self.files["app.py"] = ("100644", "2" * 40)
        current = parse_catalog(json.dumps(self.data).encode())
        self.assertTrue(check_catalog(current, self.files, set(), previous=previous))
        self.data["entries"].append(entry(review="pending"))
        current = parse_catalog(json.dumps(self.data).encode())
        self.assertEqual(check_catalog(current, self.files, set(), previous=previous), [])

    def test_env_example_suffix_cannot_bypass_new_artifact_policy(self) -> None:
        for path in (
            ".env.production.example",
            "nested/.env.local.example",
            ".env.Example",
            "nested/.env.EXAMPLE",
        ):
            self.files[path] = ("100644", OID)
            self.assertTrue(self.check(added={path}))
