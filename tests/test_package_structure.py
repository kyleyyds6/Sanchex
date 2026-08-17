import importlib
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch

from sanchex import app
from sanchex.mcp import MCPServerConfig
from sanchex.memory import MemoryStore
from sanchex.orchestration import OrchestrationPolicy
from sanchex.tools.subagent_registry import (
    DEFAULT_SUBAGENT_TOOL_NAMES,
    FORBIDDEN_SUBAGENT_TOOL_NAMES,
    build_subagent_registries,
)


class PackageStructureTests(unittest.TestCase):
    def test_legacy_modules_alias_canonical_implementations(self):
        aliases = {
            "agent": "sanchex.agents.main.loop",
            "config": "sanchex.config",
            "context": "sanchex.context.conversation",
            "hooks": "sanchex.hooks.runtime",
            "main": "sanchex.app",
            "mcp_runtime": "sanchex.mcp.runtime",
            "memory_store": "sanchex.memory.store",
            "orchestration": "sanchex.orchestration.runtime",
            "session_store": "sanchex.sessions.store",
            "skills": "sanchex.skills.catalog",
            "state": "sanchex.tools.state",
            "subagent": "sanchex.agents.subagent.runtime",
            "tools": "sanchex.tools.registry",
        }

        for legacy_name, canonical_name in aliases.items():
            with self.subTest(legacy_name=legacy_name):
                legacy = importlib.import_module(legacy_name)
                canonical = importlib.import_module(canonical_name)
                self.assertIs(legacy, canonical)

    def test_module_entrypoint_calls_application(self):
        with patch.object(app, "run_cli") as run_cli:
            runpy.run_module("sanchex", run_name="__main__")

        run_cli.assert_called_once_with()

    def test_legacy_script_entrypoint_calls_application(self):
        root = Path(__file__).resolve().parents[1]
        with patch.object(app, "run_cli") as run_cli:
            runpy.run_path(str(root / "main.py"), run_name="__main__")

        run_cli.assert_called_once_with()

    def test_public_types_are_owned_by_capability_modules(self):
        self.assertEqual(MCPServerConfig.__module__, "sanchex.mcp.config")
        self.assertEqual(MemoryStore.__module__, "sanchex.memory.store")
        self.assertEqual(
            OrchestrationPolicy.__module__,
            "sanchex.orchestration.policy",
        )

    def test_subagent_registry_is_explicit_and_independent(self):
        schemas, handlers = build_subagent_registries(
            DEFAULT_SUBAGENT_TOOL_NAMES
        )
        names = {schema["name"] for schema in schemas}

        self.assertEqual(names, set(handlers))
        self.assertEqual(names, set(DEFAULT_SUBAGENT_TOOL_NAMES))
        self.assertTrue(names.isdisjoint(FORBIDDEN_SUBAGENT_TOOL_NAMES))

        source = (
            Path(__file__).resolve().parents[1]
            / "sanchex"
            / "tools"
            / "subagent_registry.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("main_registry", source)


if __name__ == "__main__":
    unittest.main()
