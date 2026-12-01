from urllib.parse import quote

import flask
from canonicalwebteam.flask_base.context import clear_trailing_slash


def permanent_trailing_slash_redirect():
    """
    Redirect any path with a trailing slash to its slash-less form.

    Replaces flask-base's clear_trailing_slash, which answers with a 302.
    The slash-less URL is the canonical one, so the move is permanent.
    """
    path = flask.request.path

    if path == "/" or not path.endswith("/"):
        return None

    location = quote(path.rstrip("/") or "/")
    query = flask.request.query_string.decode()

    if query:
        location = f"{location}?{query}"

    return flask.redirect(location, code=301)


def use_permanent_trailing_slash_redirect(app):
    """
    Swap flask-base's 302 hook for the 301 one, keeping its position so
    it still runs before the redirects.yaml hooks.
    """
    hooks = app.before_request_funcs.setdefault(None, [])

    if clear_trailing_slash in hooks:
        hooks[hooks.index(clear_trailing_slash)] = (
            permanent_trailing_slash_redirect
        )
    else:
        hooks.insert(0, permanent_trailing_slash_redirect)
