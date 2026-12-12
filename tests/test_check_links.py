import contextlib
import html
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
CONFIG_KEYS = {
    "scope",
    "sitemap",
    "depth",
    "page_concurrency",
    "timeout",
    "max_retries",
    "insecure",
    "accept",
    "accept_timeouts",
    "exclude",
    "ignore_errors",
    "host_concurrency",
    "host_request_interval",
    "max_cache_age",
}


def html_page(*links):
    body = "".join(f'<a href="{html.escape(link)}">x</a>' for link in links)
    return f"<!doctype html><body>{body}</body>".encode()


def sitemap(*urls, index=False):
    tag, child = ("sitemapindex", "sitemap") if index else ("urlset", "url")
    entries = "".join(f"<{child}><loc>{u}</loc></{child}>" for u in urls)
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    return f'<{tag} xmlns="{namespace}">{entries}</{tag}>'.encode()


class FakeSite:
    """Pages by URL: bytes for a working page, an int for an error status,
    or None for a network error."""

    def __init__(self, pages):
        self.pages = pages
        self.fetched = []

    def fetch_once(self, url, timeout, scope):
        self.fetched.append(url)
        content = self.pages.get(url, 404)
        if content is None:
            return check_links.Page(url, error="timed out")
        if isinstance(content, int):
            return check_links.Page(url, content, error=f"HTTP {content}")
        is_xml = content.lstrip().startswith(b"<urlset") or (
            content.lstrip().startswith(b"<sitemapindex")
        )
        page = check_links.Page(url, 200)
        if scope is None or (not is_xml and check_links.in_scope(url, scope)):
            page.body = content
        return page


class FakeLychee:
    """Lychee runs: each a dict of the failing URLs and their status.

    A status is an int for a rejected status code, or "timeout".
    """

    def __init__(self, *runs, returncode=None):
        self.runs = list(runs)
        self.returncode = returncode
        self.commands = []
        self.inputs = []

    def run(self, command, **kwargs):
        self.commands.append(command)
        failing = self.runs.pop(0)
        output = next(
            arg.split("=", 1)[1]
            for arg in command
            if arg.startswith("--output=")
        )
        with open(command[-1]) as f:
            lines = f.read().splitlines()
        urls = {}
        for number, line in enumerate(lines, 1):
            match = re.search(r'href="([^"]*)"', line)
            if match:
                urls[html.unescape(match.group(1))] = number
        self.inputs.append(list(urls))
        errors, timeouts = [], []
        for url, status in failing.items():
            # Lychee reports the URL normalised, so a trailing slash is
            # added here to show that the line number is what is used.
            entry = {
                "url": url + "/",
                "span": {"line": urls[url], "column": 10},
            }
            if status == "timeout":
                entry["status"] = {
                    "text": "Timeout",
                    "details": "Request timed out",
                }
                timeouts.append(entry)
            elif isinstance(status, str):
                entry["status"] = {"text": f"Network error: {status}"}
                errors.append(entry)
            else:
                entry["status"] = {
                    "text": f"Rejected status code: {status}",
                    "code": status,
                }
                errors.append(entry)
        result = {
            "error_map": {command[-1]: errors} if errors else {},
            "timeout_map": {command[-1]: timeouts} if timeouts else {},
        }
        with open(output, "w") as f:
            json.dump(result, f)
        returncode = self.returncode
        if returncode is None:
            returncode = 2 if failing else 0
        return subprocess.CompletedProcess(command, returncode, "", "")


class LinkCheckTestCase(unittest.TestCase):
    def run_check(self, config, site, lychee, url=ROOT):
        self.site = FakeSite(site)
        self.lychee = lychee
        self.sleeps = []
        output = io.StringIO()
        with mock.patch.object(
            check_links, "fetch_once", side_effect=self.site.fetch_once
        ), mock.patch.object(
            check_links.subprocess, "run", side_effect=lychee.run
        ), mock.patch.object(
            check_links.time, "sleep", side_effect=self.sleeps.append
        ), contextlib.redirect_stdout(
            output
        ), contextlib.redirect_stderr(
            output
        ):
            try:
                status = check_links.check(config, url)
            finally:
                self.output = output.getvalue()
        return status


class TestExtractLinks(unittest.TestCase):
    def test_resolves_and_filters_links(self):
        body = (
            '<base href="/docs/">'
            '<a href="page#section">'
            '<a href="page">'
            '<img src="https://cdn.example.org/a.png">'
            '<a href="#top"><a href="mailto:a@example.com">'
            '<a href="javascript:void(0)"><a href="ftp://example.com/f">'
            '<link rel="stylesheet" href="/style.css">'
        )
        self.assertEqual(
            check_links.extract_links("https://example.com/x", body),
            [
                "https://example.com/docs/page",
                "https://cdn.example.org/a.png",
                "https://example.com/style.css",
            ],
        )


class TestInScope(unittest.TestCase):
    def test_in_scope(self):
        scope = "https://example.com/docs/"
        self.assertTrue(check_links.in_scope(scope, scope))
        self.assertTrue(
            check_links.in_scope("https://example.com/docs", scope)
        )
        self.assertTrue(
            check_links.in_scope("http://example.com/docs/a", scope)
        )
        self.assertFalse(
            check_links.in_scope("https://example.com/docsx", scope)
        )
        self.assertFalse(
            check_links.in_scope("https://other.com/docs/a", scope)
        )
        self.assertTrue(check_links.in_scope("https://example.com/any", ROOT))


class TestCheck(LinkCheckTestCase):
    def test_clean_run_exits_0(self):
        site = {ROOT: html_page("https://other.org/")}
        status = self.run_check({}, site, FakeLychee({}))
        self.assertEqual(status, 0)
        self.assertEqual(self.lychee.inputs, [["https://other.org/"]])
        self.assertIn("No broken links found.", self.output)

    def test_first_run_uses_the_cache_and_rechecks_do_not(self):
        site = {ROOT: html_page("https://other.org/")}
        lychee = FakeLychee({"https://other.org/": 500}, {})
        status = self.run_check({"max_cache_age": "2d"}, site, lychee)
        self.assertEqual(status, 0)
        first, recheck = lychee.commands
        self.assertIn("--cache", first)
        self.assertIn("--max-cache-age=2d", first)
        self.assertNotIn("--cache", recheck)
        self.assertEqual(self.sleeps, [60])
        self.assertIn("resolved on recheck 1", self.output)

    def test_persistent_failures_exit_1_with_report(self):
        broken = "https://other.org/gone"
        site = {
            ROOT: html_page(f"{ROOT}/a", broken),
            f"{ROOT}/a": html_page(broken),
        }
        lychee = FakeLychee({broken: 404}, {broken: 404}, {broken: 404})
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "report.json")
            with mock.patch.dict(
                os.environ, {"LINK_REPORT_PATH": report_path}
            ):
                status = self.run_check({}, site, lychee)
            with open(report_path) as f:
                report = json.load(f)
        self.assertEqual(status, 1)
        self.assertEqual(self.sleeps, [60, 120])
        self.assertEqual(
            report,
            [
                {
                    "url": broken,
                    "result": "Rejected status code: 404",
                    "parents": [ROOT, f"{ROOT}/a"],
                }
            ],
        )
        self.assertIn(f"{broken} (Rejected status code: 404) on", self.output)
        self.assertIn("and 1 other page(s)", self.output)

    def test_only_links_still_broken_are_rechecked(self):
        a, b = "https://a.org/", "https://b.org/"
        site = {ROOT: html_page(a, b)}
        lychee = FakeLychee({a: 404, b: 503}, {a: 404}, {a: 404})
        status = self.run_check({}, site, lychee)
        self.assertEqual(status, 1)
        self.assertEqual(lychee.inputs, [[a, b], [a, b], [a]])

    def test_timeouts_count_unless_accepted(self):
        slow = "https://slow.org/"
        site = {ROOT: html_page(slow)}
        runs = [{slow: "timeout"}] * 3
        self.assertEqual(self.run_check({}, site, FakeLychee(*runs)), 1)
        self.assertIn("Timeout: Request timed out", self.output)
        status = self.run_check(
            {"accept_timeouts": True}, site, FakeLychee(*runs)
        )
        self.assertEqual(status, 0)

    def test_ignored_errors_do_not_count(self):
        flaky = "https://flaky.org/"
        site = {ROOT: html_page(flaky)}
        lychee = FakeLychee({flaky: "Connection reset by peer"})
        config = {"ignore_errors": ["connection reset"]}
        self.assertEqual(self.run_check(config, site, lychee), 0)

    def test_lychee_failure_raises(self):
        site = {ROOT: html_page("https://other.org/")}
        lychee = FakeLychee({}, returncode=3)
        with self.assertRaises(check_links.CheckError):
            self.run_check({}, site, lychee)

    def test_flags_follow_the_config(self):
        site = {ROOT: html_page("https://other.org/")}
        config = {
            "timeout": 7,
            "insecure": True,
            "accept": "200..=299,403",
            "exclude": ["skip\\.me"],
        }
        self.run_check(config, site, FakeLychee({}))
        command = self.lychee.commands[0]
        for flag in (
            "--timeout=7",
            "--insecure",
            "--accept=200..=299,403",
            "--exclude=skip\\.me",
            "--host-concurrency=4",
            "--exclude-all-private",
        ):
            self.assertIn(flag, command)


class TestCollect(LinkCheckTestCase):
    def test_unlimited_crawl_follows_links_in_scope(self):
        scope = f"{ROOT}/docs"
        site = {
            scope: html_page(f"{scope}/a", f"{ROOT}/other", "https://x.org/"),
            f"{scope}/a": html_page(f"{scope}/b#part", scope),
            f"{scope}/b": html_page(f"{scope}/missing"),
        }
        self.run_check({"scope": scope}, site, FakeLychee({}), url=scope)
        self.assertEqual(
            self.site.fetched,
            [scope, f"{scope}/a", f"{scope}/b", f"{scope}/missing"],
        )
        # Pages that were fetched are known to work; the missing page and
        # the links out of scope are left to lychee.
        self.assertEqual(
            sorted(self.lychee.inputs[0]),
            [f"{scope}/missing", f"{ROOT}/other", "https://x.org/"],
        )

    def test_depth_limits_the_pages_fetched(self):
        site = {
            ROOT: html_page(f"{ROOT}/a"),
            f"{ROOT}/a": html_page(f"{ROOT}/b"),
            f"{ROOT}/b": html_page(f"{ROOT}/c"),
        }
        self.run_check({"depth": 2}, site, FakeLychee({}))
        self.assertEqual(self.site.fetched, [ROOT, f"{ROOT}/a"])
        self.assertEqual(self.lychee.inputs, [[f"{ROOT}/b"]])

    def test_excluded_links_are_neither_fetched_nor_checked(self):
        site = {ROOT: html_page(f"{ROOT}/blog/x", "https://skip.org/")}
        config = {"exclude": ["/blog", "skip\\.org"]}
        status = self.run_check(config, site, FakeLychee())
        self.assertEqual(status, 0)
        self.assertEqual(self.site.fetched, [ROOT])
        self.assertEqual(self.lychee.commands, [])

    def test_sitemap_lists_the_pages(self):
        index = f"{ROOT}/sitemap.xml"
        site = {
            index: sitemap(f"{ROOT}/s1.xml", f"{ROOT}/s2.xml", index=True),
            f"{ROOT}/s1.xml": sitemap(f"{ROOT}/a", "https://other.org/"),
            f"{ROOT}/s2.xml": sitemap(f"{ROOT}/b", f"{ROOT}/blog/c"),
            ROOT: html_page(f"{ROOT}/a"),
            f"{ROOT}/a": html_page(f"{ROOT}/d", "https://x.org/"),
        }
        config = {"sitemap": index, "exclude": ["/blog"]}
        lychee = FakeLychee({f"{ROOT}/b": 404}, {f"{ROOT}/b": 404}, {})
        status = self.run_check(config, site, lychee)
        self.assertEqual(status, 0)
        pages = sorted(self.site.fetched[3:])
        self.assertEqual(pages, [ROOT, f"{ROOT}/a", f"{ROOT}/b"])
        # Links on the listed pages are checked, not followed.
        self.assertEqual(
            sorted(lychee.inputs[0]),
            [f"{ROOT}/b", f"{ROOT}/d", "https://x.org/"],
        )

    def test_sitemap_page_with_error_reports_the_sitemap(self):
        index = f"{ROOT}/sitemap.xml"
        site = {index: sitemap(f"{ROOT}/gone"), ROOT: html_page()}
        runs = [{f"{ROOT}/gone": 404}] * 3
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "report.json")
            with mock.patch.dict(
                os.environ, {"LINK_REPORT_PATH": report_path}
            ):
                status = self.run_check(
                    {"sitemap": index}, site, FakeLychee(*runs)
                )
            with open(report_path) as f:
                report = json.load(f)
        self.assertEqual(status, 1)
        self.assertEqual(report[0]["parents"], [index])

    def test_missing_sitemap_raises(self):
        site = {ROOT: html_page()}
        with self.assertRaises(check_links.CheckError):
            self.run_check(
                {"sitemap": f"{ROOT}/sitemap.xml"}, site, FakeLychee()
            )

    def test_root_page_failure_raises(self):
        for content in (404, None):
            with self.assertRaises(check_links.CheckError):
                self.run_check({}, {ROOT: content}, FakeLychee())

    def test_unreachable_page_is_tried_again(self):
        site = {ROOT: html_page(f"{ROOT}/a")}
        attempts = []

        def flaky(url, timeout, scope):
            attempts.append(url)
            if url == f"{ROOT}/a" and attempts.count(url) <= 3:
                return check_links.Page(url, error="timed out")
            return FakeSite(site).fetch_once(url, timeout, scope)

        site[f"{ROOT}/a"] = html_page()
        with mock.patch.object(check_links, "fetch_once", side_effect=flaky):
            with mock.patch.object(check_links.time, "sleep"):
                with contextlib.redirect_stderr(io.StringIO()):
                    parents, unreachable = check_links.collect({}, ROOT)
        self.assertEqual(parents, {})
        self.assertEqual(unreachable, {})
        self.assertEqual(attempts.count(f"{ROOT}/a"), 4)

    def test_unreachable_page_fails_but_scan_continues(self):
        dead, alive = f"{ROOT}/dead", f"{ROOT}/alive"
        site = {
            ROOT: html_page(dead, alive),
            dead: None,
            alive: html_page("https://other.org/"),
        }
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "report.json")
            with mock.patch.dict(
                os.environ, {"LINK_REPORT_PATH": report_path}
            ):
                # Lychee finds no broken links, not even for the dead
                # page, but the page's own links were never collected.
                status = self.run_check({}, site, FakeLychee({}))
            with open(report_path) as f:
                report = json.load(f)
        self.assertEqual(status, 1)
        # The scan continued past the unreachable page.
        self.assertIn(alive, self.site.fetched)
        self.assertEqual(
            self.lychee.inputs,
            [[dead, "https://other.org/"]],
        )
        self.assertIn(
            f"{dead} (could not fetch: timed out) on {ROOT}", self.output
        )
        self.assertEqual(
            report,
            [
                {
                    "url": dead,
                    "result": "could not fetch: timed out",
                    "parents": [ROOT],
                }
            ],
        )

    def test_transient_status_is_retried(self):
        site = {ROOT: html_page(f"{ROOT}/a"), f"{ROOT}/a": 503}
        lychee = FakeLychee({f"{ROOT}/a": 503}, {})
        self.assertEqual(self.run_check({}, site, lychee), 0)
        self.assertEqual(self.site.fetched.count(f"{ROOT}/a"), 3)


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
            bad_regex = os.path.join(directory, "regex.json")
            with open(bad_regex, "w") as f:
                json.dump({"ignore_errors": ["("]}, f)
            missing = os.path.join(directory, "missing.json")
            for path in (bad, bad_regex, missing):
                output = io.StringIO()
                with contextlib.redirect_stderr(output):
                    status = check_links.main([path, ROOT])
                self.assertEqual(status, 2)
                self.assertIn("Could not read the config", output.getvalue())

    def test_check_error_exits_2(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "config.json")
            with open(path, "w") as f:
                json.dump({}, f)
            output = io.StringIO()
            with mock.patch.object(
                check_links,
                "check",
                side_effect=check_links.CheckError("boom"),
            ), contextlib.redirect_stderr(output):
                status = check_links.main([path, ROOT])
        self.assertEqual(status, 2)
        self.assertIn("boom", output.getvalue())

    def test_configs_are_valid(self):
        config_dir = os.path.join(os.path.dirname(__file__), "..", ".lychee")
        names = os.listdir(config_dir)
        self.assertTrue(names)
        for name in names:
            with open(os.path.join(config_dir, name)) as f:
                config = json.load(f)
            self.assertLessEqual(set(config), CONFIG_KEYS, name)
            for pattern in config.get("exclude", []):
                re.compile(pattern)
            check_links.ignored_errors(config)
            check_links.lychee_flags(config)


if __name__ == "__main__":
    unittest.main()
