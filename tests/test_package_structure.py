import ast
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


LEGACY_MODULE_ALIASES = {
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

EXPECTED_LEGACY_MODULES = frozenset({
    "agent",
    "config",
    "context",
    "hooks",
    "main",
    "mcp_runtime",
    "memory_store",
    "orchestration",
    "session_store",
    "skills",
    "state",
    "subagent",
    "tools",
})


def _legacy_import_violations(source: str, path: str) -> list[str]:
    legacy_names = set(LEGACY_MODULE_ALIASES)
    violations: set[tuple[int, str]] = set()

    def record(module_name: str, line: int) -> None:
        root_name = module_name.split(".", 1)[0]
        if root_name in legacy_names:
            violations.add((line, root_name))

    tree = ast.parse(source, filename=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                record(alias.name, node.lineno)
            continue
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module is not None:
                record(node.module, node.lineno)
            continue
        if not isinstance(node, ast.Call) or not node.args:
            continue

        is_import_call = (
            isinstance(node.func, ast.Name)
            and node.func.id == "__import__"
        ) or (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "importlib"
            and node.func.attr == "import_module"
        )
        module_argument = node.args[0]
        if (
            is_import_call
            and isinstance(module_argument, ast.Constant)
            and isinstance(module_argument.value, str)
        ):
            record(module_argument.value, node.lineno)

    return [
        f"{path}:{line}: {module_name}"
        for line, module_name in sorted(violations)
    ]


class PackageStructureTests(unittest.TestCase):
    def test_legacy_module_contract_has_exact_names(self):
        self.assertEqual(
            set(LEGACY_MODULE_ALIASES),
            EXPECTED_LEGACY_MODULES,
        )

    def test_legacy_modules_alias_canonical_implementations(self):
        for legacy_name, canonical_name in LEGACY_MODULE_ALIASES.items():
            with self.subTest(legacy_name=legacy_name):
                legacy = importlib.import_module(legacy_name)
                canonical = importlib.import_module(canonical_name)
                self.assertIs(legacy, canonical)

    def test_legacy_import_inspection_covers_static_and_dynamic_forms(self):
        source = "\n".join([
            "import agent",
            "from tools import run_read",
            "import importlib",
            'importlib.import_module("config")',
            '__import__("subagent")',
            "from sanchex import config",
            'importlib.import_module("sanchex.app")',
        ])

        self.assertEqual(
            _legacy_import_violations(source, "sample.py"),
            [
                "sample.py:1: agent",
                "sample.py:2: tools",
                "sample.py:4: config",
                "sample.py:5: subagent",
            ],
        )

    def test_canonical_sources_do_not_import_legacy_root_modules(self):
        root = Path(__file__).resolve().parents[1]
        excluded = Path(__file__).resolve()
        sources = [
            *sorted((root / "sanchex").rglob("*.py")),
            *sorted((root / "tests").rglob("test*.py")),
        ]
        violations = []
        for source_path in sources:
            if source_path.resolve() == excluded:
                continue
            relative_path = source_path.relative_to(root).as_posix()
            violations.extend(_legacy_import_violations(
                source_path.read_text(encoding="utf-8"),
                relative_path,
            ))

        self.assertEqual(
            violations,
            [],
            "Legacy root-module imports found:\n" + "\n".join(violations),
        )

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
