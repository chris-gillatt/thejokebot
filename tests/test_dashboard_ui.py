import json
import subprocess
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from thejokebot.commands import (
    dashboard_reposts,
    dashboard_workflows,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_HTML = REPO_ROOT / "dashboard" / "index.html"
DASHBOARD_JS = REPO_ROOT / "dashboard" / "app.js"
DASHBOARD_CSS = REPO_ROOT / "dashboard" / "styles.css"


class _Node:
    def __init__(self, tag, attributes, parent=None):
        self.tag = tag
        self.attributes = dict(attributes)
        self.parent = parent
        self.children = []
        self.text = ""

    def descendants(self):
        for child in self.children:
            yield child
            yield from child.descendants()


class _DocumentParser(HTMLParser):
    VOID_ELEMENTS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }

    def __init__(self):
        super().__init__()
        self.root = _Node("document", [])
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in self.VOID_ELEMENTS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_ELEMENTS:
            self.stack.pop()

    def handle_endtag(self, tag):
        if len(self.stack) > 1 and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].text += data


class DashboardUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        parser = _DocumentParser()
        parser.feed(DASHBOARD_HTML.read_text())
        parser.close()
        cls.nodes = list(parser.root.descendants())
        cls.by_id = {
            node.attributes["id"]: node for node in cls.nodes if "id" in node.attributes
        }

    def test_dashboard_tabs_have_reciprocal_accessible_relationships(self):
        tabs = [node for node in self.nodes if node.attributes.get("role") == "tab"]
        panels = [
            node for node in self.nodes if node.attributes.get("role") == "tabpanel"
        ]

        self.assertEqual(len(tabs), 2)
        self.assertEqual(len(panels), 2)
        self.assertEqual(
            sum(tab.attributes.get("aria-selected") == "true" for tab in tabs), 1
        )
        for tab in tabs:
            panel = self.by_id[tab.attributes["aria-controls"]]
            self.assertEqual(panel.attributes["aria-labelledby"], tab.attributes["id"])

    def test_range_controls_have_one_pressed_button_each(self):
        for attribute, count in (
            ("data-audience-range", 5),
            ("data-following-range", 5),
            ("data-pack-range", 4),
            ("data-operations-range", 6),
            ("data-top-range", 3),
            ("data-performance-range", 3),
            ("data-repost-range", 3),
        ):
            buttons = [node for node in self.nodes if attribute in node.attributes]
            self.assertEqual(len(buttons), count)
            self.assertEqual(
                sum(
                    button.attributes.get("aria-pressed") == "true"
                    for button in buttons
                ),
                1,
            )

    def test_operational_overview_and_tables_are_fully_visible(self):
        operations_panel = self.by_id["operations-panel"]
        details = [
            node for node in operations_panel.descendants() if node.tag == "details"
        ]

        self.assertEqual(details, [])
        for element_id in (
            "operational-pulse",
            "automation-rate",
            "posting-delivery-rate",
            "provider-table",
            "workflow-table",
        ):
            self.assertTrue(
                self._has_ancestor(self.by_id[element_id], operations_panel)
            )
        self.assertEqual(
            self.by_id["provider-table"].parent.parent.attributes["aria-labelledby"],
            "providers-heading",
        )
        self.assertEqual(
            self.by_id["workflow-table"].parent.parent.attributes["aria-labelledby"],
            "workflows-heading",
        )

    def test_collected_operational_alerts_have_specific_dashboard_messages(self):
        now = datetime(2026, 10, 27, 12, tzinfo=timezone.utc)
        alerts = dashboard_workflows._operational_alerts(
            {
                "workflows": [
                    {
                        "name": "python_tests",
                        "consecutive_failures": 6,
                    },
                    {
                        "name": "bluesky_follows_and_likes",
                        "last_run_at": "2026-10-27T07:00:00Z",
                        "last_conclusion": "failure",
                        "expected_interval_hours": 2,
                    },
                ]
            },
            {"providers": [{"configured": True, "healthy": False}]},
            {"windows": {"7": {"missed": 2}}},
            now,
            state={"joke_requests": {}},
            workflow_runs=[
                {
                    "id": 42,
                    "name": "bluesky_follows_and_likes",
                    "conclusion": "failure",
                    "created_at": "2026-10-27T07:00:00Z",
                }
            ],
            workflow_activity={
                "runs": [
                    {
                        "id": 42,
                        "workflow": "bluesky_follows_and_likes",
                        "attempt": 1,
                        "follows": 1,
                    }
                ]
            },
        )
        alerts.extend(
            [
                {"kind": "stale_dashboard"},
                {"kind": "provider_health", "count": 2},
                {"kind": "posting_delivery", "count": 1},
                {"kind": "future_alert"},
            ]
        )
        javascript = DASHBOARD_JS.read_text()
        names = javascript[
            javascript.index("function displayName(") : javascript.index(
                "function appendCell("
            )
        ]
        formatter = javascript[
            javascript.index("function operationalAlertText(") : javascript.index(
                "function renderOperationalPulse("
            )
        ]
        result = subprocess.run(
            [
                "node",
                "-e",
                'const fs = require("node:fs");'
                'const numberFormat = new Intl.NumberFormat("en-GB");'
                + names
                + formatter
                + "console.log(JSON.stringify("
                'JSON.parse(fs.readFileSync(0, "utf8")).map(operationalAlertText)));',
            ],
            input=json.dumps(alerts),
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            json.loads(result.stdout),
            [
                "Python tests failed 6 consecutive completed runs; check the workflow logs",
                "Follows and likes is overdue",
                "Follows and likes failed most recently",
                "Follows and likes run 42, attempt 1 failed after making changes; verify saved state against completed actions before retrying",
                "Joke-request checking is overdue; check the Follows and likes workflow",
                "1 configured provider needs attention",
                "2 posting slots missed in 7 complete days",
                "Dashboard collection is overdue",
                "2 configured providers need attention",
                "1 posting slot missed in 7 complete days",
                "Unrecognised operational alert: future_alert; check the dashboard collector",
            ],
        )

    def test_audience_has_separate_totals_and_follow_order(self):
        for field in ("audience", "following"):
            self.assertIn(f"{field}-chart", self.by_id)
            self.assertIn(f"{field}-history-custom", self.by_id)
        table = self.by_id["incoming-table"]
        labels = [node.text for node in table.descendants() if node.tag == "th"]
        self.assertIn("Followed TJB first", labels)
        self.assertIn("Followed TJB back", labels)
        self.assertIn("TJB followed back", labels)
        self.assertIn("Via starter packs", labels)

    def test_repost_rankings_change_with_period_and_keep_safe_profile_links(self):
        now = datetime(2026, 11, 14, tzinfo=timezone.utc)
        common = {
            "author_did": "did:plc:author",
            "handle": "author.test",
            "created_at": "2026-11-13T00:00:00Z",
            "kind": "text",
            "is_reply": False,
        }
        data = dashboard_reposts.collect(
            {
                "repost_reviews": {
                    "inventory": {
                        "collected_at": now.isoformat(),
                        "entries": [
                            {**common, "post_uri": "first"},
                            {**common, "post_uri": "second"},
                            {
                                **common,
                                "post_uri": "third",
                                "author_did": "did:plc:other",
                                "handle": "other.test",
                                "created_at": "2026-11-04T00:00:00Z",
                                "kind": "image",
                            },
                        ],
                    },
                }
            },
            now,
        )
        data["received"] = 517
        recent = self._render_reposts(data, "7")
        month = self._render_reposts(data, "30")
        self.assertEqual(recent["values"]["reposts-received"], "517")
        self.assertEqual(month["values"]["reposts-received"], "517")
        self.assertEqual(recent["values"]["repost-coverage"], "2 reposts from 1 author")
        self.assertEqual(month["values"]["repost-coverage"], "3 reposts from 2 authors")
        self.assertEqual(recent["rows"][0], ["@author.test", "2"])
        self.assertEqual(month["rows"][0], ["@author.test", "2"])
        self.assertEqual(month["links"][0], "https://bsky.app/profile/author.test")

    def test_repost_review_outcomes_are_independent_of_inventory(self):
        now = datetime(2026, 11, 14, tzinfo=timezone.utc)
        post = {"author_did": "did:plc:author", "handle": "author.test", "uri": "one"}
        data = dashboard_reposts.collect(
            {
                "repost_reviews": {
                    "candidates": {
                        "approved": {
                            "action": "repost",
                            "post": post,
                            "status": "published",
                            "approved_at": now.isoformat(),
                        },
                        "declined": {
                            "action": "repost",
                            "post": {**post, "uri": "two"},
                            "status": "rejected",
                        },
                        "pending": {
                            "action": "repost",
                            "post": {**post, "uri": "three"},
                            "status": "proposed",
                        },
                        "remove": {
                            "action": "remove",
                            "post": post,
                            "status": "removed",
                            "removed_at": now.isoformat(),
                        },
                    }
                }
            },
            now,
        )
        assert data["windows"] == {}
        assert data["author_reviews"] == [
            {"handle": "author.test", "reviewed": 2, "approved": 1, "removed": 1}
        ]

    def test_repost_missing_inventory_differs_from_confirmed_empty_inventory(self):
        now = datetime(2026, 11, 14, tzinfo=timezone.utc)
        missing = self._render_reposts(dashboard_reposts.collect({}, now), "30")
        empty = self._render_reposts(
            dashboard_reposts.collect(
                {
                    "repost_reviews": {
                        "inventory": {"collected_at": now.isoformat(), "entries": []},
                    }
                },
                now,
            ),
            "30",
        )
        self.assertIn("awaiting", missing["values"]["repost-coverage"])
        self.assertEqual(
            missing["values"]["reposts-received"], "Waiting for updated data"
        )
        self.assertEqual(empty["values"]["repost-coverage"], "0 reposts from 0 authors")
        self.assertNotIn("NaN", json.dumps(empty))

    def test_repost_unknown_subject_keeps_count_without_inventing_author_or_format(
        self,
    ):
        now = datetime(2026, 11, 14, tzinfo=timezone.utc)
        data = dashboard_reposts.collect(
            {
                "repost_reviews": {
                    "inventory": {
                        "collected_at": now.isoformat(),
                        "entries": [
                            {
                                "post_uri": "unknown",
                                "author_did": "did:plc:author",
                                "handle": None,
                                "created_at": now.isoformat(),
                                "kind": "unknown",
                                "is_reply": None,
                            }
                        ],
                    }
                }
            },
            now,
        )
        rendered = self._render_reposts(data, "30")
        self.assertEqual(
            rendered["values"]["repost-coverage"], "1 repost from 1 author"
        )
        self.assertEqual(rendered["rows"][0][0], "Unavailable author")
        self.assertIsNone(rendered["links"][0])

    @staticmethod
    def _render_reposts(data, period):
        javascript = DASHBOARD_JS.read_text()
        renderer = javascript[
            javascript.index("function linkedCell(") : javascript.index(
                "function renderTable("
            )
        ]
        result = subprocess.run(
            [
                "node",
                "-e",
                'const fs=require("node:fs"); const input=JSON.parse(fs.readFileSync(0,"utf8"));'
                "const metrics={reposts:input.data};const selectedRepostRange=input.period;"
                "const values={};const nodes={};const charts={};const colours=['','','green'];"
                "const numberFormat=new Intl.NumberFormat('en-GB');"
                "const percentageFormat=new Intl.NumberFormat('en-GB',{maximumFractionDigits:1});"
                "const dateTimeFormat=new Intl.DateTimeFormat('en-GB');"
                "class Element{constructor(){this.children=[];this.classList={toggle(){}};}"
                "append(...children){this.children.push(...children);}replaceChildren(){this.children=[];}}"
                "const node=id=>nodes[id]??=new Element();"
                "const document={getElementById:node,querySelector:node,createElement:()=>new Element()};"
                "const setText=(id,value)=>{values[id]=value;};"
                "const metricText=value=>value==null?'--':numberFormat.format(value);"
                "const appendCell=(row,text)=>{const cell=new Element();cell.textContent=text;row.append(cell);};"
                + renderer
                + "renderReposts();const rows=node('#repost-author-table tbody').children;"
                "console.log(JSON.stringify({values,rows:rows.map(row=>row.children.map(cell=>cell.textContent??cell.children[0]?.textContent)),"
                "links:rows.map(row=>row.children[0].children[0]?.href)}));",
            ],
            input=json.dumps({"data": data, "period": period}),
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(result.stdout)

    def test_starter_packs_have_a_persistent_list_and_date_view(self):
        self.assertEqual(self.by_id["pack-table"].tag, "table")
        self.assertEqual(self.by_id["pack-dates"].tag, "table")
        self.assertEqual(self.by_id["pack-chart"].tag, "canvas")

    def test_latest_and_top_jokes_share_the_bluesky_embed_renderer(self):
        javascript = DASHBOARD_JS.read_text()

        self.assertIn("function createPostEmbed(post)", javascript)
        self.assertIn("stage.replaceChildren(createPostEmbed(latest))", javascript)
        self.assertIn("article.append(createPostEmbed(post))", javascript)
        self.assertIn("window.bluesky.scan(container)", javascript)
        self.assertEqual(self.by_id["top-posts"].attributes["aria-live"], "polite")

    def test_top_jokes_use_responsive_columns(self):
        stylesheet = DASHBOARD_CSS.read_text()

        self.assertIn(
            ".post-grid {\n  display: grid;\n  grid-template-columns: repeat(2, minmax(0, 1fr));",
            stylesheet,
        )
        self.assertIn(
            "@media (max-width: 900px)",
            stylesheet,
        )
        self.assertIn(
            ".post-grid {\n    grid-template-columns: 1fr;\n  }",
            stylesheet,
        )

    def test_no_script_fallback_exposes_both_dashboard_views(self):
        no_script_styles = [
            node
            for node in self.nodes
            if node.tag == "style"
            and any(parent.tag == "noscript" for parent in self._ancestors(node))
        ]

        self.assertEqual(len(no_script_styles), 1)
        self.assertIn('[role="tabpanel"][hidden]', no_script_styles[0].text)
        self.assertIn("display: block", no_script_styles[0].text)

    def test_pages_staging_contains_deployed_dashboard_assets(self):
        subprocess.run(
            [str(REPO_ROOT / "scripts" / "prepare-dashboard-pages.sh")],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        staging = REPO_ROOT / ".agent-tmp" / "pages"
        for relative_path in (
            ".nojekyll",
            "index.html",
            "app.js",
            "history.js",
            "styles.css",
            "data/metrics.json",
            "data/history/daily.json",
            "images/jokebot_cover.png",
            "images/jokebot_logo.webp",
        ):
            self.assertTrue((staging / relative_path).exists(), relative_path)

    @staticmethod
    def _ancestors(node):
        current = node.parent
        while current is not None:
            yield current
            current = current.parent

    @classmethod
    def _has_ancestor(cls, node, ancestor):
        return ancestor in cls._ancestors(node)


if __name__ == "__main__":
    unittest.main()
