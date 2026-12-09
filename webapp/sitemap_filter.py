"""
Keep sitemaps consistent with what the site actually serves.

A URL must not be advertised in a sitemap when robots.txt blocks it, when it
redirects, is deleted or is served noindex, or when it is not a page at all.
directory_parser can only skip whole directories, so pages are filtered here.
"""

# Standard library
import re
from functools import lru_cache
from pathlib import Path

# Packages
import canonicalwebteam.directory_parser as directory_parser
import flask
import yaml

# Local
from webapp.seo import NOINDEX_PATHS

ROOT = Path(__file__).resolve().parent.parent

# Templates that are not pages at their own URL
NON_PAGE_PATHS = {
    # Redirects to the login page
    "/pro/distributor",
    # Template for /developer-diaries/<slug>; the literal URL is a 404
    "/developer-diaries/article",
}


class RobotsRules:
    """robots.txt matching with Google's precedence: the longest matching
    rule wins and Allow wins a tie"""

    def __init__(self, text):
        self.groups = []
        rules = None
        collecting_agents = False

        for line in text.splitlines():
            field, _, value = line.split("#", 1)[0].partition(":")
            field, value = field.strip().lower(), value.strip()

            if field == "user-agent":
                if not collecting_agents:
                    rules = []
                    self.groups.append(rules)
                collecting_agents = True
            elif field in ("allow", "disallow"):
                collecting_agents = False
                if value:
                    rules.append((field == "allow", value, self._regex(value)))

    @staticmethod
    def _regex(pattern):
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        regex = "".join(
            ".*" if char == "*" else re.escape(char) for char in body
        )
        return re.compile(regex + ("$" if anchored else ""))

    @staticmethod
    def _is_allowed(rules, path):
        best_length, allowed = -1, True
        for is_allow, pattern, regex in rules:
            if regex.match(path) and (
                len(pattern) > best_length
                or (len(pattern) == best_length and is_allow)
            ):
                best_length, allowed = len(pattern), is_allow
        return allowed

    def blocked_for_any_group(self, path):
        return any(not self._is_allowed(rules, path) for rules in self.groups)


@lru_cache(maxsize=None)
def robots_rules():
    return RobotsRules((ROOT / "robots.txt").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _served_elsewhere_patterns():
    """Patterns of the paths the app redirects or answers with 410"""
    patterns = []
    for name in ("redirects.yaml", "permanent-redirects.yaml", "deleted.yaml"):
        path = ROOT / name
        if path.is_file():
            for pattern in yaml.safe_load(path.read_text("utf-8")) or {}:
                pattern = str(pattern)
                if not pattern.startswith("/"):
                    pattern = "/" + pattern
                patterns.append(re.compile(pattern))
    return patterns


def is_listable(path):
    """Whether a page at this path belongs in a sitemap"""
    if path in NON_PAGE_PATHS or path in NOINDEX_PATHS:
        return False

    # The template finder treats these as partials and answers 404
    if any(part.startswith("_") for part in path.split("/")):
        return False

    if robots_rules().blocked_for_any_group(path):
        return False

    return not any(
        pattern.fullmatch(path) for pattern in _served_elsewhere_patterns()
    )


def _exclude_unlistable(node):
    if not node.get("sitemap_exclude") and not is_listable(
        node["name"] or "/"
    ):
        node["sitemap_exclude"] = True
    for child in node["children"]:
        _exclude_unlistable(child)


def scan_sitemap_tree(directory_path, exclude_paths=None):
    tree = directory_parser.scan_directory(directory_path, exclude_paths)
    _exclude_unlistable(tree)
    return tree


def generate_sitemap(directory_path, base_url, exclude_paths=None):
    return flask.render_template(
        "sitemap_template.xml",
        tree=scan_sitemap_tree(directory_path, exclude_paths),
        base_url=base_url,
    )
