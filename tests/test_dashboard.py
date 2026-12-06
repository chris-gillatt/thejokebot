import json
import io
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from thejokebot.commands import collect_dashboard_metrics as dashboard_collector
from thejokebot.commands import dashboard_metrics as dashboard
from thejokebot.commands import dashboard_history
from thejokebot.commands import dashboard_workflows
from thejokebot.commands import follows_and_likes as bluesky_follows_and_likes
from thejokebot.commands import post_joke as bluesky_post_joke
from thejokebot.commands import process_reports as bluesky_process_reports


class _Response:
    def __init__(self, payload=None, content=None):
        self.payload = payload
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _Session:
    def __init__(self, profile, latest_post, feed_pages):
        self.profile = profile
        self.latest_post = latest_post
        self.feed_pages = feed_pages

    def get(self, url, params, timeout):
        del timeout
        method = url.rsplit("/", 1)[-1]
        if method == "app.bsky.actor.getProfile":
            return _Response(self.profile)
        if method == "app.bsky.feed.getPosts":
            return _Response({"posts": [self.latest_post]})
        if method == "app.bsky.feed.getAuthorFeed":
            if params["includePins"] != "false":
                raise AssertionError("includePins must use the XRPC boolean format")
            return _Response(self.feed_pages[params.get("cursor")])
        raise AssertionError(f"Unexpected method: {method}")


class _WorkflowSession:
    def __init__(self, pages):
        self.pages = pages
        self.requested_pages = []

    def get(self, url, params, headers, timeout):
        del url, headers, timeout
        page = params["page"]
        self.requested_pages.append(page)
        return _Response({"workflow_runs": self.pages[page]})


class _LogSession:
    def __init__(self, content):
        self.content = content

    def get(self, url, headers, timeout):
        del url, headers, timeout
        return _Response(content=self.content)


def _log_archive(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("job.txt", text)
    return buffer.getvalue()


def _post(uri, author="did:bot", text="A joke", **counts):
    return {
        "uri": uri,
        "author": {"did": author},
        "record": {"text": text, "createdAt": "2026-08-22T00:00:00Z"},
        "indexedAt": "2026-08-22T00:00:01Z",
        **counts,
    }


class DashboardCollectorTests(unittest.TestCase):
    def setUp(self):
        self.first_uri = "at://did:bot/app.bsky.feed.post/first"
        self.latest_uri = "at://did:bot/app.bsky.feed.post/latest"
        self.profile = {
            "did": "did:bot",
            "handle": "thejokebot.bsky.social",
            "displayName": "The Joke Bot",
            "followersCount": 6400,
            "followsCount": 10800,
            "postsCount": 2320,
        }
        self.latest_post = _post(
            self.latest_uri,
            text="The latest joke",
            likeCount=7,
            replyCount=2,
            repostCount=1,
            quoteCount=1,
            bookmarkCount=3,
        )
        self.state = {
            "posted_jokes": [
                {
                    "ts": 1787350000,
                    "post_uri": self.first_uri,
                    "provider": "icanhazdadjoke",
                },
                {
                    "ts": 1787357528,
                    "post_uri": self.latest_uri,
                    "provider": "groandeck",
                },
            ],
            "provider": {
                "failures": {
                    "icanhazdadjoke": {
                        "count": 4,
                        "last_failure_at": 1787350000,
                        "last_error": "duplicate or too long",
                        "reason_counts": {
                            "duplicate": 11,
                            "too_long": 2,
                            "network_error": 1,
                            "provider_error": 0,
                        },
                    }
                },
                "health_checks": {
                    "icanhazdadjoke": {
                        "last_check_at": 1787350000,
                        "last_check_success": True,
                        "consecutive_failures": 0,
                        "configured": True,
                    }
                },
            },
            "reports": {"deleted_post_uris": []},
            "unfollow_history": {
                "entries": [{"did": "did:audience", "unfollowed_at": 1787357000}]
            },
        }

    def test_repost_inventory_reaches_compact_published_metrics(self):
        now = datetime(2026, 11, 14, tzinfo=timezone.utc)
        self.state["repost_reviews"] = {
            "inventory": {
                "collected_at": now.isoformat(),
                "entries": [
                    {
                        "post_uri": "at://did:plc:creator/app.bsky.feed.post/joke",
                        "author_did": "did:plc:creator",
                        "handle": "creator.test",
                        "created_at": "2026-11-13T00:00:00Z",
                        "kind": "image",
                        "is_reply": False,
                    }
                ],
            },
            "candidates": {},
        }
        own_repost = {
            "author_did": self.profile["did"],
            "handle": self.profile["handle"],
            "created_at": "2026-11-13T00:00:00Z",
            "kind": "text",
            "is_reply": False,
        }
        self.state["repost_reviews"]["inventory"]["entries"].extend(
            {**own_repost, "post_uri": uri} for uri in (self.latest_uri, self.first_uri)
        )
        metrics = dashboard.collect_metrics(
            "thejokebot.bsky.social",
            self.state,
            now=now,
            fetch_profile_call=lambda *_: self.profile,
            fetch_post_call=lambda *_: self.latest_post,
            fetch_original_posts_call=lambda *_: [
                {**self.latest_post, "repostCount": 5},
                _post(self.first_uri, repostCount=0),
                _post("at://did:bot/app.bsky.feed.post/announcement", repostCount=2),
            ],
        )
        published = dashboard_history._compact_metrics(metrics, now)["reposts"]
        self.assertIn(
            "creator.test",
            [author["handle"] for author in published["windows"]["all"]["authors"]],
        )
        self.assertEqual(published["windows"]["all"]["image"], 1)
        self.assertEqual(metrics["current"]["engagement"]["reposts"], 5)
        self.assertEqual(published["received"], 6)
        self.assertNotIn("did:plc:creator", json.dumps(published))

    def test_bluesky_fetchers_reject_malformed_payloads(self):
        response = _Response([])
        session = Mock()
        session.get.return_value = response
        with self.assertRaisesRegex(ValueError, "response format"):
            dashboard._request_json(session, "method", {})

        with self.assertRaisesRegex(ValueError, "required counters"):
            dashboard.fetch_profile(
                object(), "actor", request_json=lambda *_: {"did": "did:bot"}
            )

        with self.assertRaisesRegex(ValueError, "could not be hydrated"):
            dashboard.fetch_post(
                object(), "at://post", request_json=lambda *_: {"posts": []}
            )

        with self.assertRaisesRegex(ValueError, "feed list"):
            dashboard.fetch_original_posts(
                object(),
                "did:bot",
                request_json=lambda *_: {"feed": None},
            )

    def test_collector_metric_wrappers_preserve_injected_seams(self):
        session = object()
        state = {"posted_jokes": []}
        now = datetime(2026, 8, 22, 6, tzinfo=timezone.utc)
        with (
            patch.object(dashboard, "fetch_profile", return_value={}) as fetch_profile,
            patch.object(dashboard, "fetch_post", return_value={}) as fetch_post,
            patch.object(
                dashboard, "fetch_original_posts", return_value=[]
            ) as fetch_posts,
            patch.object(dashboard, "collect_metrics", return_value={}) as collect,
        ):
            self.assertEqual(dashboard_collector.fetch_profile(session, "actor"), {})
            self.assertEqual(dashboard_collector.fetch_post(session, "uri"), {})
            self.assertEqual(
                dashboard_collector.fetch_original_posts(
                    session, "did:bot", max_pages=2, max_runtime_seconds=3
                ),
                [],
            )
            self.assertEqual(
                dashboard_collector.collect_metrics(
                    "actor", state, session=session, now=now
                ),
                {},
            )

        fetch_profile.assert_called_once_with(
            session, "actor", request_json=dashboard_collector._request_json
        )
        fetch_post.assert_called_once_with(
            session, "uri", request_json=dashboard_collector._request_json
        )
        fetch_posts.assert_called_once_with(
            session,
            "did:bot",
            max_pages=2,
            max_runtime_seconds=3,
            request_json=dashboard_collector._request_json,
        )
        collect.assert_called_once_with(
            "actor",
            state,
            existing=None,
            session=session,
            now=now,
            workflow_runs=None,
            workflow_activity=None,
            fetch_profile_call=dashboard_collector.fetch_profile,
            fetch_post_call=dashboard_collector.fetch_post,
            fetch_original_posts_call=dashboard_collector.fetch_original_posts,
        )

    def test_collects_aggregates_without_audience_identifiers(self):
        first_post = _post(self.first_uri, likeCount=2, replyCount=1)
        repost = {"reason": {"by": "did:audience"}, "post": self.latest_post}
        reply = _post("at://did:bot/app.bsky.feed.post/reply")
        reply["record"]["reply"] = {"root": {}}
        audience_post = _post(
            "at://did:audience/app.bsky.feed.post/other", author="did:audience"
        )
        session = _Session(
            self.profile,
            self.latest_post,
            {
                None: {
                    "feed": [
                        {"post": first_post},
                        repost,
                        {"post": reply},
                        {"post": audience_post},
                    ],
                    "cursor": "next",
                },
                "next": {"feed": [{"post": self.latest_post}]},
            },
        )
        existing = {
            "schema_version": 1,
            "snapshots": [
                {
                    "period_start": "2026-08-22T00:00:00+00:00",
                    "collected_at": "2026-08-22T00:05:00+00:00",
                    "followers": 1,
                    "following": 1,
                    "profile_posts": 1,
                }
            ],
        }

        metrics = dashboard.collect_metrics(
            "thejokebot.bsky.social",
            self.state,
            existing=existing,
            session=session,
            now=datetime(2026, 8, 22, 2, 30, tzinfo=timezone.utc),
        )

        self.assertEqual(metrics["current"]["joke_posts"], 2)
        self.assertEqual(metrics["current"]["engagement"]["likes"], 9)
        self.assertEqual(metrics["current"]["engagement"]["bookmarks"], 3)
        self.assertEqual(metrics["latest_joke"]["uri"], self.latest_uri)
        self.assertEqual(len(metrics["snapshots"]), 1)
        self.assertEqual(metrics["snapshots"][0]["followers"], 6400)
        self.assertEqual(metrics["snapshots"][0]["engagement_total"], 17)
        self.assertEqual(
            metrics["engagement_momentum"]["deltas"], {"7": None, "30": None}
        )
        providers = {item["name"]: item for item in metrics["providers"]["providers"]}
        self.assertEqual(providers["icanhazdadjoke"]["published"], 1)
        self.assertEqual(providers["icanhazdadjoke"]["fallthroughs"], 4)
        self.assertEqual(
            providers["icanhazdadjoke"]["rejection_counts"],
            {
                "duplicate": 11,
                "too_long": 2,
                "network_error": 1,
                "provider_error": 0,
            },
        )
        self.assertTrue(providers["icanhazdadjoke"]["configured"])
        self.assertEqual(providers["groandeck"]["visible_posts"], 1)
        self.assertIsNone(providers["groandeck"]["average_interactions"])
        self.assertNotIn("did:audience", json.dumps(metrics))

    def test_provider_average_requires_minimum_visible_sample(self):
        uri_prefix = "at://did:bot/app.bsky.feed.post/"
        posts = [
            _post(f"{uri_prefix}{index}", likeCount=index)
            for index in range(dashboard.PROVIDER_COMPARISON_MIN_POSTS)
        ]
        state = {
            "posted_jokes": [
                {"post_uri": post["uri"], "provider": "sampled"} for post in posts
            ],
            "provider": {"failures": {}, "health_checks": {}},
        }

        below_minimum = dashboard._provider_metrics(state, posts[:-1])
        at_minimum = dashboard._provider_metrics(state, posts)

        self.assertIsNone(below_minimum["providers"][0]["average_interactions"])
        self.assertEqual(at_minimum["providers"][0]["average_interactions"], 14.5)
        self.assertEqual(
            at_minimum["minimum_comparison_posts"],
            dashboard.PROVIDER_COMPARISON_MIN_POSTS,
        )

    def test_latest_joke_skips_deleted_post(self):
        self.state["reports"]["deleted_post_uris"] = [self.latest_uri]
        self.assertEqual(dashboard._latest_joke_uri(self.state), self.first_uri)

    def test_top_posts_returns_six_highest_ranked_posts(self):
        posts = [
            _post(f"at://did:bot/app.bsky.feed.post/{index}", likeCount=index)
            for index in range(7)
        ]

        summaries = dashboard._top_post_summaries(posts, "thejokebot.bsky.social")

        self.assertEqual(len(summaries), 6)
        self.assertTrue(summaries[0]["uri"].endswith("/6"))
        self.assertTrue(summaries[-1]["uri"].endswith("/1"))

    def test_top_posts_by_window_ranks_only_posts_observed_in_each_period(self):
        now = datetime(2026, 8, 24, tzinfo=timezone.utc)
        recent = _post("at://did:bot/app.bsky.feed.post/recent", likeCount=2)
        recent["record"]["createdAt"] = "2026-08-23T00:00:00Z"
        monthly = _post("at://did:bot/app.bsky.feed.post/monthly", likeCount=5)
        monthly["record"]["createdAt"] = "2026-08-10T00:00:00Z"
        older = _post("at://did:bot/app.bsky.feed.post/older", likeCount=9)
        older["record"]["createdAt"] = "2026-07-01T00:00:00Z"

        windows = dashboard._top_posts_by_window(
            [recent, monthly, older], "thejokebot.bsky.social", now
        )

        self.assertEqual([post["uri"] for post in windows["7"]], [recent["uri"]])
        self.assertEqual(
            [post["uri"] for post in windows["30"]],
            [monthly["uri"], recent["uri"]],
        )
        self.assertEqual(
            [post["uri"] for post in windows["all"]],
            [older["uri"], monthly["uri"], recent["uri"]],
        )

    def test_repeated_feed_cursor_fails_closed(self):
        session = _Session(
            self.profile,
            self.latest_post,
            {
                None: {"feed": [], "cursor": "stalled"},
                "stalled": {"feed": [], "cursor": "stalled"},
            },
        )
        with self.assertRaisesRegex(RuntimeError, "repeated cursor"):
            dashboard.fetch_original_posts(session, "did:bot")

    def test_rejects_unknown_schema_version(self):
        with self.assertRaisesRegex(ValueError, "schema version"):
            dashboard._normalise_existing({"schema_version": 12, "snapshots": []})

    def test_normalise_existing_upgrades_schema_one(self):
        existing = {"schema_version": 1, "snapshots": []}
        self.assertEqual(
            dashboard._normalise_existing(existing)["schema_version"],
            dashboard.SCHEMA_VERSION,
        )

    def test_migrates_existing_history_into_sorted_months(self):
        existing = {
            "snapshots": [
                {
                    "period_start": "2026-09-01T00:00:00+00:00",
                    "collected_at": "2026-09-01T00:10:00+00:00",
                    "followers": 11,
                    "following": 21,
                    "profile_posts": 31,
                    "engagement_total": 41,
                    "source": "bluesky_snapshot",
                    "private": "discarded",
                },
                {
                    "period_start": "2026-08-31T18:00:00+00:00",
                    "collected_at": "2026-08-31T18:10:00+00:00",
                    "followers": 10,
                    "following": 20,
                    "profile_posts": 30,
                    "source": "bluesky_snapshot",
                },
                {
                    "period_start": "2026-08-31T23:59:59+00:00",
                    "collected_at": "2026-08-31T23:59:59+00:00",
                    "source": "workflow_history",
                },
            ],
            "workflow_activity": {
                "runs": [
                    {
                        "id": 7,
                        "attempt": 2,
                        "workflow": "bluesky_post_joke",
                        "created_at": "2026-09-01T00:05:00Z",
                        "provider_attempts": 2,
                        "starter_pack_follows": 3,
                        "starter_pack_scan_complete": 1,
                        "log_text": "discarded",
                    },
                    {
                        "id": 6,
                        "attempt": 1,
                        "created_at": "2026-08-31T20:05:00Z",
                        "follows": 1,
                        "unfollows": 0,
                    },
                ]
            },
            "daily_activity": [
                {
                    "date": "2026-08-31",
                    "joke_posts": 4,
                    "follows": 5,
                    "unfollows": 6,
                }
            ],
        }

        partitions = dashboard_history._partition_metrics(existing)

        self.assertEqual(list(partitions), ["2026-08", "2026-09"])
        self.assertEqual(
            partitions["2026-08"]["account_observations"][0]["followers"], 10
        )
        self.assertEqual(partitions["2026-08"]["daily_activity"][0]["joke_posts"], 4)
        self.assertEqual(
            partitions["2026-08"]["activity_runs"][0]["workflow"],
            "legacy_activity",
        )
        self.assertEqual(partitions["2026-09"]["activity_runs"][0]["attempt"], 2)
        self.assertEqual(
            partitions["2026-09"]["activity_runs"][0]["starter_pack_follows"],
            3,
        )
        serialised = json.dumps(partitions)
        self.assertNotIn("workflow_history", serialised)
        self.assertNotIn("private", serialised)
        self.assertNotIn("log_text", serialised)

    def test_history_merge_replaces_same_identity_and_sorts(self):
        partition = dashboard_history._empty_history_partition("2026-08")
        dashboard_history._merge_history_records(
            partition,
            "account_observations",
            [
                {"period_start": "2026-08-31T18:00:00+00:00", "followers": 1},
                {"period_start": "2026-08-31T12:00:00+00:00", "followers": 2},
            ],
        )
        dashboard_history._merge_history_records(
            partition,
            "account_observations",
            [{"period_start": "2026-08-31T18:00:00+00:00", "followers": 3}],
        )

        self.assertEqual(
            [item["followers"] for item in partition["account_observations"]],
            [2, 3],
        )

    def test_history_merge_replaces_legacy_activity_with_attributed_run(self):
        partition = dashboard_history._empty_history_partition("2026-08")
        dashboard_history._merge_history_records(
            partition,
            "activity_runs",
            [
                {
                    "id": 7,
                    "attempt": 1,
                    "workflow": "legacy_activity",
                    "created_at": "2026-08-31T12:00:00Z",
                }
            ],
        )
        dashboard_history._merge_history_records(
            partition,
            "activity_runs",
            [
                {
                    "id": 7,
                    "attempt": 1,
                    "workflow": "bluesky_follows_and_likes",
                    "created_at": "2026-08-31T12:00:00Z",
                }
            ],
        )

        self.assertEqual(len(partition["activity_runs"]), 1)
        self.assertEqual(
            partition["activity_runs"][0]["workflow"],
            "bluesky_follows_and_likes",
        )

    def test_history_rejects_non_utc_timestamp(self):
        with self.assertRaisesRegex(ValueError, "UTC"):
            dashboard_history._utc_month("2026-08-31T18:00:00+01:00")

    def test_writes_and_loads_monthly_history_with_manifest(self):
        existing = {
            "snapshots": [
                {
                    "period_start": "2026-07-31T18:00:00+00:00",
                    "collected_at": "2026-07-31T18:15:00+00:00",
                    "followers": 9,
                    "following": 19,
                    "profile_posts": 29,
                    "source": "bluesky_snapshot",
                },
                {
                    "period_start": "2026-08-01T00:00:00+00:00",
                    "collected_at": "2026-08-01T00:15:00+00:00",
                    "followers": 10,
                    "following": 20,
                    "profile_posts": 30,
                    "source": "bluesky_snapshot",
                },
            ],
            "daily_activity": [
                {"date": "2026-07-31", "joke_posts": 4, "follows": 5, "unfollows": 6}
            ],
        }
        partitions = dashboard_history._partition_metrics(existing)
        now = datetime(2026, 9, 1, tzinfo=timezone.utc)

        with TemporaryDirectory() as temporary_directory:
            history_dir = Path(temporary_directory)
            dashboard_history._write_history(partitions, now, history_dir=history_dir)
            loaded = dashboard_history._load_history_partitions(history_dir)
            manifest = json.loads((history_dir / "index.json").read_text())
            daily = json.loads((history_dir / "daily.json").read_text())

        self.assertEqual(loaded, partitions)
        self.assertEqual(
            [month["month"] for month in manifest["months"]],
            ["2026-07", "2026-08"],
        )
        self.assertEqual(daily["snapshots"][0]["followers"], 9)
        self.assertEqual(daily["snapshots"][0]["source"], "bluesky_daily")
        self.assertEqual(daily["daily_activity"][0]["joke_posts"], 4)

    def test_history_partition_rejects_record_in_wrong_month(self):
        partition = dashboard_history._empty_history_partition("2026-08")
        partition["account_observations"] = [
            {
                "period_start": "2026-09-01T00:00:00+00:00",
                "collected_at": "2026-09-01T00:01:00+00:00",
            }
        ]

        with self.assertRaisesRegex(ValueError, "wrong month"):
            dashboard_history._validate_history_partition(partition, "2026-08")

    def test_history_partition_rejects_unsorted_records(self):
        partition = dashboard_history._empty_history_partition("2026-08")
        partition["daily_activity"] = [
            {"date": "2026-08-02"},
            {"date": "2026-08-01"},
        ]

        with self.assertRaisesRegex(ValueError, "not sorted"):
            dashboard_history._validate_history_partition(partition, "2026-08")

    def test_history_partition_rejects_invalid_shape_and_identity(self):
        partition = dashboard_history._empty_history_partition("2026-08")
        partition["schema_version"] = 0
        with self.assertRaisesRegex(ValueError, "schema version"):
            dashboard_history._validate_history_partition(partition, "2026-08")

        partition = dashboard_history._empty_history_partition("2026-09")
        with self.assertRaisesRegex(ValueError, "month"):
            dashboard_history._validate_history_partition(partition, "2026-08")

        partition = dashboard_history._empty_history_partition("2026-08")
        partition["daily_activity"] = {}
        with self.assertRaisesRegex(ValueError, "must be a list"):
            dashboard_history._validate_history_partition(partition, "2026-08")

        duplicate = {"date": "2026-08-01"}
        partition["daily_activity"] = [duplicate, duplicate]
        with self.assertRaisesRegex(ValueError, "duplicates"):
            dashboard_history._validate_history_partition(partition, "2026-08")

    def test_history_storage_handles_missing_merge_and_unchanged_write(self):
        incoming = dashboard_history._empty_history_partition("2026-08")
        incoming["daily_activity"] = [
            {"date": "2026-08-01", "joke_posts": 1, "follows": 0, "unfollows": 0}
        ]

        merged = dashboard_history._merge_history_partitions({}, {"2026-08": incoming})

        with TemporaryDirectory() as temporary_directory:
            history_dir = Path(temporary_directory) / "missing"
            self.assertEqual(
                dashboard_history._load_history_partitions(history_dir), {}
            )
            output = history_dir / "item.json"
            dashboard_history._write_json(output, {"value": 1})
            modified_at = output.stat().st_mtime_ns
            dashboard_history._write_json(output, {"value": 1})
            self.assertEqual(output.stat().st_mtime_ns, modified_at)

        self.assertEqual(
            merged["2026-08"]["daily_activity"], incoming["daily_activity"]
        )

    def test_collector_existing_reads_and_validates_stored_metadata(self):
        now = datetime(2026, 9, 1, tzinfo=timezone.utc)
        with TemporaryDirectory() as temporary_directory:
            history_dir = Path(temporary_directory)
            collector_path = history_dir / "collector.json"
            collector_path.write_text(
                json.dumps(
                    {
                        "schema_version": dashboard_history.HISTORY_SCHEMA_VERSION,
                        "coverage_start": "2026-08-01T00:00:00+00:00",
                        "expired_before": "2026-08-02T00:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )

            rebuilt = dashboard_history._collector_existing({}, now, history_dir)
            self.assertEqual(
                rebuilt["workflow_activity"]["coverage_start"],
                "2026-08-01T00:00:00+00:00",
            )

            collector_path.write_text(
                json.dumps({"schema_version": 0}), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "collector schema"):
                dashboard_history._collector_existing({}, now, history_dir)

    def test_archives_allowlisted_automation_and_operational_telemetry(self):
        generated_at = "2026-08-31T18:15:00+00:00"
        metrics = {
            "generated_at": generated_at,
            "snapshots": [],
            "daily_activity": [],
            "providers": {
                "providers": [
                    {
                        "name": "jokeapi",
                        "published": 10,
                        "visible_posts": 8,
                        "average_interactions": 4.5,
                        "fallthroughs": 2,
                        "rejection_counts": {"duplicate": 3},
                        "healthy": True,
                        "configured": True,
                        "last_health_check_at": 123,
                        "consecutive_health_failures": 0,
                        "last_failure_reason": "discarded",
                    }
                ]
            },
            "posting_delivery": {
                "schedule": "private schedule detail",
                "current_streak": 7,
                "windows": {"7": {"expected": 42, "delivered": 40}},
            },
            "network_maintenance": {
                "response_window": {"active": 5},
                "private_state": "discarded upstream",
            },
            "audience_growth": {
                "window_days": 30,
                "net_followers": {"7": 4, "30": 12},
                "sources": {
                    "followback": {
                        "denominator": "candidates",
                        "considered": 3,
                        "acquired": 3,
                        "success_rate": 100.0,
                        "private_member_hash": "discarded",
                    }
                },
                "cohorts": {
                    "checkpoint_days": [30, 90],
                    "coverage_started_at": "2026-08-01T00:00:00+00:00",
                    "periods": [],
                    "members": {"private-hash": {}},
                },
                "coverage": {"social_started_at": "2026-08-01T00:00:00Z"},
            },
            "starter_pack_attribution": {
                "total_follows": 6,
                "windows": {"7": 2, "30": 6},
                "packs": [
                    {
                        "name": "Comedy",
                        "follows": 6,
                        "windows": {"7": 2, "30": 6},
                        "share_30_day": 100.0,
                    }
                ],
            },
        }
        workflow_runs = [
            {
                "id": 12,
                "run_attempt": 2,
                "name": "python_tests",
                "created_at": "2026-08-31T17:00:00Z",
                "updated_at": "2026-08-31T17:05:00Z",
                "status": "completed",
                "conclusion": "success",
                "head_sha": "discarded",
            },
            {
                "id": 13,
                "name": "untracked_workflow",
                "created_at": "2026-08-31T17:00:00Z",
            },
        ]

        partitions = dashboard_history._history_from_collection(metrics, workflow_runs)

        partition = partitions["2026-08"]
        self.assertEqual(partition["automation_runs"][0]["attempt"], 2)
        self.assertEqual(
            partition["operational_observations"][0]["providers"][0]["name"],
            "jokeapi",
        )
        self.assertEqual(
            partition["operational_observations"][0]["network_maintenance"][
                "response_window"
            ]["active"],
            5,
        )
        self.assertEqual(
            partition["operational_observations"][0]["starter_pack_attribution"][
                "total_follows"
            ],
            6,
        )
        self.assertEqual(
            partition["operational_observations"][0]["audience_growth"][
                "net_followers"
            ]["30"],
            12,
        )
        serialised = json.dumps(partition)
        self.assertNotIn("head_sha", serialised)
        self.assertNotIn("untracked_workflow", serialised)
        self.assertNotIn("last_failure_reason", serialised)
        self.assertNotIn("private schedule detail", serialised)
        self.assertNotIn("private_state", serialised)
        self.assertNotIn("private_member_hash", serialised)
        self.assertNotIn("private-hash", serialised)

    def test_collector_existing_rebuilds_recent_cache_from_history(self):
        existing = {
            "workflow_activity": {
                "coverage_start": "2026-07-01T00:00:00+00:00",
                "expired_before": "2026-07-15T00:00:00+00:00",
            }
        }
        partitions = dashboard_history._partition_metrics(
            {
                "snapshots": [
                    {
                        "period_start": "2026-07-31T18:00:00+00:00",
                        "collected_at": "2026-07-31T18:05:00+00:00",
                        "source": "bluesky_snapshot",
                    },
                    {
                        "period_start": "2026-08-31T18:00:00+00:00",
                        "collected_at": "2026-08-31T18:05:00+00:00",
                        "source": "bluesky_snapshot",
                    },
                ],
                "workflow_activity": {
                    "runs": [
                        {
                            "id": 4,
                            "attempt": 1,
                            "workflow": "bluesky_post_joke",
                            "created_at": "2026-08-31T16:00:00Z",
                        }
                    ]
                },
            }
        )
        now = datetime(2026, 9, 1, tzinfo=timezone.utc)

        with TemporaryDirectory() as temporary_directory:
            history_dir = Path(temporary_directory)
            dashboard_history._write_history(
                partitions, now, existing["workflow_activity"], history_dir
            )
            rebuilt = dashboard_history._collector_existing(
                partitions, now, history_dir
            )

        self.assertEqual(len(rebuilt["snapshots"]), 2)
        self.assertEqual(rebuilt["snapshots"][0]["source"], "bluesky_snapshot")
        self.assertEqual(rebuilt["workflow_activity"]["runs"][0]["id"], 4)
        self.assertEqual(
            rebuilt["workflow_activity"]["expired_before"],
            "2026-07-15T00:00:00+00:00",
        )

    def test_compact_metrics_keeps_rolling_data_and_removes_collector_cache(self):
        now = datetime(2026, 9, 1, tzinfo=timezone.utc)
        metrics = {
            "snapshots": [
                {"collected_at": "2026-07-01T00:00:00Z"},
                {"collected_at": "2026-08-31T00:00:00Z"},
            ],
            "daily_activity": [
                {"date": "2026-07-01"},
                {"date": "2026-08-31"},
            ],
            "workflow_activity": {"runs": [{"id": 1}]},
        }

        compact = dashboard_history._compact_metrics(metrics, now)

        self.assertEqual(compact["snapshots"], [metrics["snapshots"][1]])
        self.assertEqual(compact["daily_activity"], [metrics["daily_activity"][1]])
        self.assertNotIn("workflow_activity", compact)

    def test_parses_and_summarises_moderation_without_identifiers(self):
        line = bluesky_process_reports._moderation_summary_line(3, 2, 1, 4)

        counts = dashboard_workflows._workflow_activity_counts(
            "bluesky_process_reports", line
        )
        assert counts is not None
        activity = {
            "runs": [
                {
                    "workflow": "bluesky_process_reports",
                    "created_at": "2026-08-22T10:00:00Z",
                    **counts,
                }
            ]
        }
        summary = dashboard._moderation_metrics(activity)

        self.assertEqual(summary["proposals"], 3)
        self.assertEqual(summary["acknowledgements"], 2)
        self.assertEqual(summary["approved_removals"], 1)
        self.assertEqual(summary["unresolved"], 4)
        self.assertNotIn("uri", json.dumps(summary))

    def test_parses_and_summarises_provider_pressure_from_run_events(self):
        line = bluesky_post_joke._provider_summary_line(
            [("jokeapi", "duplicates", {"duplicate": 4, "too_long": 1})],
            "jokeapi",
            "groandeck",
            True,
        )
        counts = dashboard_workflows._workflow_activity_counts(
            "bluesky_post_joke", line
        )
        assert counts is not None
        activity = {
            "runs": [
                {
                    "workflow": "bluesky_post_joke",
                    "created_at": "2026-08-22T10:00:00Z",
                    **counts,
                }
            ]
        }

        pressure = dashboard._provider_pressure_metrics(
            activity, datetime(2026, 8, 24, tzinfo=timezone.utc)
        )

        self.assertEqual(pressure["windows"]["7"]["completed_runs"], 1)
        self.assertEqual(pressure["windows"]["7"]["average_attempts"], 2.0)
        self.assertEqual(pressure["windows"]["7"]["fallthrough_rate"], 100.0)
        self.assertEqual(
            pressure["windows"]["7"]["rejections"],
            {
                "duplicate": 4,
                "too_long": 1,
                "network_error": 0,
                "provider_error": 0,
            },
        )
        self.assertEqual(pressure["windows"]["7"]["starting_providers"], {"jokeapi": 1})
        self.assertEqual(
            pressure["windows"]["7"]["successful_sources"], {"groandeck": 1}
        )

    def test_parses_provider_summary_from_before_starting_provider_telemetry(self):
        counts = dashboard_workflows._provider_activity_counts(
            "Provider summary: attempts=1, successful_source=jokeapi, "
            "fallthrough=false, static_fallback=false, duplicate=0, "
            "too_long=0, network_error=0, provider_error=0, posted=true."
        )

        assert counts is not None
        self.assertIsNone(counts["starting_provider"])
        self.assertEqual(counts["successful_source"], "jokeapi")

    def test_engagement_momentum_requires_full_observed_windows(self):
        now = datetime(2026, 8, 31, 12, tzinfo=timezone.utc)
        snapshots = [
            {
                "source": "bluesky_snapshot",
                "collected_at": "2026-08-01T12:00:00Z",
                "engagement_total": 100,
            },
            {
                "source": "bluesky_snapshot",
                "collected_at": "2026-08-24T12:00:00Z",
                "engagement_total": 130,
            },
            {
                "source": "bluesky_snapshot",
                "collected_at": now.isoformat(),
                "engagement_total": 145,
            },
        ]

        momentum = dashboard._engagement_momentum(snapshots, now)

        self.assertEqual(momentum["deltas"], {"7": 15, "30": 45})
        self.assertEqual(momentum["basis"], "visible_joke_snapshot_total")

    def test_parses_confirmed_follow_and_unfollow_counts(self):
        follows_and_likes = "\n".join(
            [
                "\x1b[32mFollowed did:...one\x1b[0m",
                "Followed interactor did:...two",
                "Followed 1 new interactor.",
            ]
        )
        discovery = "\n".join(
            [
                "Total users to follow: 8",
                "Unexpected error trying to follow did:...failed: timeout",
            ]
        )
        discovery_summary = (
            "Discovery summary: selected=8, followed=6, failed=2, dry_run=false."
        )
        social_summary = bluesky_follows_and_likes._social_summary_line(
            {
                "follow_back_candidates": 8,
                "follow_back_added": 5,
                "protected": 3,
                "interaction_candidates": 12,
                "interaction_eligible": 4,
                "interaction_added": 3,
                "interactions_liked": 7,
                "joke_replies": 2,
                "starter_pack_follows": 0,
                "starter_pack_scan_complete": 0,
                "failed": 2,
            },
            dry_run=False,
        )

        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follows_and_likes", follows_and_likes
            ),
            {
                "follows": 2,
                "unfollows": 0,
                "social_summary_observed": False,
            },
        )
        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follows_and_likes", social_summary
            ),
            {
                "follows": 8,
                "unfollows": 0,
                "social_summary_observed": True,
                "follow_back_candidates": 8,
                "follow_back_added": 5,
                "protected": 3,
                "interaction_candidates": 12,
                "interaction_eligible": 4,
                "interaction_added": 3,
                "interactions_liked": 7,
                "joke_replies": 2,
                "starter_pack_follows": 0,
                "starter_pack_scan_complete": 0,
                "failed": 2,
            },
        )

        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follow_fellows", discovery
            ),
            {"follows": 7, "unfollows": 0, "selected": 8, "failed": 1},
        )
        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follow_fellows", discovery_summary
            ),
            {"follows": 6, "unfollows": 0, "selected": 8, "failed": 2},
        )
        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_unfollow",
                "Found 9 users to unfollow (excluding ignorable accounts).\n"
                "Run stopped early after throttle detection.\n"
                "Summary: processed=5, unfollowed=4, failed=1, missing_uri=0.",
            ),
            {
                "follows": 0,
                "unfollows": 4,
                "eligible": 9,
                "processed": 5,
                "failed": 1,
                "missing_uri": 0,
                "stopped_early": True,
            },
        )
        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follow_fellows",
                "Dry-run mode enabled.\nTotal users to follow: 8",
            ),
            {"follows": 0, "unfollows": 0},
        )

    def test_social_summary_parser_does_not_cross_lines(self):
        plain_text = (
            "Social summary: follow_back_candidates=8,\n"
            "follow_back_added=5, dry_run=false."
        )

        self.assertEqual(dashboard_workflows._social_summary_counts(plain_text), {})

    def test_activity_parsers_reject_unrecognised_summaries(self):
        self.assertIsNone(dashboard_workflows._moderation_activity_counts("missing"))
        self.assertIsNone(dashboard_workflows._unfollow_activity_counts("missing"))
        self.assertIsNone(dashboard_workflows._provider_activity_counts("missing"))
        self.assertIsNone(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_follow_fellows", "missing"
            )
        )
        self.assertEqual(
            dashboard_workflows._workflow_activity_counts(
                "bluesky_manage_starter_pack", "Followed list member did:...one"
            ),
            {"follows": 1, "unfollows": 0},
        )
        self.assertIsNone(
            dashboard_workflows._workflow_activity_counts("unknown", "missing")
        )

    def test_fetch_workflow_run_logs_reads_zip_archive(self):
        logs = dashboard_workflows.fetch_workflow_run_logs(
            _LogSession(_log_archive("Followed did:...safe")),
            "owner/repository",
            123,
            "token",
        )

        self.assertEqual(logs, "Followed did:...safe")

    def test_fetch_workflow_logs_uses_the_requested_attempt_endpoint(self):
        session = Mock()
        session.get.return_value.content = _log_archive("safe summary")
        result = dashboard_workflows.fetch_workflow_run_logs(
            session,
            "owner/repository",
            123,
            None,
            attempt=2,
            retry_call=lambda call, **kwargs: call(),
        )
        self.assertEqual(result, "safe summary")
        self.assertEqual(
            session.get.call_args.args[0],
            "https://api.github.com/repos/owner/repository/actions/runs/123/attempts/2/logs",
        )

    def test_collector_workflow_wrappers_preserve_injected_seams(self):
        session = object()
        now = datetime(2026, 8, 22, 6, tzinfo=timezone.utc)
        with (
            patch.object(
                dashboard_workflows, "fetch_workflow_runs", return_value=[]
            ) as fetch_runs,
            patch.object(
                dashboard_workflows, "fetch_workflow_run_logs", return_value="logs"
            ) as fetch_logs,
            patch.object(
                dashboard_workflows, "collect_workflow_activity", return_value={}
            ) as collect_activity,
        ):
            self.assertEqual(
                dashboard_collector.fetch_workflow_runs(
                    session, "owner/repository", "token", now, max_pages=3
                ),
                [],
            )
            self.assertEqual(
                dashboard_collector.fetch_workflow_run_logs(
                    session, "owner/repository", 123, "token"
                ),
                "logs",
            )
            self.assertEqual(
                dashboard_collector.collect_workflow_activity(
                    session, "owner/repository", "token", [], None, now
                ),
                {},
            )

        fetch_runs.assert_called_once_with(
            session,
            "owner/repository",
            "token",
            now,
            max_pages=3,
            retry_call=dashboard_collector.retry_network_call,
        )
        fetch_logs.assert_called_once_with(
            session,
            "owner/repository",
            123,
            "token",
            attempt=1,
            retry_call=dashboard_collector.retry_network_call,
        )
        collect_activity.assert_called_once_with(
            session,
            "owner/repository",
            "token",
            [],
            None,
            now,
            fetch_logs=dashboard_collector.fetch_workflow_run_logs,
        )

    def test_fetch_workflow_runs_rejects_invalid_and_unbounded_pages(self):
        invalid_session = _WorkflowSession({1: None})
        collected_at = datetime(2026, 8, 22, 6, tzinfo=timezone.utc)

        def fetch_invalid_runs():
            dashboard_workflows.fetch_workflow_runs(
                invalid_session,
                "owner/repository",
                None,
                collected_at,
            )

        with self.assertRaisesRegex(ValueError, "workflow_runs"):
            fetch_invalid_runs()

        full_page = [{} for _ in range(100)]
        bounded_session = _WorkflowSession({1: full_page})

        def fetch_bounded_runs():
            dashboard_workflows.fetch_workflow_runs(
                bounded_session,
                "owner/repository",
                None,
                collected_at,
                max_pages=1,
            )

        with self.assertRaisesRegex(RuntimeError, "safety limit"):
            fetch_bounded_runs()

    def test_fetch_workflow_logs_rejects_oversized_archives(self):
        oversized_archive_session = _LogSession(b"too large")
        oversized_logs_session = _LogSession(_log_archive("too large"))

        def fetch_oversized_archive():
            dashboard_workflows.fetch_workflow_run_logs(
                oversized_archive_session,
                "owner/repository",
                123,
                None,
            )

        with (
            patch.object(dashboard_workflows, "MAX_WORKFLOW_LOG_BYTES", 1),
            self.assertRaisesRegex(ValueError, "archive.*too large"),
        ):
            fetch_oversized_archive()

        def fetch_oversized_logs():
            dashboard_workflows.fetch_workflow_run_logs(
                oversized_logs_session,
                "owner/repository",
                123,
                None,
            )

        with (
            patch.object(dashboard_workflows, "MAX_WORKFLOW_LOG_UNCOMPRESSED_BYTES", 1),
            self.assertRaisesRegex(ValueError, "logs.*too large"),
        ):
            fetch_oversized_logs()

    def test_collect_workflow_activity_does_not_retry_expired_or_cached_runs(self):
        existing = {
            "workflow_activity": {
                "expired_before": "2026-08-20T00:00:00+00:00",
                "runs": [
                    {
                        "id": 2,
                        "attempt": 1,
                        "workflow": "bluesky_follows_and_likes",
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 3,
                        "unfollows": 0,
                        "social_summary_observed": True,
                        "follow_back_candidates": 3,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 1,
                "run_attempt": 1,
                "name": "bluesky_follows_and_likes",
                "conclusion": "success",
                "created_at": "2026-08-19T00:00:00Z",
            },
            {
                "id": 2,
                "run_attempt": 1,
                "name": "bluesky_follows_and_likes",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            },
        ]

        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_not_called()
        self.assertEqual(activity["expired_before"], "2026-08-20T00:00:00+00:00")
        self.assertEqual([item["id"] for item in activity["runs"]], [2])

    def test_collect_workflow_activity_marks_legacy_social_run_checked(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 2,
                        "attempt": 1,
                        "workflow": "bluesky_follows_and_likes",
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 3,
                        "unfollows": 0,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 2,
                "run_attempt": 1,
                "name": "bluesky_follows_and_likes",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]

        with patch.object(
            dashboard_workflows,
            "fetch_workflow_run_logs",
            return_value="Followed did:plc:example",
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertFalse(activity["runs"][0]["social_summary_observed"])
        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                {"workflow_activity": activity},
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
        fetch_logs.assert_not_called()

    def test_collect_workflow_activity_upgrades_cached_social_run_once(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 2,
                        "attempt": 1,
                        "workflow": "bluesky_follows_and_likes",
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 3,
                        "unfollows": 0,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 2,
                "run_attempt": 1,
                "name": "bluesky_follows_and_likes",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]
        log_text = (
            "Social summary: follow_back_candidates=5, follow_back_added=2, "
            "protected=1, interaction_candidates=4, interaction_eligible=3, "
            "interaction_added=1, interactions_liked=2, joke_replies=1, "
            "failed=0, dry_run=false."
        )

        with patch.object(
            dashboard_workflows, "fetch_workflow_run_logs", return_value=log_text
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertTrue(activity["runs"][0]["social_summary_observed"])
        self.assertEqual(activity["runs"][0]["follow_back_candidates"], 5)
        self.assertEqual(activity["runs"][0]["interaction_eligible"], 3)
        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                {"workflow_activity": activity},
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
        fetch_logs.assert_not_called()

    def test_collect_workflow_activity_upgrades_legacy_discovery_once(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 2,
                        "attempt": 1,
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 3,
                        "unfollows": 0,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 2,
                "run_attempt": 1,
                "name": "bluesky_follow_fellows",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]

        with patch.object(
            dashboard_workflows,
            "fetch_workflow_run_logs",
            return_value=(
                "Discovery summary: selected=5, followed=3, failed=2, dry_run=false."
            ),
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertEqual(
            activity["runs"],
            [
                {
                    "id": 2,
                    "attempt": 1,
                    "workflow": "bluesky_follow_fellows",
                    "created_at": "2026-08-21T00:00:00Z",
                    "follows": 3,
                    "unfollows": 0,
                    "selected": 5,
                    "failed": 2,
                    "conclusion": "success",
                }
            ],
        )

        complete_existing = {"workflow_activity": activity}
        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                complete_existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_not_called()

    def test_collect_workflow_activity_marks_expired_legacy_discovery(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 2,
                        "attempt": 1,
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 3,
                        "unfollows": 0,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 2,
                "run_attempt": 1,
                "name": "bluesky_follow_fellows",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]
        response = dashboard_workflows.requests.Response()
        response.status_code = 410
        expired = dashboard_workflows.requests.HTTPError(response=response)

        with patch.object(
            dashboard_workflows, "fetch_workflow_run_logs", side_effect=expired
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertEqual(activity["expired_before"], "2026-08-21T00:00:00+00:00")
        self.assertEqual(activity["coverage_start"], "2026-08-21T00:00:00+00:00")
        self.assertEqual(activity["runs"], existing["workflow_activity"]["runs"])
        self.assertEqual(dashboard._discovery_metrics(activity)["completed_runs"], 0)

    def test_collect_workflow_activity_upgrades_cached_unfollow_once(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 3,
                        "attempt": 1,
                        "workflow": "bluesky_unfollow",
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 0,
                        "unfollows": 4,
                    }
                ],
            }
        }
        workflow_runs = [
            {
                "id": 3,
                "run_attempt": 1,
                "name": "bluesky_unfollow",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]
        log_text = (
            "Found 9 users to unfollow (excluding ignorable accounts).\n"
            "Summary: processed=5, unfollowed=4, failed=1, missing_uri=0."
        )

        with patch.object(
            dashboard_workflows, "fetch_workflow_run_logs", return_value=log_text
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertEqual(activity["runs"][0]["eligible"], 9)
        self.assertEqual(activity["runs"][0]["processed"], 5)
        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                {"workflow_activity": activity},
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
        fetch_logs.assert_not_called()

    def test_collect_workflow_activity_upgrades_cached_provider_run_once(self):
        existing = {
            "workflow_activity": {
                "runs": [
                    {
                        "id": 4,
                        "attempt": 1,
                        "workflow": "bluesky_post_joke",
                        "created_at": "2026-08-21T00:00:00Z",
                        "follows": 0,
                        "unfollows": 0,
                    }
                ]
            }
        }
        workflow_runs = [
            {
                "id": 4,
                "run_attempt": 1,
                "name": "bluesky_post_joke",
                "conclusion": "success",
                "created_at": "2026-08-21T00:00:00Z",
            }
        ]
        log_text = bluesky_post_joke._provider_summary_line(
            [], "jokeapi", "jokeapi", True
        )

        with patch.object(
            dashboard_workflows, "fetch_workflow_run_logs", return_value=log_text
        ) as fetch_logs:
            activity = dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                existing,
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )

        fetch_logs.assert_called_once()
        self.assertEqual(activity["runs"][0]["provider_attempts"], 1)
        self.assertEqual(activity["runs"][0]["starting_provider"], "jokeapi")
        self.assertEqual(activity["runs"][0]["successful_source"], "jokeapi")
        with patch.object(dashboard_workflows, "fetch_workflow_run_logs") as fetch_logs:
            dashboard_workflows.collect_workflow_activity(
                object(),
                "owner/repository",
                "token",
                workflow_runs,
                {"workflow_activity": activity},
                datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
        fetch_logs.assert_not_called()

    def test_summarises_discovery_runs_without_identifiers(self):
        activity = {
            "window_days": 30,
            "runs": [
                {
                    "workflow": "bluesky_follow_fellows",
                    "created_at": "2026-08-20T01:10:00Z",
                    "selected": 8,
                    "follows": 6,
                    "failed": 2,
                },
                {
                    "workflow": "bluesky_follow_fellows",
                    "created_at": "2026-08-22T01:10:00Z",
                    "selected": 5,
                    "follows": 0,
                    "failed": 5,
                },
                {
                    "workflow": "bluesky_follows_and_likes",
                    "created_at": "2026-08-22T02:20:00Z",
                    "follows": 3,
                },
            ],
        }

        summary = dashboard._discovery_metrics(activity)

        self.assertEqual(summary["completed_runs"], 2)
        self.assertEqual(summary["selected"], 13)
        self.assertEqual(summary["followed"], 6)
        self.assertEqual(summary["failed"], 7)
        self.assertEqual(summary["completion_rate"], 46.2)
        self.assertEqual(summary["average_per_run"], 3.0)
        self.assertEqual(summary["median_per_run"], 3.0)
        self.assertEqual(summary["zero_result_runs"], 1)
        self.assertNotIn("id", json.dumps(summary))

    def test_summarises_social_and_network_activity_without_identifiers(self):
        now = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
        activity = {
            "runs": [
                {
                    "workflow": "bluesky_follows_and_likes",
                    "created_at": "2026-08-22T10:00:00Z",
                    "follow_back_candidates": 8,
                    "follow_back_added": 5,
                    "protected": 3,
                    "interaction_candidates": 12,
                    "interaction_eligible": 4,
                    "interaction_added": 3,
                    "interactions_liked": 7,
                    "joke_replies": 2,
                    "failed": 2,
                },
                {
                    "workflow": "bluesky_unfollow",
                    "created_at": "2026-08-01T13:00:00Z",
                    "eligible": 9,
                    "processed": 5,
                    "unfollows": 4,
                    "failed": 1,
                    "missing_uri": 0,
                    "stopped_early": True,
                },
            ]
        }
        state = {
            "follow_grace": {
                "entries": [
                    {
                        "did": "did:private:one",
                        "followed_at": now.timestamp(),
                        "source": "follow_fellows",
                    },
                    {
                        "did": "did:private:two",
                        "followed_at": now.timestamp(),
                        "source": "interaction",
                    },
                ]
            }
        }

        social = dashboard._social_activity_metrics(activity)
        network = dashboard._network_maintenance_metrics(state, activity, now)

        self.assertEqual(social["follow_back_added"], 5)
        self.assertEqual(social["interaction_added"], 3)
        self.assertEqual(social["interactions_liked"], 7)
        self.assertEqual(social["joke_replies"], 2)
        self.assertEqual(network["response_window"]["active"], 2)
        self.assertEqual(network["response_window"]["by_source"]["discovery"], 1)
        self.assertEqual(network["unfollow"]["cap_remaining"], 4)
        self.assertEqual(network["unfollow"]["stopped_early_runs"], 1)
        public_metrics = json.dumps({"social": social, "network": network})
        self.assertNotIn("did:private", public_metrics)
        self.assertNotIn('"id"', public_metrics)

    def test_starter_pack_metrics_export_only_aggregate_public_data(self):
        now = datetime(2026, 8, 31, 12, tzinfo=timezone.utc)
        state = {
            "follow_tracking": {
                "starter_pack_attribution": {
                    "coverage_started_at": "2026-08-01T12:00:00Z",
                    "last_checked_at": "2026-08-31T11:00:00Z",
                    "high_water_indexed_at": "2026-08-31T10:00:00Z",
                    "boundary_notification_hashes": ["private-hash"],
                    "packs": {
                        "at://did:plc:creator/app.bsky.graph.starterpack/comedy": {
                            "name": "Comedy people",
                            "creator_handle": "creator.example",
                            "daily_counts": {
                                "2026-08-01": 3,
                                "2026-08-02": 2,
                                "2026-08-31": 4,
                            },
                        }
                    },
                }
            }
        }

        metrics = dashboard._starter_pack_attribution_metrics(state, now)

        self.assertEqual(metrics["total_follows"], 6)
        self.assertEqual(metrics["windows"], {"7": 4, "30": 6})
        self.assertEqual(metrics["packs"][0]["follows"], 6)
        self.assertEqual(metrics["packs"][0]["share_30_day"], 100.0)
        self.assertEqual(
            metrics["packs"][0]["url"],
            "https://bsky.app/starter-pack/did:plc:creator/comedy",
        )
        public_metrics = json.dumps(metrics)
        self.assertNotIn("private-hash", public_metrics)
        self.assertNotIn("high_water", public_metrics)
        self.assertNotIn("daily_counts", public_metrics)

    def test_audience_growth_keeps_source_denominators_and_aggregate_cohorts(self):
        now = datetime(2026, 9, 5, 12, tzinfo=timezone.utc)
        acquired_at = int(datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp())
        state = dashboard.bot_state._default_state()
        dashboard.bot_state.record_acquisition(
            state, "did:private:retained", "interaction", acquired_at=acquired_at
        )
        dashboard.bot_state.reconcile_acquisition_cohorts(
            state,
            {"did:private:retained"},
            observed_at=acquired_at + 30 * 24 * 60 * 60,
        )
        snapshots = [
            {
                "source": "bluesky_snapshot",
                "collected_at": "2026-08-01T12:00:00+00:00",
                "followers": 90,
            },
            {
                "source": "bluesky_snapshot",
                "collected_at": "2026-08-29T12:00:00+00:00",
                "followers": 100,
            },
            {
                "source": "bluesky_snapshot",
                "collected_at": now.isoformat(),
                "followers": 108,
            },
        ]
        discovery = {
            "selected": 20,
            "followed": 10,
            "coverage_start": "2026-08-06T00:00:00Z",
            "runs": [],
        }
        social = {
            "follow_back_candidates": 8,
            "follow_back_added": 8,
            "interaction_eligible": 5,
            "interaction_added": 3,
            "runs": [{"created_at": "2026-08-06T01:00:00Z"}],
        }

        metrics = dashboard._audience_growth_metrics(
            state, snapshots, discovery, social, now
        )

        self.assertEqual(metrics["net_followers"], {"7": 8, "30": 18})
        self.assertEqual(
            metrics["sources"]["interaction"],
            {
                "denominator": "eligible",
                "considered": 5,
                "acquired": 3,
                "success_rate": 60.0,
            },
        )
        checkpoint = metrics["cohorts"]["periods"][0]["checkpoints"]["30"]
        self.assertEqual(checkpoint["observed"], 1)
        self.assertEqual(checkpoint["rate"], 100.0)
        public_metrics = json.dumps(metrics)
        self.assertNotIn("did:private", public_metrics)
        self.assertNotIn("members", public_metrics)

    def test_audience_growth_marks_unobserved_windows_unavailable(self):
        now = datetime(2026, 9, 5, 12, tzinfo=timezone.utc)
        snapshots = [
            {
                "source": "bluesky_snapshot",
                "collected_at": now.isoformat(),
                "followers": 108,
            }
        ]

        metrics = dashboard._audience_growth_metrics({}, snapshots, {}, {}, now)

        self.assertEqual(metrics["net_followers"], {"7": None, "30": None})
        self.assertIsNone(metrics["sources"]["discovery"]["success_rate"])
        self.assertEqual(metrics["cohorts"]["periods"], [])

    def test_reconstructs_following_and_posts_without_inventing_followers(self):
        now = datetime(2026, 8, 22, 6, tzinfo=timezone.utc)
        state = {
            "posted_jokes": [
                {"ts": datetime(2026, 8, 21, tzinfo=timezone.utc).timestamp()}
            ],
            "unfollow_history": {"entries": []},
        }
        activity = {
            "coverage_start": "2026-08-20T00:00:00+00:00",
            "runs": [
                {
                    "id": 1,
                    "created_at": "2026-08-21T12:00:00Z",
                    "follows": 5,
                    "unfollows": 1,
                }
            ],
        }

        snapshots = dashboard._reconstructed_snapshots(
            {"following": 100, "profile_posts": 10}, state, activity, now
        )
        by_day = {item["collected_at"][:10]: item for item in snapshots}

        self.assertEqual(by_day["2026-08-21"]["following"], 100)
        self.assertEqual(by_day["2026-08-20"]["following"], 96)
        self.assertEqual(by_day["2026-08-20"]["profile_posts"], 9)
        self.assertIsNone(by_day["2026-08-20"]["followers"])

    def test_workflow_metrics_summarise_rolling_runs(self):
        now = datetime(2026, 8, 22, 6, tzinfo=timezone.utc)
        runs = [
            {
                "name": "python_tests",
                "status": "completed",
                "conclusion": "success",
                "created_at": "2026-08-22T05:00:00Z",
                "updated_at": "2026-08-22T05:02:00Z",
            },
            {
                "name": "python_tests",
                "conclusion": "failure",
                "created_at": "2026-08-21T05:00:00Z",
            },
            {
                "name": "codeql",
                "status": "in_progress",
                "conclusion": None,
                "created_at": "2026-08-22T05:30:00Z",
            },
            {
                "name": "bluesky_post_joke",
                "conclusion": "success",
                "created_at": "2026-08-22T04:00:00Z",
            },
        ]

        summary = dashboard_workflows._workflow_metrics(runs, now)

        self.assertEqual(summary["runs"], 4)
        self.assertEqual(summary["successful"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["success_rate"], 66.7)
        tests = next(
            item for item in summary["workflows"] if item["name"] == "python_tests"
        )
        self.assertEqual(tests["last_conclusion"], "success")
        self.assertEqual(tests["last_status"], "completed")
        self.assertEqual(tests["latest_duration_seconds"], 120)
        self.assertEqual(tests["median_duration_seconds"], 120)
        post_joke = next(
            item for item in summary["workflows"] if item["name"] == "bluesky_post_joke"
        )
        self.assertEqual(post_joke["expected_interval_hours"], 4.0)
        codeql = next(item for item in summary["workflows"] if item["name"] == "codeql")
        self.assertEqual(codeql["last_status"], "in_progress")
        self.assertIsNone(codeql["last_conclusion"])
        starter_pack = next(
            item
            for item in summary["workflows"]
            if item["name"] == "bluesky_manage_starter_pack"
        )
        self.assertEqual(starter_pack["runs"], 0)
        self.assertIsNone(starter_pack["last_conclusion"])
        self.assertIsNone(starter_pack["median_duration_seconds"])

    def test_summarises_posting_delivery_without_counting_incomplete_day(self):
        now = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
        start = datetime(2026, 8, 15, tzinfo=timezone.utc)
        slots = [
            start + timedelta(days=day, hours=hour)
            for day in range(7)
            for hour in (0, 4, 8, 12, 16, 20)
        ]
        publications = [slot for slot in slots if slot != slots[3]]
        publications[4] += timedelta(minutes=45)
        publications.extend(
            datetime(2026, 8, 22, hour, tzinfo=timezone.utc) for hour in (0, 4, 8)
        )
        state = {
            "posted_jokes": [
                {"ts": publication.timestamp()} for publication in publications
            ]
        }

        delivery = dashboard._posting_delivery(state, "0 0,4,8,12,16,20 * * *", now)

        self.assertEqual(delivery["windows"]["7"]["expected"], 42)
        self.assertEqual(delivery["windows"]["7"]["delivered"], 41)
        self.assertEqual(delivery["windows"]["7"]["missed"], 1)
        self.assertEqual(delivery["windows"]["7"]["delayed"], 1)
        self.assertEqual(delivery["windows"]["7"]["delivery_rate"], 97.6)
        self.assertEqual(delivery["current_streak"], 41)

    def test_operational_alerts_use_aggregate_current_conditions(self):
        now = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
        automation = {
            "workflows": [
                {
                    "name": "bluesky_post_joke",
                    "last_conclusion": "failure",
                    "last_run_at": "2026-08-22T11:00:00Z",
                },
                {
                    "name": "python_tests",
                    "last_conclusion": "failure",
                    "last_run_at": "2026-08-22T11:00:00Z",
                },
                {
                    "name": "bluesky_dashboard",
                    "last_conclusion": "success",
                    "last_run_at": "2026-08-22T01:00:00Z",
                    "expected_interval_hours": 6.0,
                },
            ]
        }
        providers = {
            "providers": [
                {"configured": True, "healthy": False},
                {"configured": False, "healthy": False},
            ]
        }
        delivery = {"windows": {"7": {"missed": 2}}}

        alerts = dashboard_workflows._operational_alerts(
            automation, providers, delivery, now
        )

        self.assertEqual(
            alerts,
            [
                {
                    "level": "attention",
                    "kind": "workflow_failure",
                    "workflow": "bluesky_post_joke",
                },
                {
                    "level": "attention",
                    "kind": "workflow_overdue",
                    "workflow": "bluesky_dashboard",
                },
                {"level": "attention", "kind": "provider_health", "count": 1},
                {
                    "level": "attention",
                    "kind": "posting_delivery",
                    "count": 2,
                    "window_days": 7,
                },
            ],
        )

    def test_operational_alerts_flag_failure_streak_stale_checkpoint_and_mutation(self):
        now = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
        automation = {
            "workflows": [
                {
                    "name": "bluesky_follows_and_likes",
                    "last_conclusion": "failure",
                    "last_run_at": "2026-08-22T11:00:00Z",
                    "expected_interval_hours": 2.0,
                    "consecutive_failures": 2,
                }
            ]
        }
        workflow_runs = [
            {
                "id": 42,
                "name": "bluesky_follows_and_likes",
                "status": "completed",
                "conclusion": "failure",
                "created_at": "2026-08-22T11:00:00Z",
            }
        ]
        activity = {
            "runs": [{"id": 42, "workflow": "bluesky_follows_and_likes", "follows": 1}]
        }

        alerts = dashboard_workflows._operational_alerts(
            automation,
            {"providers": []},
            {"windows": {"7": {"missed": 0}}},
            now,
            state={"joke_requests": {"last_checked_at": now.timestamp() - 18000}},
            workflow_runs=workflow_runs,
            workflow_activity=activity,
        )

        self.assertIn(
            {
                "level": "urgent",
                "kind": "workflow_failure_streak",
                "workflow": "bluesky_follows_and_likes",
                "count": 2,
            },
            alerts,
        )
        self.assertIn(
            {
                "level": "urgent",
                "kind": "mutation_persistence_uncertain",
                "workflow": "bluesky_follows_and_likes",
                "run_id": 42,
                "attempt": 1,
            },
            alerts,
        )
        self.assertIn(
            {"level": "attention", "kind": "joke_request_checkpoint_stale"},
            alerts,
        )

    def test_workflow_metrics_counts_only_latest_failure_streak(self):
        now = datetime(2026, 8, 22, 12, tzinfo=timezone.utc)
        runs = [
            {
                "name": "bluesky_post_joke",
                "status": "completed",
                "conclusion": conclusion,
                "created_at": f"2026-08-22T{hour:02d}:00:00Z",
                "updated_at": f"2026-08-22T{hour:02d}:01:00Z",
            }
            for hour, conclusion in (
                (11, "failure"),
                (10, "failure"),
                (9, "success"),
                (8, "failure"),
            )
        ]

        metrics = dashboard_workflows._workflow_metrics(runs, now)
        posting = next(
            item for item in metrics["workflows"] if item["name"] == "bluesky_post_joke"
        )

        self.assertEqual(posting["consecutive_failures"], 2)

    def test_fetch_workflow_runs_collects_multiple_pages(self):
        runs = [
            {
                "name": "python_tests",
                "conclusion": "success",
                "created_at": "2026-08-22T05:00:00Z",
            }
            for _ in range(101)
        ]
        session = _WorkflowSession({1: runs[:100], 2: runs[100:]})

        collected = dashboard_workflows.fetch_workflow_runs(
            session,
            "owner/repository",
            "token",
            datetime(2026, 8, 22, 6, tzinfo=timezone.utc),
        )

        self.assertEqual(len(collected), 101)
        self.assertEqual(session.requested_pages, [1, 2])


if __name__ == "__main__":
    unittest.main()
