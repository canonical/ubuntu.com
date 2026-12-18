import unittest
from unittest.mock import Mock

from requests.exceptions import HTTPError

# Local
from webapp.app import app
from webapp.shop.api.ua_contracts.api import UnauthorizedErrorView


class LogoutRedirects(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()
        return super().setUp()

    def test_logout(self):
        response = self.client.get("/logout")

        self.assertEqual(302, response.status_code)

        self.assertEqual("/", response.location)

    def test_logout_with_return(self):
        response = self.client.get("/logout?return_to=/pro")

        self.assertEqual(302, response.status_code)

        self.assertEqual("/pro", response.location)

    def test_logout_with_return_to_same_host(self):
        response = self.client.get("/logout?return_to=http://localhost/pro")

        self.assertEqual(302, response.status_code)

        self.assertEqual("http://localhost/pro", response.location)

    def test_logout_rejects_offsite_return_to(self):
        for return_to in ["https://evil.example/", "//evil.example/"]:
            response = self.client.get(f"/logout?return_to={return_to}")

            self.assertEqual(302, response.status_code)

            self.assertEqual("/", response.location)


class LoginRedirects(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session["openid"] = {"fullname": "Test", "email": "t@test"}
            session["authentication_token"] = "token"
        return super().setUp()

    def test_login_with_next(self):
        response = self.client.get("/login?next=/pro")

        self.assertEqual(302, response.status_code)

        self.assertEqual("/pro", response.location)

    def test_login_rejects_offsite_next(self):
        for next_url in ["//evil.example/", "/\\evil.example/"]:
            response = self.client.get(
                "/login", query_string={"next": next_url}
            )

            self.assertEqual(302, response.status_code)

            self.assertEqual("/", response.location)


class ExpiredTokenRedirects(unittest.TestCase):
    def test_redirects_to_current_page(self):
        error = UnauthorizedErrorView(
            HTTPError(response=Mock(status_code=401))
        )

        for url in ["/pro", "/pro?page=2"]:
            with app.test_request_context(url):
                response = app.handle_user_exception(error)

            self.assertEqual(302, response.status_code)

            self.assertEqual(url, response.location)

    def test_stays_on_site_for_slash_tricks(self):
        error = UnauthorizedErrorView(
            HTTPError(response=Mock(status_code=401))
        )

        for path, location in [
            ("//evil.example/pro", "/evil.example/pro"),
            ("/\\evil.example/pro", "/"),
        ]:
            with app.test_request_context(
                environ_overrides={"PATH_INFO": path}
            ):
                response = app.handle_user_exception(error)

            self.assertEqual(302, response.status_code)

            self.assertEqual(location, response.location)
