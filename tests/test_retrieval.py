import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from openai import OpenAI

from app.tools import retrieval


class RulebookTests(unittest.TestCase):
    def test_rulebook_identifies_the_door_rule(self):
        rules = retrieval.parse_passages(retrieval.RULEBOOK.read_text(encoding="utf-8"))
        self.assertIn("The player may enter the door only while holding the key.", rules["door-01"])

    def test_invalid_passages_are_rejected_before_replacing_the_index(self):
        for markdown in (
            "# Game rules",
            "## door-01\n## key-01\nPick up a key.",
            "## door-01\nFirst.\n## door-01\nSecond.",
            "## missing id\nA rule.",
        ):
            with self.subTest(markdown=markdown), self.assertRaises(ValueError):
                retrieval.parse_passages(markdown)

    def test_embedding_request_uses_configured_key_model_and_response_indices(self):
        def respond(request):
            self.assertEqual(request.headers["Authorization"], "Bearer explicit-test-key")
            self.assertEqual(str(request.url), "https://api.openai.com/v1/embeddings")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "model-under-test")
            self.assertEqual(body["input"], ["left", "right"])
            return httpx.Response(200, json={
                "object": "list", "model": body["model"],
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
                "data": [
                    {"object": "embedding", "index": 1, "embedding": [0.0, 1.0]},
                    {"object": "embedding", "index": 0, "embedding": [1.0, 0.0]},
                ],
            })

        def local_client(**options):
            return OpenAI(**options, http_client=httpx.Client(transport=httpx.MockTransport(respond)))

        with patch.dict(os.environ, {"OPENAI_KEY": "explicit-test-key", "OPENAI_API_KEY": "wrong"}), \
             patch.object(retrieval, "OpenAI", side_effect=local_client):
            vectors, call = retrieval._embed(["left", "right"], "model-under-test")
        self.assertEqual(vectors, [[1.0, 0.0], [0.0, 1.0]])
        self.assertEqual((call["kind"], call["model"], call["usage"], call["billed"]),
                         ("embedding", "model-under-test", {"input_tokens": 2}, True))
        self.assertEqual(call["cost"], {"usd": None, "complete": False, "missing": "rate", "rates": None})
        self.assertNotIn("explicit-test-key", str(call))

    def test_default_sdk_key_cannot_replace_explicit_lab_setting(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.settings.ROOT", Path(tmp)), \
             patch.dict(os.environ, {"OPENAI_KEY": "", "OPENAI_API_KEY": "wrong"}):
            with self.assertRaisesRegex(ValueError, "OPENAI_KEY"):
                retrieval._embed(["test"], "model-under-test")

    def test_ingestion_summary_reports_tokens_and_cost(self):
        call = {"call_id": "c", "kind": "embedding", "billed": True, "usage": {"input_tokens": 160},
                "cost": {"usd": 0.0000032, "complete": True}}
        self.assertEqual(retrieval.describe_ingestion({"passages": 4, "embedded": 4, "calls": [call]}),
                         "Indexed 4 passages from rulebook/game.md. Embedded 4 changed passages with 160 input "
                         "tokens. Estimated cost: $0.0000032.")
        unpriced = {**call, "cost": {"usd": None, "complete": False}}
        self.assertIn("unknown", retrieval.describe_ingestion({"passages": 4, "embedded": 4, "calls": [unpriced]}))
        self.assertIn("nothing was embedded", retrieval.describe_ingestion({"passages": 4, "embedded": 0, "calls": []}))

    def test_blank_query_is_rejected_before_embedding(self):
        with self.assertRaisesRegex(ValueError, "query"):
            retrieval.search_rules("   ")


@unittest.skipUnless(os.getenv("PUZZLE_TEST_DATABASE_URL"), "Set PUZZLE_TEST_DATABASE_URL for pgvector integration")
class RuleIndexIntegrationTests(unittest.TestCase):
    def test_repeat_ingestion_edit_removal_and_model_isolation(self):
        url = os.environ["PUZZLE_TEST_DATABASE_URL"]
        model = f"test-{uuid4().hex}"
        other_model = f"{model}-other"

        def embeddings(texts, model_name):
            call = {"call_id": uuid4().hex, "kind": "embedding", "billed": True, "usage": {"input_tokens": len(texts)}}
            return [[1.0, 0.0] if "key" in text else [0.0, 1.0] for text in texts], call

        def clean():
            with psycopg.connect(url) as db:
                db.execute("DELETE FROM rule_passages WHERE model IN (%s, %s)", (model, other_model))

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "OPENAI_EMBEDDING_MODEL": model, "LAB_DATABASE_URL": url,
        }), patch.object(retrieval, "_embed", side_effect=embeddings), \
             patch.object(retrieval, "RULEBOOK", Path(tmp) / "game.md"):
            book = Path(tmp) / "game.md"
            book.write_text("## door-01\nCarry the key.\n\n## floor-01\nOpen floor.", encoding="utf-8")
            retrieval.ingest_rules()
            self.addCleanup(clean)
            retrieval.ingest_rules()
            with patch.dict(os.environ, {"OPENAI_EMBEDDING_MODEL": other_model}):
                retrieval.ingest_rules()

            query = "Make a maze where I must collect the key before reaching the exit."
            matches = retrieval.search_rules(query)["passages"]
            self.assertEqual([p["id"] for p in matches], ["door-01", "floor-01"])
            self.assertEqual(matches[0]["source"], "rulebook/game.md")
            book.write_text("## door-01\nBring the key to the door.", encoding="utf-8")
            with patch.object(retrieval, "_embed", side_effect=RuntimeError("offline")):
                with self.assertRaises(RuntimeError):
                    retrieval.ingest_rules()
            self.assertEqual(retrieval.search_rules(query)["passages"], matches)
            self.assertEqual(retrieval.ingest_rules()["embedded"], 1)
            self.assertEqual(retrieval.search_rules(query)["passages"], [
                {"id": "door-01", "text": "Bring the key to the door.", "source": "rulebook/game.md"},
            ])
            with patch.dict(os.environ, {"OPENAI_EMBEDDING_MODEL": other_model}):
                self.assertEqual(retrieval.search_rules(query)["passages"], matches)
