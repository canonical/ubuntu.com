#!/usr/bin/env python3
"""Check the links on a site with lychee, retrying links that fail.

Usage:
    check_links.py CONFIG URL

The pages of the site are fetched here and the links on them collected; lychee
then checks every unique link once, reusing connections and limiting the
requests made to each host. Lychee cannot crawl a site itself.

CONFIG is a JSON file (see .lychee/) with these keys, all optional:

    scope                  Only pages whose URL starts with this prefix are
                           fetched for their links. Defaults to URL.
    sitemap                A sitemap (or sitemap index) listing the pages to
                           fetch, with URL. Their links are checked but not
                           followed.
    depth                  Without a sitemap, pages are found by following
                           links from URL. With a depth of 2, URL and the
                           pages it links to are fetched, and the links on
                           those are checked but not followed. Omitted, every
                           page in scope is fetched.
    page_concurrency       How many pages are fetched at once (default 4).
    timeout                Request timeout in seconds (default 20).
    max_retries            Lychee's retries of a failed request (default 3).
    insecure               Do not verify TLS certificates.
    accept                 Status codes that count as working, in lychee's
                           syntax (default "200..=299").
    accept_timeouts        Do not count a link that times out as broken.
    exclude                Regular expressions of URLs that are neither
                           fetched nor checked. They must mean the same in
                           Python and in Rust, which plain patterns do.
    host_concurrency       Requests lychee makes to one host at once
                           (default 4).
    host_request_interval  Time between two requests to one host (default
                           "100ms").
    ignore_errors          Regular expressions (Python syntax, matched
                           without regard to case) of lychee errors that do
                           not count as a broken link, such as dropped
                           connections.
    max_cache_age          How long a working link is remembered in
                           .lycheecache, so that it is not checked again
                           (default "1d").

A page that returns an error status is checked by lychee as any other link, so
it is reported with the pages that link to it (or the sitemap that lists it).
A page that cannot be fetched at all, because of a network error, is tried
again after a short wait. If it still fails, the scan continues without it
and the page is reported with the other errors, since its links could not be
checked. If the URL itself or the sitemap cannot be fetched, the check stops
with status 2, as there is then nothing to scan.

Links that fail are checked again twice, after 60 and 120 seconds, since some
links return a transient error rather than being broken.

Environment:
    LINK_REPORT_PATH   if set, write the links still broken after the last
                       pass, with the pages they appear on, to this JSON file

Exit status: 0 if no link is broken and every page was scanned, 1 if some
links are broken or some pages could not be fetched, 2 on any other error.
"""

import html
import http.client
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen

RECHECK_DELAYS = (60, 120)
FETCH_ATTEMPTS = 3
FETCH_RETRY_DELAY = 5
PAGE_RETRY_DELAY = 10
PROGRESS_EVERY = 100
MAX_PAGE_BYTES = 5_000_000
USER_AGENT = "Mozilla/5.0 (compatible; ubuntu.com link checker)"
# Status codes that may go away when a page is fetched again.
TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
# The attributes whose URLs are checked, as LinkChecker and muffet did.
LINK_ATTRIBUTES = {
    "a": "href",
    "link": "href",
    "img": "src",
    "script": "src",
    "source": "src",
    "iframe": "src",
    "video": "src",
    "audio": "src",
}
SKIPPED_SCHEMES = ("mailto:", "tel:", "javascript:", "data:")
# Line of the first link in the file of links given to lychee.
FIRST_LINK_LINE = 2


def log(message, file=None):
    """Print a timestamped line straight away, so CI shows progress."""
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", file=file or sys.stdout, flush=True)


class CheckError(Exception):
    """The check could not run, rather than finding broken links."""


class Page:
    """The outcome of fetching a page."""

    def __init__(self, url, status=None, body=None, error=None):
        self.url = url  # after any redirects
        self.status = status
        self.body = body  # bytes, if read
        self.error = error

    @property
    def ok(self):
        return self.status is not None and 200 <= self.status < 300


class LinkParser(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.links = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "base" and attributes.get("href"):
            self.base = urljoin(self.base, attributes["href"].strip())
            return
        value = (attributes.get(LINK_ATTRIBUTES.get(tag, "")) or "").strip()
        if not value or value.startswith("#"):
            return
        if value.lower().startswith(SKIPPED_SCHEMES):
            return
        link = without_fragment(urljoin(self.base, value))
        if link.startswith(("http://", "https://")):
            self.links.append(link)


def without_fragment(url):
    return urldefrag(url)[0]


def extract_links(base, body):
    """The unique absolute http(s) links on a page, in order."""
    parser = LinkParser(base)
    parser.feed(body)
    return list(dict.fromkeys(parser.links))


def in_scope(url, scope):
    parts, scope_parts = urlsplit(url), urlsplit(scope)
    if parts.scheme not in ("http", "https"):
        return False
    if parts.hostname != scope_parts.hostname:
        return False
    prefix = scope_parts.path.rstrip("/")
    return (
        not prefix
        or parts.path == prefix
        or parts.path.startswith(prefix + "/")
    )


def fetch(url, timeout, scope=None):
    """Fetch a page, trying again on network errors and transient statuses.

    With a scope, the body is only read for an HTML page in scope, as only
    the links of those are collected; without one, it is always read.
    """
    page = None
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        page = fetch_once(url, timeout, scope)
        transient = page.status is None or page.status in TRANSIENT_STATUSES
        if not transient or attempt == FETCH_ATTEMPTS:
            return page
        time.sleep(FETCH_RETRY_DELAY * attempt)
    return page


def fetch_once(url, timeout, scope):
    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:
            page = Page(response.geturl(), response.status)
            is_html = response.headers.get_content_type() == "text/html"
            if scope is None or (is_html and in_scope(page.url, scope)):
                page.body = response.read(MAX_PAGE_BYTES)
            return page
    except HTTPError as error:
        return Page(url, error.code, error=str(error))
    except (OSError, http.client.HTTPException, ValueError) as error:
        return Page(url, error=str(error) or type(error).__name__)


def sitemap_urls(url, timeout, seen=None):
    """The page URLs listed in a sitemap, following sitemap indexes."""
    seen = set() if seen is None else seen
    seen.add(url)
    page = fetch(url, timeout)
    if not page.ok:
        raise CheckError(f"could not fetch {url}: {page.error or page.status}")
    try:
        root = ElementTree.fromstring(page.body)
    except ElementTree.ParseError as error:
        raise CheckError(
            f"could not read the sitemap {url}: {error}"
        ) from error
    locations = [
        element.text.strip()
        for element in root.iter()
        if element.tag.rpartition("}")[2] == "loc" and element.text
    ]
    if root.tag.rpartition("}")[2] != "sitemapindex":
        return locations
    urls = []
    for location in locations:
        if location not in seen:
            urls += sitemap_urls(location, timeout, seen)
    return urls


def excluded(url, patterns):
    return any(pattern.search(url) for pattern in patterns)


def collect(config, url):
    """Fetch the pages of the site and return the links to check and
    the pages that could not be fetched.

    Returns the links not yet known to work, a dict mapping each to the
    pages it is on in the order they were found, and a dict of the pages
    that could not be fetched, with the fetch error for each.
    """
    scope = config.get("scope", url)
    timeout = config.get("timeout", 20)
    patterns = [re.compile(p) for p in config.get("exclude", [])]
    parents = {}

    def wanted(page_url):
        return in_scope(page_url, scope) and not excluded(page_url, patterns)

    root = without_fragment(url)
    level = [root]
    depth = config.get("depth")
    if config.get("sitemap"):
        log(f"Reading the sitemap {config['sitemap']}")
        listed = sitemap_urls(config["sitemap"], timeout)
        for page_url in dict.fromkeys(map(without_fragment, listed)):
            if page_url != root and wanted(page_url):
                level.append(page_url)
                parents.setdefault(page_url, []).append(config["sitemap"])
        depth = 1

    fetched = itertools.count(1)

    def fetch_logged(page_url):
        page = fetch(page_url, timeout, scope)
        count = next(fetched)
        if count % PROGRESS_EVERY == 0:
            log(f"Fetched {count} page(s)")
        return page

    working = set()
    unreachable = {}
    visited = set(level)
    current_depth = 0
    with ThreadPoolExecutor(config.get("page_concurrency", 4)) as pool:
        while level and (depth is None or current_depth < depth):
            log(f"Fetching {len(level)} page(s) at depth {current_depth}")
            next_level = []
            pages = list(pool.map(fetch_logged, level))
            pages, still_unreachable = retry_unreachable(
                level, pages, timeout, scope, root
            )
            unreachable.update(still_unreachable)
            for page_url, page in zip(level, pages):
                if not page.ok:
                    # Lychee checks it with the other links.
                    continue
                working.add(page_url)
                if page.body is None:
                    continue
                body = page.body.decode("utf-8", errors="replace")
                for link in extract_links(page.url, body):
                    if excluded(link, patterns):
                        continue
                    parents.setdefault(link, []).append(page_url)
                    if link not in visited and wanted(link):
                        visited.add(link)
                        next_level.append(link)
            level = next_level
            current_depth += 1

    return (
        {
            link: pages
            for link, pages in parents.items()
            if link not in working
        },
        unreachable,
    )


def retry_unreachable(urls, pages, timeout, scope, root):
    """Fetch the pages that had network errors again.

    The root page must be readable for the check to run at all, so a
    second failure to fetch it raises CheckError. Any other page that
    still cannot be fetched is skipped and returned in the second
    value, so the rest of the site is still scanned and the page is
    reported at the end.
    """
    unreachable = [
        i
        for i, page in enumerate(pages)
        if page.status is None or (urls[i] == root and not page.ok)
    ]
    if not unreachable:
        return pages, {}
    log(
        f"Fetching {len(unreachable)} page(s) again in {PAGE_RETRY_DELAY}s",
        file=sys.stderr,
    )
    time.sleep(PAGE_RETRY_DELAY)
    pages = list(pages)
    failed = {}
    for i in unreachable:
        pages[i] = page = fetch(urls[i], timeout, scope)
        if page.status is None or (urls[i] == root and not page.ok):
            error = page.error or page.status
            if urls[i] == root:
                raise CheckError(f"could not fetch {urls[i]}: {error}")
            failed[urls[i]] = str(error)
    return pages, failed


def lychee_flags(config):
    flags = [
        "--no-progress",
        "--format=json",
        f"--timeout={config.get('timeout', 20)}",
        f"--max-retries={config.get('max_retries', 3)}",
        f"--accept={config.get('accept', '200..=299')}",
        f"--host-concurrency={config.get('host_concurrency', 4)}",
        "--host-request-interval="
        + config.get("host_request_interval", "100ms"),
        "--exclude-all-private",
    ]
    if config.get("insecure"):
        flags.append("--insecure")
    for pattern in config.get("exclude", []):
        flags.append(f"--exclude={pattern}")
    return flags


def cache_flags(config):
    """Remember working links between runs. Failures are always checked."""
    return [
        "--cache",
        f"--max-cache-age={config.get('max_cache_age', '1d')}",
        "--cache-exclude-status=400..",
    ]


def run_lychee(urls, flags, accept_timeouts=False, ignored=()):
    """Check `urls` with lychee and return the failures by URL.

    Lychee is given the URLs as the links of an HTML file, one per line, so
    the line it reports for a failure gives back the URL as it was found,
    whatever lychee did to normalise it.
    """
    with tempfile.TemporaryDirectory() as directory:
        links_path = os.path.join(directory, "links.html")
        output_path = os.path.join(directory, "result.json")
        with open(links_path, "w") as f:
            f.write("<!doctype html>\n")
            for url in urls:
                f.write(f'<a href="{html.escape(url)}"></a>\n')
        process = subprocess.run(
            ["lychee", *flags, f"--output={output_path}", links_path],
            capture_output=True,
            text=True,
        )
        # Lychee exits 2 when it finds broken links.
        if process.returncode not in (0, 2):
            raise CheckError(process.stderr.strip() or "lychee failed")
        try:
            with open(output_path) as f:
                result = json.load(f)
        except (OSError, ValueError) as error:
            raise CheckError(f"lychee printed no results: {error}") from error

    maps = ["error_map"] if accept_timeouts else ["error_map", "timeout_map"]
    failures = {}
    for name in maps:
        for entries in (result.get(name) or {}).values():
            for entry in entries:
                text = failure_text(entry.get("status", {}))
                if not any(pattern.search(text) for pattern in ignored):
                    failures[original_url(entry, urls)] = text
    return failures


def original_url(entry, urls):
    line = (entry.get("span") or {}).get("line")
    index = line - FIRST_LINK_LINE if isinstance(line, int) else -1
    if 0 <= index < len(urls):
        return urls[index]
    return entry["url"]


def failure_text(status):
    text = status.get("text") or "error"
    details = status.get("details")
    if details and details not in text:
        return f"{text}: {details}"
    return text


def ignored_errors(config):
    return [
        re.compile(pattern, re.IGNORECASE)
        for pattern in config.get("ignore_errors", [])
    ]


def write_report(failures, parents, path):
    report = [
        {"url": url, "result": result, "parents": parents.get(url, [])}
        for url, result in sorted(failures.items())
    ]
    with open(path, "w") as f:
        json.dump(report, f, indent=2)


def report_link(url, result, parents):
    """Print one failing URL with the pages that link to it."""
    pages = parents.get(url, [])
    on = f" on {pages[0]}" if pages else ""
    more = f" and {len(pages) - 1} other page(s)" if len(pages) > 1 else ""
    print(f"{url} ({result}){on}{more}", flush=True)


def check(config, url):
    parents, unreachable = collect(config, url)
    urls = list(parents)
    if not urls and not unreachable:
        log("No links to check.")
        return 0
    log(f"Checking {len(urls)} link(s) with lychee")
    flags = lychee_flags(config)
    options = {
        "accept_timeouts": config.get("accept_timeouts", False),
        "ignored": ignored_errors(config),
    }
    failures = run_lychee(urls, flags + cache_flags(config), **options)

    if not failures and not unreachable:
        log("No broken links found.")
        return 0

    if failures:
        log(f"First pass found {len(failures)} broken link(s)")
        for attempt, delay in enumerate(RECHECK_DELAYS, 1):
            log(
                f"Recheck {attempt}/{len(RECHECK_DELAYS)}: checking "
                f"{len(failures)} link(s) again after {delay}s"
            )
            time.sleep(delay)
            failures = run_lychee(sorted(failures), flags, **options)
            if not failures:
                log(f"All remaining links resolved on recheck {attempt}.")
                break

    if not failures and not unreachable:
        return 0

    if failures:
        log(f"{len(failures)} link(s) still broken:")
        for broken, result in sorted(failures.items()):
            report_link(broken, result, parents)
    if unreachable:
        log(
            f"{len(unreachable)} page(s) could not be fetched, "
            "so their links were not checked:"
        )
        for page_url, error in sorted(unreachable.items()):
            report_link(page_url, f"could not fetch: {error}", parents)
    report_path = os.environ.get("LINK_REPORT_PATH")
    if report_path:
        reported = dict(failures)
        for page_url, error in unreachable.items():
            reported.setdefault(page_url, f"could not fetch: {error}")
        try:
            write_report(reported, parents, report_path)
        except OSError as error:
            print(
                f"Could not write the link report to {report_path}: {error}",
                file=sys.stderr,
            )
    return 1


def main(argv):
    if len(argv) != 2:
        print(f"Usage: {sys.argv[0]} CONFIG URL", file=sys.stderr)
        return 2
    config_path, url = argv
    try:
        with open(config_path) as f:
            config = json.load(f)
        for pattern in config.get("exclude", []):
            re.compile(pattern)
        ignored_errors(config)
    except (OSError, ValueError, re.error) as error:
        print(
            f"Could not read the config {config_path}: {error}",
            file=sys.stderr,
        )
        return 2
    try:
        return check(config, url)
    except CheckError as error:
        print(f"The link check failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
