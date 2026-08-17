import tempfile
import unittest
from pathlib import Path

import config
import skills


class SkillDiscoveryTests(unittest.TestCase):
    def setUp(self):
        """保存全局提示状态，并隔离技能注册表。"""
        self.original_system = config.SYSTEM
        skills.SKILL_REGISTRY.clear()

    def tearDown(self):
        """在每个测试用例结束后恢复全局提示状态。"""
        config.SYSTEM = self.original_system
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
            original_skills_dir = skills.SKILLS_DIR
            skills.SKILLS_DIR = Path(temp_dir)
            try:
                skills.setup_skills()
            finally:
                skills.SKILLS_DIR = original_skills_dir

        self.assertIn("Skills available:\n- (none discovered)", config.SYSTEM)
        self.assertIn("Use load_skill", config.SYSTEM)
        self.assertIn("memory_search", config.SYSTEM)
        self.assertIn("memory_propose", config.SYSTEM)
        self.assertIn("never claim that you approved", config.SYSTEM)
        self.assertEqual(
            skills.load_skill("missing"),
            "Error: unknown skill 'missing'. Available skills: none",
        )


if __name__ == "__main__":
    unittest.main()
