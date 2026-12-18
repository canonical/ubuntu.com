import logging
from importlib import import_module
from unittest.mock import patch

# Suppress noisy VCR cassette debug output in test runs
logging.getLogger("vcr.cassette").setLevel(logging.WARNING)
logging.getLogger("vcr.request").setLevel(logging.WARNING)

# Do not let the app's startup refresh outlive a test's VCR cassette.
with patch("webapp.certified.filter_cache.FilterOptionCache._start_refresh"):
    import_module("webapp.app")
