import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sanchex import config
from sanchex.skills import catalog as skills


class SkillDiscoveryTests(unittest.TestCase):
    def setUp(self):
        """保存全局提示状态，并隔离技能注册表。"""
        self.original_system = config.SYSTEM
        self.original_skills_dir = skills.SKILLS_DIR
        skills.SKILL_REGISTRY.clear()

    def tearDown(self):
        """在每个测试用例结束后恢复全局提示状态。"""
        config.SYSTEM = self.original_system
        skills.SKILLS_DIR = self.original_skills_dir
        skills.SKILL_REGISTRY.clear()

    def test_scan_builds_catalog_and_preserves_raw_manifest(self):
        """验证元数据发现，并保留加载时返回的原始清单内容。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            skill_dir = Path(temp_dir) / "reviewer"
            skill_dir.mkdir()
            raw = (
                "---\n"
                "name: code-review\n"
                "description: Review changes for correctness\n"
                "---\n"
                "# Instructions\n"
                "Inspect the diff.\n"
            )
            (skill_dir / "SKILL.md").write_text(raw, encoding="utf-8")

            skills._scan_skills(Path(temp_dir))

        self.assertEqual(
            skills.list_skills(),
            "- **code-review**: Review changes for correctness",
        )
        self.assertEqual(skills.load_skill("code-review"), raw)

    def test_scan_uses_directory_and_heading_as_fallbacks(self):
        """验证缺少 frontmatter 时使用目录名和首个标题作为后备值。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            skill_dir = Path(temp_dir) / "plain-skill"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "# Plain skill\n\nDo the work.\n",
                encoding="utf-8",
            )

            skills._scan_skills(Path(temp_dir))

        self.assertEqual(
            skills.SKILL_REGISTRY["plain-skill"]["description"],
            "Plain skill",
        )

    def test_setup_updates_system_and_missing_skill_is_actionable(self):
        """验证系统提示刷新，并为未知技能提供可用名称。"""
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(config, "skill_roots", return_value=(Path(temp_dir),)):
                skills.setup_skills()

        self.assertIn("Skills available:\n- (none discovered)", config.SYSTEM)
        self.assertIn("Use list_skills", config.SYSTEM)
        self.assertIn("Use load_skill", config.SYSTEM)
        self.assertIn("memory_search", config.SYSTEM)
        self.assertIn("memory_propose", config.SYSTEM)
        self.assertIn("never claim that you approved", config.SYSTEM)
        self.assertEqual(
            skills.load_skill("missing"),
            "Error: unknown skill 'missing'. Available skills: none",
        )

    def test_scan_multiple_roots_keeps_first_duplicate_and_isolates_bad_utf8(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            first = base / "first"
            second = base / "second"
            (first / "shared").mkdir(parents=True)
            (second / "duplicate").mkdir(parents=True)
            (second / "unique").mkdir(parents=True)
            (second / "broken").mkdir(parents=True)
            (first / "shared" / "SKILL.md").write_text(
                "---\nname: shared\ndescription: first\n---\nfirst body\n",
                encoding="utf-8",
            )
            (second / "duplicate" / "SKILL.md").write_text(
                "---\nname: shared\ndescription: second\n---\nsecond body\n",
                encoding="utf-8",
            )
            (second / "unique" / "SKILL.md").write_text(
                "# Unique\n",
                encoding="utf-8",
            )
            (second / "broken" / "SKILL.md").write_bytes(b"\xff\xfe")

            diagnostics = skills._scan_skills((first, second, first))

        self.assertEqual(list(skills.SKILL_REGISTRY), ["shared", "unique"])
        self.assertIn("first body", skills.load_skill("shared"))
        self.assertEqual(len(diagnostics), 2)
        self.assertTrue(any("Duplicate skill 'shared'" in item for item in diagnostics))
        self.assertTrue(any("broken" in item for item in diagnostics))

    def test_malformed_frontmatter_and_control_character_name_are_skipped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            unterminated = root / "unterminated"
            invalid_name = root / "invalid-name"
            valid = root / "valid"
            unterminated.mkdir()
            invalid_name.mkdir()
            valid.mkdir()
            (unterminated / "SKILL.md").write_text(
                "---\nname: broken\n",
                encoding="utf-8",
            )
            (invalid_name / "SKILL.md").write_text(
                "---\nname: bad\tname\n---\nbody\n",
                encoding="utf-8",
            )
            (valid / "SKILL.md").write_text("# Valid\n", encoding="utf-8")

            diagnostics = skills._scan_skills(root)

        self.assertEqual(list(skills.SKILL_REGISTRY), ["valid"])
        self.assertEqual(len(diagnostics), 2)
        self.assertTrue(any("invalid frontmatter" in item for item in diagnostics))
        self.assertTrue(any("invalid name" in item for item in diagnostics))

    def test_catalog_preview_is_bounded_and_full_index_is_searchable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for index in range(30):
                directory = root / f"skill-{index:02d}"
                directory.mkdir()
                (directory / "SKILL.md").write_text(
                    "---\n"
                    f"name: skill-{index:02d}\n"
                    f"description: topic-{index:02d}-" + ("x" * 300) + "\n"
                    "---\nbody\n",
                    encoding="utf-8",
                )

            skills._scan_skills(root)
            system = skills.build_system()

        catalog = system.split("Skills available:\n", 1)[1].split(
            "\nUse list_skills", 1,
        )[0]
        self.assertLessEqual(len(catalog), skills.CATALOG_PREVIEW_MAX_CHARS)
        self.assertIn("use list_skills", catalog)
        page = skills.list_skills(query="topic-25", offset=0, limit=5)
        self.assertIn("skill-25", page)
        self.assertNotIn("skill-24", page)
        first_page = skills.list_skills(limit=3)
        self.assertIn("next_offset=3", first_page)
        self.assertLessEqual(
            len(skills.SKILL_REGISTRY["skill-00"]["description"]),
            skills.SKILL_DESCRIPTION_MAX_CHARS,
        )

    def test_large_skill_uses_explicit_continuation_without_losing_content(self):
        raw = "header\n" + ("0123456789" * 1_500)
        skills.SKILL_REGISTRY["large"] = {
            "name": "large",
            "description": "Large skill",
            "content": raw,
            "source": "skills/large/SKILL.md",
        }

        first = skills.load_skill("large")
        marker = re.search(r"\n\[skill continuation .*next_offset=(\d+) ", first)
        self.assertIsNotNone(marker)
        next_offset = int(marker.group(1))
        first_content = first[:marker.start()]
        second = skills.load_skill("large", offset=next_offset)

        self.assertLessEqual(len(first), skills.SKILL_CHUNK_MAX_CHARS)
        self.assertEqual(first_content + second, raw)
        self.assertEqual(
            skills.load_skill("large", offset=len(raw) + 1),
            "Error: offset exceeds skill 'large' length",
        )

    def test_list_and_load_validate_paging_inputs(self):
        self.assertEqual(
            skills.list_skills(offset=-1),
            "Error: offset must be a non-negative integer",
        )
        self.assertEqual(
            skills.list_skills(limit=skills.SKILL_LIST_MAX_LIMIT + 1),
            f"Error: limit must be between 1 and {skills.SKILL_LIST_MAX_LIMIT}",
        )
        self.assertEqual(
            skills.load_skill("missing", offset=-1),
            "Error: offset must be a non-negative integer",
        )
        self.assertEqual(
            skills.load_skill("x" * (skills.SKILL_NAME_MAX_CHARS + 1)),
            f"Error: name must not exceed {skills.SKILL_NAME_MAX_CHARS} characters",
        )

    def test_skill_listing_and_diagnostics_have_total_bounds(self):
        for index in range(skills.SKILL_LIST_MAX_LIMIT):
            name = f"{index:02d}-" + ("n" * (skills.SKILL_NAME_MAX_CHARS - 3))
            skills.SKILL_REGISTRY[name] = {
                "name": name,
                "description": "d" * skills.SKILL_DESCRIPTION_MAX_CHARS,
                "content": "body",
                "source": "test",
            }

        listing = skills.list_skills(limit=skills.SKILL_LIST_MAX_LIMIT)
        self.assertLess(len(listing), 12_000)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for index in range(6):
                directory = root / f"duplicate-{index}"
                directory.mkdir()
                (directory / "SKILL.md").write_text(
                    "---\nname: same\n---\nbody\n",
                    encoding="utf-8",
                )
            with patch.object(skills, "DIAGNOSTIC_MAX_ENTRIES", 3):
                diagnostics = skills._scan_skills(root)

        self.assertEqual(len(diagnostics), 3)
        self.assertEqual(diagnostics[-1], "Additional skill diagnostics were omitted")


if __name__ == "__main__":
    unittest.main()
