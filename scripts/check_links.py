#!/usr/bin/env python3
"""Check the links on a site with muffet, retrying links that fail.

Usage:
    check_links.py CONFIG URL

CONFIG is a JSON file (see .muffet/) with these keys, all optional:

    scope                  Only pages whose URL starts with this prefix are
                           crawled. Defaults to the host of URL.
    depth                  How many links away from URL pages are still
                           crawled: with 2, URL and the pages it links to are
                           crawled, and the links on those are checked but not
                           followed.
                           Omitted, every page in scope is crawled.
    rate_limit             Maximum requests per second.
    timeout                Request timeout in seconds (default 10).
    max_retries            Muffet's own retries for network errors (default 2).
    skip_tls_verification  Do not verify TLS certificates.
    ignore_fragments       Do not check that the #fragment of a link exists
                           on its page, as LinkChecker did not.
    accepted_status_codes  Status codes that count as working, in muffet's
                           syntax (default "200..300").
    exclude                Regular expressions (Go syntax) of URLs that are
                           not checked at all.
    ignore_errors          Regular expressions (Python syntax) of muffet
                           errors that do not count as a broken link, such as
                           read timeouts and dropped connections.

Without a depth, muffet crawls the site itself. Links to pages on the same host
outside the scope are then not checked, as muffet would crawl them too.

Links that fail are rechecked on their own up to 3 times with an exponential
backoff, since some links return a transient error rather than being broken.

A page of a depth-limited check that muffet cannot fetch is tried once more
after a short wait. If it fails again, the check stops with status 2, as its
links would otherwise go unchecked.

Progress is printed with timestamps as the check runs.

Environment:
    LINK_REPORT_PATH   if set, write the links still broken after the last
                       pass, with the pages they appear on, to this JSON file

Exit status: 0 if no link is broken, 1 if some still are, 2 on any other
error.
"""

import html
import re
import http.server
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

MAX_ATTEMPTS = 3
INITIAL_DELAY = 60
PAGE_RETRY_DELAY = 10
# Muffet's default 4 kB buffer is too small for the response headers of many
# sites, which then fail with "small read buffer".
BUFFER_SIZE = 16384
# Linux limits a single command-line argument to 128 kB.
MAX_PATTERN_LENGTH = 60_000
GO_REGEX_SPECIAL = set("\\.+*?()|[]{}^$")
GO_CLASS_SPECIAL = set("\\]^-[")


def log(message, file=None):
    """Print a timestamped line straight away, so CI shows progress."""
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", file=file or sys.stdout, flush=True)


class CheckError(Exception):
    """Muffet could not run, rather than finding broken links."""


def go_escape(text, special=GO_REGEX_SPECIAL):
    """Escape text for a Go regular expression.

    Python's re.escape also escapes characters such as spaces, which Go
    rejects.
    """
    return "".join("\\" + c if c in special else c for c in text)


def out_of_scope_pattern(scope):
    """A Go regex matching URLs on the scope's host but outside its path.

    Go regexes have no negative lookahead, so the pattern lists every way a
    URL can diverge from the scope path.
    """
    parts = urlsplit(scope)
    path = parts.path.rstrip("/")
    if not path:
        return None
    alternatives = ["$", "[?#]"]
    for i in range(1, len(path)):
        prefix = go_escape(path[:i])
        char = go_escape(path[i], GO_CLASS_SPECIAL)
        alternatives.append(f"{prefix}($|[^{char}])")
    alternatives.append(go_escape(path) + "[^/?#]")
    host = go_escape(parts.hostname)
    return f"^https?://{host}(?:{'|'.join(alternatives)})"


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


def exact_patterns(urls):
    """Go regexes matching exactly these URLs, each short enough to pass."""
    patterns, current, length = [], [], 0
    for url in sorted(urls):
        escaped = go_escape(url)
        if current and length + len(escaped) > MAX_PATTERN_LENGTH:
            patterns.append(current)
            current, length = [], 0
        current.append(escaped)
        length += len(escaped) + 1
    if current:
        patterns.append(current)
    return [f"^(?:{'|'.join(group)})$" for group in patterns]


def base_flags(config):
    flags = [
        "--format=json",
        f"--buffer-size={BUFFER_SIZE}",
        f"--timeout={config.get('timeout', 10)}",
        f"--max-retries={config.get('max_retries', 2)}",
        "--accepted-status-codes="
        + config.get("accepted_status_codes", "200..300"),
    ]
    if config.get("rate_limit"):
        flags.append(f"--rate-limit={config['rate_limit']}")
    if config.get("skip_tls_verification"):
        flags.append("--skip-tls-verification")
    if config.get("ignore_fragments"):
        flags.append("--ignore-fragments")
    for pattern in config.get("exclude", []):
        flags.append(f"--exclude={pattern}")
    return flags


def run_muffet(url, flags):
    """Run muffet and return its JSON results, a list of pages.

    Muffet exits 1 both for broken links and when it cannot run at all; only
    in the first case does it print its results.
    """
    process = subprocess.run(
        ["muffet", *flags, url], capture_output=True, text=True
    )
    try:
        results = json.loads(process.stdout)
    except ValueError:
        results = None
    if process.returncode not in (0, 1) or not isinstance(results, list):
        raise CheckError(process.stderr.strip() or "muffet printed no results")
    return results


def ignored_errors(config):
    return [re.compile(p) for p in config.get("ignore_errors", [])]


def record(results, failures, successes=None, ignored=()):
    """Add the failures of muffet's results to `failures`.

    `failures` maps each broken URL to its error and the pages it is on.
    Errors matching a pattern in `ignored` are left out.
    """
    for page in results:
        for link in page.get("links", []):
            if "error" in link:
                if any(p.search(link["error"]) for p in ignored):
                    continue
                entry = failures.setdefault(
                    link["url"], {"result": link["error"], "parents": []}
                )
                if page["url"] not in entry["parents"]:
                    entry["parents"].append(page["url"])
            elif successes is not None:
                successes.add(link["url"])


def crawl(config, url):
    """Check every page in scope and return the links that failed."""
    flags = base_flags(config)
    pattern = out_of_scope_pattern(config.get("scope", url))
    if pattern:
        flags.append(f"--exclude={pattern}")
    failures = {}
    log(f"Crawling {config.get('scope', url)} from {url}")
    results = run_muffet(url, flags)
    record(results, failures, ignored=ignored_errors(config))
    log(f"Checked {len(results)} page(s) with broken links")
    return failures


def crawl_to_depth(config, url, depth):
    """Check the pages up to `depth` links from `url` one at a time.

    Muffet cannot limit how deep it crawls, so each page is checked with
    --one-page-only. Links that already worked are excluded from the later
    pages, so links shared by every page, like the navigation, are checked
    once. Broken links are checked again on each page, so that the report has
    every page they are on.
    """
    scope = config.get("scope", url)
    flags = base_flags(config) + ["--one-page-only", "--verbose"]
    failures, successes = {}, set()
    ignored = ignored_errors(config)
    visited = {urlunsplit(urlsplit(url)._replace(fragment=""))}
    level = [url]
    for current_depth in range(depth):
        next_level = []
        log(f"Checking {len(level)} page(s) at depth {current_depth}")
        for index, page in enumerate(level, 1):
            log(f"[{index}/{len(level)}] {page}")
            excludes = [f"--exclude={p}" for p in exact_patterns(successes)]
            checked_before = set(successes)
            results = check_page(page, flags + excludes, url)
            if results is None:
                continue
            record(results, failures, successes, ignored)
            if current_depth + 1 == depth:
                continue
            for link in sorted(successes - checked_before):
                page_url = urlunsplit(urlsplit(link)._replace(fragment=""))
                if page_url not in visited and in_scope(page_url, scope):
                    visited.add(page_url)
                    next_level.append(page_url)
        level = next_level
    return failures


def check_page(page, flags, root):
    """Run muffet on one page, trying a page other than `root` twice.

    Returns None for a page that has no links to check, like a PDF.
    """
    try:
        return run_muffet(page, flags)
    except CheckError as error:
        if "invalid content type" in str(error):
            return None
        if page == root:
            raise
        log(
            f"Retrying {page} in {PAGE_RETRY_DELAY}s: {error}", file=sys.stderr
        )
    time.sleep(PAGE_RETRY_DELAY)
    try:
        return run_muffet(page, flags)
    except CheckError as error:
        if "invalid content type" in str(error):
            return None
        raise CheckError(f"could not check {page}: {error}") from error


class LinkPageHandler(http.server.BaseHTTPRequestHandler):
    body = b""

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


def recheck(config, urls):
    """Check `urls` on their own and return the errors of those still broken.

    Muffet checks the links of a page, so the URLs are served as the links of
    a local page.
    """
    links = "".join(f'<a href="{html.escape(url)}"></a>\n' for url in urls)
    handler = type(
        "Handler",
        (LinkPageHandler,),
        {"body": f"<!doctype html><title>Links</title>\n{links}".encode()},
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        flags = base_flags(config) + ["--one-page-only"]
        page = f"http://127.0.0.1:{server.server_address[1]}/"
        still_broken = {}
        record(
            run_muffet(page, flags),
            still_broken,
            ignored=ignored_errors(config),
        )
        return still_broken
    finally:
        server.shutdown()
        server.server_close()


def write_report(failures, path):
    report = [
        {"url": url, "result": entry["result"], "parents": entry["parents"]}
        for url, entry in failures.items()
    ]
    with open(path, "w") as f:
        json.dump(report, f, indent=2)


def check(config, url):
    depth = config.get("depth")
    if depth is None:
        failures = crawl(config, url)
    else:
        failures = crawl_to_depth(config, url, depth)

    if not failures:
        log("No broken links found.")
        return 0

    log(f"First pass found {len(failures)} broken link(s)")
    delay = INITIAL_DELAY
    for attempt in range(1, MAX_ATTEMPTS + 1):
        log(
            f"Attempt {attempt}/{MAX_ATTEMPTS}: rechecking "
            f"{len(failures)} link(s) after {delay}s"
        )
        time.sleep(delay)
        still_broken = recheck(config, sorted(failures))
        failures = {
            url: dict(entry, result=still_broken[url]["result"])
            for url, entry in failures.items()
            if url in still_broken
        }
        if not failures:
            log(f"All remaining links resolved on attempt {attempt}.")
            return 0
        delay *= 2

    log(f"{len(failures)} link(s) still broken after {MAX_ATTEMPTS} attempts:")
    for url, entry in sorted(failures.items()):
        print(f"{url} ({entry['result']})", flush=True)
    report_path = os.environ.get("LINK_REPORT_PATH")
    if report_path:
        try:
            write_report(failures, report_path)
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
        print(f"Muffet failed unexpectedly: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
