import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from thejokebot.commands import (
    collect_dashboard_metrics as bluesky_collect_dashboard_metrics,
)
from thejokebot import runtime as runtime
from thejokebot import config as runtime_config
from thejokebot.commands import create_report_prs as bluesky_create_report_prs
from thejokebot import denylist as joke_denylist
from thejokebot import providers as joke_providers
from thejokebot.commands import manage_starter_pack as bluesky_manage_starter_pack
from thejokebot.commands import process_reports as bluesky_process_reports
from thejokebot import state as bot_state
from thejokebot.commands import unfollow as bluesky_unfollow
from thejokebot import paths


class RepositoryPathTests(unittest.TestCase):
    def test_dashboard_collection_uses_bounded_schedule_triggers(self):
        repository_root = Path(__file__).resolve().parents[1]
        dashboard_workflow = (
            repository_root / ".github" / "workflows" / "bluesky_dashboard.yml"
        ).read_text(encoding="utf-8")

        self.assertIn('    - cron: "30 0,6,12,18 * * *"', dashboard_workflow)
        self.assertNotIn("  workflow_run:\n", dashboard_workflow)

    def test_workflow_state_writers_use_shared_persistence_with_declared_domains(self):
        repository_root = Path(__file__).resolve().parents[1]
        workflow_dir = repository_root / ".github" / "workflows"
        declared_domains = {
            "bluesky_post_joke.yml": "state/posting_state.json",
            "bluesky_follows_and_likes.yml": (
                "state/posting_state.json state/social_state.json"
            ),
            "bluesky_follow_fellows.yml": "state/social_state.json",
            "bluesky_unfollow.yml": "state/social_state.json",
            "bluesky_process_reports.yml": "state/moderation_state.json",
            "bluesky_dashboard.yml": "dashboard/data",
            "bluesky_manage_starter_pack.yml": ("resources/jokebot_starter_pack.json"),
        }

        workflows = {
            name: (workflow_dir / name).read_text(encoding="utf-8")
            for name in declared_domains
        }

        for name, declared_domain in declared_domains.items():
            with self.subTest(workflow=name):
                workflow = workflows[name]
                self.assertRegex(
                    workflow,
                    r"python (?:scripts/persist_workflow_state.py|-m scripts.persist_workflow_state --finish)",
                )
                self.assertIn(declared_domain, workflow)

        posting = workflows["bluesky_post_joke.yml"]
        self.assertIn("id: post_joke", posting)
        self.assertIn("steps.post_joke.outcome == 'success'", posting)
        self.assertIn("steps.post_joke.outcome == 'failure'", posting)
        self.assertIn('payload = json.loads(Path("state/posting_state.json")', posting)

        shared_queue = (
            "concurrency:\n"
            "  group: joke_and_social_state_writer\n"
            "  queue: max\n"
            "  cancel-in-progress: false"
        )
        for name in (
            "bluesky_post_joke.yml",
            "bluesky_follows_and_likes.yml",
            "bluesky_unfollow.yml",
            "bluesky_review_reposts.yml",
            "bluesky_check_transport.yml",
            "bluesky_process_reports.yml",
            "bluesky_acknowledge_starter_packs.yml",
        ):
            with self.subTest(concurrency_workflow=name):
                workflow = (workflow_dir / name).read_text(encoding="utf-8")
                self.assertIn(shared_queue, workflow)

        discovery = workflows["bluesky_follow_fellows.yml"]
        before_discovery, discovery_job = discovery.split(
            "\n  bluesky_follow_fellows:\n"
        )
        self.assertNotIn("concurrency:", before_discovery)
        self.assertIn(
            "\n".join(f"    {line}" for line in shared_queue.splitlines()),
            discovery_job,
        )

    def test_first_party_code_does_not_import_deleted_root_modules(self):
        repository_root = Path(__file__).resolve().parents[1]
        deleted_modules = {
            "bluesky_blocks",
            "bluesky_collect_dashboard_metrics",
            "bluesky_common",
            "bluesky_config",
            "bluesky_create_report_prs",
            "bluesky_denylist",
            "bluesky_follow_fellows",
            "bluesky_follower_utils",
            "bluesky_follows_and_likes",
            "bluesky_joke_providers",
            "bluesky_manage_starter_pack",
            "bluesky_post_joke",
            "bluesky_process_reports",
            "bluesky_state",
            "bluesky_unfollow",
            "bluesky_validate_runtime_config",
            "bluesky_validate_unfollow_ignore",
            "bluesky_verify_latest_joke_post",
        }
        python_files = list(repository_root.glob("*.py"))
        for directory in ("src", "scripts", "tests"):
            python_files.extend((repository_root / directory).rglob("*.py"))

        stale_imports = []
        for python_file in python_files:
            tree = ast.parse(python_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported_modules = {
                        alias.name.split(".", 1)[0] for alias in node.names
                    }
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported_modules = {node.module.split(".", 1)[0]}
                else:
                    continue
                for module in deleted_modules & imported_modules:
                    stale_imports.append(
                        f"{python_file.relative_to(repository_root)}:{node.lineno}: {module}"
                    )

        self.assertEqual(stale_imports, [])

    def test_no_first_party_bluesky_modules_remain_at_repository_root(self):
        repository_root = Path(__file__).resolve().parents[1]

        self.assertEqual(list(repository_root.glob("bluesky_*.py")), [])

    def test_defaults_resolve_to_repository_owned_paths(self):
        repository_root = Path(__file__).resolve().parents[1]

        self.assertEqual(paths.PROJECT_ROOT, repository_root)
        self.assertEqual(paths.ENV_FILE, repository_root / ".env")
        self.assertEqual(paths.RESOURCES_DIR, repository_root / "resources")
        self.assertEqual(paths.STATE_DIR, repository_root / "state")
        self.assertEqual(paths.LOCKS_DIR, repository_root / ".locks")
        self.assertEqual(paths.DASHBOARD_DIR, repository_root / "dashboard")
        self.assertEqual(paths.AGENT_TMP_DIR, repository_root / ".agent-tmp")
        self.assertEqual(
            runtime.DEFAULT_SESSION_FILE_PATH,
            str(repository_root / ".agent-tmp" / "bluesky_session.txt"),
        )
        self.assertEqual(
            runtime_config._CONFIG_PATH,
            repository_root / "resources" / "jokebot_runtime_config.json",
        )
        self.assertEqual(bot_state.STATE_DIR, repository_root / "state")
        self.assertEqual(
            joke_denylist.DENYLIST_FILE,
            repository_root / "resources" / "jokebot_denylist.json",
        )
        self.assertEqual(
            joke_providers._JOKEBOOK_PATH,
            repository_root / "resources" / "jokebot_jokebook.json",
        )
        self.assertEqual(
            bluesky_manage_starter_pack._CONFIG_PATH,
            repository_root / "resources" / "jokebot_starter_pack.json",
        )
        self.assertEqual(
            bluesky_unfollow._STARTER_PACK_CONFIG_PATH,
            repository_root / "resources" / "jokebot_starter_pack.json",
        )
        self.assertEqual(
            bluesky_collect_dashboard_metrics.METRICS_FILE,
            repository_root / "dashboard" / "data" / "metrics.json",
        )
        self.assertEqual(
            bluesky_create_report_prs.DEFAULT_PROPOSALS_PATH,
            repository_root / ".agent-tmp" / "report_proposals.json",
        )
        self.assertEqual(
            bluesky_process_reports.DEFAULT_OUTPUT_PATH,
            repository_root / ".agent-tmp" / "report_proposals.json",
        )

    def test_package_root_is_independent_of_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from thejokebot.paths import PROJECT_ROOT; print(PROJECT_ROOT)",
                ],
                cwd=temporary_directory,
                check=True,
                capture_output=True,
                text=True,
            )

        self.assertEqual(
            result.stdout.strip(), str(Path(__file__).resolve().parents[1])
        )


if __name__ == "__main__":
    unittest.main()
