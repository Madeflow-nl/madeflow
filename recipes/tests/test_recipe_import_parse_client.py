"""Tests voor de parse-client (COMMIT_5a): request-vorm, respons-extractie, fail-closed.

Raken de echte Anthropic-API nooit: `requests.post` wordt gemockt en de
fail-closed-test draait zonder `ANTHROPIC_API_KEY`.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

from django.test import SimpleTestCase

from recipes.services.recipe_import.client import (
    MODEL,
    AnthropicRecipeParseClient,
    build_request,
    default_client,
    extract_json,
)
from recipes.services.recipe_import.prompt import FROZEN_PROMPT
from recipes.services.recipe_import.schema import ParseError


class BuildRequestTests(SimpleTestCase):
    def test_request_shape(self) -> None:
        content = [{"type": "text", "text": "platte excel"}]
        body = build_request(content)

        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["model"], "claude-opus-4-8")
        self.assertEqual(body["system"], FROZEN_PROMPT)
        self.assertEqual(body["thinking"], {"type": "adaptive"})
        # GEEN output_config: het rijke schema werd te groot voor de strict-grammar (400).
        self.assertNotIn("output_config", body)
        self.assertEqual(body["messages"], [{"role": "user", "content": content}])


class ExtractJsonTests(SimpleTestCase):
    def test_picks_text_block_after_thinking(self) -> None:
        response = {
            "content": [
                {"type": "thinking", "thinking": ""},
                {"type": "text", "text": '{"recipes": [], "components": []}'},
            ]
        }

        self.assertEqual(extract_json(response), {"recipes": [], "components": []})

    def test_extract_strips_markdown_fences_and_prose(self) -> None:
        # Zonder output_config kan het model fences/tekst toevoegen; we pakken de {...}.
        text = 'Hier is het resultaat:\n```json\n{"recipes": [], "components": []}\n```'
        self.assertEqual(
            extract_json({"content": [{"type": "text", "text": text}]}),
            {"recipes": [], "components": []},
        )

    def test_no_text_block_raises(self) -> None:
        with self.assertRaises(ParseError):
            extract_json({"content": [{"type": "thinking", "thinking": ""}]})

    def test_afgekapt_op_max_tokens_geeft_duidelijke_melding(self) -> None:
        # Geen text-block + stop_reason max_tokens = afgekapt; de melding moet dat zeggen,
        # niet "onleesbaar bestand".
        with self.assertRaises(ParseError) as ctx:
            extract_json(
                {"stop_reason": "max_tokens", "content": [{"type": "thinking", "thinking": ""}]}
            )
        self.assertIn("afgekapt", str(ctx.exception))

    def test_invalid_json_raises(self) -> None:
        with self.assertRaises(ParseError):
            extract_json({"content": [{"type": "text", "text": "geen json"}]})


class DefaultClientTests(SimpleTestCase):
    def test_fail_closed_without_key(self) -> None:
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}, clear=False):
            with self.assertRaises(ParseError):
                default_client()

    def test_builds_client_with_key(self) -> None:
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-test"}, clear=False):
            client = default_client()

        self.assertIsInstance(client, AnthropicRecipeParseClient)


class AnthropicClientExtractTests(SimpleTestCase):
    def test_extract_composes_request_and_parses_response(self) -> None:
        fake_response = mock.Mock()
        fake_response.json.return_value = {
            "content": [{"type": "text", "text": '{"recipes": [], "components": []}'}]
        }
        fake_response.raise_for_status.return_value = None
        content: list[dict[str, Any]] = [{"type": "text", "text": "platte excel"}]

        with mock.patch(
            "recipes.services.recipe_import.client.requests.post", return_value=fake_response
        ) as post:
            result = AnthropicRecipeParseClient("sk-test").extract(content)

        self.assertEqual(result, {"recipes": [], "components": []})
        _, kwargs = post.call_args
        self.assertEqual(kwargs["headers"]["x-api-key"], "sk-test")
        self.assertEqual(kwargs["json"]["model"], "claude-opus-4-8")
        self.assertEqual(kwargs["json"]["messages"][0]["content"], content)
