"""Prompt registry: identity, v1 byte stability, version selection."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from smart_cs.prompts import (
    PromptNotFound,
    active_prompt_versions,
    get_prompt,
    get_prompt_text,
    list_versions,
    prompt_manifest,
    reload_prompts,
    resolve_version,
)

EXPECTED_V1 = {
    "action_planner.system": "1f1b1d5c016419263386e3c276c08d3003b2f6d09a6da2d021a03d3e81ad2dc8",
    "compliance_checker.system": "1462013242dc53b5c52759b223c1a4d4a1104e9f4657416a6e4b3a4cc931142e",
    "intent_router.system": "c9573f52af86c972107c342fdfce9d21b1a0957905fc4e8dbd3a16e968660e47",
    "knowledge_rag.query_rewrite": "68635ef73cec373b7c141773fdd4298cbab225c977616cbdbcb584edc08f20dd",
    "knowledge_rag.system": "c336becd690b308d8129c80968fff67753783ff8ca683793d5db7c454ee0737f",
    "knowledge_rag.wiki_compile": "f7530822fb8a64ee6b49a1b102a34b621557a0b8fc54f121305faa7124a42cb8",
    "ticket_handler.system": "629acbadde570f960f6326acb0fc78fddfbe3d731f43f0b26177ffb2bad1643f",
}


class PromptRegistryTest(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("PROMPT_VERSION_INTENT_ROUTER", None)
        os.environ.pop("PROMPT_VERSION_INTENT_ROUTER_SYSTEM", None)
        os.environ.pop("SMART_CS_PROMPT_ROOT", None)
        os.environ.pop("SMART_CS_PROJECT_ROOT", None)
        reload_prompts()

    def test_all_v1_prompts_are_byte_stable(self):
        manifest = prompt_manifest()
        self.assertEqual({key: item["version"] for key, item in manifest.items()}, {key: "v1" for key in EXPECTED_V1})
        self.assertEqual({key: item["sha256"] for key, item in manifest.items()}, EXPECTED_V1)

    def test_expected_keys_are_discoverable(self):
        self.assertEqual(set(active_prompt_versions()), set(EXPECTED_V1))
        self.assertEqual(list_versions("knowledge_rag", "system"), ["v1"])
        self.assertEqual(list_versions("knowledge_rag", "missing"), [])

    def test_explicit_version_wins_then_role_env_then_default(self):
        os.environ["PROMPT_VERSION_INTENT_ROUTER"] = "v9"
        self.assertEqual(resolve_version("intent_router", "system"), "v9")
        self.assertEqual(resolve_version("intent_router", "system", "v3"), "v3")
        os.environ["PROMPT_VERSION_INTENT_ROUTER_SYSTEM"] = "v8"
        self.assertEqual(resolve_version("intent_router", "system"), "v8")

    def test_missing_prompt_lists_available_versions(self):
        with self.assertRaises(PromptNotFound) as caught:
            get_prompt("intent_router", "system", "v99")
        self.assertIn("v1", str(caught.exception))

    def test_registry_files_are_used_by_agent_modules(self):
        from smart_cs.agents import action_planner, compliance_checker, intent_router, knowledge_rag, ticket_handler

        self.assertTrue(intent_router.INTENT_SYSTEM_PROMPT.startswith(get_prompt_text("intent_router", "system")))
        self.assertIn("任务提案必须满足以下 JSON Schema", intent_router.INTENT_SYSTEM_PROMPT)
        self.assertEqual(knowledge_rag.RAG_SYSTEM_PROMPT, get_prompt_text("knowledge_rag", "system"))
        self.assertEqual(knowledge_rag.QUERY_REWRITE_PROMPT, get_prompt_text("knowledge_rag", "query_rewrite"))
        self.assertEqual(ticket_handler.TICKET_SYSTEM_PROMPT, get_prompt_text("ticket_handler", "system"))
        self.assertEqual(compliance_checker.COMPLIANCE_SYSTEM_PROMPT, get_prompt_text("compliance_checker", "system"))
        self.assertEqual(action_planner.PLANNER_PROMPT, get_prompt_text("action_planner", "system"))

    def test_custom_root_supports_multiple_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for version, text in (("v1", "first\n"), ("v2", "second\n")):
                path = root / "demo" / "system" / f"{version}.yaml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    f"role: demo\nname: system\nversion: {version}\nsystem: |\n  {text}",
                    encoding="utf-8",
                )
            os.environ["SMART_CS_PROMPT_ROOT"] = directory
            reload_prompts()
            self.assertEqual(get_prompt_text("demo", "system"), "first\n")
            self.assertEqual(get_prompt_text("demo", "system", "v2"), "second\n")
            self.assertEqual(list_versions("demo", "system"), ["v1", "v2"])

    def test_project_root_env_is_used_for_container_installs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prompts" / "demo" / "system" / "v1.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("role: demo\nname: system\nversion: v1\nsystem: |\n  container\n", encoding="utf-8")
            os.environ["SMART_CS_PROJECT_ROOT"] = directory
            reload_prompts()
            self.assertEqual(get_prompt_text("demo", "system"), "container\n")

    def test_prompt_spec_rejects_unknown_fields(self):
        spec = get_prompt("intent_router", "system")
        with self.assertRaises(Exception):
            spec.__class__.model_validate({**spec.model_dump(), "unexpected": True})


if __name__ == "__main__":
    unittest.main()