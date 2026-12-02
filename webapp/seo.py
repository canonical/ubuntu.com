from urllib.parse import urlencode

import flask

# Query parameters that select different content, so a URL carrying them
# keeps its own canonical. Everything else (utm_*, gh_src, _ga, q, ...) is
# dropped, otherwise any external link can mint a self-canonical duplicate.
CANONICAL_QUERY_PARAMS = frozenset(
    {
        # Blog, engage and tutorials listings
        "page",
        "tag",
        "language",
        "resource",
        "topic",
        "sort",
        "category",
        "group",
        "month",
        "year",
        # Security notices and CVE listings
        "release",
        "limit",
        "offset",
        "order",
        "priority",
        "package",
        "component",
        "version",
        "status",
        # Certified hardware filters
        "vendor",
        "model_family",
        "processor_model",
        "gpu",
        "memory_min",
        "memory_max",
        "architecture",
        "certified_year",
        "vendors_limit",
        "releases_limit",
    }
)

# Parameters that only ever hold a number; a free-text value here would let a
# spam link create an indexable variant of any page.
NUMERIC_QUERY_PARAMS = frozenset(
    {
        "page",
        "month",
        "year",
        "limit",
        "offset",
        "memory_min",
        "memory_max",
        "certified_year",
        "vendors_limit",
        "releases_limit",
    }
)

# Paths served with X-Robots-Tag: noindex.
NOINDEX_PATHS = frozenset({"/search"})

# Values that select the same content as omitting the parameter, so
# ?page=1 and ?offset=0 share the canonical of the base URL.
DEFAULT_QUERY_PARAM_VALUES = {"page": 1, "offset": 0}


def canonical_url():
    """The request URL without its query string, plus allowlisted params.

    The homepage never keeps a query string.
    """
    request = flask.request
    base = request.base_url
    if request.path == "/":
        return base

    params = []
    for key in sorted(CANONICAL_QUERY_PARAMS & set(request.args)):
        for value in request.args.getlist(key):
            if not value:
                continue
            if key in NUMERIC_QUERY_PARAMS and not value.isdecimal():
                continue
            if (
                key in DEFAULT_QUERY_PARAM_VALUES
                and int(value) == DEFAULT_QUERY_PARAM_VALUES[key]
            ):
                continue
            params.append((key, value))

    if not params:
        return base
    return f"{base}?{urlencode(params)}"
