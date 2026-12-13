import os
import re

import flask
import yaml
from canonicalwebteam.yaml_responses.flask_helpers import YamlRegexMap

# Legacy redirects are cached for a short time: they only apply while the
# page is missing, so a page that comes back must not stay hidden in caches.
CACHE_SECONDS = 300


def load_patterns(path):
    """Compile the keys of a deleted.yaml-style file (path regexes)"""
    if not os.path.isfile(path):
        return []

    with open(path) as file:
        rules = yaml.safe_load(file) or {}

    return [re.compile("/" + str(pattern)) for pattern in rules]


def prepare_legacy_fallbacks(redirects_path, deleted_path):
    """
    Return an after_request hook that turns a 404 into a 301 (redirects_path)
    or a 410 (deleted_path) for URLs of retired hosts. A response that is not
    a 404 is never changed.
    """
    redirects = YamlRegexMap(redirects_path)
    deleted = load_patterns(deleted_path)

    def apply_legacy_fallbacks(response):
        if response.status_code != 404 or flask.request.method not in (
            "GET",
            "HEAD",
        ):
            return response

        path = flask.request.path
        target = redirects.get_target(path)

        if target:
            fallback = flask.redirect(target, code=301)
        elif any(pattern.fullmatch(path) for pattern in deleted):
            fallback = flask.make_response(
                flask.render_template("410.html"), 410
            )
        else:
            return response

        fallback.cache_control.public = True
        fallback.cache_control.max_age = CACHE_SECONDS

        return fallback

    return apply_legacy_fallbacks
