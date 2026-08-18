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
    def test_repository_root_has_no_python_modules(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(
            sorted(path.name for path in root.glob("*.py")),
            [],
        )

    def test_module_entrypoint_calls_application(self):
        with patch.object(app, "run_cli") as run_cli:
            runpy.run_module("sanchex", run_name="__main__")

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
