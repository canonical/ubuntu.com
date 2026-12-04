import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import check_links  # noqa: E402

ROOT = "https://example.com"


def page(url, ok=(), broken=()):
    links = [{"url": u, "status": 200} for u in ok]
    links += [{"url": u, "error": "404"} for u in broken]
    return {"url": url, "links": links}


def result(pages=None, returncode=None, stderr=""):
    """A muffet run: its JSON pages, or no output if pages is None."""
    if returncode is None:
        broken = any("error" in link for p in pages for link in p["links"])
        returncode = 1 if broken else 0
    stdout = "" if pages is None else json.dumps(pages)
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class MuffetTestCase(unittest.TestCase):
    def run_check(self, config, runs):
        """Run check_links against muffet runs given in order."""
        self.calls = []
        runs = iter(runs)

        def fake_run(command, **kwargs):
            self.calls.append(command)
            return next(runs)

        output = io.StringIO()
        with mock.patch.object(
            check_links.subprocess, "run", side_effect=fake_run
        ), mock.patch.object(
            check_links.time, "sleep"
        ), contextlib.redirect_stdout(
            output
        ), contextlib.redirect_stderr(
            output
        ):
            status = check_links.check(config, ROOT)
        self.output = output.getvalue()
        return status


class TestCheck(MuffetTestCase):
    def test_clean_run_exits_0(self):
        status = self.run_check({}, [result([])])
        self.assertEqual(status, 0)
        self.assertIn("No broken links found.", self.output)

    def test_transient_failure_clears_on_recheck(self):
        status = self.run_check(
            {},
            [result([page(ROOT, broken=[f"{ROOT}/flaky"])]), result([])],
        )
        self.assertEqual(status, 0)
        self.assertIn("resolved on attempt 1", self.output)
        self.assertIn("--one-page-only", self.calls[1])

    def test_persistent_failure_uses_every_attempt(self):
        broken = result([page(ROOT, broken=[f"{ROOT}/dead"])])
        recheck = result([page("http://127.0.0.1/", broken=[f"{ROOT}/dead"])])
        status = self.run_check({}, [broken, recheck, recheck, recheck])
        self.assertEqual(status, 1)
        self.assertEqual(len(self.calls), 4)
        self.assertIn(f"{ROOT}/dead (404)", self.output)

    def test_muffet_runtime_error_raises(self):
        with self.assertRaises(check_links.CheckError):
            self.run_check(
                {}, [result(None, returncode=1, stderr="failed to fetch root")]
            )

    def test_duplicate_failures_are_rechecked_once(self):
        status = self.run_check(
            {},
            [
                result(
                    [
                        page(ROOT, broken=[f"{ROOT}/a", f"{ROOT}/b"]),
                        page(f"{ROOT}/x", broken=[f"{ROOT}/a"]),
                    ]
                ),
                result([]),
            ],
        )
        self.assertEqual(status, 0)
        self.assertIn("rechecking 2 link(s)", self.output)

    def test_report_lists_links_still_broken_with_their_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "report.json")
            recheck = result(
                [page("http://127.0.0.1/", broken=[f"{ROOT}/dead"])]
            )
            with mock.patch.dict(os.environ, {"LINK_REPORT_PATH": path}):
                status = self.run_check(
                    {},
                    [
                        result(
                            [
                                page(
                                    ROOT,
                                    broken=[f"{ROOT}/dead", f"{ROOT}/gone"],
                                ),
                                page(f"{ROOT}/x", broken=[f"{ROOT}/dead"]),
                            ]
                        ),
                        recheck,
                        recheck,
                        recheck,
                    ],
                )
            with open(path) as f:
                report = json.load(f)
        self.assertEqual(status, 1)
        self.assertEqual(
            report,
            [
                {
                    "url": f"{ROOT}/dead",
                    "result": "404",
                    "parents": [ROOT, f"{ROOT}/x"],
                }
            ],
        )

    def test_scope_excludes_the_rest_of_the_host(self):
        self.run_check({"scope": f"{ROOT}/blog"}, [result([])])
        self.assertIn(
            "--exclude=" + check_links.out_of_scope_pattern(f"{ROOT}/blog"),
            self.calls[0],
        )
        self.assertNotIn("--one-page-only", self.calls[0])

    def test_config_becomes_flags(self):
        self.run_check(
            {
                "rate_limit": 5,
                "timeout": 60,
                "skip_tls_verification": True,
                "ignore_fragments": True,
                "accepted_status_codes": "200..300,503",
                "exclude": ["q_auto"],
            },
            [result([])],
        )
        for flag in (
            "--rate-limit=5",
            "--timeout=60",
            "--skip-tls-verification",
            "--ignore-fragments",
            "--accepted-status-codes=200..300,503",
            "--exclude=q_auto",
            "--format=json",
        ):
            self.assertIn(flag, self.calls[0])
        self.assertEqual(self.calls[0][-1], ROOT)


class TestCrawlToDepth(MuffetTestCase):
    def test_crawls_pages_in_scope_to_the_given_depth(self):
        status = self.run_check(
            {"depth": 2},
            [
                result(
                    [
                        page(
                            ROOT,
                            ok=[
                                f"{ROOT}/a#top",
                                f"{ROOT}/b",
                                "https://other.example/c",
                            ],
                        )
                    ]
                ),
                result([page(f"{ROOT}/a", ok=[f"{ROOT}/deep"])]),
                result([page(f"{ROOT}/b")]),
            ],
        )
        self.assertEqual(status, 0)
        checked = [command[-1] for command in self.calls]
        self.assertEqual(checked, [ROOT, f"{ROOT}/a", f"{ROOT}/b"])
        self.assertTrue(
            all("--one-page-only" in command for command in self.calls)
        )

    def test_links_that_worked_are_excluded_from_later_pages(self):
        self.run_check(
            {"depth": 2},
            [
                result([page(ROOT, ok=[f"{ROOT}/a"])]),
                result([page(f"{ROOT}/a")]),
            ],
        )
        self.assertIn(r"--exclude=^(?:https://example\.com/a)$", self.calls[1])

    def test_pages_that_are_not_html_are_skipped(self):
        status = self.run_check(
            {"depth": 2},
            [
                result([page(ROOT, ok=[f"{ROOT}/file.pdf"])]),
                result(
                    None,
                    returncode=1,
                    stderr="root page has invalid content type",
                ),
            ],
        )
        self.assertEqual(status, 0)
        self.assertNotIn("Skipping", self.output)

    def test_child_page_that_fails_is_tried_again(self):
        status = self.run_check(
            {"depth": 2},
            [
                result([page(ROOT, ok=[f"{ROOT}/a"])]),
                result(None, returncode=1, stderr="fasthttp: timeout"),
                result([page(f"{ROOT}/a")]),
            ],
        )
        self.assertEqual(status, 0)
        self.assertEqual(
            [c[-1] for c in self.calls], [ROOT, f"{ROOT}/a", f"{ROOT}/a"]
        )

    def test_child_page_that_fails_twice_stops_the_check(self):
        with self.assertRaises(check_links.CheckError) as raised:
            self.run_check(
                {"depth": 2},
                [
                    result([page(ROOT, ok=[f"{ROOT}/a"])]),
                    result(None, returncode=1, stderr="fasthttp: timeout"),
                    result(None, returncode=1, stderr="fasthttp: timeout"),
                ],
            )
        self.assertIn(f"{ROOT}/a", str(raised.exception))


class TestIgnoredErrors(MuffetTestCase):
    def test_matching_errors_are_not_broken_links(self):
        timeout = {
            "url": ROOT,
            "links": [
                {"url": f"{ROOT}/slow", "error": "fasthttp: timeout"},
                {"url": f"{ROOT}/dead", "error": "404"},
            ],
        }
        status = self.run_check(
            {"ignore_errors": ["fasthttp: timeout"]},
            [result([timeout]), result([])],
        )
        self.assertEqual(status, 0)
        self.assertIn("rechecking 1 link(s)", self.output)

    def test_rechecks_use_the_configured_timeout(self):
        self.run_check(
            {"timeout": 20},
            [result([page(ROOT, broken=[f"{ROOT}/flaky"])]), result([])],
        )
        self.assertIn("--timeout=20", self.calls[1])


class TestPatterns(unittest.TestCase):
    def test_out_of_scope_pattern(self):
        pattern = re.compile(
            check_links.out_of_scope_pattern("https://ubuntu.com/ceph/docs/")
        )
        for url in (
            "https://ubuntu.com",
            "https://ubuntu.com/",
            "https://ubuntu.com/?q=1",
            "https://ubuntu.com/ceph",
            "https://ubuntu.com/ceph/doc",
            "https://ubuntu.com/ceph/docsx",
            "https://ubuntu.com/kubernetes",
            "http://ubuntu.com/pro",
        ):
            self.assertTrue(pattern.search(url), url)
        for url in (
            "https://ubuntu.com/ceph/docs",
            "https://ubuntu.com/ceph/docs/",
            "https://ubuntu.com/ceph/docs/install",
            "https://ubuntu.com/ceph/docs?page=2",
            "https://ubuntu.com/ceph/docs#top",
            "https://ubuntu.community/ceph",
            "https://github.com/ceph",
        ):
            self.assertFalse(pattern.search(url), url)

    def test_no_pattern_for_a_whole_host(self):
        self.assertIsNone(
            check_links.out_of_scope_pattern("https://ubuntu.com/")
        )

    def test_escaping_leaves_characters_go_rejects(self):
        self.assertEqual(
            check_links.go_escape("https://a.com/x y?(1)"),
            r"https://a\.com/x y\?\(1\)",
        )

    def test_exact_patterns_split_long_lists(self):
        urls = [f"https://example.com/{i:05d}" for i in range(5000)]
        patterns = check_links.exact_patterns(urls)
        self.assertGreater(len(patterns), 1)
        self.assertTrue(
            all(
                len(p) < check_links.MAX_PATTERN_LENGTH + 100 for p in patterns
            )
        )
        matched = [u for u in urls if any(re.search(p, u) for p in patterns)]
        self.assertEqual(matched, urls)


class TestMain(unittest.TestCase):
    def test_missing_url_prints_usage(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            status = check_links.main(["config.json"])
        self.assertEqual(status, 2)
        self.assertIn("Usage:", output.getvalue())

    def test_unreadable_config_exits_2(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = os.path.join(directory, "bad.json")
            with open(bad, "w") as f:
                f.write("{not json")
            for path in (bad, os.path.join(directory, "missing.json")):
                output = io.StringIO()
                with contextlib.redirect_stderr(output):
                    status = check_links.main([path, ROOT])
                self.assertEqual(status, 2)
                self.assertIn("Could not read the config", output.getvalue())

    def test_configs_are_valid(self):
        config_dir = os.path.join(os.path.dirname(__file__), "..", ".muffet")
        for name in os.listdir(config_dir):
            with open(os.path.join(config_dir, name)) as f:
                config = json.load(f)
            for pattern in config.get("exclude", []):
                re.compile(pattern)
            check_links.ignored_errors(config)
            check_links.base_flags(config)


if __name__ == "__main__":
    unittest.main()
