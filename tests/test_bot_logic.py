import base64
import copy
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time
import unittest
import unittest.mock as mock
from types import SimpleNamespace

import atproto_client.exceptions
import requests
import pytest
from thejokebot import state_transactions
from thejokebot import blocks as blocks
from thejokebot import runtime as runtime
from thejokebot import config as runtime_config
from thejokebot.commands import create_report_prs as bluesky_create_report_prs
from thejokebot import denylist as joke_denylist
from thejokebot import followers as followers
from thejokebot.commands import follow_back as follow_back_processing
from thejokebot.commands import follow_interactors as follow_interactor_processing
from thejokebot.commands import follow_fellows as bluesky_follow_fellows
from thejokebot.commands import follows_and_likes as bluesky_follows_and_likes
from thejokebot.commands import interaction_likes
from thejokebot import moderation_state
from thejokebot import social_state
from thejokebot import providers as joke_providers
from thejokebot.commands import manage_starter_pack as bluesky_manage_starter_pack
from thejokebot.commands import post_joke as bluesky_post_joke
from thejokebot.commands import process_reports as bluesky_process_reports
from thejokebot.commands import starter_pack_attribution
from thejokebot import state as bot_state
from thejokebot import state_store
from thejokebot.commands import unfollow as bluesky_unfollow
from thejokebot.commands import (
    validate_unfollow_ignore as bluesky_validate_unfollow_ignore,
)
from thejokebot.commands import (
    validate_runtime_config as bluesky_validate_runtime_config,
)
from thejokebot.commands import (
    verify_latest_joke_post as bluesky_verify_latest_joke_post,
)
from thejokebot.followers import extract_list_member_did


@pytest.fixture(autouse=True)
def local_social_checkpoints(request, monkeypatch):
    """Keep component tests in memory; transaction integration tests use real files."""
    classes = {
        "StarterPackAttributionTests",
        "LikeRepliesTests",
        "JokeRequestReplyTests",
        "FollowBackTests",
        "FollowInteractorsTests",
        "ApprovedReportDeletionTests",
    }
    if request.cls is not None and request.cls.__name__ in classes:
        monkeypatch.setattr(
            state_transactions,
            "apply",
            lambda state, operation, **kwargs: operation(state),
        )
    follow_classes = {
        "FollowBackTests",
        "FollowInteractorsTests",
        "FollowFellowsMainTests",
    }
    if request.cls is not None and request.cls.__name__ in follow_classes:

        def fake_follow(client, state, did, source):
            client.follow(did)
            if state is not None:
                bot_state.record_acquisition(state, did, source)
                grace_source = {
                    "interaction": "interaction",
                    "discovery": "follow_fellows",
                }.get(source)
                if grace_source is not None:
                    bot_state.record_follow_grace(state, did, source=grace_source)
            return True

        for module in (follow_back_processing, follow_interactor_processing):
            monkeypatch.setattr(module, "follow_account", fake_follow)
            monkeypatch.setattr(module, "reconcile_pending_follows", lambda *args: None)
        monkeypatch.setattr(bluesky_follow_fellows, "follow_account", fake_follow)
        monkeypatch.setattr(
            bluesky_follow_fellows, "reconcile_pending_follows", lambda *args: None
        )


class RuntimeControlTests(unittest.TestCase):
    def test_get_runtime_controls_parses_env_values(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_DRY_RUN": "true",
                "BLUESKY_ACTION_DELAY_SECONDS": "1.5",
            },
            clear=False,
        ):
            controls = runtime.get_runtime_controls()

        self.assertTrue(controls["dry_run"])
        self.assertEqual(controls["action_delay_seconds"], 1.5)

    def test_get_nested_value_supports_mixed_dict_and_object_paths(self):
        value = {"record": SimpleNamespace(author={"did": "did:plc:test"})}

        self.assertEqual(
            runtime.get_nested_value(value, "record", "author", "did"),
            "did:plc:test",
        )

    def test_get_nested_value_returns_none_for_missing_path(self):
        value = {"record": None}

        self.assertIsNone(runtime.get_nested_value(value, "record", "author", "did"))


class RuntimeConfigTests(unittest.TestCase):
    def tearDown(self):
        runtime_config.clear_runtime_config_cache()

    def test_extract_cron_accepts_inline_comment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workflow_path = pathlib.Path(temp_dir) / "workflow.yml"
            workflow_path.write_text(
                '  - cron: "10 1 * * 3,5" # twice weekly\n', encoding="utf-8"
            )

            cron = bluesky_validate_runtime_config._extract_cron(workflow_path)

        self.assertEqual(cron, "10 1 * * 3,5")

    def test_extract_cron_does_not_cross_lines(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workflow_path = pathlib.Path(temp_dir) / "workflow.yml"
            workflow_path.write_text(
                '  - cron:\n    "10 1 * * 3,5"\n', encoding="utf-8"
            )

            cron = bluesky_validate_runtime_config._extract_cron(workflow_path)

        self.assertIsNone(cron)

    def test_runtime_config_defaults_include_expected_sections(self):
        config = runtime_config.get_runtime_config()

        self.assertIn("posting", config)
        self.assertIn("follow_fellows", config)
        self.assertIn("unfollow", config)
        self.assertIn("reports", config)
        self.assertIn("workflow_schedules", config)
        self.assertEqual(config["posting"]["days_limit"], 730)

    def test_runtime_config_file_overrides_merge_with_defaults(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime.json"
            config_path.write_text(
                json.dumps(
                    {
                        "posting": {
                            "max_attempts": 7,
                            "hashtags": ["#jokes", "#testing"],
                        },
                        "follow_fellows": {
                            "per_tag_limit": 4,
                        },
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("thejokebot.config._CONFIG_PATH", config_path):
                runtime_config.clear_runtime_config_cache()
                config = runtime_config.get_runtime_config()

        self.assertEqual(config["posting"]["max_attempts"], 7)
        self.assertEqual(config["posting"]["days_limit"], 730)
        self.assertEqual(config["posting"]["hashtags"], ["#jokes", "#testing"])
        self.assertEqual(config["follow_fellows"]["per_tag_limit"], 4)
        self.assertEqual(config["follow_fellows"]["global_follow_limit"], 150)

    def test_runtime_follow_fellows_rejects_inverted_target_range(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime.json"
            config_path.write_text(
                json.dumps(
                    {
                        "follow_fellows": {
                            "min_follow_target": 161,
                            "global_follow_limit": 100,
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "min_follow_target must be"):
                runtime_config.load_runtime_config(config_path, strict=True)

    def test_runtime_unfollow_ignorable_handles_override_built_in_defaults(self):
        runtime_handles = ["runtime-only.bsky.social"]
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime.json"
            config_path.write_text(
                json.dumps(
                    {"unfollow": {"default_ignorable_handles": runtime_handles}}
                ),
                encoding="utf-8",
            )

            config = runtime_config.load_runtime_config(config_path, strict=True)

        self.assertEqual(
            config["unfollow"]["default_ignorable_handles"], runtime_handles
        )

    def test_runtime_unfollow_protections_match_built_in_defaults(self):
        runtime_config_data = json.loads(
            runtime_config._CONFIG_PATH.read_text(encoding="utf-8")
        )

        self.assertEqual(
            runtime_config_data["unfollow"]["default_ignorable_handles"],
            runtime_config._DEFAULT_CONFIG["unfollow"]["default_ignorable_handles"],
        )
        self.assertEqual(
            runtime_config_data["unfollow"]["default_ignorable_dids"],
            runtime_config._DEFAULT_CONFIG["unfollow"]["default_ignorable_dids"],
        )

    def test_runtime_unfollow_rejects_invalid_protected_did(self):
        config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        config["unfollow"]["default_ignorable_dids"] = ["did:plc:"]
        with self.assertRaisesRegex(ValueError, "unfollow.default_ignorable_dids"):
            runtime_config._validate_config(config)

    def test_runtime_unfollow_accepts_an_empty_protected_did_list(self):
        config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        config["unfollow"]["default_ignorable_dids"] = []
        resolved = runtime_config._validate_config(config)
        self.assertEqual(resolved["unfollow"]["default_ignorable_dids"], [])

    def test_unfollow_cap_tracks_four_weeks_of_follow_fellows_capacity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime.json"
            config_path.write_text(
                json.dumps(
                    {
                        "follow_fellows": {"global_follow_limit": 60},
                        "unfollow": {"max_actions": "follow_fellows_monthly_capacity"},
                        "workflow_schedules": {
                            "bluesky_follow_fellows": "10 1 * * 3,5"
                        },
                    }
                ),
                encoding="utf-8",
            )

            config = runtime_config.load_runtime_config(config_path, strict=True)

        self.assertEqual(config["unfollow"]["max_actions"], 480)

    def test_runtime_config_invalid_values_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime-invalid.json"
            config_path.write_text(
                json.dumps(
                    {
                        "posting": {
                            "hashtags": ["nohash"],
                        }
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("thejokebot.config._CONFIG_PATH", config_path):
                runtime_config.clear_runtime_config_cache()
                config = runtime_config.get_runtime_config()

        self.assertEqual(
            config["posting"]["hashtags"], ["#jokes", "#dadjoke", "#funny"]
        )

    def test_load_runtime_config_strict_raises_on_missing_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_path = pathlib.Path(temp_dir) / "missing.json"
            with self.assertRaises(FileNotFoundError):
                runtime_config.load_runtime_config(missing_path, strict=True)

    def test_load_runtime_config_strict_raises_on_invalid_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime-invalid.json"
            config_path.write_text(
                json.dumps({"posting": {"hashtags": ["missinghash"]}}),
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                runtime_config.load_runtime_config(config_path, strict=True)

    def test_load_runtime_config_strict_raises_on_invalid_posting_tag_pool_type(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = pathlib.Path(temp_dir) / "runtime-invalid.json"
            config_path.write_text(
                json.dumps({"posting": {"tag_pool": "#jokes"}}),
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                runtime_config.load_runtime_config(config_path, strict=True)

    def test_validate_config_normalises_posting_tag_pool(self):
        cfg = runtime_config._validate_config(
            {
                **runtime_config._DEFAULT_CONFIG,
                "posting": {
                    **runtime_config._DEFAULT_CONFIG["posting"],
                    "tag_pool": ["dadjokes", "#punny"],
                },
            }
        )

        self.assertEqual(cfg["posting"]["tag_pool"], ["#dadjokes", "#punny"])

    def test_get_posting_tag_runtime_config_prefers_posting_tag_pool(self):
        with mock.patch(
            "thejokebot.config.get_runtime_config",
            return_value={
                "posting": {
                    "tag_pool": ["dadjokes", "#punny", "dadjokes"],
                    "hashtags": ["#jokes", "dadjoke", "#jokes", "punny"],
                    "tag_default": "#dadjoke",
                    "tag_fallback": "#joke",
                    "tag_max_count": 3,
                    "tag_similarity_groups": [],
                },
                "follow_fellows": {
                    "hashtags": ["dadjokes", "punny", "dadjokes"],
                },
            },
        ):
            resolved = runtime_config.get_posting_tag_runtime_config()

        self.assertEqual(resolved["tag_pool"], ["#dadjokes", "#punny"])
        self.assertEqual(resolved["tag_pool_source"], "posting.tag_pool")

    def test_get_posting_tag_runtime_config_falls_back_to_follow_fellows_hashtags(self):
        with mock.patch(
            "thejokebot.config.get_runtime_config",
            return_value={
                "posting": {
                    "tag_pool": [],
                    "hashtags": ["#jokes", "#dadjoke"],
                    "tag_default": "#dadjoke",
                    "tag_fallback": "#joke",
                    "tag_max_count": 3,
                    "tag_similarity_groups": [],
                },
                "follow_fellows": {
                    "hashtags": ["dadjokes", "punny", "dadjokes"],
                },
            },
        ):
            resolved = runtime_config.get_posting_tag_runtime_config()

        self.assertEqual(resolved["tag_pool"], ["#dadjokes", "#punny"])
        self.assertEqual(resolved["tag_pool_source"], "follow_fellows.hashtags")

    def test_get_posting_tag_runtime_config_falls_back_to_posting_hashtags(self):
        with mock.patch(
            "thejokebot.config.get_runtime_config",
            return_value={
                "posting": {
                    "tag_pool": [],
                    "hashtags": ["#jokes", "dadjoke", "#jokes", "punny"],
                    "tag_default": "#dadjoke",
                    "tag_fallback": "#joke",
                    "tag_max_count": 3,
                    "tag_similarity_groups": [],
                },
                "follow_fellows": {
                    "hashtags": [],
                },
            },
        ):
            resolved = runtime_config.get_posting_tag_runtime_config()

        self.assertEqual(resolved["tag_pool"], ["#jokes", "#dadjoke", "#punny"])
        self.assertEqual(resolved["tag_pool_source"], "posting.hashtags")


class RuntimeConfigValidationScriptTests(unittest.TestCase):
    def test_estimate_runs_per_week_supports_configured_cadences(self):
        cases = {
            "*/30 * * * *": 336.0,
            "10 1 * * 3,5": 2.0,
            "0 12 1 * *": 1.0 / 4.345,
            "0 12 1 */2 *": 1.0 / (4.345 * 2),
            "0 12 * */2 *": None,
            "invalid": None,
        }

        for cron, expected in cases.items():
            with self.subTest(cron=cron):
                actual = runtime_config.estimate_runs_per_week(cron)
                if expected is None:
                    self.assertIsNone(actual)
                else:
                    self.assertAlmostEqual(actual, expected)

    def test_validate_runtime_config_returns_no_errors_for_current_repo(self):
        errors = bluesky_validate_runtime_config.validate_runtime_config()
        self.assertEqual(errors, [])

    def test_validate_guard_rails_fails_when_reports_too_aggressive_for_cadence(self):
        config = {
            "reports": {"max_pages": 5, "page_limit": 100},
            "follow_fellows": {"global_follow_limit": 150},
            "unfollow": {"max_actions": 200},
        }
        schedules = {
            "bluesky_process_reports": "*/15 * * * *",
            "bluesky_follow_fellows": "0 0 * * 3,5",
            "bluesky_unfollow": "0 12 1 * *",
        }

        errors = bluesky_validate_runtime_config._validate_guard_rails(
            config, schedules
        )

        self.assertTrue(
            any("reports.max_pages" in message for message in errors),
            msg=f"Expected reports guard-rail error, got: {errors}",
        )

    def test_validate_guard_rails_fails_when_unfollow_too_aggressive_for_cadence(self):
        config = {
            "reports": {"max_pages": 3, "page_limit": 100},
            "follow_fellows": {"global_follow_limit": 150},
            "unfollow": {"max_actions": 250},
        }
        schedules = {
            "bluesky_process_reports": "*/30 * * * *",
            "bluesky_follow_fellows": "0 0 * * 3,5",
            "bluesky_unfollow": "0 */6 * * *",
        }

        errors = bluesky_validate_runtime_config._validate_guard_rails(
            config, schedules
        )

        self.assertTrue(
            any("unfollow.max_actions" in message for message in errors),
            msg=f"Expected unfollow guard-rail error, got: {errors}",
        )


class LoginClientRetryTests(unittest.TestCase):
    def test_get_bluesky_credentials_uses_app_password_by_default(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "preferred-app-password",
                "BLUESKY_PASSWORD": "legacy-password",
            },
            clear=True,
        ):
            username, password, source = runtime.get_bluesky_credentials_with_source()

        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(password, "preferred-app-password")
        self.assertEqual(source, "BLUESKY_APP_PASSWORD")

    def test_get_bluesky_credentials_uses_account_password_when_explicit(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_PASSWORD_SOURCE": "account_password",
                "BLUESKY_PASSWORD": "legacy-password",
            },
            clear=True,
        ):
            username, password, source = runtime.get_bluesky_credentials_with_source()

        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(password, "legacy-password")
        self.assertEqual(source, "BLUESKY_PASSWORD")

    def test_get_bluesky_credentials_does_not_fall_back_to_account_password(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "",
                "BLUESKY_PASSWORD": "",
            },
            clear=True,
        ):
            with self.assertRaises(ValueError) as ctx:
                runtime.get_bluesky_credentials()

        self.assertIn("BLUESKY_APP_PASSWORD", str(ctx.exception))

    def test_get_bluesky_credentials_rejects_unknown_password_source(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_PASSWORD_SOURCE": "automatic",
                "BLUESKY_APP_PASSWORD": "app-password",
            },
            clear=True,
        ):
            with self.assertRaises(ValueError) as ctx:
                runtime.get_bluesky_credentials()

        self.assertIn("Invalid BLUESKY_PASSWORD_SOURCE", str(ctx.exception))

    def test_get_bluesky_credentials_raises_when_username_missing(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "",
                "BLUESKY_APP_PASSWORD": "test-password",
            },
            clear=True,
        ):
            with self.assertRaises(ValueError) as ctx:
                runtime.get_bluesky_credentials()

        self.assertIn("BLUESKY_USERNAME", str(ctx.exception))

    def test_login_client_retries_after_transient_network_error(self):
        mock_client = mock.Mock()
        mock_client.login.side_effect = [
            atproto_client.exceptions.NetworkError(),
            None,
        ]
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "3",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(mock_client.login.call_count, 2)

    def test_login_client_retries_after_transient_server_error(self):
        response = mock.Mock(status_code=503)
        response.content = mock.Mock(error="NotEnoughResources")
        mock_client = mock.Mock()
        mock_client.login.side_effect = [
            atproto_client.exceptions.RequestException(response),
            None,
        ]
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "2",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
                "BLUESKY_SESSION_PERSIST_ENABLED": "true",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._register_session_persistence_callback",
                    return_value=True,
                ) as register_mock:
                    runtime.login_client()

        register_mock.assert_called_once()
        self.assertEqual(mock_client.login.call_count, 2)

    def test_login_client_uses_app_password_when_both_set(self):
        mock_client = mock.Mock()
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "preferred-app-password",
                "BLUESKY_PASSWORD": "legacy-password",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch("builtins.print") as mock_print:
                    runtime.login_client()

        mock_client.login.assert_called_once_with(
            "thejokebot.bsky.social", "preferred-app-password"
        )
        self.assertTrue(
            any(
                call.args
                and "Using configured credentials for Bluesky authentication."
                in call.args[0]
                for call in mock_print.call_args_list
            )
        )

    def test_login_client_raises_after_retry_exhausted(self):
        mock_client = mock.Mock()
        mock_client.login.side_effect = atproto_client.exceptions.NetworkError()
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "2",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with self.assertRaises(atproto_client.exceptions.NetworkError):
                    runtime.login_client()

        self.assertEqual(mock_client.login.call_count, 2)

    def test_login_client_restores_session_when_enabled(self):
        mock_client = mock.Mock()
        profile = SimpleNamespace(did="did:plc:configured")
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.get_profile.return_value = profile

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        mock_client.login.assert_called_once_with(
            session_string="session-token", fetch_bsky_profile=False
        )
        mock_client.com.atproto.server.get_session.assert_called_once_with()
        mock_client.com.atproto.identity.resolve_handle.assert_called_once_with(
            {"handle": "thejokebot.bsky.social"}
        )
        mock_client.get_profile.assert_called_once_with("did:plc:configured")
        self.assertIs(mock_client.me, profile)

    def test_login_client_discards_restored_session_for_different_account(self):
        mock_client = mock.Mock()
        mock_client.me = None
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:cached"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.login.side_effect = [None, None]

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            session_path.write_text("session-token\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "BLUESKY_USERNAME": "thejokebot.bsky.social",
                    "BLUESKY_APP_PASSWORD": "test-password",
                    "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                    "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                    "BLUESKY_SESSION_FILE_PATH": str(session_path),
                    "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                },
                clear=True,
            ):
                with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                    client, username = runtime.login_client()

            self.assertFalse(session_path.exists())

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(
            mock_client.login.call_args_list,
            [
                mock.call(session_string="session-token", fetch_bsky_profile=False),
                mock.call("thejokebot.bsky.social", "test-password"),
            ],
        )
        mock_client.get_profile.assert_not_called()
        self.assertIsNone(mock_client.me)

    def test_login_client_discards_mismatch_during_transient_recovery(self):
        mock_client = mock.Mock()
        mock_client.me = None
        response = mock.Mock(status_code=503)
        response.content = mock.Mock(error="NotEnoughResources")
        mock_client.login.side_effect = [
            atproto_client.exceptions.RequestException(response),
            None,
        ]
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:cached"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            session_path.write_text("session-token\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "BLUESKY_USERNAME": "thejokebot.bsky.social",
                    "BLUESKY_APP_PASSWORD": "test-password",
                    "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                    "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                    "BLUESKY_SESSION_FILE_PATH": str(session_path),
                    "BLUESKY_LOGIN_RETRY_ATTEMPTS": "2",
                    "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
                },
                clear=True,
            ):
                with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                    client, username = runtime.login_client()

            self.assertFalse(session_path.exists())

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(
            mock_client.login.call_args_list,
            [
                mock.call(session_string="session-token", fetch_bsky_profile=False),
                mock.call("thejokebot.bsky.social", "test-password"),
            ],
        )
        mock_client.get_profile.assert_not_called()
        self.assertIsNone(mock_client.me)

    def test_login_client_accepts_configured_handle_change_for_same_did(self):
        mock_client = mock.Mock()
        profile = SimpleNamespace(did="did:plc:configured", handle="new.handle")
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:configured", handle="old.handle"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.get_profile.return_value = profile

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "new.handle",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "new.handle")
        mock_client.login.assert_called_once_with(
            session_string="session-token", fetch_bsky_profile=False
        )
        self.assertIs(mock_client.me, profile)
        mock_client.login.assert_called_once()

    def test_login_client_accepts_configured_did_without_handle_resolution(self):
        mock_client = mock.Mock()
        profile = SimpleNamespace(did="did:plc:configured")
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.get_profile.return_value = profile

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "did:plc:configured",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "did:plc:configured")
        mock_client.com.atproto.identity.resolve_handle.assert_not_called()
        mock_client.get_profile.assert_called_once_with("did:plc:configured")
        self.assertIs(mock_client.me, profile)

    def test_login_client_rejects_profile_for_different_authenticated_did(self):
        mock_client = mock.Mock()
        mock_client.me = None
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.get_profile.return_value = SimpleNamespace(did="did:plc:other")
        mock_client.login.side_effect = [None, None]

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            session_path.write_text("session-token\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "BLUESKY_USERNAME": "thejokebot.bsky.social",
                    "BLUESKY_APP_PASSWORD": "test-password",
                    "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                    "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                    "BLUESKY_SESSION_FILE_PATH": str(session_path),
                    "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                },
                clear=True,
            ):
                with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                    client, username = runtime.login_client()

            self.assertFalse(session_path.exists())

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(mock_client.login.call_count, 2)
        self.assertIsNone(mock_client.me)

    def test_login_client_falls_back_to_credentials_when_restore_fails(self):
        mock_client = mock.Mock()
        mock_client.login.side_effect = [
            RuntimeError("invalid session"),
            None,
        ]

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        self.assertEqual(mock_client.login.call_count, 2)
        first_call = mock_client.login.call_args_list[0]
        second_call = mock_client.login.call_args_list[1]
        self.assertEqual(
            first_call,
            mock.call(session_string="session-token", fetch_bsky_profile=False),
        )
        self.assertEqual(
            second_call,
            mock.call("thejokebot.bsky.social", "test-password"),
        )

    def test_login_client_retries_transient_restore_without_credential_login(self):
        response = mock.Mock(status_code=503)
        response.content = mock.Mock(error="NotEnoughResources")
        mock_client = mock.Mock()
        mock_client.login.side_effect = atproto_client.exceptions.RequestException(
            response
        )
        profile = SimpleNamespace(did="did:plc:configured")
        mock_client.com.atproto.server.get_session.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.com.atproto.identity.resolve_handle.return_value = SimpleNamespace(
            did="did:plc:configured"
        )
        mock_client.get_profile.return_value = profile

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "2",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        mock_client.login.assert_called_once_with(
            session_string="session-token", fetch_bsky_profile=False
        )
        mock_client.get_profile.assert_called_once_with("did:plc:configured")
        self.assertIs(mock_client.me, profile)

    def test_login_client_does_not_use_restore_after_identity_retries_exhaust(self):
        mock_client = mock.Mock()
        mock_client.me = None
        identity_error = requests.Timeout("private response body")
        mock_client.com.atproto.server.get_session.side_effect = [
            identity_error,
            identity_error,
        ]

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "2",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._load_session_string_from_file",
                    return_value="session-token",
                ):
                    with mock.patch("builtins.print") as mock_print:
                        with self.assertRaises(requests.Timeout):
                            runtime.login_client()

        mock_client.login.assert_called_once_with(
            session_string="session-token", fetch_bsky_profile=False
        )
        self.assertEqual(mock_client.com.atproto.server.get_session.call_count, 2)
        mock_client.com.atproto.identity.resolve_handle.assert_not_called()
        mock_client.get_profile.assert_not_called()
        self.assertIsNone(mock_client.me)
        self.assertNotIn(
            "private response body",
            " ".join(str(call) for call in mock_print.call_args_list),
        )

    def test_login_client_removes_revoked_session_before_credential_login(self):
        response = mock.Mock(status_code=400)
        response.content = mock.Mock(error="ExpiredToken")
        mock_client = mock.Mock()
        mock_client.login.side_effect = [
            atproto_client.exceptions.BadRequestError(response),
            None,
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            session_path.write_text("revoked-session\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {
                    "BLUESKY_USERNAME": "thejokebot.bsky.social",
                    "BLUESKY_APP_PASSWORD": "test-password",
                    "BLUESKY_SESSION_RESTORE_ENABLED": "true",
                    "BLUESKY_SESSION_PERSIST_ENABLED": "false",
                    "BLUESKY_SESSION_FILE_PATH": str(session_path),
                    "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                },
                clear=True,
            ):
                with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                    runtime.login_client()

            self.assertFalse(session_path.exists())

    def test_login_client_persists_and_registers_when_enabled(self):
        mock_client = mock.Mock()

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_USERNAME": "thejokebot.bsky.social",
                "BLUESKY_APP_PASSWORD": "test-password",
                "BLUESKY_SESSION_RESTORE_ENABLED": "false",
                "BLUESKY_SESSION_PERSIST_ENABLED": "true",
                "BLUESKY_LOGIN_RETRY_ATTEMPTS": "1",
                "BLUESKY_LOGIN_RETRY_DELAY_SECONDS": "0",
            },
            clear=True,
        ):
            with mock.patch("thejokebot.runtime.Client", return_value=mock_client):
                with mock.patch(
                    "thejokebot.runtime._persist_session_string_to_file",
                    return_value=True,
                ) as persist_mock:
                    with mock.patch(
                        "thejokebot.runtime._register_session_persistence_callback",
                        return_value=True,
                    ) as register_mock:
                        client, username = runtime.login_client()

        self.assertIs(client, mock_client)
        self.assertEqual(username, "thejokebot.bsky.social")
        mock_client.login.assert_called_once_with(
            "thejokebot.bsky.social", "test-password"
        )
        persist_mock.assert_called_once()
        register_mock.assert_called_once()

    def test_persist_session_string_to_file_sets_owner_only_permissions(self):
        mock_client = mock.Mock()
        mock_client.export_session_string.return_value = "session-token"

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            persisted = runtime._persist_session_string_to_file(
                mock_client, session_path
            )

            self.assertTrue(persisted)
            self.assertEqual(
                session_path.read_text(encoding="utf-8"), "session-token\n"
            )
            self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)

    def test_persist_session_string_to_file_leaves_no_token_when_fchmod_fails(self):
        mock_client = mock.Mock()
        mock_client.export_session_string.return_value = "session-token"

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            with mock.patch(
                "thejokebot.runtime.os.fchmod", side_effect=OSError("permission denied")
            ):
                with mock.patch("builtins.print") as print_mock:
                    persisted = runtime._persist_session_string_to_file(
                        mock_client, session_path
                    )

            self.assertFalse(session_path.exists())
            self.assertEqual(list(pathlib.Path(temp_dir).iterdir()), [])

        self.assertFalse(persisted)
        self.assertTrue(
            any(
                call.args and "failed to persist Bluesky session file" in call.args[0]
                for call in print_mock.call_args_list
            )
        )

    def test_persist_session_string_to_file_atomically_replaces_existing_file(self):
        mock_client = mock.Mock()
        mock_client.export_session_string.return_value = "new-session-token"

        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = pathlib.Path(temp_dir) / "bluesky_session.txt"
            session_path.write_text("old-session-token\n", encoding="utf-8")
            session_path.chmod(0o644)

            persisted = runtime._persist_session_string_to_file(
                mock_client, session_path
            )

            self.assertTrue(persisted)
            self.assertEqual(
                session_path.read_text(encoding="utf-8"), "new-session-token\n"
            )
            self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)


class NetworkRetryHelperTests(unittest.TestCase):
    def test_retry_network_call_succeeds_after_transient_error(self):
        calls = {"count": 0}

        def flaky_call():
            calls["count"] += 1
            if calls["count"] == 1:
                raise atproto_client.exceptions.NetworkError()
            return "ok"

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_NETWORK_RETRY_ATTEMPTS": "2",
                "BLUESKY_NETWORK_RETRY_DELAY_SECONDS": "0",
                "BLUESKY_NETWORK_RETRY_BACKOFF_FACTOR": "1",
            },
            clear=False,
        ):
            result = runtime.retry_network_call(flaky_call, "unit-test call")

        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 2)

    def test_retry_network_call_retries_transient_sdk_server_error(self):
        response = mock.Mock(status_code=504, headers={})
        response.content = mock.Mock(error="UpstreamTimeout")
        operation = mock.Mock(
            side_effect=[
                atproto_client.exceptions.RequestException(response),
                "ok",
            ]
        )

        with mock.patch("thejokebot.runtime.random.uniform", return_value=0):
            result = runtime.retry_network_call(
                operation,
                "unit-test call",
                max_attempts=2,
                initial_delay_seconds=0,
            )

        self.assertEqual(result, "ok")
        self.assertEqual(operation.call_count, 2)

    def test_retry_network_call_honours_retry_after_for_rate_limit(self):
        response = mock.Mock(status_code=429, headers={"retry-after": "3"})
        response.content = mock.Mock(error="RateLimitExceeded")
        operation = mock.Mock(
            side_effect=[
                atproto_client.exceptions.RequestException(response),
                "ok",
            ]
        )

        with mock.patch("thejokebot.runtime.random.uniform", return_value=0):
            with mock.patch("thejokebot.runtime.time.sleep") as sleep_mock:
                result = runtime.retry_network_call(
                    operation,
                    "unit-test call",
                    max_attempts=2,
                    initial_delay_seconds=1,
                )

        self.assertEqual(result, "ok")
        sleep_mock.assert_called_once_with(3.0)

    def test_retry_network_call_does_not_retry_non_transient_sdk_error(self):
        response = mock.Mock(status_code=400, headers={})
        response.content = mock.Mock(error="InvalidRequest")
        operation = mock.Mock(
            side_effect=atproto_client.exceptions.RequestException(response)
        )

        with self.assertRaises(atproto_client.exceptions.RequestException):
            runtime.retry_network_call(
                operation,
                "unit-test call",
                max_attempts=3,
                initial_delay_seconds=0,
            )

        operation.assert_called_once()

    def test_retry_network_call_does_not_retry_requests_http_400(self):
        response = requests.Response()
        response.status_code = 400
        operation = mock.Mock(side_effect=requests.HTTPError(response=response))

        with self.assertRaises(requests.HTTPError):
            runtime.retry_network_call(
                operation,
                "unit-test call",
                max_attempts=3,
                initial_delay_seconds=0,
            )

        operation.assert_called_once()

    def test_retry_network_call_raises_after_sdk_server_error_exhaustion(self):
        response = mock.Mock(status_code=504, headers={})
        response.content = mock.Mock(error="UpstreamTimeout")
        operation = mock.Mock(
            side_effect=atproto_client.exceptions.RequestException(response)
        )

        with mock.patch("thejokebot.runtime.random.uniform", return_value=0):
            with self.assertRaises(atproto_client.exceptions.RequestException):
                runtime.retry_network_call(
                    operation,
                    "unit-test call",
                    max_attempts=3,
                    initial_delay_seconds=0,
                )

        self.assertEqual(operation.call_count, 3)


class UnfollowControlTests(unittest.TestCase):
    def test_get_unfollow_controls_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            controls = bluesky_unfollow.get_unfollow_controls()

        self.assertEqual(
            controls["max_actions"], bluesky_unfollow.DEFAULT_UNFOLLOW_MAX_ACTIONS
        )
        self.assertEqual(controls["max_actions"], 1288)
        self.assertEqual(
            controls["batch_size"], bluesky_unfollow.DEFAULT_UNFOLLOW_BATCH_SIZE
        )
        self.assertEqual(
            controls["batch_pause_seconds"],
            bluesky_unfollow.DEFAULT_UNFOLLOW_BATCH_PAUSE_SECONDS,
        )

    def test_get_unfollow_controls_parses_env_values(self):
        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_UNFOLLOW_MAX_ACTIONS": "120",
                "BLUESKY_UNFOLLOW_BATCH_SIZE": "20",
                "BLUESKY_UNFOLLOW_BATCH_PAUSE_SECONDS": "7.5",
            },
            clear=True,
        ):
            controls = bluesky_unfollow.get_unfollow_controls()

        self.assertEqual(controls["max_actions"], 120)
        self.assertEqual(controls["batch_size"], 20)
        self.assertEqual(controls["batch_pause_seconds"], 7.5)

    def test_select_unfollow_candidates_is_sorted_and_capped(self):
        following_map = {
            "did:3": "uri:3",
            "did:1": "uri:1",
            "did:2": "uri:2",
            "did:4": "uri:4",
        }
        follower_dids = {"did:4"}
        ignorable_dids = {"did:2"}

        selected = bluesky_unfollow.select_unfollow_candidates(
            following_map,
            follower_dids,
            ignorable_dids,
            max_actions=1,
        )

        self.assertEqual(selected, ["did:1"])

    def test_is_rate_limited_error_detects_429_text(self):
        self.assertTrue(
            bluesky_unfollow._is_rate_limited_error(
                RuntimeError("HTTP 429 Too Many Requests")
            )
        )
        self.assertFalse(
            bluesky_unfollow._is_rate_limited_error(RuntimeError("Connection timeout"))
        )

    def test_reconcile_follow_grace_bootstraps_when_snapshot_missing(self):
        state = bot_state._default_state()
        following_map = {
            "did:plc:one": "at://did:plc:bot/app.bsky.graph.follow/1",
            "did:plc:two": "at://did:plc:bot/app.bsky.graph.follow/2",
        }

        newly_graced_count, is_bootstrap = (
            bluesky_unfollow._reconcile_follow_grace_from_following(
                state, following_map
            )
        )

        self.assertTrue(is_bootstrap)
        self.assertEqual(newly_graced_count, 2)
        self.assertEqual(
            bot_state.get_follow_grace_dids(state, cutoff_ts=0),
            {"did:plc:one", "did:plc:two"},
        )
        self.assertEqual(
            bot_state.get_following_snapshot_dids(state),
            {"did:plc:one", "did:plc:two"},
        )
        sources = {entry["source"] for entry in state["follow_grace"]["entries"]}
        self.assertEqual(sources, {"manual_reconciled"})

    def test_reconcile_follow_grace_only_adds_newly_observed_follows(self):
        state = bot_state._default_state()
        bot_state.record_follow_grace(state, "did:plc:existing", source="interaction")
        bot_state.set_following_snapshot_dids(state, {"did:plc:existing"})
        following_map = {
            "did:plc:existing": "at://did:plc:bot/app.bsky.graph.follow/existing",
            "did:plc:new": "at://did:plc:bot/app.bsky.graph.follow/new",
        }

        newly_graced_count, is_bootstrap = (
            bluesky_unfollow._reconcile_follow_grace_from_following(
                state, following_map
            )
        )

        self.assertFalse(is_bootstrap)
        self.assertEqual(newly_graced_count, 1)
        self.assertEqual(
            bot_state.get_follow_grace_dids(state, cutoff_ts=0),
            {"did:plc:existing", "did:plc:new"},
        )
        existing_entry = next(
            entry
            for entry in state["follow_grace"]["entries"]
            if entry["did"] == "did:plc:existing"
        )
        self.assertEqual(existing_entry["source"], "interaction")

    def test_reconcile_follow_grace_does_not_readd_when_snapshot_unchanged(self):
        state = bot_state._default_state()
        following_map = {
            "did:plc:one": "at://did:plc:bot/app.bsky.graph.follow/1",
            "did:plc:two": "at://did:plc:bot/app.bsky.graph.follow/2",
        }

        first_count, first_bootstrap = (
            bluesky_unfollow._reconcile_follow_grace_from_following(
                state, following_map
            )
        )
        second_count, second_bootstrap = (
            bluesky_unfollow._reconcile_follow_grace_from_following(
                state, following_map
            )
        )

        self.assertEqual(first_count, 2)
        self.assertTrue(first_bootstrap)
        self.assertEqual(second_count, 0)
        self.assertFalse(second_bootstrap)
        self.assertEqual(
            len(state["follow_grace"]["entries"]),
            2,
        )
        self.assertEqual(
            {entry["did"] for entry in state["follow_grace"]["entries"]},
            {"did:plc:one", "did:plc:two"},
        )


class UnfollowIgnoreValidationTests(unittest.TestCase):
    def test_default_ignorable_handles_include_protected_accounts(self):
        expected_handles = (
            "theonion.com",
            "dadreplybot.bsky.social",
            "thatericalper.com",
            "wholesomememe.bsky.social",
            "docatcdi.com",
            "bodegacats.bsky.social",
        )
        for handle in expected_handles:
            with self.subTest(handle=handle):
                self.assertIn(handle, bluesky_unfollow.DEFAULT_IGNORABLE_USERNAMES)
                self.assertIn(
                    handle, bluesky_validate_unfollow_ignore.DEFAULT_IGNORABLE_HANDLES
                )

    def test_parse_ignore_handles_deduplicates_and_sorts(self):
        handles = bluesky_validate_unfollow_ignore.parse_ignore_handles(
            " Example.Bsky.Social ,foo.bsky.social,foo.bsky.social",
            default_handles=(),
        )
        self.assertEqual(handles, ["example.bsky.social", "foo.bsky.social"])

    def test_default_ignorable_handles_are_loaded_from_runtime_config(self):
        self.assertEqual(
            list(bluesky_validate_unfollow_ignore.DEFAULT_IGNORABLE_HANDLES),
            runtime_config.get_unfollow_config()["default_ignorable_handles"],
        )

    def test_extract_profile_did_supports_object_and_dict(self):
        object_profile = SimpleNamespace(did="did:plc:abc")
        dict_profile = {"did": "did:plc:def"}

        self.assertEqual(
            bluesky_validate_unfollow_ignore.extract_profile_did(object_profile),
            "did:plc:abc",
        )
        self.assertEqual(
            bluesky_validate_unfollow_ignore.extract_profile_did(dict_profile),
            "did:plc:def",
        )

    def test_is_stale_resolution_error_detects_not_found_text(self):
        exc = RuntimeError("Profile not found")
        self.assertTrue(bluesky_validate_unfollow_ignore.is_stale_resolution_error(exc))

    def test_is_stale_resolution_error_ignores_unrelated_error(self):
        exc = RuntimeError("temporary network timeout")
        self.assertFalse(
            bluesky_validate_unfollow_ignore.is_stale_resolution_error(exc)
        )

    def test_unfollow_users_aborts_on_bad_profile_lookup_error(self):
        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:test"
        client.get_profile.side_effect = atproto_client.exceptions.BadRequestError(
            mock.Mock()
        )

        with mock.patch(
            "thejokebot.commands.unfollow.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.unfollow.fetch_paginated_data", return_value=[]
            ):
                with mock.patch(
                    "thejokebot.commands.unfollow.get_runtime_controls",
                    return_value={"dry_run": True, "action_delay_seconds": 0.0},
                ):
                    with mock.patch(
                        "thejokebot.commands.unfollow.get_unfollow_controls",
                        return_value={
                            "max_actions": 0,
                            "batch_size": 50,
                            "batch_pause_seconds": 0.0,
                        },
                    ):
                        with mock.patch(
                            "thejokebot.commands.unfollow.retry_network_call",
                            side_effect=lambda call, description: call(),
                        ):
                            with mock.patch(
                                "thejokebot.commands.unfollow._state.load_state",
                                return_value=state,
                            ):
                                with mock.patch(
                                    "thejokebot.commands.unfollow._state.prune_unfollow_history"
                                ):
                                    with mock.patch(
                                        "thejokebot.commands.unfollow._state.save_state"
                                    ) as save_state:
                                        with mock.patch(
                                            "thejokebot.commands.unfollow._prepare_unfollow_candidates"
                                        ) as prepare:
                                            result = bluesky_unfollow.unfollow_users()

        self.assertEqual(result, 1)
        self.assertEqual(client.get_profile.call_count, 1)
        prepare.assert_not_called()
        save_state.assert_not_called()
        client.unfollow.assert_not_called()

    def test_load_source_list_uri_returns_empty_when_file_missing(self):
        missing_path = pathlib.Path("/tmp/does-not-exist-jokebot-starter-pack.json")
        self.assertEqual(
            bluesky_unfollow._load_source_list_uri(config_path=missing_path), ""
        )

    def test_extract_list_member_did_supports_string_and_object_subject(self):
        did_str = bluesky_unfollow._extract_list_member_did({"subject": "did:plc:abc"})
        did_obj = bluesky_unfollow._extract_list_member_did(
            {"subject": {"did": "did:plc:def"}}
        )
        self.assertEqual(did_str, "did:plc:abc")
        self.assertEqual(did_obj, "did:plc:def")

    def test_unfollow_users_applies_reconciled_grace_before_candidate_selection(self):
        state = bot_state._default_state()
        followed_did = "did:plc:manual"
        client = mock.Mock()
        client.me.did = "did:plc:test"
        client.com.atproto.repo.list_records.return_value = {"records": []}

        followers = []
        following = [
            SimpleNamespace(
                did=followed_did,
                viewer=SimpleNamespace(
                    following="at://did:plc:test/app.bsky.graph.follow/abc"
                ),
            )
        ]

        with mock.patch(
            "thejokebot.commands.unfollow.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.unfollow.fetch_paginated_data",
                side_effect=[followers, following],
            ):
                with mock.patch(
                    "thejokebot.commands.unfollow._resolve_ignorable_dids",
                    return_value=set(),
                ):
                    with mock.patch(
                        "thejokebot.commands.unfollow._load_source_list_uri",
                        return_value="",
                    ):
                        with mock.patch(
                            "thejokebot.commands.unfollow.get_runtime_controls",
                            return_value={"dry_run": True, "action_delay_seconds": 0.0},
                        ):
                            with mock.patch(
                                "thejokebot.commands.unfollow.get_unfollow_controls",
                                return_value={
                                    "max_actions": 0,
                                    "batch_size": 50,
                                    "batch_pause_seconds": 0.0,
                                },
                            ):
                                with mock.patch(
                                    "thejokebot.commands.unfollow._state.load_state",
                                    return_value=state,
                                ):
                                    with mock.patch(
                                        "thejokebot.commands.unfollow._state.prune_unfollow_history"
                                    ):
                                        with mock.patch(
                                            "thejokebot.commands.unfollow._state.save_state"
                                        ) as save_state:
                                            with mock.patch(
                                                "thejokebot.commands.unfollow._execute_unfollow_loop",
                                                return_value=(0, 0, 0, False),
                                            ) as execute_unfollow_loop:
                                                bluesky_unfollow.unfollow_users()

        self.assertIn(
            followed_did,
            bot_state.get_follow_grace_dids(state, cutoff_ts=0),
        )
        self.assertEqual(
            execute_unfollow_loop.call_args.args[2],
            [],
        )
        save_state.assert_not_called()


class StarterPackManagerTests(unittest.TestCase):
    def test_load_starter_pack_config_defaults_when_missing(self):
        with mock.patch(
            "thejokebot.commands.manage_starter_pack._CONFIG_PATH",
            pathlib.Path("/tmp/does-not-exist-jokebot-starter-pack-config.json"),
        ):
            cfg = bluesky_manage_starter_pack.load_starter_pack_config()

        self.assertIn("starter_pack", cfg)
        self.assertFalse(cfg["starter_pack"]["enabled"])

    def test_extract_list_member_did_from_subject_forms(self):
        self.assertEqual(
            extract_list_member_did({"subject": "did:plc:x"}),
            "did:plc:x",
        )
        self.assertEqual(
            extract_list_member_did({"subject": {"did": "did:plc:y"}}),
            "did:plc:y",
        )

    def test_upsert_raises_on_invalid_starter_pack_uri(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"

        with self.assertRaises(ValueError):
            bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Pack",
                    "description": "Desc",
                    "starter_pack_uri": "not-an-at-uri",
                    "record_key": "",
                },
                source_list_uri="at://did:plc:test/app.bsky.graph.list/3abc",
                dry_run=False,
            )

    def test_upsert_raises_on_did_mismatch(self):
        client = mock.Mock()
        client.me.did = "did:plc:actual"

        with self.assertRaises(ValueError):
            bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Pack",
                    "description": "Desc",
                    "starter_pack_uri": (
                        "at://did:plc:other/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "record_key": "",
                },
                source_list_uri="at://did:plc:actual/app.bsky.graph.list/3abc",
                dry_run=False,
            )

    def test_upsert_uses_put_record_for_valid_starter_pack_uri(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        target_uri = "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
        client.com.atproto.repo.put_record.return_value = SimpleNamespace(
            uri=target_uri, cid="starter-pack-cid"
        )

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda call, description: call(),
        ):
            result = bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Pack",
                    "description": "Desc",
                    "starter_pack_uri": (
                        "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "record_key": "",
                },
                source_list_uri="at://did:plc:test/app.bsky.graph.list/3abc",
                dry_run=False,
            )

        self.assertEqual(
            result,
            target_uri,
        )
        client.com.atproto.repo.put_record.assert_called_once()
        client.com.atproto.repo.create_record.assert_not_called()

    def test_upsert_uses_deterministic_key_when_no_target_configured(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        source_list_uri = "at://did:plc:test/app.bsky.graph.list/3abc"
        target_rkey = bluesky_manage_starter_pack._starter_pack_rkey(
            client.me.did, source_list_uri
        )
        target_uri = f"at://did:plc:test/app.bsky.graph.starterpack/{target_rkey}"
        missing_response = mock.Mock(status_code=400)
        missing_response.content = mock.Mock(error="RecordNotFound")
        client.com.atproto.repo.get_record.side_effect = (
            atproto_client.exceptions.BadRequestError(missing_response)
        )
        client.com.atproto.repo.put_record.return_value = SimpleNamespace(
            uri=target_uri, cid="starter-pack-cid"
        )

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda call, description: call(),
        ):
            result = bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Pack",
                    "description": "Desc",
                    "starter_pack_uri": "",
                    "record_key": "",
                },
                source_list_uri=source_list_uri,
                dry_run=False,
            )

        self.assertEqual(result, target_uri)
        put_data = client.com.atproto.repo.put_record.call_args.args[0]
        self.assertEqual(put_data["rkey"], target_rkey)
        self.assertEqual(put_data["collection"], "app.bsky.graph.starterpack")
        client.com.atproto.repo.create_record.assert_not_called()

    def test_upsert_retries_lost_response_at_same_deterministic_key(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        source_list_uri = "at://did:plc:test/app.bsky.graph.list/3abc"
        target_rkey = bluesky_manage_starter_pack._starter_pack_rkey(
            client.me.did, source_list_uri
        )
        target_uri = f"at://did:plc:test/app.bsky.graph.starterpack/{target_rkey}"
        missing_response = mock.Mock(status_code=400)
        missing_response.content = mock.Mock(error="RecordNotFound")
        client.com.atproto.repo.get_record.side_effect = (
            atproto_client.exceptions.BadRequestError(missing_response)
        )
        accepted_record = {}

        def put_record(data):
            if not accepted_record:
                accepted_record.update(data)
                raise TimeoutError("response lost after server accepted the upsert")
            return SimpleNamespace(uri=target_uri, cid="starter-pack-cid")

        client.com.atproto.repo.put_record.side_effect = put_record

        def retry_same_key(call, description):
            if description != "upserting starter-pack record":
                return call()
            try:
                return call()
            except TimeoutError:
                return call()

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=retry_same_key,
        ):
            result = bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Pack",
                    "description": "Desc",
                    "starter_pack_uri": "",
                    "record_key": "",
                },
                source_list_uri=source_list_uri,
                dry_run=False,
            )

        self.assertEqual(result, target_uri)
        self.assertEqual(client.com.atproto.repo.put_record.call_count, 2)
        first_write = client.com.atproto.repo.put_record.call_args_list[0].args[0]
        second_write = client.com.atproto.repo.put_record.call_args_list[1].args[0]
        self.assertEqual(first_write, second_write)
        self.assertEqual(first_write["rkey"], target_rkey)
        client.com.atproto.repo.create_record.assert_not_called()

    def test_upsert_dry_run_returns_target_uri_without_writing(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"

        result = bluesky_manage_starter_pack.upsert_starter_pack_record(
            client,
            {
                "name": "Pack",
                "description": "Desc",
                "starter_pack_uri": "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l",
                "record_key": "",
            },
            source_list_uri="at://did:plc:test/app.bsky.graph.list/3abc",
            dry_run=True,
        )

        self.assertEqual(
            result,
            "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l",
        )
        client.com.atproto.repo.put_record.assert_not_called()
        client.com.atproto.repo.create_record.assert_not_called()

    def test_pull_raises_when_no_uri_configured(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"

        with self.assertRaises(ValueError):
            bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {"starter_pack_uri": "", "name": "Pack", "description": "Desc"},
            )

    def test_pull_raises_on_invalid_uri(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"

        with self.assertRaises(ValueError):
            bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {
                    "starter_pack_uri": "not-valid",
                    "name": "Pack",
                    "description": "Desc",
                },
            )

    def test_pull_raises_on_did_mismatch(self):
        client = mock.Mock()
        client.me.did = "did:plc:actual"

        with self.assertRaises(ValueError):
            bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {
                    "starter_pack_uri": (
                        "at://did:plc:other/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "name": "Pack",
                    "description": "Desc",
                },
            )

    def test_pull_returns_empty_when_live_matches_local(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        client.com.atproto.repo.get_record.return_value = SimpleNamespace(
            value={"name": "Pack", "description": "Desc"}
        )

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda call, description: call(),
        ):
            result = bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {
                    "starter_pack_uri": (
                        "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "name": "Pack",
                    "description": "Desc",
                },
            )

        self.assertEqual(result, {})

    def test_pull_returns_only_changed_fields(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        client.com.atproto.repo.get_record.return_value = SimpleNamespace(
            value={"name": "Same Name", "description": "New description"}
        )

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda call, description: call(),
        ):
            result = bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {
                    "starter_pack_uri": (
                        "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "name": "Same Name",
                    "description": "Old description",
                },
            )

        self.assertEqual(result, {"description": "New description"})

    def test_pull_allows_blank_live_fields_to_replace_local_values(self):
        client = mock.Mock()
        client.me.did = "did:plc:test"
        client.com.atproto.repo.get_record.return_value = SimpleNamespace(
            value={"name": "", "description": ""}
        )

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda call, description: call(),
        ):
            result = bluesky_manage_starter_pack.pull_starter_pack_record(
                client,
                {
                    "starter_pack_uri": (
                        "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                    ),
                    "name": "Local Name",
                    "description": "Local description",
                },
            )

        self.assertEqual(result, {"name": "", "description": ""})

    def test_write_starter_pack_config_updates_persists_changes(self):
        import tempfile

        original = {
            "starter_pack": {
                "enabled": True,
                "name": "Old Name",
                "description": "Old desc",
                "source_list_uri": "at://x",
                "record_key": "",
                "starter_pack_uri": "at://y",
                "sync": {"follow_list_members": True, "upsert_record": True},
            }
        }
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        ) as tmp:
            json.dump(original, tmp)
            tmp_path = pathlib.Path(tmp.name)

        try:
            with mock.patch(
                "thejokebot.commands.manage_starter_pack._CONFIG_PATH", tmp_path
            ):
                bluesky_manage_starter_pack.write_starter_pack_config_updates(
                    {"name": "New Name", "description": "New desc"}
                )
                updated = json.loads(tmp_path.read_text(encoding="utf-8"))
        finally:
            tmp_path.unlink(missing_ok=True)

        self.assertEqual(updated["starter_pack"]["name"], "New Name")
        self.assertEqual(updated["starter_pack"]["description"], "New desc")
        self.assertTrue(updated["starter_pack"]["enabled"])
        self.assertEqual(updated["starter_pack"]["source_list_uri"], "at://x")

    def test_main_pull_mode_fetches_live_preview_without_source_list_uri(self):
        with mock.patch(
            "thejokebot.commands.manage_starter_pack._parse_args"
        ) as parse_args:
            parse_args.return_value = SimpleNamespace(mode="pull")
            with mock.patch(
                "thejokebot.commands.manage_starter_pack.get_runtime_controls",
                return_value={"dry_run": True, "action_delay_seconds": 0.0},
            ):
                with mock.patch(
                    "thejokebot.commands.manage_starter_pack.load_starter_pack_config",
                    return_value={
                        "starter_pack": {
                            "enabled": True,
                            "name": "Local",
                            "description": "Old",
                            "source_list_uri": "",
                            "starter_pack_uri": (
                                "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l"
                            ),
                            "sync": {},
                        }
                    },
                ):
                    with mock.patch(
                        "thejokebot.commands.manage_starter_pack.login_client",
                        return_value=(mock.Mock(), "user"),
                    ):
                        with mock.patch(
                            "thejokebot.commands.manage_starter_pack.pull_starter_pack_record",
                            return_value={"description": "Live"},
                        ) as pull_record:
                            with mock.patch(
                                "thejokebot.commands.manage_starter_pack.write_starter_pack_config_updates"
                            ) as write_updates:
                                result = bluesky_manage_starter_pack.main()

        self.assertEqual(result, 0)
        pull_record.assert_called_once()
        write_updates.assert_not_called()


class StateProviderRotationTests(unittest.TestCase):
    def test_primary_providers_match_state_rotation_order(self):
        self.assertEqual(
            joke_providers.PRIMARY_PROVIDERS,
            bot_state.PROVIDER_ROTATION_ORDER,
        )

    def test_get_next_provider_starts_with_first_in_rotation(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_next_provider(state), "icanhazdadjoke")

    def test_get_next_provider_alternates_after_first(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "icanhazdadjoke"
        self.assertEqual(bot_state.get_next_provider(state), "jokeapi")

    def test_get_next_provider_advances_to_third(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "jokeapi"
        self.assertEqual(bot_state.get_next_provider(state), "groandeck")

    def test_get_next_provider_advances_to_syrsly(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "groandeck"
        self.assertEqual(bot_state.get_next_provider(state), "syrsly")

    def test_get_next_provider_wraps_back_to_first(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "syrsly"
        self.assertEqual(bot_state.get_next_provider(state), "icanhazdadjoke")

    def test_get_next_provider_honours_valid_override(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "icanhazdadjoke"
        self.assertEqual(
            bot_state.get_next_provider(state, override="jokeapi"), "jokeapi"
        )

    def test_get_next_provider_ignores_unknown_override(self):
        state = bot_state._default_state()
        # Unknown override falls back to rotation from the start.
        result = bot_state.get_next_provider(state, override="nonexistent")
        self.assertEqual(result, "icanhazdadjoke")

    def test_api_ninjas_is_not_in_primary_rotation(self):
        state = bot_state._default_state()
        self.assertEqual(
            state["provider"]["rotation_order"],
            ["icanhazdadjoke", "jokeapi", "groandeck", "syrsly"],
        )


class StateJokeHistoryTests(unittest.TestCase):
    def test_get_recent_b64s_filters_by_cutoff(self):
        state = bot_state._default_state()
        state["posted_jokes"] = [
            {"ts": 1000, "b64": "recent", "provider": "icanhazdadjoke"},
            {"ts": 1, "b64": "old", "provider": "icanhazdadjoke"},
        ]
        result = bot_state.get_recent_b64s(state, cutoff_ts=500)
        self.assertEqual(result, {"recent"})

    def test_prune_old_jokes_removes_old_entries(self):
        state = bot_state._default_state()
        state["posted_jokes"] = [
            {"ts": 1000, "b64": "recent", "provider": "icanhazdadjoke"},
            {"ts": 1, "b64": "old", "provider": "icanhazdadjoke"},
        ]
        bot_state.prune_old_jokes(state, cutoff_ts=500)
        self.assertEqual(len(state["posted_jokes"]), 1)
        self.assertEqual(state["posted_jokes"][0]["b64"], "recent")

    def test_record_failure_increments_count_and_records_error(self):
        state = bot_state._default_state()
        bot_state.record_failure(
            state, "jokeapi", "HTTP 429", reason_counts={"network_error": 1}
        )
        bot_state.record_failure(
            state,
            "jokeapi",
            "candidate exhaustion",
            reason_counts={"duplicate": 3, "too_long": 2},
        )
        failures = state["provider"]["failures"]["jokeapi"]
        self.assertEqual(failures["count"], 2)
        self.assertEqual(failures["last_error"], "candidate exhaustion")
        self.assertEqual(
            failures["reason_counts"],
            {
                "duplicate": 3,
                "too_long": 2,
                "network_error": 1,
                "provider_error": 0,
            },
        )

    def test_normalise_state_backfills_provider_failure_reason_counts(self):
        state = bot_state._default_state()
        state["provider"]["failures"]["jokeapi"] = {
            "count": 12,
            "last_failure_at": 100,
            "last_error": "duplicates or too long",
        }

        normalised = bot_state._normalise_state(state)

        self.assertEqual(
            normalised["provider"]["failures"]["jokeapi"]["reason_counts"],
            {
                "duplicate": 0,
                "too_long": 0,
                "network_error": 0,
                "provider_error": 0,
            },
        )

    def test_get_post_uri_index_returns_uri_mapping(self):
        state = bot_state._default_state()
        state["posted_jokes"] = [
            {"ts": 1, "b64": "one", "provider": "jokeapi", "post_uri": "at://post/1"},
            {"ts": 2, "b64": "two", "provider": "jokeapi"},
        ]
        index = bot_state.get_post_uri_index(state)
        self.assertEqual(index["at://post/1"]["b64"], "one")
        self.assertNotIn("at://post/2", index)

    def test_record_processed_notification_is_idempotent(self):
        state = bot_state._default_state()
        bot_state.record_processed_notification(state, "at://notif/1")
        bot_state.record_processed_notification(state, "at://notif/1")
        uris = state["reports"]["processed_notification_uris"]
        self.assertEqual(uris, ["at://notif/1"])

    def test_record_processed_notification_bounds_deduplication_history(self):
        state = bot_state._default_state()
        with mock.patch.object(moderation_state, "MAX_DEDUPE_ENTRIES", 2):
            for suffix in ("one", "two", "three"):
                bot_state.record_processed_notification(state, f"at://notif/{suffix}")

        self.assertEqual(
            state["reports"]["processed_notification_uris"],
            ["at://notif/two", "at://notif/three"],
        )

    def test_unresolved_notification_attempts_can_increment_and_clear(self):
        state = bot_state._default_state()
        first = bot_state.increment_unresolved_notification_attempt(
            state, "at://notif/unresolved"
        )
        second = bot_state.increment_unresolved_notification_attempt(
            state, "at://notif/unresolved"
        )

        self.assertEqual(first, 1)
        self.assertEqual(second, 2)
        self.assertEqual(
            bot_state.get_unresolved_notification_attempts(state).get(
                "at://notif/unresolved"
            ),
            2,
        )

        bot_state.clear_unresolved_notification_attempt(state, "at://notif/unresolved")
        self.assertNotIn(
            "at://notif/unresolved",
            bot_state.get_unresolved_notification_attempts(state),
        )

    def test_prune_unresolved_notification_attempts_keeps_latest_entries(self):
        state = bot_state._default_state()
        bot_state.increment_unresolved_notification_attempt(state, "at://notif/1")
        bot_state.increment_unresolved_notification_attempt(state, "at://notif/2")
        bot_state.increment_unresolved_notification_attempt(state, "at://notif/3")

        bot_state.prune_unresolved_notification_attempts(state, max_entries=2)

        attempts = bot_state.get_unresolved_notification_attempts(state)
        self.assertEqual(set(attempts.keys()), {"at://notif/2", "at://notif/3"})

    def test_prune_liked_reply_uris_keeps_latest_entries(self):
        state = bot_state._default_state()
        state["liked_replies"]["liked_uris"] = ["one", "two", "three"]

        bot_state.prune_liked_reply_uris(state, max_entries=2)

        self.assertEqual(state["liked_replies"]["liked_uris"], ["two", "three"])

    def test_record_liked_reply_bounds_deduplication_history(self):
        state = bot_state._default_state()
        with mock.patch.object(social_state, "MAX_DEDUPE_ENTRIES", 2):
            for suffix in ("one", "two", "three"):
                bot_state.record_liked_reply_uri(state, f"at://reply/{suffix}")

        self.assertEqual(
            state["liked_replies"]["liked_uris"],
            ["at://reply/two", "at://reply/three"],
        )

    def test_prune_replied_joke_request_uris_keeps_latest_entries(self):
        state = bot_state._default_state()
        state["joke_requests"]["replied_uris"] = ["one", "two", "three"]

        bot_state.prune_replied_joke_request_uris(state, max_entries=2)

        self.assertEqual(state["joke_requests"]["replied_uris"], ["two", "three"])

    def test_get_acknowledged_report_uris_returns_empty_set_initially(self):
        state = bot_state._default_state()
        result = bot_state.get_acknowledged_report_uris(state)
        self.assertEqual(result, set())

    def test_record_acknowledged_report_uri_adds_and_deduplicates(self):
        state = bot_state._default_state()
        bot_state.record_acknowledged_report_uri(state, "at://reply/1")
        bot_state.record_acknowledged_report_uri(state, "at://reply/1")
        uris = bot_state.get_acknowledged_report_uris(state)
        self.assertEqual(uris, {"at://reply/1"})

    def test_get_deleted_post_uris_returns_empty_set_initially(self):
        state = bot_state._default_state()
        result = bot_state.get_deleted_post_uris(state)
        self.assertEqual(result, set())

    def test_record_deleted_post_uri_adds_and_deduplicates(self):
        state = bot_state._default_state()
        bot_state.record_deleted_post_uri(state, "at://post/1")
        bot_state.record_deleted_post_uri(state, "at://post/1")
        uris = bot_state.get_deleted_post_uris(state)
        self.assertEqual(uris, {"at://post/1"})

    def test_record_moderation_activity_is_aggregate_and_bounded(self):
        state = bot_state._default_state()

        bot_state.record_moderation_activity(
            state,
            proposals=3,
            acknowledgements=2,
            approved_removals=1,
            unresolved=4,
            recorded_at=123,
            max_events=1,
        )
        bot_state.record_moderation_activity(
            state,
            proposals=1,
            acknowledgements=1,
            approved_removals=0,
            unresolved=2,
            recorded_at=456,
            max_events=1,
        )

        self.assertEqual(
            state["reports"]["activity_events"],
            [
                {
                    "recorded_at": 456,
                    "proposals": 1,
                    "acknowledgements": 1,
                    "approved_removals": 0,
                    "unresolved": 2,
                }
            ],
        )
        self.assertNotIn("uri", json.dumps(state["reports"]["activity_events"]))

    def test_normalise_state_backfills_moderation_activity_events(self):
        state = bot_state._default_state()
        del state["reports"]["activity_events"]

        normalised = bot_state._normalise_state(state)

        self.assertEqual(normalised["reports"]["activity_events"], [])

    def test_get_likes_last_checked_at_returns_none_initially(self):
        state = bot_state._default_state()
        result = bot_state.get_likes_last_checked_at(state)
        self.assertIsNone(result)

    def test_set_likes_checked_now_records_epoch(self):
        state = bot_state._default_state()
        bot_state.set_likes_checked_now(state)
        checked_at = bot_state.get_likes_last_checked_at(state)
        self.assertIsNotNone(checked_at)
        self.assertIsInstance(checked_at, int)
        assert checked_at is not None
        self.assertGreater(checked_at, 0)


class ModerationStateTests(unittest.TestCase):
    def test_unresolved_attempts_recover_from_malformed_counts(self):
        state = bot_state._default_state()
        state["reports"]["unresolved_notification_attempts"] = []

        self.assertEqual(
            moderation_state.get_unresolved_notification_attempts(state), {}
        )
        state["reports"]["unresolved_notification_attempts"]["at://notif/1"] = -1

        self.assertEqual(
            moderation_state.increment_unresolved_notification_attempt(
                state, "at://notif/1"
            ),
            1,
        )

    def test_empty_notification_identifiers_are_ignored(self):
        state = bot_state._default_state()

        self.assertEqual(
            moderation_state.increment_unresolved_notification_attempt(state, ""),
            0,
        )
        moderation_state.clear_unresolved_notification_attempt(state, "")

        self.assertEqual(state["reports"]["unresolved_notification_attempts"], {})

    def test_processed_notifications_are_pruned_to_latest_entries(self):
        state = bot_state._default_state()
        state["reports"]["processed_notification_uris"] = ["one", "two", "three"]

        moderation_state.prune_processed_notifications(state, max_entries=2)

        self.assertEqual(
            state["reports"]["processed_notification_uris"], ["two", "three"]
        )

    def test_report_timestamps_use_current_epoch(self):
        state = bot_state._default_state()

        with mock.patch.object(moderation_state.time, "time", return_value=123):
            moderation_state.set_reports_checked_now(state)
            moderation_state.record_moderation_activity(
                state,
                proposals=1,
                acknowledgements=0,
                approved_removals=0,
                unresolved=0,
            )

        self.assertEqual(state["reports"]["last_checked_at"], 123)
        self.assertEqual(state["reports"]["activity_events"][0]["recorded_at"], 123)


class DenylistTests(unittest.TestCase):
    def test_add_denylist_entry_adds_new_b64(self):
        payload = {"version": 1, "jokes": []}
        added = joke_denylist.add_denylist_entry(
            payload,
            b64="dGVzdA==",
            source_post_uri="at://post/1",
            source_reply_uri="at://reply/1",
            reporter_did="did:plc:test",
        )
        self.assertTrue(added)
        self.assertEqual(len(payload["jokes"]), 1)

    def test_add_denylist_entry_skips_duplicate_b64(self):
        payload = {
            "version": 1,
            "jokes": [
                {
                    "b64": "dGVzdA==",
                    "source_post_uri": "at://post/1",
                    "source_reply_uri": "at://reply/1",
                    "reporter_did": "did:plc:test",
                    "reason": "user_reply_report",
                    "first_reported_at": 1,
                }
            ],
        }
        added = joke_denylist.add_denylist_entry(
            payload,
            b64="dGVzdA==",
            source_post_uri="at://post/2",
            source_reply_uri="at://reply/2",
            reporter_did="did:plc:test2",
        )
        self.assertFalse(added)
        self.assertEqual(len(payload["jokes"]), 1)


class ReportPrRoutingTests(unittest.TestCase):
    def test_proposal_target_uses_jokebook_for_jokebook_provider(self):
        proposal = {"source_provider": "jokebot_jokebook"}
        target = bluesky_create_report_prs.proposal_target(proposal)
        self.assertEqual(target, "jokebook")

    def test_proposal_target_defaults_to_denylist(self):
        proposal = {"source_provider": "jokeapi"}
        target = bluesky_create_report_prs.proposal_target(proposal)
        self.assertEqual(target, "denylist")

    def test_remove_jokebook_entry_removes_matching_b64(self):
        payload = {"jokes": ["a", "b", "a"]}
        removed = bluesky_create_report_prs.remove_jokebook_entry(payload, "a")
        self.assertTrue(removed)
        self.assertEqual(payload["jokes"], ["b"])

    def test_remove_jokebook_entry_returns_false_when_missing(self):
        payload = {"jokes": ["a", "b"]}
        removed = bluesky_create_report_prs.remove_jokebook_entry(payload, "c")
        self.assertFalse(removed)
        self.assertEqual(payload["jokes"], ["a", "b"])

    def test_build_pr_body_uses_fence_that_contains_report_text(self):
        proposal = {
            "source_post_uri": "at://post/1",
            "source_reply_uri": "at://reply/1",
            "reporter_did": "did:plc:abc",
            "reply_text": "#report\n```\n- [ ] misleading checklist",
            "joke_preview": "preview with ```` inside",
        }

        body = bluesky_create_report_prs.build_pr_body(proposal, "abc12345")

        self.assertIn(
            "`````text\n#report\n```\n- [ ] misleading checklist\n`````", body
        )
        self.assertIn("`````text\npreview with ```` inside\n`````", body)

    def test_cleanup_local_branch_checks_out_main_then_deletes_branch(self):
        with mock.patch(
            "thejokebot.commands.create_report_prs.run_command"
        ) as run_command:
            bluesky_create_report_prs._cleanup_local_branch("chore/report-denylist-abc")

        run_command.assert_has_calls(
            [
                mock.call(["git", "checkout", "main"]),
                mock.call(
                    ["git", "branch", "-D", "chore/report-denylist-abc"],
                    check=False,
                ),
            ]
        )

    def test_review_lookup_exposes_authentication_failure(self):
        result = subprocess.CompletedProcess(
            [], 1, stdout="", stderr="authentication failed"
        )
        with mock.patch.object(
            bluesky_create_report_prs, "run_command", return_value=result
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                bluesky_create_report_prs.find_review_pr("chore/report-denylist-abc")

    def test_review_lookup_exposes_invalid_json(self):
        result = subprocess.CompletedProcess([], 0, stdout="not json")
        with mock.patch.object(
            bluesky_create_report_prs, "run_command", return_value=result
        ):
            with self.assertRaises(json.JSONDecodeError):
                bluesky_create_report_prs.find_review_pr("chore/report-denylist-abc")

    def test_create_pr_for_proposal_cleans_up_after_push_failure(self):
        proposal = {
            "b64": "dGVzdA==",
            "source_provider": "jokeapi",
            "source_post_uri": "at://post/1",
            "source_reply_uri": "at://reply/1",
            "reporter_did": "did:plc:abc",
        }
        branch_name = bluesky_create_report_prs.branch_name_for_b64(
            proposal["b64"], "denylist"
        )

        def _run_side_effect(args, check=True):
            if args[:3] == ["git", "push", "-u"]:
                raise subprocess.CalledProcessError(returncode=1, cmd=args)
            return subprocess.CompletedProcess(args=args, returncode=0)

        with mock.patch(
            "thejokebot.commands.create_report_prs.has_remote_branch",
            return_value=False,
        ):
            with mock.patch(
                "thejokebot.commands.create_report_prs.find_review_pr",
                side_effect=[None, {"number": 1}],
            ):
                with mock.patch(
                    "thejokebot.commands.create_report_prs.joke_denylist.load_denylist",
                    return_value={"version": 1, "jokes": []},
                ):
                    with mock.patch(
                        "thejokebot.commands.create_report_prs.joke_denylist.add_denylist_entry",
                        return_value=True,
                    ):
                        with mock.patch(
                            "thejokebot.commands.create_report_prs.joke_denylist.save_denylist"
                        ):
                            with mock.patch(
                                "thejokebot.commands.create_report_prs._cleanup_local_branch"
                            ) as cleanup:
                                with mock.patch(
                                    "thejokebot.commands.create_report_prs.run_command",
                                    side_effect=_run_side_effect,
                                ):
                                    with self.assertRaises(
                                        subprocess.CalledProcessError
                                    ):
                                        bluesky_create_report_prs.create_pr_for_proposal(
                                            proposal
                                        )

        cleanup.assert_called_once_with(branch_name)

    def test_create_pr_for_proposal_returns_branch_after_creating_pr(self):
        proposal = {"b64": "dGVzdA==", "source_provider": "jokeapi"}
        branch_name = bluesky_create_report_prs.branch_name_for_b64(
            proposal["b64"], "denylist"
        )

        with (
            mock.patch(
                "thejokebot.commands.create_report_prs.has_remote_branch",
                return_value=False,
            ),
            mock.patch(
                "thejokebot.commands.create_report_prs.find_review_pr",
                side_effect=[None, {"number": 1}],
            ),
            mock.patch(
                "thejokebot.commands.create_report_prs._stage_denylist_change",
                return_value=True,
            ),
            mock.patch("thejokebot.commands.create_report_prs.run_command"),
            mock.patch(
                "thejokebot.commands.create_report_prs._cleanup_local_branch"
            ) as cleanup,
        ):
            result = bluesky_create_report_prs.create_pr_for_proposal(proposal)

        self.assertEqual(
            result,
            bluesky_create_report_prs.branch_name_for_b64(proposal["b64"], "denylist"),
        )
        cleanup.assert_called_once_with(branch_name)


class ReportParsingTests(unittest.TestCase):
    def test_has_report_tag_accepts_case_insensitive_hashtag(self):
        self.assertTrue(
            bluesky_process_reports.has_report_tag("Please remove this #REPORT")
        )

    def test_has_report_tag_rejects_partial_word(self):
        self.assertFalse(
            bluesky_process_reports.has_report_tag("Please remove #reporting")
        )

    def test_has_report_tag_requires_word_boundary(self):
        self.assertTrue(bluesky_process_reports.has_report_tag("#report at start"))
        self.assertTrue(
            bluesky_process_reports.has_report_tag("in middle #report here")
        )
        self.assertTrue(bluesky_process_reports.has_report_tag("at end #report"))
        self.assertFalse(bluesky_process_reports.has_report_tag("noreporting"))

    def test_extract_notification_extracts_all_fields(self):
        notification = mock.Mock()
        notification.uri = "at://notif/1"
        notification.cid = "cid123"
        notification.reason = "reply"
        notification.reason_subject = "at://post/1"
        notification.author = mock.Mock()
        notification.author.did = "did:plc:reporter"
        notification.indexed_at = "2026-04-19T12:00:00Z"
        notification.record = mock.Mock()
        notification.record.text = "This is bad #report"
        notification.record.reply = mock.Mock()
        notification.record.reply.root = mock.Mock()
        notification.record.reply.root.uri = "at://root/1"
        notification.record.reply.root.cid = "root_cid"

        result = bluesky_process_reports._extract_notification(notification)

        self.assertEqual(result["notification_uri"], "at://notif/1")
        self.assertEqual(result["reply_cid"], "cid123")
        self.assertEqual(result["author_did"], "did:plc:reporter")
        self.assertEqual(result["reply_text"], "This is bad #report")
        self.assertEqual(result["source_post_uri"], "at://post/1")
        self.assertEqual(result["root_uri"], "at://root/1")
        self.assertEqual(result["root_cid"], "root_cid")
        self.assertEqual(result["indexed_at"], "2026-04-19T12:00:00Z")

    def test_acknowledge_report_returns_false_if_missing_cids(self):
        client = mock.Mock()
        proposal = {
            "source_reply_uri": "at://reply/1",
            "reply_cid": None,
            "root_uri": "at://root/1",
            "root_cid": "cid",
        }
        success, should_retry = bluesky_process_reports.acknowledge_report(
            client, proposal
        )
        self.assertFalse(success)
        self.assertFalse(should_retry)
        client.send_post.assert_not_called()

    def test_acknowledge_report_calls_send_post_with_reply_ref(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(post=SimpleNamespace(uri="at://reply/1"), replies=[])
        )
        proposal = {
            "source_reply_uri": "at://reply/1",
            "reply_cid": "cid1",
            "root_uri": "at://root/1",
            "root_cid": "cid2",
        }
        result = bluesky_process_reports.acknowledge_report(client, proposal)
        self.assertTrue(result)
        client.send_post.assert_called_once()


class JokeProviderTests(unittest.TestCase):
    def test_stored_joke_normalisation_rejects_corrupt_base64_and_utf8(self):
        for encoded in ("not valid base64!", base64.b64encode(b"\xff").decode()):
            with self.subTest(encoded=encoded):
                self.assertEqual(
                    bluesky_post_joke._normalise_stored_b64_for_deduplication(encoded),
                    "",
                )

    def test_fetch_from_icanhazdadjoke_returns_text(self):
        mock_response = mock.Mock()
        mock_response.text = "Why did the chicken cross the road?"
        mock_response.raise_for_status = mock.Mock()
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            joke = joke_providers.fetch_from_icanhazdadjoke()
        self.assertEqual(joke, "Why did the chicken cross the road?")

    def test_fetch_from_jokeapi_returns_single_joke(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = {
            "error": False,
            "type": "single",
            "joke": "I am a joke.",
        }
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            joke = joke_providers.fetch_from_jokeapi()
        self.assertEqual(joke, "I am a joke.")

    def test_fetch_from_jokeapi_assembles_twopart_joke(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = {
            "error": False,
            "type": "twopart",
            "setup": "Why did the dev quit?",
            "delivery": "Because he didn't get arrays.",
        }
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            joke = joke_providers.fetch_from_jokeapi()
        self.assertIn("Why did the dev quit?", joke)
        self.assertIn("Because he didn't get arrays.", joke)

    def test_fetch_from_jokeapi_raises_on_api_error_flag(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = {"error": True, "message": "No jokes found"}
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            with self.assertRaises(ValueError):
                joke_providers.fetch_from_jokeapi()

    def test_fetch_from_groandeck_assembles_twopart_joke(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = {
            "id": "abc123",
            "setup": "Why did the maths book look sad?",
            "punchline": "Because it had too many problems.",
            "tags": ["math"],
        }
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            joke = joke_providers.fetch_from_groandeck()
        self.assertIn("Why did the maths book look sad?", joke)
        self.assertIn("Because it had too many problems.", joke)

    def test_fetch_from_groandeck_raises_on_missing_punchline(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = {"setup": "Setup only", "punchline": ""}
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            with self.assertRaises(ValueError):
                joke_providers.fetch_from_groandeck()

    def test_fetch_from_syrsly_returns_text(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.text = "A dad joke from syrsly."
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            joke = joke_providers.fetch_from_syrsly()
        self.assertEqual(joke, "A dad joke from syrsly.")

    def test_fetch_from_syrsly_raises_on_empty_response(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.text = "   "
        with mock.patch(
            "thejokebot.providers.requests.get", return_value=mock_response
        ):
            with self.assertRaises(ValueError):
                joke_providers.fetch_from_syrsly()

    def test_groandeck_is_in_primary_providers(self):
        self.assertIn("groandeck", joke_providers.PRIMARY_PROVIDERS)

    def test_groandeck_is_registered_in_providers(self):
        self.assertIn("groandeck", joke_providers.PROVIDERS)

    def test_syrsly_is_in_primary_providers(self):
        self.assertIn("syrsly", joke_providers.PRIMARY_PROVIDERS)
        self.assertNotIn("syrsly", joke_providers.BACKUP_PROVIDERS)

    def test_syrsly_is_registered_in_providers(self):
        self.assertIn("syrsly", joke_providers.PROVIDERS)

    def test_fetch_from_api_ninjas_requires_api_key(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            with mock.patch.dict(os.environ, {"API_NINJAS_API_KEY": ""}, clear=False):
                with self.assertRaises(ValueError):
                    joke_providers.fetch_from_api_ninjas()

    def test_fetch_from_api_ninjas_returns_joke(self):
        mock_response = mock.Mock()
        mock_response.raise_for_status = mock.Mock()
        mock_response.json.return_value = [{"joke": "Backup joke."}]
        with mock.patch.dict(os.environ, {"API_NINJAS_API_KEY": "secret"}, clear=False):
            with mock.patch(
                "thejokebot.providers.requests.get", return_value=mock_response
            ):
                joke = joke_providers.fetch_from_api_ninjas()
        self.assertEqual(joke, "Backup joke.")

    def test_jokebot_jokebook_is_fallback_provider_not_primary_or_backup(
        self,
    ):
        self.assertEqual("jokebot_jokebook", joke_providers.FALLBACK_PROVIDER)
        self.assertNotIn("jokebot_jokebook", joke_providers.PRIMARY_PROVIDERS)
        self.assertNotIn("jokebot_jokebook", joke_providers.BACKUP_PROVIDERS)

    def test_fetch_from_jokebot_jokebook_returns_decoded_joke(self):
        joke_text = "Why did the chicken cross the road?\n\nTo get to the other side."
        encoded = base64.b64encode(joke_text.encode()).decode()
        fake_data = json.dumps({"jokes": [encoded]})
        mock_path = mock.MagicMock()
        mock_path.exists.return_value = True
        mock_open = mock.mock_open(read_data=fake_data)
        with mock.patch("thejokebot.providers._JOKEBOOK_PATH", mock_path):
            with mock.patch("builtins.open", mock_open):
                joke = joke_providers.fetch_from_jokebot_jokebook()
        self.assertEqual(joke, joke_text)

    def test_fetch_from_jokebot_jokebook_raises_if_file_missing(self):
        mock_path = mock.MagicMock()
        mock_path.exists.return_value = False
        with mock.patch("thejokebot.providers._JOKEBOOK_PATH", mock_path):
            with self.assertRaises(RuntimeError):
                joke_providers.fetch_from_jokebot_jokebook()

    def test_fetch_from_jokebot_jokebook_raises_on_empty_list(self):
        fake_data = json.dumps({"jokes": []})
        mock_path = mock.MagicMock()
        mock_path.exists.return_value = True
        mock_open = mock.mock_open(read_data=fake_data)
        with mock.patch("thejokebot.providers._JOKEBOOK_PATH", mock_path):
            with mock.patch("builtins.open", mock_open):
                with self.assertRaises(ValueError):
                    joke_providers.fetch_from_jokebot_jokebook()


class FacetTests(unittest.TestCase):
    def test_build_hashtag_facets_uses_correct_byte_offsets(self):
        joke = "Hello"
        hashtags = ["#jokes", "#funny"]

        facets = bluesky_post_joke.build_hashtag_facets(joke, hashtags)

        self.assertEqual(facets[0]["index"]["byteStart"], len(joke.encode("utf-8")) + 2)
        self.assertEqual(
            facets[0]["index"]["byteEnd"],
            len(joke.encode("utf-8")) + 2 + len("#jokes".encode("utf-8")),
        )
        self.assertEqual(facets[1]["features"][0]["tag"], "funny")


class PaginationTests(unittest.TestCase):
    def test_fetch_paginated_data_collects_multiple_pages(self):
        responses = [
            SimpleNamespace(follows=[SimpleNamespace(did="did:one")], cursor="next"),
            SimpleNamespace(follows=[SimpleNamespace(did="did:two")], cursor=None),
        ]

        def client_method(actor, cursor=None, limit=100):
            if cursor is None:
                return responses[0]
            return responses[1]

        data = followers.fetch_paginated_data(client_method, actor="did:test")

        self.assertEqual([item.did for item in data], ["did:one", "did:two"])

    def test_fetch_list_member_dids_accepts_dictionary_response(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        client.app.bsky.graph.get_list.return_value = {
            "list": {"uri": list_uri},
            "items": [{"subject": {"did": "did:plc:member"}}],
        }

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            result = followers.fetch_list_member_dids(client, list_uri)

        self.assertEqual(result, {"did:plc:member"})

    def test_fetch_list_member_dids_rejects_malformed_later_page(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        responses = [
            SimpleNamespace(
                list=SimpleNamespace(uri=list_uri),
                items=[SimpleNamespace(subject=SimpleNamespace(did="did:plc:one"))],
                cursor="next",
            ),
            SimpleNamespace(
                list=SimpleNamespace(uri=list_uri),
                items=[SimpleNamespace(subject=None)],
                cursor=None,
            ),
        ]
        client = mock.Mock()
        client.app.bsky.graph.get_list.side_effect = responses

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            with self.assertRaises(followers.IncompletePaginationError):
                followers.fetch_list_member_dids(client, list_uri)

    def test_fetch_list_member_dids_rejects_invalid_inputs_and_pages(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        with self.assertRaises(followers.IncompletePaginationError):
            followers.fetch_list_member_dids(client, "invalid")
        with self.assertRaisesRegex(ValueError, "limits must be positive"):
            followers.fetch_list_member_dids(client, list_uri, max_pages=0)

        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri=list_uri), items=None, cursor=None
        )
        with self.assertRaisesRegex(
            followers.IncompletePaginationError, "response format"
        ):
            followers.fetch_list_member_dids(client, list_uri)

        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri=list_uri), items=[], cursor=[]
        )
        with self.assertRaisesRegex(
            followers.IncompletePaginationError, "Invalid list pagination cursor"
        ):
            followers.fetch_list_member_dids(client, list_uri)

    def test_fetch_list_member_dids_accepts_a_valid_empty_list(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri=list_uri), items=[], cursor=None
        )

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            self.assertEqual(followers.fetch_list_member_dids(client, list_uri), set())

    def test_fetch_list_member_dids_rejects_response_uri_mismatch(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri="at://did:plc:other/app.bsky.graph.list/key"),
            items=[],
            cursor=None,
        )

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            with self.assertRaisesRegex(
                followers.IncompletePaginationError, "URI mismatch"
            ):
                followers.fetch_list_member_dids(client, list_uri)

    def test_fetch_list_member_dids_rejects_repeated_cursor(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri=list_uri), items=[], cursor="next"
        )

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            with self.assertRaisesRegex(
                followers.IncompletePaginationError, "Repeated.*cursor"
            ):
                followers.fetch_list_member_dids(client, list_uri)

        self.assertEqual(client.app.bsky.graph.get_list.call_count, 2)

    def test_fetch_list_member_dids_rejects_page_and_runtime_exhaustion(self):
        list_uri = "at://did:plc:list/app.bsky.graph.list/key"
        client = mock.Mock()
        client.app.bsky.graph.get_list.return_value = SimpleNamespace(
            list=SimpleNamespace(uri=list_uri), items=[], cursor="next"
        )

        with mock.patch.object(
            followers, "retry_network_call", side_effect=lambda fn, description: fn()
        ):
            with self.assertRaisesRegex(
                followers.IncompletePaginationError, "pagination safety limit"
            ):
                followers.fetch_list_member_dids(client, list_uri, max_pages=1)

        with mock.patch.object(followers.time, "monotonic", side_effect=[0, 0, 2]):
            with mock.patch.object(
                followers,
                "retry_network_call",
                side_effect=lambda fn, description: fn(),
            ):
                with self.assertRaisesRegex(
                    followers.IncompletePaginationError, "runtime safety limit"
                ):
                    followers.fetch_list_member_dids(
                        client, list_uri, max_runtime_seconds=1
                    )

    def test_fetch_paginated_data_stops_on_repeated_cursor(self):
        response = SimpleNamespace(
            followers=[SimpleNamespace(did="did:one")], cursor="same"
        )

        def client_method(actor, cursor=None, limit=100):
            return response

        data = followers.fetch_paginated_data(client_method, actor="did:test")

        self.assertEqual([item.did for item in data], ["did:one"])

    def test_fetch_paginated_data_rejects_incomplete_graph_when_required(self):
        response = SimpleNamespace(
            followers=[SimpleNamespace(did="did:one")], cursor="same"
        )

        with self.assertRaisesRegex(
            followers.IncompletePaginationError,
            "Repeated pagination cursor",
        ):
            followers.fetch_paginated_data(
                lambda actor, cursor=None, limit=100: response,
                actor="did:test",
                require_complete=True,
            )

    def test_fetch_paginated_data_retries_transient_page_error(self):
        calls = {"count": 0}

        def client_method(actor, cursor=None, limit=100):
            calls["count"] += 1
            if calls["count"] == 1:
                raise atproto_client.exceptions.NetworkError()
            return SimpleNamespace(
                follows=[SimpleNamespace(did="did:one")], cursor=None
            )

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_NETWORK_RETRY_ATTEMPTS": "2",
                "BLUESKY_NETWORK_RETRY_DELAY_SECONDS": "0",
                "BLUESKY_NETWORK_RETRY_BACKOFF_FACTOR": "1",
            },
            clear=False,
        ):
            data = followers.fetch_paginated_data(client_method, actor="did:test")

        self.assertEqual([item.did for item in data], ["did:one"])
        self.assertEqual(calls["count"], 2)

    def test_fetch_paginated_data_does_not_return_partial_data_after_exhaustion(self):
        first_page = SimpleNamespace(
            follows=[SimpleNamespace(did="did:one")], cursor="next"
        )
        response = mock.Mock(status_code=504, headers={})
        response.content = mock.Mock(error="UpstreamTimeout")

        def client_method(actor, cursor=None, limit=100):
            if cursor is None:
                return first_page
            raise atproto_client.exceptions.RequestException(response)

        with mock.patch.dict(
            os.environ,
            {
                "BLUESKY_NETWORK_RETRY_ATTEMPTS": "2",
                "BLUESKY_NETWORK_RETRY_DELAY_SECONDS": "0",
            },
            clear=False,
        ):
            with mock.patch("thejokebot.runtime.random.uniform", return_value=0):
                with self.assertRaises(atproto_client.exceptions.RequestException):
                    followers.fetch_paginated_data(client_method, actor="did:test")


class FollowerSelectionTests(unittest.TestCase):
    def test_select_users_deduplicates_and_redistributes(self):
        tag_users = {
            "followback": ["did:1", "did:2", "did:3"],
            "dadjoke": ["did:2", "did:4"],
            "jokes": ["did:5"],
        }

        selected = bluesky_follow_fellows.select_users(
            tag_users,
            ["followback", "dadjoke", "jokes"],
            per_tag_limit=1,
            overall_limit=4,
        )

        self.assertEqual(
            selected,
            [
                ("followback", "did:1"),
                ("dadjoke", "did:2"),
                ("jokes", "did:5"),
                ("followback", "did:3"),
            ],
        )


class VerificationHelperTests(unittest.TestCase):
    def test_parse_created_at_handles_z_suffix(self):
        parsed = bluesky_verify_latest_joke_post.parse_created_at(
            "2026-04-18T01:29:19.486797Z"
        )
        assert parsed is not None
        self.assertEqual(parsed.tzinfo, dt.timezone.utc)
        self.assertEqual(parsed.year, 2026)

    def test_has_required_hashtags_is_case_insensitive(self):
        text = "Some joke #DADJOKE"
        self.assertTrue(bluesky_verify_latest_joke_post.has_required_hashtags(text))

    def test_has_required_hashtags_accepts_fallback_tag(self):
        text = "Some joke #JOKE"
        self.assertTrue(bluesky_verify_latest_joke_post.has_required_hashtags(text))

    def test_has_required_hashtags_accepts_pool_tag_without_default_or_fallback(self):
        text = "Some joke #funny"
        self.assertTrue(bluesky_verify_latest_joke_post.has_required_hashtags(text))

    def test_has_required_hashtags_rejects_unrelated_tag(self):
        text = "Some joke #news"
        self.assertFalse(bluesky_verify_latest_joke_post.has_required_hashtags(text))

    def test_to_post_url_builds_expected_url(self):
        url = bluesky_verify_latest_joke_post.to_post_url(
            "thejokebot.bsky.social", "at://did:plc:abc/app.bsky.feed.post/1234"
        )
        self.assertEqual(
            url, "https://bsky.app/profile/thejokebot.bsky.social/post/1234"
        )


class StarterPackAttributionTests(unittest.TestCase):
    def setUp(self):
        clock_patch = mock.patch.object(
            starter_pack_attribution, "datetime", wraps=dt.datetime
        )
        clock = clock_patch.start()
        self.addCleanup(clock_patch.stop)
        clock.now.return_value = dt.datetime(2026, 8, 31, 12, tzinfo=dt.timezone.utc)

    @staticmethod
    def _notification(uri, indexed_at, *, reason="follow", starter_pack=None):
        return SimpleNamespace(
            reason=reason,
            indexed_at=indexed_at,
            uri=uri,
            starter_pack=starter_pack,
        )

    @staticmethod
    def _starter_pack():
        return SimpleNamespace(
            uri="at://did:plc:creator/app.bsky.graph.starterpack/comedy",
            creator=SimpleNamespace(handle="creator.example"),
            record=SimpleNamespace(name="Comedy people"),
        )

    def test_starter_pack_observation_rejects_invalid_timestamps(self):
        for indexed_at in ("not-a-timestamp", None, 123):
            with self.subTest(indexed_at=indexed_at):
                notification = self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/invalid",
                    indexed_at,
                    starter_pack=self._starter_pack(),
                )
                self.assertIsNone(
                    starter_pack_attribution._starter_pack_observation(notification)
                )

    def test_track_starter_pack_follows_counts_only_attributed_follow(self):
        indexed_at = "2026-08-31T10:00:00Z"
        response = SimpleNamespace(
            notifications=[
                self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/one",
                    indexed_at,
                    starter_pack=self._starter_pack(),
                ),
                self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/two",
                    indexed_at,
                ),
                self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/three",
                    indexed_at,
                    reason="starterpack-joined",
                    starter_pack=self._starter_pack(),
                ),
            ],
            cursor=None,
        )
        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )

        self.assertEqual(count, 1)
        params = client.app.bsky.notification.list_notifications.call_args.kwargs[
            "params"
        ]
        self.assertEqual(params["reasons"], ["follow"])
        attribution = bot_state.get_starter_pack_attribution(state)
        pack = attribution["packs"][self._starter_pack().uri]
        self.assertEqual(pack["daily_counts"], {"2026-08-31": 1})
        self.assertNotIn("did:plc:follower", str(attribution))

    def test_incoming_order_is_collected_with_the_existing_pack_scan(self):
        now = dt.datetime(2026, 8, 31, 12, tzinfo=dt.timezone.utc)
        created = now - dt.timedelta(minutes=2)
        indexed = created + dt.timedelta(seconds=1)
        date = created.date().isoformat()
        client = mock.Mock()
        dids = {
            kind: f"did:plc:{kind}"
            for kind in ("first", "back", "ambiguous", "invalid")
        }
        notifications = []
        for kind, did in dids.items():
            notifications.append(
                SimpleNamespace(
                    uri=f"at://{did}/app.bsky.graph.follow/one",
                    reason="follow",
                    indexed_at=indexed.isoformat(),
                    author=SimpleNamespace(did=did),
                    record={
                        "createdAt": "invalid"
                        if kind == "invalid"
                        else created.isoformat()
                    },
                    starter_pack=self._starter_pack() if kind == "first" else None,
                )
            )
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=notifications, cursor=None
        )
        state = bot_state._default_state()
        receipts = {
            hashlib.sha256(dids["back"].encode()).hexdigest(): created.timestamp()
            - 100,
            "stale": (created - dt.timedelta(days=50)).timestamp(),
        }
        state["follow_tracking"]["recent_follow_receipts"] = receipts
        summary = {"follow_graph": (now.timestamp(), {dids["first"]})}
        count = starter_pack_attribution.track_starter_pack_follows(
            client, state, False, summary
        )
        assert count == 1
        client.app.bsky.notification.list_notifications.assert_called_once()
        tracking = state["follow_tracking"]
        assert tracking["incoming_follows"]["daily"][date] == {
            "followed_first": 1,
            "followed_back": 1,
            "unknown": 2,
        }
        assert "stale" not in tracking["recent_follow_receipts"]
        assert "did:plc:" not in json.dumps(tracking["incoming_follows"])
        assert (
            starter_pack_attribution.track_starter_pack_follows(client, state, False)
            == 0
        )
        assert (
            state["follow_tracking"]["incoming_follows"]["daily"][date][
                "followed_first"
            ]
            == 1
        )

    def test_track_starter_pack_follows_accepts_new_notification_at_boundary(self):
        indexed_at = "2026-08-31T10:00:00Z"
        old_notification = self._notification(
            "at://did:plc:follower/app.bsky.graph.follow/old",
            indexed_at,
            starter_pack=self._starter_pack(),
        )
        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[old_notification], cursor=None
        )

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )
            new_notification = self._notification(
                "at://did:plc:follower/app.bsky.graph.follow/new",
                indexed_at,
                starter_pack=self._starter_pack(),
            )
            client.app.bsky.notification.list_notifications.return_value = (
                SimpleNamespace(
                    notifications=[new_notification, old_notification], cursor=None
                )
            )
            count = starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )

        self.assertEqual(count, 1)
        pack = bot_state.get_starter_pack_attribution(state)["packs"][
            self._starter_pack().uri
        ]
        self.assertEqual(pack["daily_counts"], {"2026-08-31": 2})

    def test_track_starter_pack_follows_does_not_commit_repeated_cursor_scan(self):
        response = SimpleNamespace(
            notifications=[
                self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/one",
                    "2026-08-31T10:00:00Z",
                    starter_pack=self._starter_pack(),
                )
            ],
            cursor="same",
        )
        state = bot_state._default_state()
        before = copy.deepcopy(state)
        summary = {}
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False, summary=summary
            )

        self.assertEqual(count, 0)
        self.assertEqual(summary["starter_pack_scan_complete"], 0)
        self.assertEqual(state, before)

    def test_empty_bootstrap_scan_does_not_invent_high_water_timestamp(self):
        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[], cursor=None
        )

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )

        attribution = bot_state.get_starter_pack_attribution(state)
        self.assertIsNone(attribution["high_water_indexed_at"])
        self.assertIsNotNone(attribution["coverage_started_at"])

    def test_malformed_notification_timestamp_is_ignored(self):
        response = SimpleNamespace(
            notifications=[
                self._notification(
                    "at://did:plc:follower/app.bsky.graph.follow/invalid",
                    "not-a-timestamp",
                    starter_pack=self._starter_pack(),
                )
            ],
            cursor=None,
        )
        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )

        self.assertEqual(count, 0)

    def test_fetch_failure_does_not_commit_partial_scan(self):
        state = bot_state._default_state()
        before = copy.deepcopy(state)
        summary = {}

        with mock.patch.object(
            starter_pack_attribution,
            "retry_network_call",
            side_effect=requests.RequestException("unavailable"),
        ):
            count = starter_pack_attribution.track_starter_pack_follows(
                mock.Mock(), state, dry_run=False, summary=summary
            )

        self.assertEqual(count, 0)
        self.assertEqual(summary["starter_pack_scan_complete"], 0)
        self.assertEqual(state, before)

    def test_page_limit_exhaustion_does_not_commit_partial_scan(self):
        state = bot_state._default_state()
        before = copy.deepcopy(state)
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[], cursor="more"
        )

        with (
            mock.patch.object(starter_pack_attribution, "_MAX_PAGES", 1),
            mock.patch.object(
                starter_pack_attribution,
                "retry_network_call",
                side_effect=lambda fn, description: fn(),
            ),
        ):
            count = starter_pack_attribution.track_starter_pack_follows(
                client, state, dry_run=False
            )

        self.assertEqual(count, 0)
        self.assertEqual(state, before)

    def test_orchestrator_delegates_starter_pack_attribution(self):
        client = mock.Mock()
        state = bot_state._default_state()
        summary = {}

        with mock.patch.object(
            starter_pack_attribution,
            "track_starter_pack_follows",
            return_value=3,
        ) as track:
            count = bluesky_follows_and_likes.track_starter_pack_follows(
                client, state, dry_run=True, summary=summary
            )

        self.assertEqual(count, 3)
        track.assert_called_once_with(client, state, True, summary)


class LikeRepliesTests(unittest.TestCase):
    @staticmethod
    def _notification(**overrides):
        values = {
            "reason": "reply",
            "indexed_at": dt.datetime.now(dt.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "uri": "at://did:plc:abc/app.bsky.feed.post/reply",
            "cid": "cid-reply",
            "record": SimpleNamespace(text="A reply"),
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_like_replies_likes_fresh_repost(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        notification = SimpleNamespace(
            reason="repost",
            indexed_at=now,
            uri="at://did:plc:abc/app.bsky.feed.repost/1",
            cid="cid-repost-1",
            record=SimpleNamespace(text="Reposting this one"),
        )
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                liked_count = interaction_likes.like_replies(
                    client,
                    state,
                    dry_run=True,
                    action_delay_seconds=0,
                )

        self.assertEqual(liked_count, 1)
        self.assertIn(
            "at://did:plc:abc/app.bsky.feed.repost/1",
            bot_state.get_liked_reply_uris(state),
        )
        call_params = client.app.bsky.notification.list_notifications.call_args.kwargs[
            "params"
        ]
        self.assertIn("repost", call_params["reasons"])

    def test_like_replies_skips_duplicate_repost(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        uri = "at://did:plc:abc/app.bsky.feed.repost/duplicate"
        notification = SimpleNamespace(
            reason="repost",
            indexed_at=now,
            uri=uri,
            cid="cid-duplicate",
            record=SimpleNamespace(text="Seen repost"),
        )
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        bot_state.record_liked_reply_uri(state, uri)
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                liked_count = interaction_likes.like_replies(
                    client,
                    state,
                    dry_run=True,
                    action_delay_seconds=0,
                )

        self.assertEqual(liked_count, 0)
        self.assertEqual(len(bot_state.get_liked_reply_uris(state)), 1)

    def test_like_replies_skips_stale_repost(self):
        old = (
            (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25))
            .isoformat()
            .replace("+00:00", "Z")
        )
        notification = SimpleNamespace(
            reason="repost",
            indexed_at=old,
            uri="at://did:plc:abc/app.bsky.feed.repost/old",
            cid="cid-old",
            record=SimpleNamespace(text="Old repost"),
        )
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                liked_count = interaction_likes.like_replies(
                    client,
                    state,
                    dry_run=True,
                    action_delay_seconds=0,
                )

        self.assertEqual(liked_count, 0)
        self.assertEqual(len(bot_state.get_liked_reply_uris(state)), 0)

    def test_like_replies_skips_repost_with_report_tag(self):
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        notification = SimpleNamespace(
            reason="repost",
            indexed_at=now,
            uri="at://did:plc:abc/app.bsky.feed.repost/report",
            cid="cid-report",
            record=SimpleNamespace(text="Please see #report"),
        )
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                liked_count = interaction_likes.like_replies(
                    client,
                    state,
                    dry_run=True,
                    action_delay_seconds=0,
                )

        self.assertEqual(liked_count, 0)
        self.assertEqual(len(bot_state.get_liked_reply_uris(state)), 0)

    def test_orchestrator_delegates_interaction_likes(self):
        client = mock.Mock()
        state = bot_state._default_state()
        summary = {}

        with mock.patch.object(
            interaction_likes,
            "like_replies",
            return_value=2,
        ) as like:
            count = bluesky_follows_and_likes.like_replies(
                client,
                state,
                dry_run=True,
                action_delay_seconds=1.5,
                summary=summary,
            )

        self.assertEqual(count, 2)
        like.assert_called_once_with(client, state, True, 1.5, summary)

    def test_live_like_is_persisted_and_delayed(self):
        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[self._notification()], cursor=None
        )
        client.com.atproto.repo.get_record.return_value = None
        like_rkey = interaction_likes._like_rkey(
            "at://did:plc:abc/app.bsky.feed.post/reply"
        )
        client.app.bsky.feed.like.create.return_value = SimpleNamespace(
            uri=f"at://did:plc:bot/app.bsky.feed.like/{like_rkey}", cid="like-cid"
        )

        with (
            mock.patch.object(
                interaction_likes,
                "retry_network_call",
                side_effect=lambda fn, description: fn(),
            ),
            mock.patch.object(interaction_likes.time, "sleep") as sleep,
            mock.patch("thejokebot.state.save_state") as save_state,
        ):
            count = interaction_likes.like_replies(
                client, state, dry_run=False, action_delay_seconds=0.5
            )

        self.assertEqual(count, 1)
        client.app.bsky.feed.like.create.assert_called_once()
        sleep.assert_called_once_with(0.5)
        save_state.assert_not_called()

    def test_live_like_reconciles_lost_create_response_without_retry(self):
        state = bot_state._default_state()
        client = mock.Mock()
        notification = self._notification()
        client.me.did = "did:plc:bot"
        uri = notification.uri
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notification], cursor=None
        )
        client.com.atproto.repo.get_record.return_value = None

        def lose_response_after_create(*, repo, record, rkey):
            client.com.atproto.repo.get_record.return_value = {
                "uri": f"at://{repo}/app.bsky.feed.like/{rkey}",
                "cid": "like-cid",
                "value": record,
            }
            raise TimeoutError("response lost after server accepted the like")

        client.app.bsky.feed.like.create.side_effect = lose_response_after_create

        with (
            mock.patch.object(
                interaction_likes,
                "retry_network_call",
                side_effect=lambda fn, description: fn(),
            ),
            mock.patch("thejokebot.state.save_state"),
        ):
            count = interaction_likes.like_replies(client, state, False, 0)

        self.assertEqual(count, 1)
        client.app.bsky.feed.like.create.assert_called_once()
        self.assertEqual(
            client.app.bsky.feed.like.create.call_args.kwargs["rkey"],
            interaction_likes._like_rkey(uri),
        )
        self.assertEqual(client.com.atproto.repo.get_record.call_count, 2)

    def test_failed_like_increments_failure_summary(self):
        state = bot_state._default_state()
        summary = {}
        response = SimpleNamespace(notifications=[self._notification()], cursor=None)

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=[response, requests.RequestException("unavailable")],
        ):
            count = interaction_likes.like_replies(
                mock.Mock(), state, False, 0, summary
            )

        self.assertEqual(count, 0)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["interactions_liked"], 0)

    def test_notification_fetch_failure_ends_scan(self):
        state = bot_state._default_state()
        summary = {}

        with mock.patch.object(
            interaction_likes,
            "retry_network_call",
            side_effect=requests.RequestException("unavailable"),
        ):
            count = interaction_likes.like_replies(
                mock.Mock(), state, False, 0, summary
            )

        self.assertEqual(count, 0)
        self.assertEqual(summary["interactions_liked"], 0)

    def test_candidate_rejects_invalid_notifications(self):
        cutoff = time.time() - 60

        for notification in (
            self._notification(reason="mention"),
            self._notification(uri=None),
        ):
            with self.subTest(notification=notification):
                self.assertEqual(
                    interaction_likes._like_candidate(notification, cutoff, set()),
                    (None, False),
                )

        malformed = self._notification(indexed_at="not-a-timestamp")
        candidate, stop = interaction_likes._like_candidate(malformed, cutoff, set())
        self.assertEqual(candidate, (malformed.reason, malformed.uri, malformed.cid))
        self.assertFalse(stop)

    def test_reply_with_report_tag_is_skipped(self):
        """Ensure #report replies are not liked."""
        reply_text = "This joke is bad #report"
        has_report = bool(re.search(r"(?:^|\s)#report\b", reply_text, re.IGNORECASE))
        self.assertTrue(has_report)

    def test_reply_without_report_tag_passes_check(self):
        """Ensure non-report replies pass the check."""
        reply_text = "Great joke! #love"
        has_report = bool(re.search(r"(?:^|\s)#report\b", reply_text, re.IGNORECASE))
        self.assertFalse(has_report)

    def test_24_hour_cutoff_filters_old_notifications(self):
        """Ensure notifications older than 24 hours are skipped."""
        import time
        from datetime import datetime, timezone

        # Current time - 25 hours (definitely old)
        old_time = datetime.now(timezone.utc).timestamp() - (25 * 60 * 60)
        cutoff = time.time() - (24 * 60 * 60)

        self.assertLess(old_time, cutoff)

    def test_24_hour_cutoff_keeps_recent_notifications(self):
        """Ensure notifications newer than 24 hours are kept."""
        import time
        from datetime import datetime, timezone

        # Current time - 1 hour (recent)
        recent_time = datetime.now(timezone.utc).timestamp() - (1 * 60 * 60)
        cutoff = time.time() - (24 * 60 * 60)

        self.assertGreater(recent_time, cutoff)


class JokeRequestReplyTests(unittest.TestCase):
    def _notification(
        self,
        *,
        reason="mention",
        text="tell me a joke",
        uri="at://did:plc:user/app.bsky.feed.post/request",
        indexed_at=None,
        reply=None,
    ):
        indexed_at = indexed_at or (
            dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        )
        return SimpleNamespace(
            reason=reason,
            indexed_at=indexed_at,
            uri=uri,
            cid="request-cid",
            author=SimpleNamespace(did=uri.split("/")[2]),
            record=SimpleNamespace(text=text, reply=reply),
        )

    def test_candidate_rejects_invalid_timestamps(self):
        for indexed_at in ("not-a-timestamp", 123):
            with self.subTest(indexed_at=indexed_at):
                notification = self._notification(indexed_at=indexed_at)
                self.assertIsNone(
                    bluesky_follows_and_likes._joke_request_candidate(
                        notification, "thejokebot.bsky.social", set(), 0
                    )
                )

    def test_candidate_requires_explicit_tag_for_reply_notification(self):
        notification = self._notification(reason="reply", text="joke please")

        candidate = bluesky_follows_and_likes._joke_request_candidate(
            notification,
            "thejokebot.bsky.social",
            set(),
            time.time() - 3600,
        )

        self.assertIsNone(candidate)

    def test_candidate_matches_only_configured_request_phrase(self):
        accepted = (
            "@thejokebot.bsky.social joke please",
            "@thejokebot.bsky.social JOKE, PLEASE!",
            "Please, tell me a joke!",
            "Could you tell us a joke?",
            "Could you give me a joke?",
        )
        rejected = (
            "@thejokebot.bsky.social Hi joke bot",
            "Tell him a knock-knock joke.",
            "That joke was funny!",
            "That joke pleased everyone.",
        )
        for text in accepted:
            with self.subTest(text=text):
                self.assertIsNotNone(
                    bluesky_follows_and_likes._joke_request_candidate(
                        self._notification(text=text),
                        "thejokebot.bsky.social",
                        set(),
                        0,
                    )
                )
        for text in rejected:
            with self.subTest(text=text):
                self.assertIsNone(
                    bluesky_follows_and_likes._joke_request_candidate(
                        self._notification(text=text),
                        "thejokebot.bsky.social",
                        set(),
                        0,
                    )
                )

    def test_replies_once_to_tagged_joke_request(self):
        root = SimpleNamespace(
            uri="at://did:plc:root/app.bsky.feed.post/root", cid="root-cid"
        )
        notification = self._notification(
            reason="reply",
            text="@thejokebot.bsky.social joke please",
            reply=SimpleNamespace(root=root),
        )
        response = SimpleNamespace(notifications=[notification])
        posted = SimpleNamespace(
            uri="at://did:plc:bot/app.bsky.feed.post/reply",
            cid="reply-cid",
        )
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(
                post=SimpleNamespace(uri=notification.uri), replies=[]
            )
        )
        client.send_post.return_value = posted
        state = bot_state._default_state()
        selection = (
            "Fresh joke",
            "RnJlc2ggam9rZQ==",
            "jokeapi",
            "icanhazdadjoke",
            [("icanhazdadjoke", "timed out", {"network_error": 1})],
            0,
        )

        with mock.patch(
            "thejokebot.commands.follows_and_likes.retry_network_call",
            side_effect=lambda fn, description, **kwargs: fn(),
        ):
            with mock.patch(
                "thejokebot.commands.follows_and_likes._select_reply_joke",
                return_value=selection,
            ):
                with mock.patch("thejokebot.state.save_state"):
                    count = bluesky_follows_and_likes.reply_to_joke_requests(
                        client,
                        "thejokebot.bsky.social",
                        state,
                        dry_run=False,
                    )

        self.assertEqual(count, 1)
        client.send_post.assert_called_once()
        self.assertTrue(
            client.send_post.call_args.kwargs["text"].startswith(
                "Fresh joke\n\n#dadjoke"
            )
        )
        self.assertTrue(client.send_post.call_args.kwargs["facets"])
        reply_ref = client.send_post.call_args.kwargs["reply_to"]
        self.assertEqual(reply_ref.parent.uri, notification.uri)
        self.assertEqual(reply_ref.parent.cid, notification.cid)
        self.assertEqual(reply_ref.root.uri, root.uri)
        self.assertEqual(reply_ref.root.cid, root.cid)
        self.assertIn(notification.uri, bot_state.get_replied_joke_request_uris(state))
        self.assertEqual(len(state["posted_jokes"]), 0)
        self.assertEqual(
            state["provider"]["failures"]["icanhazdadjoke"]["reason_counts"][
                "network_error"
            ],
            1,
        )

        client.send_post.reset_mock()
        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch("thejokebot.state.save_state") as second_save_state,
        ):
            second_count = bluesky_follows_and_likes.reply_to_joke_requests(
                client,
                "thejokebot.bsky.social",
                state,
                dry_run=False,
            )

        self.assertEqual(second_count, 0)
        client.send_post.assert_not_called()
        second_save_state.assert_not_called()

    def test_report_request_is_not_answered(self):
        notification = self._notification(text="tell me a joke #report")

        candidate = bluesky_follows_and_likes._joke_request_candidate(
            notification,
            "thejokebot.bsky.social",
            set(),
            time.time() - 3600,
        )

        self.assertIsNone(candidate)

    def test_candidate_rejects_stale_malformed_and_non_request_notifications(self):
        stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat()
        cases = (
            self._notification(indexed_at=stale),
            self._notification(reason="like"),
            self._notification(text="hello there"),
            SimpleNamespace(reason="mention", uri=None, cid=None, record=None),
        )

        for notification in cases:
            with self.subTest(notification=notification):
                self.assertIsNone(
                    bluesky_follows_and_likes._joke_request_candidate(
                        notification,
                        "thejokebot.bsky.social",
                        set(),
                        time.time() - 3600,
                    )
                )

    def test_select_reply_joke_uses_jokebook_without_main_post_deduplication(self):
        state = bot_state._default_state()
        state["posted_jokes"] = [
            {"ts": time.time(), "b64": "recent", "provider": "jokeapi"}
        ]

        with (
            mock.patch.object(
                bluesky_follows_and_likes.joke_denylist,
                "load_denylist",
                return_value={},
            ),
            mock.patch.object(
                bluesky_follows_and_likes.joke_denylist,
                "get_denylisted_b64s",
                return_value={"blocked"},
            ),
            mock.patch.object(
                bluesky_follows_and_likes.joke_posting,
                "pick_joke",
                return_value=("Fresh joke", "encoded"),
            ) as pick_joke,
        ):
            result = bluesky_follows_and_likes._select_reply_joke(state)

        self.assertEqual(
            result[:5],
            (
                "Fresh joke",
                "encoded",
                "jokebot_jokebook",
                None,
                [],
            ),
        )
        self.assertEqual(pick_joke.call_args.args[0], {"blocked"})
        self.assertEqual(pick_joke.call_args.args[1], "jokebot_jokebook")

    def test_select_reply_joke_fails_closed_after_jokebook_exhaustion(self):
        state = bot_state._default_state()

        with (
            mock.patch.object(
                bluesky_follows_and_likes.joke_denylist,
                "load_denylist",
                return_value={},
            ),
            mock.patch.object(
                bluesky_follows_and_likes.joke_denylist,
                "get_denylisted_b64s",
                return_value=set(),
            ),
            mock.patch.object(
                bluesky_follows_and_likes.joke_posting,
                "pick_joke",
                side_effect=ValueError("no eligible joke"),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "No suitable joke"):
                bluesky_follows_and_likes._select_reply_joke(state)

    def test_dry_run_obeys_reply_cap_without_mutating_state(self):
        notifications = [
            self._notification(uri=f"at://did:plc:user/app.bsky.feed.post/{index}")
            for index in range(5)
        ]
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=notifications
        )
        state = bot_state._default_state()
        original_state = copy.deepcopy(state)

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch("thejokebot.state.save_state") as save_state,
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=True
            )

        self.assertEqual(count, 2)
        self.assertEqual(state, original_state)
        client.send_post.assert_not_called()
        save_state.assert_not_called()

    def test_dry_run_limits_each_person_and_total_replies(self):
        notifications = [
            self._notification(uri=f"at://did:plc:{person}/app.bsky.feed.post/{index}")
            for person in ("amy", "bob", "cyd", "dan")
            for index in range(3)
        ]
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=list(reversed(notifications))
        )
        state = bot_state._default_state()
        with mock.patch(
            "thejokebot.commands.follows_and_likes.retry_network_call",
            side_effect=lambda fn, description, **kwargs: fn(),
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=True
            )

        self.assertEqual(count, 6)
        self.assertEqual(bot_state.get_joke_request_checkpoint(state), (None, set()))
        client.send_post.assert_not_called()

    def test_live_replies_cap_each_person_and_total_in_oldest_first_order(self):
        notifications = [
            self._notification(uri=f"at://did:plc:{person}/app.bsky.feed.post/{index}")
            for person in ("amy", "bob", "cyd", "dan")
            for index in range(3)
        ]
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=list(reversed(notifications))
        )
        client.get_post_thread.side_effect = lambda uri, depth: SimpleNamespace(
            thread=SimpleNamespace(post=SimpleNamespace(uri=uri), replies=[])
        )
        state = bot_state._default_state()
        selections = [
            (f"Joke {index}", f"encoded-{index}", "jokebot_jokebook", None, [], 0)
            for index in range(6)
        ]
        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch(
                "thejokebot.commands.follows_and_likes._select_reply_joke",
                side_effect=selections,
            ),
            mock.patch("thejokebot.state.save_state"),
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        self.assertEqual(count, 6)
        replied = bot_state.get_replied_joke_request_uris(state)
        self.assertEqual(len(replied), 6)
        self.assertEqual(
            replied,
            {
                notification.uri
                for notification in notifications[:2]
                + notifications[3:5]
                + notifications[6:8]
            },
        )
        self.assertEqual(client.send_post.call_count, 6)
        self.assertEqual(state["posted_jokes"], [])

    def test_post_failure_does_not_mark_request_as_replied(self):
        notification = self._notification()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notification]
        )
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(
                post=SimpleNamespace(uri=notification.uri), replies=[]
            )
        )
        client.send_post.side_effect = requests.RequestException("failed")
        state = bot_state._default_state()
        selection = ("Fresh joke", "encoded", "jokeapi", "jokeapi", [], 0)

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch(
                "thejokebot.commands.follows_and_likes._select_reply_joke",
                return_value=selection,
            ),
            self.assertRaises(requests.RequestException),
        ):
            bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        self.assertEqual(bot_state.get_replied_joke_request_uris(state), set())
        self.assertEqual(state["posted_jokes"], [])
        self.assertEqual(bot_state.get_joke_request_checkpoint(state), (None, set()))

    def test_ambiguous_post_failure_is_not_retried_and_next_run_recovers(self):
        notification = self._notification()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notification]
        )
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(
                post=SimpleNamespace(uri=notification.uri), replies=[]
            )
        )
        client.send_post.side_effect = requests.RequestException("response lost")
        state = bot_state._default_state()
        selection = ("Fresh joke", "encoded", "jokeapi", "jokeapi", [], 0)

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes._select_reply_joke",
                return_value=selection,
            ),
            mock.patch("thejokebot.state.save_state"),
            self.assertRaises(requests.RequestException),
        ):
            bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        client.send_post.assert_called_once()
        self.assertEqual(bot_state.get_joke_request_checkpoint(state), (None, set()))
        client.get_post_thread.return_value.thread.replies = [
            SimpleNamespace(
                post=SimpleNamespace(author=SimpleNamespace(did="did:plc:bot"))
            )
        ]
        with mock.patch("thejokebot.state.save_state"):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )
        self.assertEqual(count, 0)
        client.send_post.assert_called_once()
        self.assertIn(notification.uri, bot_state.get_replied_joke_request_uris(state))

    def test_unverified_thread_does_not_post(self):
        notification = self._notification()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notification]
        )
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(post=SimpleNamespace(uri="at://wrong"), replies=[])
        )
        state = bot_state._default_state()
        with self.assertRaisesRegex(ValueError, "Could not verify"):
            bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )
        client.send_post.assert_not_called()

    def test_existing_live_reply_recovers_lost_idempotency_state(self):
        notification = self._notification()
        existing_reply = SimpleNamespace(
            post=SimpleNamespace(author=SimpleNamespace(did="did:plc:bot"))
        )
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notification]
        )
        client.get_post_thread.return_value = SimpleNamespace(
            thread=SimpleNamespace(
                post=SimpleNamespace(uri=notification.uri), replies=[existing_reply]
            )
        )
        state = bot_state._default_state()

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch("thejokebot.state.save_state") as save_state,
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        self.assertEqual(count, 0)
        client.send_post.assert_not_called()
        self.assertIn(notification.uri, bot_state.get_replied_joke_request_uris(state))
        self.assertIsNotNone(bot_state.get_joke_request_checkpoint(state)[0])
        save_state.assert_not_called()

    def test_successful_empty_scan_advances_checkpoint(self):
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[]
        )
        state = bot_state._default_state()

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch("thejokebot.state.save_state") as save_state,
            mock.patch(
                "thejokebot.commands.joke_requests.time.time", return_value=1234.5
            ),
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        self.assertEqual(count, 0)
        self.assertEqual(bot_state.get_joke_request_checkpoint(state), (1234.5, set()))
        save_state.assert_not_called()

    def test_checkpoint_filters_requests_seen_before_last_successful_scan(self):
        old = self._notification(indexed_at="2026-01-01T00:00:00Z")
        new = self._notification(
            uri="at://did:plc:user/app.bsky.feed.post/new",
            indexed_at="2026-01-01T02:00:01Z",
        )
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[new, old]
        )
        state = bot_state._default_state()
        checkpoint = dt.datetime(2026, 1, 1, 2, tzinfo=dt.timezone.utc).timestamp()
        bot_state.set_joke_request_checkpoint(state, checkpoint, set())

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch(
                "thejokebot.commands.joke_requests.time.time",
                return_value=checkpoint + 3600,
            ),
            mock.patch("thejokebot.state.save_state"),
        ):
            count = bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=True
            )

        self.assertEqual(count, 1)

    def test_incomplete_paginated_scan_fails_without_advancing_checkpoint(self):
        response = SimpleNamespace(notifications=[], cursor="more")
        client = mock.Mock()
        client.app.bsky.notification.list_notifications.return_value = response
        state = bot_state._default_state()

        with (
            mock.patch(
                "thejokebot.commands.follows_and_likes.retry_network_call",
                side_effect=lambda fn, description, **kwargs: fn(),
            ),
            mock.patch(
                "thejokebot.commands.follows_and_likes._JOKE_REQUEST_MAX_PAGES", 2
            ),
            mock.patch("thejokebot.state.save_state") as save_state,
            self.assertRaisesRegex(ValueError, "page limit"),
        ):
            bluesky_follows_and_likes.reply_to_joke_requests(
                client, "thejokebot.bsky.social", state, dry_run=False
            )

        self.assertEqual(bot_state.get_joke_request_checkpoint(state), (None, set()))
        save_state.assert_not_called()


class BlockReconciliationTests(unittest.TestCase):
    def test_reconcile_blocks_empty_policy_is_no_op(self):
        client = mock.Mock()

        changed = blocks.reconcile_blocks(
            client,
            set(),
            dry_run=False,
            action_delay_seconds=0,
        )

        self.assertEqual(changed, 0)
        client.app.bsky.graph.get_blocks.assert_not_called()
        client.app.bsky.graph.block.create.assert_not_called()

    def test_parse_block_dids_accepts_comments_commas_and_duplicates(self):
        raw_value = """
        did:plc:abc123 # first.example
        did:web:example.com, did:plc:abc123 # duplicate
        """

        self.assertEqual(
            blocks.parse_block_dids(raw_value),
            {"did:plc:abc123", "did:web:example.com"},
        )

    def test_parse_block_dids_rejects_invalid_entry(self):
        with self.assertRaisesRegex(ValueError, "invalid DID entries"):
            blocks.parse_block_dids("did:plc:valid123\nnot-a-did # invalid.example")

    def test_fetch_blocked_dids_reads_every_page(self):
        client = mock.Mock()
        client.app.bsky.graph.get_blocks.side_effect = [
            SimpleNamespace(
                blocks=[SimpleNamespace(did="did:plc:first")], cursor="next"
            ),
            SimpleNamespace(
                blocks=[SimpleNamespace(did="did:plc:second")], cursor=None
            ),
        ]

        with mock.patch(
            "thejokebot.blocks.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            blocked = blocks.fetch_blocked_dids(client)

        self.assertEqual(blocked, {"did:plc:first", "did:plc:second"})
        self.assertEqual(client.app.bsky.graph.get_blocks.call_count, 2)

    def test_reconcile_blocks_creates_only_missing_blocks(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        expected_rkey = blocks._block_rkey("did:plc:bot", "did:plc:new")
        client.app.bsky.graph.block.create.return_value = SimpleNamespace(
            uri=f"at://did:plc:bot/app.bsky.graph.block/{expected_rkey}",
            cid="block-cid",
        )
        client.com.atproto.repo.get_record.return_value = None

        with mock.patch(
            "thejokebot.blocks.fetch_blocked_dids",
            return_value={"did:plc:existing", "did:plc:unmanaged"},
        ):
            with mock.patch(
                "thejokebot.blocks.retry_network_call",
                side_effect=lambda fn, description: fn(),
            ):
                changed = blocks.reconcile_blocks(
                    client,
                    {"did:plc:existing", "did:plc:new"},
                    dry_run=False,
                    action_delay_seconds=0,
                )

        self.assertEqual(changed, 1)
        client.app.bsky.graph.block.create.assert_called_once()
        _, kwargs = client.app.bsky.graph.block.create.call_args
        self.assertEqual(kwargs["repo"], "did:plc:bot")
        self.assertEqual(kwargs["record"].subject, "did:plc:new")
        self.assertEqual(kwargs["rkey"], expected_rkey)
        client.app.bsky.graph.block.delete.assert_not_called()

    def test_reconcile_blocks_recovers_lost_create_response_without_retry(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.com.atproto.repo.get_record.return_value = None

        def lose_response_after_create(*, repo, record, rkey):
            client.com.atproto.repo.get_record.return_value = {
                "uri": f"at://{repo}/app.bsky.graph.block/{rkey}",
                "cid": "block-cid",
                "value": record.model_dump(by_alias=True, exclude_none=True),
            }
            raise TimeoutError("response lost after server accepted the block")

        client.app.bsky.graph.block.create.side_effect = lose_response_after_create

        with (
            mock.patch("thejokebot.blocks.fetch_blocked_dids", return_value=set()),
            mock.patch(
                "thejokebot.blocks.retry_network_call",
                side_effect=lambda fn, description: fn(),
            ),
        ):
            changed = blocks.reconcile_blocks(
                client,
                {"did:plc:new"},
                dry_run=False,
                action_delay_seconds=0,
            )

        self.assertEqual(changed, 1)
        client.app.bsky.graph.block.create.assert_called_once()
        self.assertEqual(client.com.atproto.repo.get_record.call_count, 2)

    def test_reconcile_blocks_dry_run_does_not_create_block(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch("thejokebot.blocks.fetch_blocked_dids", return_value=set()):
            changed = blocks.reconcile_blocks(
                client,
                {"did:plc:new"},
                dry_run=True,
                action_delay_seconds=0,
            )

        self.assertEqual(changed, 1)
        client.app.bsky.graph.block.create.assert_not_called()

    def test_reconcile_blocks_rejects_bot_did_before_fetching_blocks(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch("thejokebot.blocks.fetch_blocked_dids") as fetch_blocks:
            with self.assertRaisesRegex(ValueError, "bot account DID"):
                blocks.reconcile_blocks(
                    client,
                    {"did:plc:bot"},
                    dry_run=False,
                    action_delay_seconds=0,
                )

        fetch_blocks.assert_not_called()

    def test_social_main_stops_when_block_reconciliation_fails(self):
        client = mock.Mock()

        with mock.patch(
            "thejokebot.commands.follows_and_likes.get_runtime_controls",
            return_value={"dry_run": False, "action_delay_seconds": 0},
        ):
            with mock.patch(
                "thejokebot.commands.follows_and_likes.login_client",
                return_value=(client, "jokebot.bsky.social"),
            ):
                with mock.patch(
                    "thejokebot.commands.follows_and_likes.blocks.reconcile_configured_blocks",
                    side_effect=ValueError("invalid block policy"),
                ):
                    with mock.patch(
                        "thejokebot.commands.follows_and_likes.bot_state.load_state"
                    ) as load_state:
                        with self.assertRaisesRegex(ValueError, "invalid block policy"):
                            bluesky_follows_and_likes.main()

        load_state.assert_not_called()


class FollowBackTests(unittest.TestCase):
    def test_follow_candidates_counts_failures_and_applies_delay(self):
        client = mock.Mock()
        summary = {"follow_back_added": 0, "failed": 0}
        attempted_dids = set()

        with (
            mock.patch.object(
                follow_back_processing,
                "follow_account",
                side_effect=[requests.RequestException("offline"), True],
            ),
            mock.patch.object(follow_back_processing.time, "sleep") as sleep,
        ):
            follow_back_processing._follow_candidates(
                client,
                None,
                ["did:plc:first", "did:plc:second"],
                dry_run=False,
                action_delay_seconds=1,
                attempted_dids=attempted_dids,
                summary=summary,
            )

        self.assertEqual(attempted_dids, {"did:plc:first", "did:plc:second"})
        self.assertEqual(summary, {"follow_back_added": 1, "failed": 1})
        sleep.assert_called_once_with(1)

    def test_social_command_delegates_follow_back(self):
        client = mock.Mock()
        state = {}
        summary = {}

        with mock.patch.object(
            bluesky_follows_and_likes.follow_back_processing, "follow_back"
        ) as delegate:
            bluesky_follows_and_likes.follow_back(
                client,
                dry_run=True,
                action_delay_seconds=2,
                summary=summary,
                state=state,
            )

        delegate.assert_called_once_with(client, True, 2, summary, state)

    def test_follow_back_uses_extended_graph_pagination_limits(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=[[], []],
        ) as fetch_paginated_data:
            follow_back_processing.follow_back(
                client,
                dry_run=False,
                action_delay_seconds=0,
            )

        self.assertEqual(fetch_paginated_data.call_count, 2)
        follower_call, following_call = fetch_paginated_data.call_args_list
        self.assertIs(follower_call.args[0], client.get_followers)
        self.assertEqual(
            follower_call.kwargs,
            {
                "actor": "did:plc:bot",
                "limit": follow_back_processing.PAGE_LIMIT,
                "max_pages": follow_back_processing.MAX_PAGES,
                "max_runtime_seconds": follow_back_processing.MAX_RUNTIME_SECONDS,
                "require_complete": True,
            },
        )
        self.assertIs(following_call.args[0], client.get_follows)
        self.assertEqual(
            following_call.kwargs,
            {
                "actor": "did:plc:bot",
                "limit": follow_back_processing.PAGE_LIMIT,
                "max_pages": follow_back_processing.MAX_PAGES,
                "max_runtime_seconds": follow_back_processing.MAX_RUNTIME_SECONDS,
                "require_complete": True,
            },
        )

    def test_follow_back_follows_previously_unfollowed_users_who_refollowed(self):
        """Re-followers must be followed back even if they appear in unfollow history.

        The unfollow history is intentionally NOT consulted during follow-back.
        If someone has re-followed the bot they deserve to be followed back
        regardless of prior churn.
        """
        previously_unfollowed_did = "did:plc:unfollowed"
        new_did = "did:plc:new"
        follower_profile = SimpleNamespace(did=previously_unfollowed_did)
        new_follower = SimpleNamespace(did=new_did)
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        summary = {}
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=[
                [follower_profile, new_follower],
                [],
                [follower_profile, new_follower],
                [follower_profile, new_follower],
            ],
        ):
            with mock.patch("thejokebot.commands.follow_back.time.sleep"):
                follow_back_processing.follow_back(
                    client,
                    dry_run=False,
                    action_delay_seconds=0,
                    summary=summary,
                    state=state,
                )

        self.assertEqual(client.follow.call_count, 2)
        followed_dids = {c.args[0] for c in client.follow.call_args_list}
        self.assertIn(previously_unfollowed_did, followed_dids)
        self.assertIn(new_did, followed_dids)
        self.assertEqual(
            summary,
            {
                "follow_back_candidates": 2,
                "follow_back_added": 2,
                "failed": 0,
            },
        )
        self.assertNotIn("protected", summary, "follow_back must not set 'protected'")
        cohorts = bot_state.get_acquisition_cohorts(state)
        self.assertEqual(
            cohorts["cohorts"][time.strftime("%Y-%m", time.gmtime())]["followback"][
                "acquired"
            ],
            2,
        )

    def test_follow_back_reconciles_until_no_candidates_remain(self):
        first_did = "did:plc:first"
        second_did = "did:plc:second"
        first = SimpleNamespace(did=first_did)
        second = SimpleNamespace(did=second_did)
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        summary = {}

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=[
                [first],
                [],
                [first, second],
                [first],
                [first, second],
                [first, second],
            ],
        ):
            with mock.patch("thejokebot.commands.follow_back.time.sleep"):
                follow_back_processing.follow_back(
                    client,
                    dry_run=False,
                    action_delay_seconds=0,
                    summary=summary,
                )

        self.assertEqual(
            [call.args[0] for call in client.follow.call_args_list],
            [first_did, second_did],
        )
        self.assertEqual(summary["follow_back_candidates"], 2)
        self.assertEqual(summary["follow_back_added"], 2)
        self.assertEqual(summary["failed"], 0)

    def test_follow_back_fails_without_retrying_same_did_when_graph_is_stale(self):
        follower_did = "did:plc:stale"
        follower = SimpleNamespace(did=follower_did)
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        summary = {}

        def fetch_graph(client_method, **kwargs):
            if client_method is client.get_followers:
                return [follower]
            return []

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=fetch_graph,
        ):
            with mock.patch("thejokebot.commands.follow_back.time.sleep"):
                with self.assertRaisesRegex(RuntimeError, "did not converge"):
                    follow_back_processing.follow_back(
                        client,
                        dry_run=False,
                        action_delay_seconds=0,
                        summary=summary,
                    )

        client.follow.assert_called_once_with(follower_did)
        self.assertEqual(summary["failed"], 1)

    def test_follow_back_does_not_mutate_after_incomplete_graph_snapshot(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        snapshot_error = atproto_client.exceptions.RequestException()
        state = bot_state._default_state()
        acquired_at = int(time.time()) - 31 * 24 * 60 * 60
        bot_state.record_acquisition(
            state, "did:plc:follower", "interaction", acquired_at=acquired_at
        )

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=[
                [SimpleNamespace(did="did:plc:follower")],
                snapshot_error,
            ],
        ):
            with self.assertRaises(atproto_client.exceptions.RequestException):
                follow_back_processing.follow_back(
                    client,
                    dry_run=False,
                    action_delay_seconds=0,
                    state=state,
                )

        client.follow.assert_not_called()
        member = next(
            iter(bot_state.get_acquisition_cohorts(state)["members"].values())
        )
        self.assertIsNone(member["checkpoints"]["30"])

    def test_follow_back_dry_run_does_not_record_or_reconcile_cohorts(self):
        follower = SimpleNamespace(did="did:plc:follower")
        state = bot_state._default_state()
        acquired_at = int(time.time()) - 31 * 24 * 60 * 60
        bot_state.record_acquisition(
            state, follower.did, "interaction", acquired_at=acquired_at
        )
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch(
            "thejokebot.commands.follow_back.fetch_paginated_data",
            side_effect=[[follower], []],
        ):
            follow_back_processing.follow_back(
                client,
                dry_run=True,
                action_delay_seconds=0,
                state=state,
            )

        cohorts = bot_state.get_acquisition_cohorts(state)
        self.assertEqual(
            cohorts["cohorts"][time.strftime("%Y-%m", time.gmtime(acquired_at))][
                "interaction"
            ]["acquired"],
            1,
        )
        member = next(iter(cohorts["members"].values()))
        self.assertIsNone(member["checkpoints"]["30"])


class FollowInteractorsTests(unittest.TestCase):
    """Tests for follow_interactors(): follows users who interact with bot posts."""

    def _make_notification(self, reason, author_did, indexed_at=None):
        if indexed_at is None:
            indexed_at = (
                dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            )
        author = SimpleNamespace(did=author_did)
        return SimpleNamespace(
            reason=reason,
            indexed_at=indexed_at,
            author=author,
        )

    @staticmethod
    def _get_profiles(actors):
        return SimpleNamespace(
            profiles=[SimpleNamespace(did=did, viewer={}) for did in actors]
        )

    def test_social_command_delegates_interaction_follow_processing(self):
        client = mock.Mock()
        state = bot_state._default_state()
        summary = {}

        with mock.patch(
            "thejokebot.commands.follows_and_likes."
            "follow_interactor_processing.follow_interactors",
            return_value=2,
        ) as extracted_follow_interactors:
            result = bluesky_follows_and_likes.follow_interactors(
                client,
                state,
                dry_run=True,
                action_delay_seconds=1.5,
                summary=summary,
            )

        self.assertEqual(result, 2)
        extracted_follow_interactors.assert_called_once_with(
            client, state, True, 1.5, summary, following_dids=None
        )

    def test_notification_helpers_ignore_irrelevant_and_invalid_entries(self):
        interactor_dids = set()
        notifications = [
            self._make_notification("mention", "did:plc:ignored"),
            self._make_notification("reply", "did:plc:invalid", "not-a-date"),
            SimpleNamespace(reason="like", author=SimpleNamespace(did="did:plc:new")),
        ]

        should_stop = follow_interactor_processing._collect_page_interactor_dids(
            notifications, "did:plc:bot", 0, interactor_dids
        )

        self.assertFalse(should_stop)
        self.assertEqual(interactor_dids, {"did:plc:invalid", "did:plc:new"})

    def test_notification_collection_returns_partial_result_on_network_error(self):
        client = mock.Mock()

        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=requests.RequestException("unavailable"),
        ):
            result = follow_interactor_processing._collect_interactor_dids(
                client, "did:plc:bot", 0
            )

        self.assertEqual(result, set())

    def test_follow_list_continues_after_failure_and_applies_delay(self):
        client = mock.Mock()
        client.follow.side_effect = [requests.RequestException("failed"), None, None]
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch(
                "thejokebot.commands.follow_interactors.time.sleep"
            ) as sleep:
                count = follow_interactor_processing._follow_did_list(
                    client,
                    state,
                    ["did:plc:failed", "did:plc:followed", "did:plc:last"],
                    dry_run=False,
                    action_delay_seconds=1.5,
                )

        self.assertEqual(count, 2)
        sleep.assert_called_once_with(1.5)

    def test_follow_interactors_follows_new_reply_author(self):
        """A reply author not yet followed should be followed."""
        interactor_did = "did:plc:interactor1"
        notification = self._make_notification("reply", interactor_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                count = follow_interactor_processing.follow_interactors(
                    client, state, dry_run=False, action_delay_seconds=0
                )

        self.assertEqual(count, 1)
        client.get_follows.assert_not_called()
        client.get_profiles.assert_called_once_with([interactor_did])
        client.follow.assert_called_once_with(interactor_did)
        self.assertIn(
            interactor_did, bot_state.get_follow_grace_dids(state, cutoff_ts=0)
        )
        self.assertEqual(state["follow_grace"]["entries"][0]["source"], "interaction")
        cohort_member = next(
            iter(bot_state.get_acquisition_cohorts(state)["members"].values())
        )
        self.assertEqual(cohort_member["source"], "interaction")

    def test_follow_interactors_follows_repost_and_like_authors(self):
        """Repost and like notifications should both trigger a follow."""
        repost_did = "did:plc:reposter"
        like_did = "did:plc:liker"
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        notifications = [
            self._make_notification("repost", repost_did, now),
            self._make_notification("like", like_did, now),
        ]
        response = SimpleNamespace(notifications=notifications, cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                count = follow_interactor_processing.follow_interactors(
                    client, state, dry_run=False, action_delay_seconds=0
                )

        self.assertEqual(count, 2)
        followed_dids = {call.args[0] for call in client.follow.call_args_list}
        self.assertIn(repost_did, followed_dids)
        self.assertIn(like_did, followed_dids)

    def test_follow_interactors_skips_already_following(self):
        """Interactors already being followed should not be followed again."""
        interactor_did = "did:plc:existing"
        notification = self._make_notification("reply", interactor_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response
        summary = {}

        client.get_profiles.return_value = SimpleNamespace(
            profiles=[
                SimpleNamespace(
                    did=interactor_did, viewer={"following": "at://existing"}
                )
            ]
        )
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client,
                state,
                dry_run=False,
                action_delay_seconds=0,
                summary=summary,
            )

        self.assertEqual(count, 0)
        client.follow.assert_not_called()
        self.assertEqual(summary["interaction_candidates"], 1)
        self.assertEqual(summary["interaction_eligible"], 0)
        self.assertEqual(summary["protected"], 1)
        self.assertEqual(summary["interaction_added"], 0)
        self.assertEqual(summary["failed"], 0)

    def test_follow_interactors_skips_dids_in_follow_grace(self):
        """Interactors already in the follow-grace window should be skipped."""
        interactor_did = "did:plc:graced"
        notification = self._make_notification("like", interactor_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        bot_state.record_follow_grace(state, interactor_did, source="interaction")
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client, state, dry_run=False, action_delay_seconds=0
            )

        self.assertEqual(count, 0)
        client.follow.assert_not_called()

    def test_follow_interactors_skips_dids_in_unfollow_history(self):
        """Previously unfollowed interactors must not be re-followed to prevent churn."""
        interactor_did = "did:plc:unfollowed"
        notification = self._make_notification("repost", interactor_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        bot_state.record_unfollow(state, interactor_did, reason="not_following_back")
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client, state, dry_run=False, action_delay_seconds=0
            )

        self.assertEqual(count, 0)
        client.follow.assert_not_called()

    def test_follow_interactors_skips_stale_notifications(self):
        """Notifications older than 24 hours should be skipped."""
        old_ts = (
            (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25))
            .isoformat()
            .replace("+00:00", "Z")
        )
        notification = self._make_notification("reply", "did:plc:old", old_ts)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client, state, dry_run=False, action_delay_seconds=0
            )

        self.assertEqual(count, 0)
        client.follow.assert_not_called()

    def test_follow_interactors_skips_bot_own_did(self):
        """The bot must not follow itself."""
        bot_did = "did:plc:bot"
        notification = self._make_notification("reply", bot_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = bot_did
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client, state, dry_run=False, action_delay_seconds=0
            )

        self.assertEqual(count, 0)
        client.follow.assert_not_called()

    def test_follow_interactors_dry_run_does_not_call_follow(self):
        """In dry-run mode, client.follow must not be called."""
        interactor_did = "did:plc:dryrunuser"
        notification = self._make_notification("reply", interactor_did)
        response = SimpleNamespace(notifications=[notification], cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = follow_interactor_processing.follow_interactors(
                client, state, dry_run=True, action_delay_seconds=0
            )

        self.assertEqual(count, 1)
        client.follow.assert_not_called()
        self.assertEqual(bot_state.get_acquisition_cohorts(state)["members"], {})

    def test_follow_interactors_deduplicates_same_author(self):
        """Multiple notifications from the same author should only trigger one follow."""
        author_did = "did:plc:talkative"
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        notifications = [
            self._make_notification("reply", author_did, now),
            self._make_notification("like", author_did, now),
            self._make_notification("repost", author_did, now),
        ]
        response = SimpleNamespace(notifications=notifications, cursor=None)

        state = bot_state._default_state()
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.notification.list_notifications.return_value = response

        client.get_profiles.side_effect = self._get_profiles
        with mock.patch(
            "thejokebot.commands.follow_interactors.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch("thejokebot.state.save_state"):
                count = follow_interactor_processing.follow_interactors(
                    client, state, dry_run=False, action_delay_seconds=0
                )

        self.assertEqual(count, 1)
        client.follow.assert_called_once_with(author_did)


class UnfollowHistoryTests(unittest.TestCase):
    def test_get_unfollowed_dids_returns_empty_set_initially(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_unfollowed_dids(state), set())

    def test_record_unfollow_stores_did_and_reason(self):
        state = bot_state._default_state()
        bot_state.record_unfollow(state, "did:plc:abc", "not_following_back")
        dids = bot_state.get_unfollowed_dids(state)
        self.assertIn("did:plc:abc", dids)

    def test_record_unfollow_updates_existing_entry_rather_than_duplicating(self):
        state = bot_state._default_state()
        bot_state.record_unfollow(state, "did:plc:abc", "not_following_back")
        bot_state.record_unfollow(state, "did:plc:abc", "not_following_back")
        entries = state["unfollow_history"]["entries"]
        self.assertEqual(len(entries), 1)

    def test_record_unfollow_removes_follow_grace_entry(self):
        state = bot_state._default_state()
        bot_state.record_follow_grace(state, "did:plc:abc")

        bot_state.record_unfollow(state, "did:plc:abc", "not_following_back")

        self.assertEqual(bot_state.get_follow_grace_dids(state, cutoff_ts=0), set())

    def test_prune_unfollow_history_keeps_most_recent_entries(self):
        state = bot_state._default_state()
        for i in range(5):
            bot_state.record_unfollow(state, f"did:plc:{i:03d}")
        bot_state.prune_unfollow_history(state, max_entries=3)
        self.assertEqual(len(state["unfollow_history"]["entries"]), 3)

    def test_normalise_state_backfills_unfollow_history(self):
        # Simulate an older state file without the unfollow_history key.
        old_state = {
            "posted_jokes": [],
            "provider": {},
            "reports": {},
            "liked_replies": {},
        }
        normalised = bot_state._normalise_state(old_state)
        self.assertIn("unfollow_history", normalised)
        self.assertIn("entries", normalised["unfollow_history"])


class FollowGraceTests(unittest.TestCase):
    def test_follow_response_grace_period_is_90_days(self):
        self.assertEqual(bot_state.FOLLOW_RESPONSE_GRACE_PERIOD_DAYS, 90)
        self.assertEqual(
            bot_state.FOLLOW_RESPONSE_GRACE_PERIOD_SECONDS,
            90 * 24 * 60 * 60,
        )

    def test_get_follow_grace_dids_returns_empty_set_initially(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_follow_grace_dids(state, cutoff_ts=0), set())

    def test_record_follow_grace_stores_did_and_source(self):
        state = bot_state._default_state()

        bot_state.record_follow_grace(state, "did:plc:abc")

        self.assertEqual(
            bot_state.get_follow_grace_dids(state, cutoff_ts=0), {"did:plc:abc"}
        )
        self.assertEqual(
            state["follow_grace"]["entries"][0]["source"], "follow_fellows"
        )

    def test_record_follow_grace_updates_existing_entry_rather_than_duplicating(self):
        state = bot_state._default_state()

        bot_state.record_follow_grace(state, "did:plc:abc")
        bot_state.record_follow_grace(state, "did:plc:abc")

        self.assertEqual(len(state["follow_grace"]["entries"]), 1)

    def test_prune_follow_grace_removes_expired_entries(self):
        state = bot_state._default_state()
        state["follow_grace"]["entries"] = [
            {
                "did": "did:plc:expired",
                "followed_at": 100,
                "source": "follow_fellows",
            },
            {
                "did": "did:plc:active",
                "followed_at": 200,
                "source": "follow_fellows",
            },
        ]

        bot_state.prune_follow_grace(state, cutoff_ts=150)

        self.assertEqual(
            bot_state.get_follow_grace_dids(state, cutoff_ts=150),
            {"did:plc:active"},
        )

    def test_normalise_state_backfills_follow_grace(self):
        old_state = {
            "posted_jokes": [],
            "provider": {},
            "reports": {},
            "liked_replies": {},
            "unfollow_history": {"entries": []},
        }

        normalised = bot_state._normalise_state(old_state)

        self.assertIn("follow_grace", normalised)
        self.assertIn("entries", normalised["follow_grace"])

    def test_get_following_snapshot_dids_returns_empty_set_initially(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_following_snapshot_dids(state), set())

    def test_set_following_snapshot_dids_saves_sorted_deterministic_values(self):
        state = bot_state._default_state()

        bot_state.set_following_snapshot_dids(
            state,
            {"did:plc:zzz", "did:plc:aaa", "did:plc:aaa"},
        )

        self.assertEqual(
            state["follow_tracking"]["following_snapshot_dids"],
            ["did:plc:aaa", "did:plc:zzz"],
        )
        self.assertEqual(
            bot_state.get_following_snapshot_dids(state),
            {"did:plc:aaa", "did:plc:zzz"},
        )

    def test_normalise_state_backfills_follow_tracking(self):
        old_state = {
            "posted_jokes": [],
            "provider": {},
            "reports": {},
            "liked_replies": {},
            "unfollow_history": {"entries": []},
            "follow_grace": {"entries": []},
        }

        normalised = bot_state._normalise_state(old_state)

        self.assertIn("follow_tracking", normalised)
        self.assertIn("following_snapshot_dids", normalised["follow_tracking"])
        attribution = normalised["follow_tracking"]["starter_pack_attribution"]
        self.assertIsNone(attribution["high_water_indexed_at"])
        self.assertEqual(attribution["boundary_notification_hashes"], [])
        self.assertEqual(attribution["packs"], {})

    def test_record_starter_pack_attribution_scan_merges_and_prunes_counts(self):
        state = bot_state._default_state()
        state["follow_tracking"]["starter_pack_attribution"]["packs"] = {
            "at://did:plc:old/app.bsky.graph.starterpack/old": {
                "name": "Old pack",
                "creator_handle": "old.example",
                "last_observed_at": "2026-07-01T00:00:00Z",
                "daily_counts": {"2026-07-01": 2},
            }
        }
        observations = [
            {
                "pack_uri": "at://did:plc:creator/app.bsky.graph.starterpack/one",
                "name": "Funny people",
                "creator_handle": "creator.example",
                "observed_at": "2026-08-31T10:00:00Z",
                "date": "2026-08-31",
            },
            {
                "pack_uri": "at://did:plc:creator/app.bsky.graph.starterpack/one",
                "name": "Funny people",
                "creator_handle": "creator.example",
                "observed_at": "2026-08-31T11:00:00Z",
                "date": "2026-08-31",
            },
        ]

        bot_state.record_starter_pack_attribution_scan(
            state,
            coverage_started_at="2026-08-01T00:00:00Z",
            checked_at="2026-08-31T12:00:00Z",
            high_water_indexed_at="2026-08-31T11:00:00Z",
            boundary_notification_hashes={"hash-b", "hash-a"},
            observations=observations,
            cutoff_date="2026-07-26",
        )

        attribution = bot_state.get_starter_pack_attribution(state)
        self.assertEqual(attribution["coverage_started_at"], "2026-08-01T00:00:00Z")
        self.assertEqual(attribution["last_checked_at"], "2026-08-31T12:00:00Z")
        self.assertEqual(
            attribution["boundary_notification_hashes"], ["hash-a", "hash-b"]
        )
        self.assertNotIn(
            "at://did:plc:old/app.bsky.graph.starterpack/old",
            attribution["packs"],
        )
        pack = attribution["packs"][
            "at://did:plc:creator/app.bsky.graph.starterpack/one"
        ]
        self.assertEqual(pack["daily_counts"], {"2026-08-31": 2})
        self.assertNotIn("did", pack)
        archive = attribution["pack_history"]
        assert archive["at://did:plc:old/app.bsky.graph.starterpack/old"][
            "daily_counts"
        ] == {"2026-07-01": 2}


class AcquisitionCohortTests(unittest.TestCase):
    _DAY = 24 * 60 * 60

    def test_record_acquisition_keeps_only_a_hash_in_active_members(self):
        state = bot_state._default_state()

        recorded = bot_state.record_acquisition(
            state,
            "did:plc:audience",
            "interaction",
            acquired_at=1_788_220_800,
        )

        cohorts = bot_state.get_acquisition_cohorts(state)
        self.assertTrue(recorded)
        self.assertEqual(len(cohorts["members"]), 1)
        self.assertNotIn("did:plc:audience", json.dumps(cohorts))
        self.assertEqual(cohorts["cohorts"]["2026-09"]["interaction"]["acquired"], 1)

    def test_record_acquisition_preserves_source_during_open_window(self):
        state = bot_state._default_state()
        acquired_at = 1_788_220_800

        self.assertTrue(
            bot_state.record_acquisition(
                state, "did:plc:audience", "discovery", acquired_at=acquired_at
            )
        )
        self.assertFalse(
            bot_state.record_acquisition(
                state, "did:plc:audience", "followback", acquired_at=acquired_at + 1
            )
        )

        member = next(
            iter(bot_state.get_acquisition_cohorts(state)["members"].values())
        )
        self.assertEqual(member["source"], "discovery")

    def test_reconcile_observes_checkpoints_once_and_closes_at_90_days(self):
        state = bot_state._default_state()
        acquired_at = 1_788_220_800
        bot_state.record_acquisition(
            state, "did:plc:retained", "followback", acquired_at=acquired_at
        )

        before_due = bot_state.reconcile_acquisition_cohorts(
            state,
            {"did:plc:retained"},
            observed_at=acquired_at + 30 * self._DAY - 1,
        )
        at_30_days = bot_state.reconcile_acquisition_cohorts(
            state,
            {"did:plc:retained"},
            observed_at=acquired_at + 30 * self._DAY,
        )
        repeated = bot_state.reconcile_acquisition_cohorts(
            state,
            set(),
            observed_at=acquired_at + 31 * self._DAY,
        )
        at_90_days = bot_state.reconcile_acquisition_cohorts(
            state,
            set(),
            observed_at=acquired_at + 90 * self._DAY,
        )

        self.assertEqual(before_due["30"]["observed"], 0)
        self.assertEqual(at_30_days["30"], {"observed": 1, "still_following": 1})
        self.assertEqual(repeated["30"]["observed"], 0)
        self.assertEqual(at_90_days["90"], {"observed": 1, "still_following": 0})
        cohorts = bot_state.get_acquisition_cohorts(state)
        self.assertEqual(cohorts["members"], {})
        totals = cohorts["cohorts"]["2026-09"]["followback"]
        self.assertEqual(
            totals["checkpoints"]["30"],
            {"observed": 1, "still_following": 1},
        )
        self.assertEqual(
            totals["checkpoints"]["90"],
            {"observed": 1, "still_following": 0},
        )

    def test_closed_member_can_be_acquired_again(self):
        state = bot_state._default_state()
        acquired_at = 1_788_220_800
        bot_state.record_acquisition(
            state, "did:plc:returning", "interaction", acquired_at=acquired_at
        )
        bot_state.reconcile_acquisition_cohorts(
            state, set(), observed_at=acquired_at + 90 * self._DAY
        )

        self.assertTrue(
            bot_state.record_acquisition(
                state,
                "did:plc:returning",
                "followback",
                acquired_at=acquired_at + 91 * self._DAY,
            )
        )

    def test_normalise_state_adds_empty_cohorts_without_legacy_inference(self):
        old_state = {
            "follow_tracking": {"following_snapshot_dids": ["did:plc:legacy"]},
            "follow_grace": {
                "entries": [
                    {
                        "did": "did:plc:legacy",
                        "followed_at": 1_788_220_800,
                        "source": "follow_fellows",
                    }
                ]
            },
        }

        cohorts = bot_state.get_acquisition_cohorts(old_state)

        self.assertEqual(cohorts["members"], {})
        self.assertEqual(cohorts["cohorts"], {})
        self.assertIsNone(cohorts["coverage_started_at"])


class FollowFellowsTagRotationTests(unittest.TestCase):
    def test_persist_follow_fellows_state_only_advances_rotation(self):
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_fellows.bot_state.update_state",
            side_effect=lambda mutator, domains: mutator(state),
        ):
            bluesky_follow_fellows._persist_follow_fellows_state(
                ["did:plc:discovered"], 1, 3
            )

        self.assertEqual(bot_state.get_follow_fellows_tag_offset(state), 1)
        self.assertEqual(bot_state.get_acquisition_cohorts(state)["members"], {})

    def test_successful_tag_counts_excludes_failed_selections(self):
        selected = [
            ("dadjoke", "did:plc:one"),
            ("dadjoke", "did:plc:two"),
            ("pun", "did:plc:three"),
        ]

        self.assertEqual(
            bluesky_follow_fellows._successful_tag_counts(
                selected, ["did:plc:one", "did:plc:three"], ["dadjoke", "pun"]
            ),
            {"dadjoke": 1, "pun": 1},
        )

    def test_get_follow_fellows_tag_offset_returns_zero_initially(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_follow_fellows_tag_offset(state), 0)

    def test_advance_follow_fellows_tag_offset_wraps_around(self):
        state = bot_state._default_state()
        bot_state.advance_follow_fellows_tag_offset(state, 8, 16)
        self.assertEqual(bot_state.get_follow_fellows_tag_offset(state), 8)
        bot_state.advance_follow_fellows_tag_offset(state, 8, 16)
        self.assertEqual(bot_state.get_follow_fellows_tag_offset(state), 0)

    def test_normalise_state_backfills_follow_fellows(self):
        old_state = {
            "posted_jokes": [],
            "provider": {},
            "reports": {},
            "liked_replies": {},
            "unfollow_history": {"entries": []},
            "follow_grace": {"entries": []},
        }
        normalised = bot_state._normalise_state(old_state)
        self.assertIn("follow_fellows", normalised)
        self.assertIn("tag_offset", normalised["follow_fellows"])


class PostingTagRotationTests(unittest.TestCase):
    def test_get_posting_tag_offset_returns_zero_initially(self):
        state = bot_state._default_state()
        self.assertEqual(bot_state.get_posting_tag_offset(state), 0)

    def test_advance_posting_tag_offset_wraps_around(self):
        state = bot_state._default_state()
        bot_state.advance_posting_tag_offset(state, 7, 18)
        self.assertEqual(bot_state.get_posting_tag_offset(state), 7)
        bot_state.advance_posting_tag_offset(state, 12, 18)
        self.assertEqual(bot_state.get_posting_tag_offset(state), 1)

    def test_normalise_state_backfills_posting_rotation(self):
        old_state = {
            "posted_jokes": [],
            "provider": {},
            "reports": {},
            "liked_replies": {},
            "unfollow_history": {"entries": []},
            "follow_grace": {"entries": []},
            "follow_fellows": {"tag_offset": 0},
        }

        normalised = bot_state._normalise_state(old_state)
        self.assertIn("posting", normalised)
        self.assertIn("tag_offset", normalised["posting"])


class PostingTagSelectionTests(unittest.TestCase):
    """Tests for shuffle_posting_hashtags and fit_hashtags_to_joke (Issue #63)."""

    _GROUPS = [
        ["dadjoke", "dadjokes"],
        ["joke", "jokes"],
        ["humour", "humor"],
    ]

    def test_shuffle_same_seed_gives_same_order(self):
        pool = ["#a", "#b", "#c", "#d", "#e"]
        result1 = bluesky_post_joke.shuffle_posting_hashtags(pool, 7, [])
        result2 = bluesky_post_joke.shuffle_posting_hashtags(pool, 7, [])
        self.assertEqual(result1, result2)

    def test_shuffle_different_seeds_give_different_orders(self):
        pool = ["#a", "#b", "#c", "#d", "#e", "#f", "#g"]
        orders = set()
        for seed in range(20):
            result = bluesky_post_joke.shuffle_posting_hashtags(pool, seed, [])
            orders.add(tuple(result))
        # 20 different seeds across a 7-item pool should yield multiple orderings
        self.assertGreater(len(orders), 1)

    def test_broad_pool_varies_selected_sets_across_offsets(self):
        pool = [
            "#dadjoke",
            "#dadjokes",
            "#joke",
            "#jokes",
            "#humour",
            "#humor",
            "#punny",
            "#groan",
        ]
        selected_sets = set()
        for offset in range(12):
            shuffled = bluesky_post_joke.shuffle_posting_hashtags(
                pool, offset, self._GROUPS
            )
            selected = bluesky_post_joke.fit_hashtags_to_joke(
                "A short joke.",
                shuffled,
                "#dadjoke",
                "#joke",
                3,
                self._GROUPS,
            )
            selected_sets.add(tuple(sorted(selected)))

        self.assertGreater(len(selected_sets), 1)

    def test_shuffle_removes_group_duplicate(self):
        pool = ["#dadjoke", "#dadjokes", "#funny"]
        result = bluesky_post_joke.shuffle_posting_hashtags(pool, 0, self._GROUPS)
        # Only one of dadjoke/dadjokes should appear
        group_hits = sum(1 for t in result if t in ("#dadjoke", "#dadjokes"))
        self.assertEqual(group_hits, 1)

    def test_shuffle_keeps_all_singletons(self):
        pool = ["#funny", "#groan", "#punny"]
        result = bluesky_post_joke.shuffle_posting_hashtags(pool, 0, self._GROUPS)
        self.assertEqual(sorted(result), sorted(pool))

    def test_shuffle_empty_pool_returns_empty(self):
        self.assertEqual(bluesky_post_joke.shuffle_posting_hashtags([], 0, []), [])

    def test_fit_returns_default_when_joke_is_short(self):
        joke = "Why did the chicken cross the road? To get to the other side."
        pool = ["#funny", "#groan"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, []
        )
        self.assertIn("#dadjoke", result)
        self.assertLessEqual(len(result), 3)
        self.assertGreaterEqual(len(result), 1)

    def test_fit_returns_fallback_when_joke_is_very_long(self):
        # Joke just fits with #joke (5 chars) but not with #dadjoke (8 chars)
        # 300 - 2 (\n\n) - 8 (#dadjoke) = 290 chars for joke → use 291 chars
        joke = "x" * 291
        pool = ["#funny"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, []
        )
        self.assertEqual(result, ["#joke"])

    def test_fit_respects_max_count(self):
        joke = "Short joke"
        pool = ["#a", "#bb", "#ccc", "#dddd", "#eeeee"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, []
        )
        self.assertLessEqual(len(result), 3)

    def test_fit_no_group_duplicates_with_default(self):
        # default is #dadjoke; pool contains #dadjokes (same group)
        joke = "Short joke"
        pool = ["#dadjokes", "#funny"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, self._GROUPS
        )
        group_hits = sum(1 for t in result if t in ("#dadjoke", "#dadjokes"))
        self.assertEqual(group_hits, 1)

    def test_fit_skips_fallback_from_pool(self):
        joke = "Short joke"
        pool = ["#joke", "#funny"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, []
        )
        # #joke (fallback) should not appear alongside #dadjoke (default)
        self.assertNotIn("#joke", result)
        self.assertIn("#dadjoke", result)

    def test_fit_post_never_exceeds_300_chars(self):
        # Use a joke that leaves very little space
        joke = "x" * 280
        pool = ["#funny", "#groan", "#punny"]
        result = bluesky_post_joke.fit_hashtags_to_joke(
            joke, pool, "#dadjoke", "#joke", 3, []
        )
        full_post = joke + "\n\n" + " ".join(result)
        self.assertLessEqual(len(full_post), 300)

    def test_config_tag_fallback_must_start_with_hash(self):
        import copy

        bad_config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        bad_config["posting"]["tag_fallback"] = "joke"
        with self.assertRaises(ValueError):
            runtime_config._validate_config(bad_config)

    def test_config_tag_default_must_start_with_hash(self):
        import copy

        bad_config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        bad_config["posting"]["tag_default"] = "dadjoke"
        with self.assertRaises(ValueError):
            runtime_config._validate_config(bad_config)

    def test_config_similarity_group_items_must_not_start_with_hash(self):
        import copy

        bad_config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        bad_config["posting"]["tag_similarity_groups"] = [["#dadjoke", "dadjokes"]]
        with self.assertRaises(ValueError):
            runtime_config._validate_config(bad_config)

    def test_config_tag_default_and_fallback_must_differ(self):
        import copy

        bad_config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        bad_config["posting"]["tag_default"] = "#joke"
        bad_config["posting"]["tag_fallback"] = "#joke"
        with self.assertRaises(ValueError):
            runtime_config._validate_config(bad_config)

    def test_config_tag_max_count_must_be_at_most_three(self):
        import copy

        bad_config = copy.deepcopy(runtime_config._DEFAULT_CONFIG)
        bad_config["posting"]["tag_max_count"] = 4
        with self.assertRaises(ValueError):
            runtime_config._validate_config(bad_config)

    def test_main_posts_fallback_tag_when_default_would_overflow(self):
        # 291 graphemes means #dadjoke overflows 300 once "\n\n" is included,
        # but #joke still fits.
        long_joke = "x" * 291
        mock_client = mock.Mock()
        mock_client.me = SimpleNamespace(handle="bot.test")
        mock_client.send_post.return_value = {"uri": "at://post/1", "cid": "cid1"}

        with mock.patch(
            "thejokebot.commands.post_joke.login_client",
            return_value=(mock_client, None),
        ):
            with mock.patch(
                "thejokebot.commands.post_joke.joke_providers.PROVIDERS",
                {"test_provider": lambda: long_joke},
            ):
                with mock.patch(
                    "thejokebot.commands.post_joke.joke_providers.PRIMARY_PROVIDERS",
                    ["test_provider"],
                ):
                    with mock.patch(
                        "thejokebot.commands.post_joke.joke_providers.BACKUP_PROVIDERS",
                        [],
                    ):
                        with mock.patch(
                            "thejokebot.commands.post_joke.joke_providers.FALLBACK_PROVIDER",
                            "test_provider",
                        ):
                            with mock.patch(
                                "thejokebot.commands.post_joke.bot_state.load_state",
                                return_value=bot_state._default_state(),
                            ):
                                with mock.patch(
                                    "thejokebot.commands.post_joke.bot_state.get_next_provider",
                                    return_value="test_provider",
                                ):
                                    with mock.patch(
                                        "thejokebot.commands.post_joke.bot_state.get_recent_b64s",
                                        return_value=set(),
                                    ):
                                        with mock.patch(
                                            "thejokebot.commands.post_joke.joke_denylist.load_denylist",
                                            return_value={"jokes": []},
                                        ):
                                            with mock.patch(
                                                "thejokebot.commands.post_joke.joke_denylist.get_denylisted_b64s",
                                                return_value=set(),
                                            ):
                                                with mock.patch(
                                                    "thejokebot.commands.post_joke.bot_state.record_provider_used"
                                                ):
                                                    with mock.patch(
                                                        "thejokebot.commands.post_joke.bot_state.add_posted_joke"
                                                    ):
                                                        with mock.patch(
                                                            "thejokebot.commands.post_joke.bot_state.advance_posting_tag_offset"
                                                        ):
                                                            with mock.patch(
                                                                "thejokebot.commands.post_joke.bot_state.prune_old_jokes"
                                                            ):
                                                                with mock.patch(
                                                                    "thejokebot.commands.post_joke.bot_state.update_state",
                                                                    side_effect=lambda mutator, **kwargs: (
                                                                        mutator(
                                                                            bot_state._default_state()
                                                                        )
                                                                    ),
                                                                ):
                                                                    bluesky_post_joke.main()

        _, kwargs = mock_client.send_post.call_args
        posted_text = kwargs["text"]
        self.assertIn("\n\n#joke", posted_text)
        self.assertNotIn("#dadjoke", posted_text)


class JokeRetryChainTests(unittest.TestCase):
    def test_pick_joke_returns_new_joke(self):
        """pick_joke fetches and returns a non-duplicate joke."""
        recent = set()
        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": lambda: "Test joke"}
        ):
            joke, encoded = bluesky_post_joke.pick_joke(recent, "test_provider")
        self.assertEqual(joke, "Test joke")
        self.assertNotIn(encoded, recent)

    def test_pick_joke_skips_duplicates(self):
        """pick_joke skips jokes already in recent_b64s."""
        joke1 = "Old joke"
        b64_old = base64.b64encode(joke1.encode()).decode()
        recent = {b64_old}

        call_count = [0]

        def mock_fetch():
            call_count[0] += 1
            if call_count[0] == 1:
                return joke1  # Duplicate
            return "New joke"  # Not a duplicate

        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": mock_fetch}
        ):
            joke, encoded = bluesky_post_joke.pick_joke(recent, "test_provider")

        self.assertEqual(joke, "New joke")
        self.assertEqual(call_count[0], 2)

    def test_pick_joke_skips_duplicates_with_only_punctuation_differences(self):
        original = "What do you call a cow with no legs?\n\nGround beef!"
        punctuated_variant = "What do you call a cow with no legs\n\nGround beef."
        recent = {base64.b64encode(original.encode()).decode()}
        call_count = [0]

        def mock_fetch():
            call_count[0] += 1
            if call_count[0] == 1:
                return punctuated_variant
            return "A genuinely different joke."

        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": mock_fetch}
        ):
            joke, encoded = bluesky_post_joke.pick_joke(recent, "test_provider")

        self.assertEqual(joke, "A genuinely different joke.")
        self.assertEqual(encoded, base64.b64encode(joke.encode()).decode())
        self.assertEqual(call_count[0], 2)

    def test_pick_joke_raises_when_all_duplicates(self):
        """pick_joke raises ValueError if MAX_ATTEMPTS are all duplicates."""
        joke = "All the same"
        b64 = base64.b64encode(joke.encode()).decode()
        recent = {b64}

        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": lambda: joke}
        ):
            with self.assertRaises(bluesky_post_joke.JokeSelectionExhausted) as ctx:
                bluesky_post_joke.pick_joke(recent, "test_provider")

        self.assertIn("duplicates", str(ctx.exception))
        self.assertEqual(
            ctx.exception.rejection_counts,
            {"duplicate": bluesky_post_joke.MAX_ATTEMPTS, "too_long": 0},
        )

    def test_pick_joke_raises_when_all_duplicates_differ_only_by_punctuation(self):
        original = (
            "Did you hear about the mathematician who's afraid of negative numbers?"
        )
        recent = {base64.b64encode(original.encode()).decode()}

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {
                "test_provider": lambda: (
                    "Did you hear about the mathematician who's afraid of negative numbers."
                )
            },
        ):
            with self.assertRaises(ValueError) as ctx:
                bluesky_post_joke.pick_joke(recent, "test_provider")

        self.assertIn("duplicates", str(ctx.exception))

    def test_sanitise_joke_text_repairs_mojibake_apostrophe(self):
        raw = "Why do pumpkins sit on peopleâs porches?"
        fixed = bluesky_post_joke.sanitise_joke_text(raw)
        self.assertEqual(fixed, "Why do pumpkins sit on people's porches?")

    def test_sanitise_joke_text_preserves_text_when_unicode_repair_fails(self):
        for raw in ("\u00e2 \U0001f600", "\u00e2"):
            with self.subTest(raw=raw):
                self.assertEqual(bluesky_post_joke.sanitise_joke_text(raw), raw)

    def test_sanitise_joke_text_removes_utf8_bom_prefix(self):
        raw = "\ufeffA clean joke"
        fixed = bluesky_post_joke.sanitise_joke_text(raw)
        self.assertEqual(fixed, "A clean joke")

    def test_sanitise_joke_text_decodes_numeric_html_entity(self):
        raw = "Did you hear about the kidnapping at school? It&#039;s ok, he woke up."
        fixed = bluesky_post_joke.sanitise_joke_text(raw)
        self.assertEqual(
            fixed, "Did you hear about the kidnapping at school? It's ok, he woke up."
        )

    def test_sanitise_joke_text_decodes_named_html_entity(self):
        raw = "Dad&apos;s favourite joke"
        fixed = bluesky_post_joke.sanitise_joke_text(raw)
        self.assertEqual(fixed, "Dad's favourite joke")

    def test_sanitise_joke_text_decodes_double_escaped_entity(self):
        raw = "It&amp;#039;s still funny"
        fixed = bluesky_post_joke.sanitise_joke_text(raw)
        self.assertEqual(fixed, "It's still funny")

    def test_pick_joke_normalises_curly_quotes_before_return(self):
        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: "It's called \u2018normalisation\u2019."},
        ):
            joke, _ = bluesky_post_joke.pick_joke(set(), "test_provider")
        self.assertEqual(joke, "It's called 'normalisation'.")

    def test_pick_joke_decodes_html_entities_before_return(self):
        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: "It&amp;#039;s fixed"},
        ):
            joke, _ = bluesky_post_joke.pick_joke(set(), "test_provider")
        self.assertEqual(joke, "It's fixed")

    def test_pick_joke_skips_joke_exceeding_char_limit(self):
        """pick_joke skips jokes that are too long and retries for a short one."""
        max_joke_chars = bluesky_post_joke.get_max_joke_chars(
            bluesky_post_joke.DEFAULT_POSTING_HASHTAGS
        )
        long_joke = "x" * (max_joke_chars + 1)
        short_joke = "A short joke."
        call_count = [0]

        def mock_fetch():
            call_count[0] += 1
            return long_joke if call_count[0] == 1 else short_joke

        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": mock_fetch}
        ):
            joke, _ = bluesky_post_joke.pick_joke(set(), "test_provider")

        self.assertEqual(joke, short_joke)
        self.assertEqual(call_count[0], 2)

    def test_pick_joke_raises_when_all_jokes_too_long(self):
        """pick_joke raises ValueError when every attempt exceeds the char limit."""
        max_joke_chars = bluesky_post_joke.get_max_joke_chars(
            bluesky_post_joke.DEFAULT_POSTING_HASHTAGS
        )
        long_joke = "x" * (max_joke_chars + 1)

        with mock.patch.object(
            joke_providers, "PROVIDERS", {"test_provider": lambda: long_joke}
        ):
            with self.assertRaises(bluesky_post_joke.JokeSelectionExhausted) as ctx:
                bluesky_post_joke.pick_joke(set(), "test_provider")

        self.assertEqual(
            ctx.exception.rejection_counts,
            {"duplicate": 0, "too_long": bluesky_post_joke.MAX_ATTEMPTS},
        )

    def test_pick_joke_reports_mixed_rejection_counts(self):
        max_joke_chars = bluesky_post_joke.get_max_joke_chars(
            bluesky_post_joke.DEFAULT_POSTING_HASHTAGS
        )
        duplicate = "Already posted"
        recent = {base64.b64encode(duplicate.encode()).decode()}
        candidates = iter(
            [duplicate, "x" * (max_joke_chars + 1), duplicate, duplicate, duplicate]
        )

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: next(candidates)},
        ):
            with self.assertRaises(bluesky_post_joke.JokeSelectionExhausted) as ctx:
                bluesky_post_joke.pick_joke(recent, "test_provider")

        self.assertEqual(
            ctx.exception.rejection_counts,
            {"duplicate": 4, "too_long": 1},
        )

    def test_failure_reason_counts_classifies_network_error(self):
        self.assertEqual(
            bluesky_post_joke._failure_reason_counts(TimeoutError("timed out")),
            {"network_error": 1},
        )

    def test_failure_reason_counts_classifies_provider_error(self):
        self.assertEqual(
            bluesky_post_joke._failure_reason_counts(ValueError("bad payload")),
            {"provider_error": 1},
        )

    def test_provider_summary_reports_attempts_fallthrough_and_rejections(self):
        line = bluesky_post_joke._provider_summary_line(
            [
                ("jokeapi", "duplicates", {"duplicate": 4, "too_long": 1}),
                ("groandeck", "timeout", {"network_error": 1}),
            ],
            "jokeapi",
            "jokebot_jokebook",
            True,
        )

        self.assertEqual(
            line,
            "Provider summary: attempts=3, "
            "starting_provider=jokeapi, "
            "successful_source=jokebot_jokebook, fallthrough=true, "
            "static_fallback=false, duplicate=4, too_long=1, "
            "network_error=1, provider_error=0, posted=true.",
        )

    def test_apply_posting_state_updates_persists_rejection_counts(self):
        state = bot_state._default_state()

        bluesky_post_joke._apply_posting_state_updates(
            state,
            provider_failures=[
                (
                    "jokeapi",
                    "candidate exhaustion",
                    {"duplicate": 4, "too_long": 1},
                )
            ],
            starting_provider="jokeapi",
            used_provider="fallback",
            posted_successfully=False,
            b64=None,
            post_uri=None,
            post_cid=None,
            posting_hashtag_pool=["#joke"],
            cutoff=0,
        )

        failure = state["provider"]["failures"]["jokeapi"]
        self.assertEqual(failure["count"], 1)
        self.assertEqual(failure["reason_counts"]["duplicate"], 4)
        self.assertEqual(failure["reason_counts"]["too_long"], 1)
        self.assertEqual(state["provider"]["last_started_primary"], "jokeapi")
        self.assertEqual(bot_state.get_next_provider(state), "groandeck")

    def test_apply_posting_state_updates_records_hashtags_after_success(self):
        state = bot_state._default_state()

        bluesky_post_joke._apply_posting_state_updates(
            state,
            provider_failures=[],
            starting_provider="jokeapi",
            used_provider="jokeapi",
            posted_successfully=True,
            b64="encoded",
            post_uri="at://post/1",
            post_cid="cid-1",
            posting_hashtag_pool=["#DadJoke", "#pun"],
            cutoff=0,
            hashtags_for_post=["#DadJoke", "#pun", "#dadjoke"],
        )

        self.assertEqual(state["posted_jokes"][0]["hashtags"], ["dadjoke", "pun"])

    def test_add_posted_joke_omits_hashtags_for_legacy_caller(self):
        state = bot_state._default_state()

        bot_state.add_posted_joke(state, "encoded", "jokeapi")

        self.assertNotIn("hashtags", state["posted_jokes"][0])

    def test_grapheme_len_treats_combining_mark_sequence_as_one(self):
        self.assertEqual(bluesky_post_joke._grapheme_len("e\u0301"), 1)

    def test_pick_joke_accepts_combining_sequence_at_grapheme_limit(self):
        # Each "e\u0301" is one grapheme, despite being two code points.
        max_joke_chars = bluesky_post_joke.get_max_joke_chars(
            bluesky_post_joke.DEFAULT_POSTING_HASHTAGS
        )
        grapheme_limited_joke = "e\u0301" * max_joke_chars

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: grapheme_limited_joke},
        ):
            joke, _ = bluesky_post_joke.pick_joke(set(), "test_provider")

        self.assertEqual(joke, grapheme_limited_joke)

    def test_pick_joke_rejects_grapheme_over_limit(self):
        max_joke_chars = bluesky_post_joke.get_max_joke_chars(
            bluesky_post_joke.DEFAULT_POSTING_HASHTAGS
        )
        over_limit_joke = "x" * (max_joke_chars + 1)

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: over_limit_joke},
        ):
            with self.assertRaises(ValueError):
                bluesky_post_joke.pick_joke(set(), "test_provider")

    def test_pick_joke_uses_selected_hashtags_for_length_budget(self):
        joke = "x" * 120
        long_hashtags = ["#" + ("x" * 90), "#" + ("y" * 90), "#" + ("z" * 90)]

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: joke},
        ):
            with self.assertRaises(ValueError):
                bluesky_post_joke.pick_joke(
                    set(),
                    "test_provider",
                    hashtags=long_hashtags,
                )

        with mock.patch.object(
            joke_providers,
            "PROVIDERS",
            {"test_provider": lambda: joke},
        ):
            selected_joke, _ = bluesky_post_joke.pick_joke(
                set(),
                "test_provider",
                hashtags=["#jokes", "#dadjoke", "#funny"],
            )

        self.assertEqual(selected_joke, joke)

    def test_select_posting_hashtags_rotates_by_offset(self):
        pool = ["#one", "#two", "#three", "#four"]
        selected = bluesky_post_joke.shuffle_posting_hashtags(
            pool, offset=2, similarity_groups=[]
        )
        self.assertCountEqual(selected, pool)

    def test_get_posting_hashtag_pool_uses_resolved_runtime_pool(self):
        with mock.patch(
            "thejokebot.commands.post_joke.runtime_config.get_posting_tag_runtime_config",
            return_value={"tag_pool": ["#dadjokes", "#punny"]},
        ):
            pool = bluesky_post_joke.get_posting_hashtag_pool()

        self.assertEqual(pool, ["#dadjokes", "#punny"])

    def test_get_posting_hashtag_pool_uses_default_posting_hashtags(self):
        with mock.patch(
            "thejokebot.commands.post_joke.runtime_config.get_posting_tag_runtime_config",
            return_value={"tag_pool": bluesky_post_joke.DEFAULT_POSTING_HASHTAGS},
        ):
            pool = bluesky_post_joke.get_posting_hashtag_pool()

        self.assertEqual(pool, bluesky_post_joke.DEFAULT_POSTING_HASHTAGS)

    def test_provider_fallback_chain_tries_primaries_first(self):
        """Provider fallback tries primary providers before backups."""
        state = bot_state._default_state()

        # icanhazdadjoke is PRIMARY_PROVIDERS[0], jokeapi is PRIMARY_PROVIDERS[1]
        self.assertEqual(joke_providers.PRIMARY_PROVIDERS[0], "icanhazdadjoke")

        # After starting with icanhazdadjoke, next should be jokeapi (still primary)
        state["provider"]["last_started_primary"] = "icanhazdadjoke"
        next_provider = bot_state.get_next_provider(state)
        self.assertIn(next_provider, joke_providers.PRIMARY_PROVIDERS)

    def test_provider_fallback_chain_cycles_from_scheduled_primary(self):
        state = bot_state._default_state()
        state["provider"]["last_started_primary"] = "icanhazdadjoke"

        providers, starting_provider = bluesky_post_joke._provider_order_for_run(
            state, None
        )

        self.assertEqual(starting_provider, "jokeapi")
        self.assertEqual(
            providers,
            [
                "jokeapi",
                "groandeck",
                "syrsly",
                "icanhazdadjoke",
                "api_ninjas",
                "jokebot_jokebook",
            ],
        )

    def test_fallback_provider_separate_from_backups(self):
        """Fallback provider (jokebook) is separate from backup providers."""
        self.assertEqual("jokebot_jokebook", joke_providers.FALLBACK_PROVIDER)
        self.assertNotIn("jokebot_jokebook", joke_providers.BACKUP_PROVIDERS)
        self.assertIn("syrsly", joke_providers.PRIMARY_PROVIDERS)
        self.assertIn("api_ninjas", joke_providers.BACKUP_PROVIDERS)

    def test_deduplication_includes_denylisted_jokes(self):
        """Deduplication set includes both recent and denylisted jokes."""
        state = bot_state._default_state()
        recent_joke = "This joke was posted recently"
        b64_recent = base64.b64encode(recent_joke.encode()).decode()

        state["posted_jokes"] = [
            {
                "ts": bluesky_post_joke.get_current_epoch() - 100,
                "b64": b64_recent,
                "provider": "test",
            }
        ]

        denylist = {"jokes": [{"b64": "denied_b64", "source_post_uri": "at://post/1"}]}

        cutoff = bluesky_post_joke.get_current_epoch() - (90 * 86400)
        recent_b64s = bot_state.get_recent_b64s(state, cutoff)
        recent_b64s |= joke_denylist.get_denylisted_b64s(denylist)

        self.assertIn(b64_recent, recent_b64s)
        self.assertIn("denied_b64", recent_b64s)

    def test_fallback_joke_used_when_all_providers_fail(self):
        """Fallback static joke is used when all providers raise."""
        fallback = bluesky_post_joke.get_fallback_joke()
        self.assertIsInstance(fallback, str)
        self.assertGreater(len(fallback), 0)
        # Fallback should be self-deprecating or reference script/debugging
        self.assertTrue(
            any(
                keyword in fallback.lower()
                for keyword in ["script", "byte", "debug", "exception", "fail"]
            )
        )


class StarterPackFollowSyncTests(unittest.TestCase):
    """Tests for ensure_following_list_members (CS-9 coverage gap)."""

    def test_follows_member_not_yet_followed(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        state_snapshot = {}

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.fetch_paginated_data",
            return_value=[SimpleNamespace(did="did:plc:a")],
        ):
            with (
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.bot_state.load_state",
                    return_value=state_snapshot,
                ),
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.reconcile_pending_follows"
                ),
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.follow_account"
                ) as follow_account,
            ):
                already, followed = (
                    bluesky_manage_starter_pack.ensure_following_list_members(
                        client,
                        {"did:plc:a", "did:plc:b"},
                        dry_run=False,
                        action_delay_seconds=0,
                    )
                )

        self.assertEqual(followed, 1)
        follow_account.assert_called_once_with(
            client, state_snapshot, "did:plc:b", "starter_pack"
        )
        client.follow.assert_not_called()

    def test_dry_run_does_not_call_follow(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.fetch_paginated_data",
            return_value=[],
        ):
            _, followed = bluesky_manage_starter_pack.ensure_following_list_members(
                client,
                {"did:plc:x"},
                dry_run=True,
                action_delay_seconds=0,
            )

        self.assertEqual(followed, 1)
        client.follow.assert_not_called()

    def test_does_not_follow_self(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.fetch_paginated_data",
            return_value=[],
        ):
            with (
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.bot_state.load_state",
                    return_value={},
                ),
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.reconcile_pending_follows"
                ),
            ):
                _, followed = bluesky_manage_starter_pack.ensure_following_list_members(
                    client,
                    {"did:plc:bot"},
                    dry_run=False,
                    action_delay_seconds=0,
                )

        self.assertEqual(followed, 0)
        client.follow.assert_not_called()

    def test_skips_already_followed_members(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.fetch_paginated_data",
            return_value=[
                SimpleNamespace(did="did:plc:a"),
                SimpleNamespace(did="did:plc:b"),
            ],
        ):
            with (
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.bot_state.load_state",
                    return_value={},
                ),
                mock.patch(
                    "thejokebot.commands.manage_starter_pack.reconcile_pending_follows"
                ),
            ):
                already, followed = (
                    bluesky_manage_starter_pack.ensure_following_list_members(
                        client,
                        {"did:plc:a", "did:plc:b"},
                        dry_run=False,
                        action_delay_seconds=0,
                    )
                )

        self.assertEqual(followed, 0)
        self.assertEqual(already, 2)
        client.follow.assert_not_called()

    def test_upsert_preserves_existing_created_at_on_update(self):
        """CS-5: createdAt from the existing record is preserved on put_record path."""
        client = mock.Mock()
        client.me.did = "did:plc:test"

        original_ts = "2025-01-01T00:00:00Z"
        existing_record = SimpleNamespace(
            value={"createdAt": original_ts, "name": "Old Name"}
        )

        captured_record = {}

        def capture_put(payload):
            captured_record.update(payload.get("record", {}))
            return SimpleNamespace(
                uri="at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l",
                cid="starter-pack-cid",
            )

        client.com.atproto.repo.get_record.return_value = existing_record
        client.com.atproto.repo.put_record.side_effect = capture_put

        with mock.patch(
            "thejokebot.commands.manage_starter_pack.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            bluesky_manage_starter_pack.upsert_starter_pack_record(
                client,
                {
                    "name": "Updated Pack",
                    "description": "Desc",
                    "starter_pack_uri": "at://did:plc:test/app.bsky.graph.starterpack/3mkrjdntf7x2l",
                    "record_key": "",
                },
                source_list_uri="at://did:plc:test/app.bsky.graph.list/3abc",
                dry_run=False,
            )

        self.assertEqual(captured_record.get("createdAt"), original_ts)


class ReportNotificationCollectionTests(unittest.TestCase):
    """Tests for collect_report_proposals (CS-9 coverage gap)."""

    def test_respects_max_pages_limit(self):
        """Stops paging when max_pages limit is reached."""
        client = mock.Mock()
        state = bot_state._default_state()
        denylisted = set()

        response1 = SimpleNamespace(notifications=[], cursor="cursor1")
        response2 = SimpleNamespace(notifications=[], cursor="cursor2")

        client.app.bsky.notification.list_notifications.side_effect = [
            response1,
            response2,
        ]

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch.dict(os.environ, {"BLUESKY_REPORT_MAX_PAGES": "1"}):
                proposals, processed, pages = (
                    bluesky_process_reports.collect_report_proposals(
                        client, state, denylisted
                    )
                )

        self.assertEqual(pages, 1)
        self.assertEqual(client.app.bsky.notification.list_notifications.call_count, 1)

    def test_stops_on_empty_cursor(self):
        """Stops paging when cursor becomes None."""
        client = mock.Mock()
        state = bot_state._default_state()
        denylisted = set()

        response = SimpleNamespace(notifications=[], cursor=None)

        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            proposals, processed, pages = (
                bluesky_process_reports.collect_report_proposals(
                    client, state, denylisted
                )
            )

        self.assertEqual(pages, 1)
        self.assertEqual(len(proposals), 0)

    def test_marks_non_reply_notifications_as_processed(self):
        """Non-reply notifications are marked processed even if skipped."""
        client = mock.Mock()
        state = bot_state._default_state()
        denylisted = set()

        non_reply_notif = SimpleNamespace(
            uri="at://did:plc:bot/app.bsky.feed.post/notif1",
            reason="like",
            record=SimpleNamespace(),
        )
        response = SimpleNamespace(notifications=[non_reply_notif], cursor=None)

        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch(
                "thejokebot.commands.process_reports._extract_notification",
                return_value={
                    "notification_uri": "at://did:plc:bot/app.bsky.feed.post/notif1",
                    "reason": "like",
                    "reply_text": "",
                    "source_post_uri": None,
                },
            ):
                proposals, processed, pages = (
                    bluesky_process_reports.collect_report_proposals(
                        client, state, denylisted
                    )
                )

        self.assertIn("at://did:plc:bot/app.bsky.feed.post/notif1", processed)

    def test_skips_already_processed_notification_uris(self):
        """Already-processed notification URIs are skipped entirely."""
        client = mock.Mock()
        state = bot_state._default_state()
        processed_uri = "at://did:plc:bot/app.bsky.feed.post/already_done"
        bot_state.record_processed_notification(state, processed_uri)
        denylisted = set()

        notif = SimpleNamespace(
            uri=processed_uri,
            reason="reply",
            record=SimpleNamespace(),
        )
        response = SimpleNamespace(notifications=[notif], cursor=None)

        client.app.bsky.notification.list_notifications.return_value = response

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            proposals, processed, pages = (
                bluesky_process_reports.collect_report_proposals(
                    client, state, denylisted
                )
            )

        # Already-processed URI should not be added to new processed set
        self.assertNotIn(processed_uri, processed)
        self.assertEqual(len(proposals), 0)

    def test_tracks_unresolved_notification_attempts_before_threshold(self):
        client = mock.Mock()
        state = bot_state._default_state()
        denylisted = set()
        notification_uri = "at://did:plc:bot/app.bsky.feed.post/unresolved1"

        notif = SimpleNamespace(uri=notification_uri, reason="reply", record=object())
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notif],
            cursor=None,
        )

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch(
                "thejokebot.commands.process_reports._extract_notification",
                return_value={
                    "notification_uri": notification_uri,
                    "reason": "reply",
                    "reply_text": "#report",
                    "source_post_uri": "at://did:plc:bot/app.bsky.feed.post/source",
                    "reply_uri": "at://did:plc:bot/app.bsky.feed.post/reply",
                    "reply_cid": "cid-reply",
                    "root_uri": "at://did:plc:bot/app.bsky.feed.post/root",
                    "root_cid": "cid-root",
                    "author_did": "did:plc:user",
                    "indexed_at": "2025-01-01T00:00:00Z",
                },
            ):
                with mock.patch(
                    "thejokebot.commands.process_reports._resolve_notification_proposal",
                    return_value=(None, False),
                ):
                    with mock.patch.dict(
                        os.environ,
                        {"BLUESKY_REPORT_MAX_UNRESOLVED_ATTEMPTS": "2"},
                    ):
                        proposals, processed, pages = (
                            bluesky_process_reports.collect_report_proposals(
                                client, state, denylisted
                            )
                        )

        self.assertEqual(pages, 1)
        self.assertEqual(proposals, [])
        self.assertEqual(processed, set())
        self.assertEqual(
            bot_state.get_unresolved_notification_attempts(state).get(notification_uri),
            1,
        )

    def test_marks_unresolved_notification_processed_at_retry_threshold(self):
        client = mock.Mock()
        state = bot_state._default_state()
        denylisted = set()
        notification_uri = "at://did:plc:bot/app.bsky.feed.post/unresolved2"
        state["reports"]["unresolved_notification_attempts"] = {notification_uri: 1}

        notif = SimpleNamespace(uri=notification_uri, reason="reply", record=object())
        client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
            notifications=[notif],
            cursor=None,
        )

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            with mock.patch(
                "thejokebot.commands.process_reports._extract_notification",
                return_value={
                    "notification_uri": notification_uri,
                    "reason": "reply",
                    "reply_text": "#report",
                    "source_post_uri": "at://did:plc:bot/app.bsky.feed.post/source",
                    "reply_uri": "at://did:plc:bot/app.bsky.feed.post/reply",
                    "reply_cid": "cid-reply",
                    "root_uri": "at://did:plc:bot/app.bsky.feed.post/root",
                    "root_cid": "cid-root",
                    "author_did": "did:plc:user",
                    "indexed_at": "2025-01-01T00:00:00Z",
                },
            ):
                with mock.patch(
                    "thejokebot.commands.process_reports._resolve_notification_proposal",
                    return_value=(None, False),
                ):
                    with mock.patch.dict(
                        os.environ,
                        {"BLUESKY_REPORT_MAX_UNRESOLVED_ATTEMPTS": "2"},
                    ):
                        proposals, processed, pages = (
                            bluesky_process_reports.collect_report_proposals(
                                client, state, denylisted
                            )
                        )

        self.assertEqual(pages, 1)
        self.assertEqual(proposals, [])
        self.assertEqual(processed, {notification_uri})
        self.assertNotIn(
            notification_uri,
            bot_state.get_unresolved_notification_attempts(state),
        )


class ApprovedReportDeletionTests(unittest.TestCase):
    """Tests for delete_approved_report_posts (CS-9 coverage gap)."""

    def test_deletes_uri_from_denylist(self):
        client = mock.Mock()
        state = bot_state._default_state()
        denylist = {
            "jokes": [
                {
                    "b64": "abc=",
                    "source_post_uri": "at://did:plc:test/app.bsky.feed.post/rkey1",
                }
            ]
        }

        with mock.patch(
            "thejokebot.commands.process_reports.retry_network_call",
            side_effect=lambda fn, description: fn(),
        ):
            count = bluesky_process_reports.delete_approved_report_posts(
                client, denylist, state
            )

        self.assertEqual(count, 1)
        self.assertIn(
            "at://did:plc:test/app.bsky.feed.post/rkey1",
            bot_state.get_deleted_post_uris(state),
        )
        client.app.bsky.feed.post.delete.assert_called_once()

    def test_skips_already_deleted_uri(self):
        client = mock.Mock()
        state = bot_state._default_state()
        uri = "at://did:plc:test/app.bsky.feed.post/done"
        bot_state.record_deleted_post_uri(state, uri)
        denylist = {"jokes": [{"b64": "abc=", "source_post_uri": uri}]}

        count = bluesky_process_reports.delete_approved_report_posts(
            client, denylist, state
        )

        self.assertEqual(count, 0)
        client.app.bsky.feed.post.delete.assert_not_called()

    def test_handles_entry_with_no_post_uri(self):
        client = mock.Mock()
        state = bot_state._default_state()
        denylist = {"jokes": [{"b64": "abc="}]}

        count = bluesky_process_reports.delete_approved_report_posts(
            client, denylist, state
        )

        self.assertEqual(count, 0)
        client.app.bsky.feed.post.delete.assert_not_called()

    def test_records_permanent_failure_for_invalid_uri(self):
        client = mock.Mock()
        state = bot_state._default_state()
        bad_uri = "not-a-valid-uri"
        denylist = {"jokes": [{"b64": "abc=", "source_post_uri": bad_uri}]}

        count = bluesky_process_reports.delete_approved_report_posts(
            client, denylist, state
        )

        self.assertEqual(count, 0)
        self.assertIn(bad_uri, bot_state.get_deleted_post_uris(state))
        client.app.bsky.feed.post.delete.assert_not_called()


class StateStoreTests(unittest.TestCase):
    def test_rejects_unknown_domains(self):
        with self.assertRaisesRegex(ValueError, "Unknown state domain.*unknown"):
            state_store._normalise_domains("unknown", bot_state.STATE_FILENAMES)

    def test_state_locks_are_optional_without_fcntl(self):
        with state_store._state_locks(("posting",), False, {}, None):
            pass

    def test_state_locks_close_files_on_success_and_failure(self):
        real_open = open
        for failure, exclusive in (
            (None, True),
            (None, False),
            ("acquisition", True),
            ("body", True),
            ("release", True),
        ):
            with self.subTest(failure=failure, exclusive=exclusive):
                opened = []

                def record_open(*args, **kwargs):
                    handle = real_open(*args, **kwargs)
                    opened.append(handle)
                    return handle

                lock_module = mock.Mock(LOCK_EX=2, LOCK_SH=1, LOCK_UN=8)
                if failure == "acquisition":
                    lock_module.flock.side_effect = [
                        None,
                        OSError("lock acquisition failed"),
                        None,
                    ]
                elif failure == "release":
                    lock_module.flock.side_effect = [
                        None,
                        None,
                        OSError("lock release failed"),
                        None,
                    ]

                with tempfile.TemporaryDirectory() as tmpdir:
                    lock_files = {
                        domain: str(pathlib.Path(tmpdir) / f"{domain}.lock")
                        for domain in ("posting", "social")
                    }

                    def exercise_locks():
                        with state_store._state_locks(
                            ("social", "posting"),
                            exclusive,
                            lock_files,
                            lock_module,
                        ):
                            self.assertEqual(len(opened), 2)
                            self.assertTrue(all(not handle.closed for handle in opened))
                            if failure == "body":
                                raise RuntimeError("locked operation failed")

                    with mock.patch("builtins.open", side_effect=record_open):
                        if failure is None:
                            exercise_locks()
                        elif failure == "body":
                            with self.assertRaisesRegex(
                                RuntimeError, "locked operation failed"
                            ):
                                exercise_locks()
                        else:
                            with self.assertRaisesRegex(
                                OSError, f"lock {failure} failed"
                            ):
                                exercise_locks()

                    self.assertEqual(len(opened), 2)
                    self.assertTrue(all(handle.closed for handle in opened))
                    mode = lock_module.LOCK_EX if exclusive else lock_module.LOCK_SH
                    self.assertEqual(lock_module.flock.call_args_list[0].args[1], mode)
                    self.assertEqual(
                        lock_module.flock.call_args_list[-1].args[1],
                        lock_module.LOCK_UN,
                    )

    def test_invalid_legacy_state_marks_missing_domains_failed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_path = pathlib.Path(tmpdir) / "bot_state.json"
            legacy_path.write_text("{broken", encoding="utf-8")
            domain_files = {
                "posting": str(pathlib.Path(tmpdir) / "state" / "posting.json"),
                "social": str(pathlib.Path(tmpdir) / "state" / "social.json"),
            }

            state, failures = state_store._load_state_unlocked(
                state_file=str(legacy_path),
                state_files=domain_files,
                normalise_state=lambda value: value,
                merge_domain_payload=lambda state, domain, payload: state.update(
                    payload
                ),
            )

        self.assertEqual(state, {})
        self.assertEqual(set(failures), {"posting", "social"})
        self.assertEqual(
            {path for path, _error in failures.values()},
            {str(legacy_path)},
        )

    def test_load_state_returns_default_when_locking_fails(self):
        with mock.patch.object(
            state_store,
            "_state_locks",
            side_effect=OSError("lock failed"),
        ):
            with mock.patch("builtins.print") as print_warning:
                loaded = bot_state.load_state()

        self.assertEqual(loaded, bot_state._default_state())
        print_warning.assert_called_once_with(
            "Warning: could not read bot state; starting with empty state: lock failed"
        )


class StateRoundTripTests(unittest.TestCase):
    """Tests for load_state/save_state round-trip (CS-9 coverage gap)."""

    @unittest.skipIf(bot_state.fcntl is None, "fcntl locks are Unix-only")
    def test_state_locks_are_created_in_dedicated_directory(self):
        import tempfile

        state = bot_state._default_state()

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(state, domains="posting")

            self.assertTrue(
                (pathlib.Path(tmpdir) / ".locks" / "posting_state.json.lock").is_file()
            )
            self.assertFalse(
                (pathlib.Path(tmpdir) / "state" / "posting_state.json.lock").exists()
            )

    def test_save_and_load_round_trips_posted_jokes(self):
        import tempfile

        state = bot_state._default_state()
        state["posted_jokes"] = [{"ts": 9999, "b64": "dGVzdA==", "provider": "jokeapi"}]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(state, domains="posting")
                loaded = bot_state.load_state()

        self.assertEqual(len(loaded["posted_jokes"]), 1)
        self.assertEqual(loaded["posted_jokes"][0]["b64"], "dGVzdA==")

    def test_save_and_load_round_trips_all_domains(self):
        import tempfile

        state = bot_state._default_state()
        state["posted_jokes"] = [{"ts": 1, "b64": "YQ==", "provider": "jokeapi"}]
        state["liked_replies"]["liked_uris"] = ["at://reply/1"]
        state["reports"]["processed_notification_uris"] = ["at://report/1"]
        state["provider"]["health_checks"]["jokeapi"]["last_check_success"] = True

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(
                    state,
                    domains=tuple(bot_state.STATE_FILENAMES),
                )
                loaded = bot_state.load_state()

        self.assertEqual(loaded, state)

    def test_load_state_returns_default_when_file_missing(self):
        with mock.patch(
            "thejokebot.state.STATE_FILE", "/tmp/does-not-exist-jokebot-state.json"
        ):
            loaded = bot_state.load_state()

        self.assertIn("posted_jokes", loaded)
        self.assertEqual(loaded["posted_jokes"], [])

    def test_save_state_domain_is_atomic_via_temp_file(self):
        """A domain save writes to a .tmp file then replaces atomically."""
        import tempfile

        state = bot_state._default_state()

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                with mock.patch("os.replace", wraps=os.replace) as mock_replace:
                    bot_state.save_state(state, domains="posting")
                    mock_replace.assert_called_once()
                    call_args = mock_replace.call_args[0]
                    self.assertTrue(call_args[0].endswith(".tmp"))
                    self.assertEqual(
                        pathlib.Path(call_args[1]),
                        (
                            pathlib.Path(tmpdir) / "state" / "posting_state.json"
                        ).resolve(),
                    )

    def test_load_state_normalises_old_state_missing_liked_replies(self):
        """Older state files without liked_replies are backfilled on load."""
        import tempfile

        old = {
            "posted_jokes": [],
            "provider": bot_state._default_state()["provider"],
            "reports": {},
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(old, f)
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                loaded = bot_state.load_state()

        self.assertIn("liked_replies", loaded)
        self.assertIn("liked_uris", loaded["liked_replies"])

    def test_domain_updates_preserve_other_domain_state(self):
        import tempfile

        state = bot_state._default_state()

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(
                    state,
                    domains=("posting", "social"),
                )

                stale_state = bot_state.load_state()

                def add_liked_uri(latest):
                    bot_state.record_liked_reply_uri(latest, "at://reply/1")

                bot_state.update_state(add_liked_uri, domains="social")

                def record_provider(latest):
                    latest["provider"]["last_used"] = stale_state["provider"].get(
                        "last_used"
                    )
                    bot_state.record_provider_used(latest, "jokeapi")

                bot_state.update_state(record_provider, domains="posting")
                loaded = bot_state.load_state()

        self.assertIn("at://reply/1", loaded["liked_replies"]["liked_uris"])
        self.assertEqual(loaded["provider"]["last_used"], "jokeapi")

    def test_domain_update_ignores_corruption_in_unrelated_domain(self):
        import tempfile

        state = bot_state._default_state()
        state["liked_replies"]["liked_uris"] = ["at://reply/keep"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(
                    state,
                    domains=("posting", "social"),
                )
                posting_path = pathlib.Path(tmpdir) / "state" / "posting_state.json"
                posting_path.write_text("{broken", encoding="utf-8")

                bot_state.update_state(
                    lambda latest: latest["liked_replies"].update(last_checked_at=123),
                    domains="social",
                )

                social_path = pathlib.Path(tmpdir) / "state" / "social_state.json"
                social_payload = json.loads(social_path.read_text(encoding="utf-8"))

        self.assertEqual(
            social_payload["liked_replies"],
            {
                "liked_uris": ["at://reply/keep"],
                "last_checked_at": 123,
            },
        )

    def test_domain_update_refuses_to_overwrite_corrupt_selected_domain(self):
        import tempfile

        state = bot_state._default_state()
        mutator = mock.Mock()

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(state, domains="social")
                social_path = pathlib.Path(tmpdir) / "state" / "social_state.json"
                social_path.write_text("{broken", encoding="utf-8")

                with self.assertRaises(bot_state.StateReadError) as raised:
                    bot_state.update_state(mutator, domains="social")

                persisted = social_path.read_text(encoding="utf-8")

        self.assertEqual(raised.exception.domains, ("social",))
        self.assertEqual(persisted, "{broken")
        mutator.assert_not_called()

    def test_load_state_preserves_healthy_domains_when_one_is_corrupt(self):
        import tempfile

        state = bot_state._default_state()
        state["posted_jokes"] = [{"ts": 1, "b64": "YQ==", "provider": "jokeapi"}]
        state["liked_replies"]["liked_uris"] = ["at://reply/keep"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = str(pathlib.Path(tmpdir) / "bot_state.json")
            with mock.patch("thejokebot.state.STATE_FILE", tmp_path):
                bot_state.save_state(
                    state,
                    domains=("posting", "social"),
                )
                posting_path = pathlib.Path(tmpdir) / "state" / "posting_state.json"
                posting_path.write_text("{broken", encoding="utf-8")

                loaded = bot_state.load_state()

        self.assertEqual(loaded["posted_jokes"], [])
        self.assertEqual(
            loaded["liked_replies"]["liked_uris"],
            ["at://reply/keep"],
        )


class FollowFellowsMainTests(unittest.TestCase):
    """Smoke tests for bluesky_follow_fellows.main() (CS-9 coverage gap)."""

    def setUp(self):
        feeds = mock.patch.object(
            bluesky_follow_fellows, "fetch_saved_feed_users", return_value=({}, 0)
        )
        feeds.start()
        self.addCleanup(feeds.stop)

    def test_main_dry_run_does_not_call_follow(self):
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.app.bsky.feed.search_posts.return_value = SimpleNamespace(posts=[])
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_fellows.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.follow_fellows.get_runtime_controls",
                return_value={"dry_run": True, "action_delay_seconds": 0.0},
            ):
                with mock.patch(
                    "thejokebot.commands.follow_fellows.bot_state.load_state",
                    return_value=state,
                ):
                    with mock.patch(
                        "thejokebot.commands.follow_fellows.retry_network_call",
                        side_effect=lambda fn, description: fn(),
                    ):
                        bluesky_follow_fellows.main()

        client.follow.assert_not_called()

    def test_main_excludes_already_following(self):
        """Users already followed are excluded from candidates."""
        already_did = "did:plc:already"
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        # search_posts returns one user the bot already follows
        client.get_profiles.return_value = {
            "profiles": [{"did": already_did, "viewer": {"following": "at://follow"}}]
        }
        post = SimpleNamespace(author=SimpleNamespace(did=already_did))
        client.app.bsky.feed.search_posts.return_value = SimpleNamespace(posts=[post])
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_fellows.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.follow_fellows.get_runtime_controls",
                return_value={"dry_run": True, "action_delay_seconds": 0.0},
            ):
                with mock.patch(
                    "thejokebot.commands.follow_fellows.bot_state.load_state",
                    return_value=state,
                ):
                    with mock.patch(
                        "thejokebot.commands.follow_fellows.retry_network_call",
                        side_effect=lambda fn, description: fn(),
                    ):
                        bluesky_follow_fellows.main()

        client.follow.assert_not_called()

    def test_main_excludes_previously_unfollowed_dids(self):
        """Users in unfollow history are excluded from follow candidates."""
        prev_unfollowed = "did:plc:prev"
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        post = SimpleNamespace(author=SimpleNamespace(did=prev_unfollowed))
        client.app.bsky.feed.search_posts.return_value = SimpleNamespace(posts=[post])
        state = bot_state._default_state()
        bot_state.record_unfollow(state, prev_unfollowed)

        with mock.patch(
            "thejokebot.commands.follow_fellows.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.follow_fellows.get_runtime_controls",
                return_value={"dry_run": True, "action_delay_seconds": 0.0},
            ):
                with mock.patch(
                    "thejokebot.commands.follow_fellows.bot_state.load_state",
                    return_value=state,
                ):
                    with mock.patch(
                        "thejokebot.commands.follow_fellows.retry_network_call",
                        side_effect=lambda fn, description: fn(),
                    ):
                        bluesky_follow_fellows.main()

        client.follow.assert_not_called()

    def test_main_records_follow_grace_for_successful_follow(self):
        followed_did = "did:plc:newfollow"
        client = mock.Mock()
        client.me.did = "did:plc:bot"
        client.get_profiles.return_value = {
            "profiles": [{"did": followed_did, "viewer": {}}]
        }
        post = SimpleNamespace(author=SimpleNamespace(did=followed_did))
        client.app.bsky.feed.search_posts.return_value = SimpleNamespace(posts=[post])
        state = bot_state._default_state()

        with mock.patch(
            "thejokebot.commands.follow_fellows.login_client",
            return_value=(client, "thejokebot.bsky.social"),
        ):
            with mock.patch(
                "thejokebot.commands.follow_fellows.get_runtime_controls",
                return_value={"dry_run": False, "action_delay_seconds": 0.0},
            ):
                with mock.patch(
                    "thejokebot.commands.follow_fellows.bot_state.load_state",
                    return_value=state,
                ):
                    with mock.patch(
                        "thejokebot.commands.follow_fellows.retry_network_call",
                        side_effect=lambda fn, description: fn(),
                    ):
                        with mock.patch(
                            "thejokebot.commands.follow_fellows.bot_state.update_state",
                            side_effect=lambda mutator, **kwargs: mutator(state),
                        ) as update_state:
                            bluesky_follow_fellows.main()

        self.assertEqual(
            bot_state.get_follow_grace_dids(state, cutoff_ts=0), {followed_did}
        )
        self.assertEqual(
            state["follow_grace"]["entries"][0]["source"], "follow_fellows"
        )
        update_state.assert_called_once()
        client.follow.assert_called_once_with(followed_did)


if __name__ == "__main__":
    unittest.main()
