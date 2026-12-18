import unittest
import os
import json
import sentry_sdk
from requests import HTTPError, Response
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from webapp.app import app
from webapp.marketo import MarketoAPI
from tests.helpers import MarketoFormTestCase

# Empty honeypot fields, as rendered by every form
HONEYPOTS = {"name": "", "website": ""}


class TestMarketoAPI(unittest.TestCase):
    def setUp(self):
        self.session = Mock(headers={})
        self.api = MarketoAPI(
            "https://example.com", "client-id", "dummy-secret", self.session
        )

    def test_identity_error_names_status_but_not_credentials(self):
        response = Response()
        response.status_code = 401
        response.url = "https://example.com/token?client_secret=dummy-secret"
        self.session.get.return_value = response
        with self.assertRaisesRegex(HTTPError, "Marketo identity.*401") as err:
            self.api.submit_form({})
        self.assertNotIn(self.api.client_secret, str(err.exception))

    def test_http_error_surfaces_before_json_parsing_even_after_retry(self):
        self.api.token = "expired"
        auth = self.session.get.return_value
        auth.status_code = 200
        auth.json.return_value = {"access_token": "new"}
        unavailable = Response()
        unavailable.status_code = 503
        for initial_status in (503, 401, 403):
            with self.subTest(initial_status=initial_status):
                responses = [unavailable]
                if initial_status != 503:
                    responses.insert(0, Mock(status_code=initial_status))
                self.session.request.side_effect = responses
                with self.assertRaises(HTTPError) as err:
                    self.api.submit_form({})
                self.assertIs(err.exception.response, unavailable)


class TestFormGenerator(MarketoFormTestCase):
    def setUp(self):
        """
        Set up Flask app for testing
        """
        super().setUp()
        app.testing = True
        self.client = app.test_client()
        self.form_gen_files = self._get_form_gen_files()

    def test_marketo_api(self):
        """
        Test Marketo API authentication
        """
        self.assertIsNotNone(self.marketo_api.token)

    def test_form_gen_files(self):
        """
        Test form generator files are discovered
        """
        self.assertGreater(len(self.form_gen_files), 0)

    def test_form_gen_files_with_marketo(self):
        """
        Test form generator files against Marketo fields.
        """
        for form_path in self.form_gen_files:
            with open(form_path, "r") as f:
                forms = json.load(f).get("form", {})
                self.assertIsNotNone(
                    forms,
                    f"Form data could not be loaded from {form_path}",
                )

            # form-data.json may have multiple forms
            for form_data in forms.values():
                form_data_obj = form_data.get("formData", {})
                form_id = form_data_obj.get("formId")

                self.assertIsNotNone(
                    form_id,
                    f"formId not found in form data for {form_path}",
                )

                # Check that marketo form exists
                marketo_fields = self._get_marketo_fields(form_id)

                # Check that form fields match Marketo fields
                form_fields = form_data.get("fieldsets", [])
                for field in form_fields:
                    field_id = field.get("id")

                    # Check that individual fields are all expected
                    # in the Marketo fields
                    if field.get("noCommentsFromLead"):
                        if field_id != "about-you":
                            self.assertIsNotNone(
                                field_id,
                                f"Field ID is None for marketo "
                                f"fields in {form_path}",
                            )

                            clean_field_id, marketo_field_ids = (
                                self._process_form_fields(
                                    "marketo", field_id, marketo_fields
                                )
                            )
                            self.assertIn(
                                clean_field_id,
                                marketo_field_ids,
                                f"Field {clean_field_id} is not present in "
                                f"Marketo fields "
                                f"for form {form_path} ID {form_id}",
                            )
                        else:
                            # Check enrichment fields separately
                            contact_fields = field.get("fields", [])
                            for contact_field in contact_fields:
                                clean_field_id, marketo_field_ids = (
                                    self._process_form_fields(
                                        "marketo",
                                        contact_field.get("id"),
                                        marketo_fields,
                                    )
                                )
                                self.assertIn(
                                    clean_field_id,
                                    marketo_field_ids,
                                    f"Field {clean_field_id} is not present "
                                    f"in Marketo fields "
                                    f"for form {form_path} ID {form_id}",
                                )

                # Check that Marketo required fields are included in form
                for marketo_field in marketo_fields:
                    id = marketo_field.get("id")
                    required = marketo_field.get("required")
                    if required:
                        self.assertIsNotNone(
                            field_id,
                            f"Field ID is None for form-data.json "
                            f"fields in {form_path}",
                        )

                        clean_marketo_id, form_field_ids = (
                            self._process_form_fields(
                                "form-data", id, form_fields
                            )
                        )

                        if clean_marketo_id and form_field_ids:
                            self.assertIn(
                                clean_marketo_id,
                                form_field_ids,
                                f"Field {clean_marketo_id} is not present in "
                                f"form-data fields"
                                f" for form {form_path}",
                            )


class TestStaticContactForms(MarketoFormTestCase):
    def setUp(self):
        """
        Set up Flask app for testing
        """
        super().setUp()
        app.testing = True
        self.client = app.test_client()

        self.contact_us_files = self._get_contact_us_files()
        self.contact_us_template_fields = (
            self._get_contact_us_template_fields()
        )

    def test_contact_us_files(self):
        """
        Test contact us files are discovered
        """
        self.assertGreater(len(self.contact_us_files), 0)

    def test_contact_us_template_fields(self):
        """
        Test contact us template fields are discovered
        """
        self.assertGreater(len(self.contact_us_template_fields), 0)
        for template in self.contact_us_template_fields:
            processed = self.contact_us_template_fields[template]["processed"]
            unprocessed = self.contact_us_template_fields[template][
                "unprocessed"
            ]
            for field in processed:
                self.assertNotIn(field, self.SET_FIELDS)
            for field in unprocessed:
                self.assertIn(field, self.SET_FIELDS)

    def test_contact_us_files_with_marketo(self):
        """
        Test contact us files with Marketo integration
        """
        for file in self.contact_us_files:
            template_path = os.getcwd() + "/templates" + file + ".html"
            fields = self._get_fields_from_file(template_path)
            # Check if not using shared template, process file directly
            if fields["processed"] and fields["unprocessed"]:
                form_id = fields.get("formId")
                if form_id:
                    marketo_fields = self._get_marketo_fields(form_id)

                    self._check_marketo_and_form_fields(
                        form_id, marketo_fields, fields, template_path
                    )

            else:
                # Get shared template and form_id
                extracted = self._extract_formid_from_template(template_path)

                for template, form_id in extracted:
                    # Check if template is in contact_us_template_fields
                    if template in self.contact_us_template_fields:
                        fields = self.contact_us_template_fields[template]
                        marketo_fields = self._get_marketo_fields(form_id)

                        self._check_marketo_and_form_fields(
                            form_id, marketo_fields, fields, template_path
                        )
                    else:
                        self.fail(
                            "Template not found in "
                            "contact_us_template_fields: " + template,
                        )


class TestMarketoSubmit(unittest.TestCase):
    """
    Tests for marketo_submit()
    Two form submissions (payload + enrichment) have to go through
    to be considered successful and avoid a Sentry alert.

    The Marketo API and Sentry reporting are mocked, so these tests do not
    require live Marketo credentials.
    """

    def setUp(self):
        app.testing = True
        if not app.config.get("SECRET_KEY"):
            app.config["SECRET_KEY"] = "test-secret-key"
        self.client = app.test_client()

    @staticmethod
    def _mock_response(json_body):
        """Build a fake requests.Response whose .json() returns json_body."""
        response = Mock()
        response.json.return_value = json_body
        return response

    @classmethod
    def setUpClass(cls):
        # Drop Sentry client so test alerts do not get sent to Sentry
        cls._sentry_client = sentry_sdk.get_client()
        sentry_sdk.get_global_scope().set_client(None)

    @classmethod
    def tearDownClass(cls):
        # Reinstantiate Sentry client
        sentry_sdk.get_global_scope().set_client(cls._sentry_client)

    def _submit(self, payload_response, enrichment_response):
        """
        POST a minimal valid form to /marketo/submit with the two Marketo
        API calls (payload first, then enrichment) mocked to return the given
        responses. Returns (http_response, mock_sentry_report).
        """
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch(
            "webapp.views.marketo_sentry_report"
        ) as mock_sentry:
            mock_submit.side_effect = [
                (
                    body
                    if isinstance(body, Exception)
                    else self._mock_response(body)
                )
                for body in (payload_response, enrichment_response)
            ]
            http_response = self.client.post(
                "/marketo/submit",
                data={
                    "formid": "1234",
                    "email": "test@example.com",
                    "firstName": "Test",
                    **HONEYPOTS,
                },
            )
        return http_response, mock_sentry

    @staticmethod
    def _sentry_messages(mock_sentry):
        """
        Return the list of human-readable messages passed to
        marketo_sentry_report (the first positional argument of each call).
        """
        return [
            call.args[0] if call.args else ""
            for call in mock_sentry.call_args_list
        ]

    def test_both_submissions_succeed_no_alert(self):
        """
        When both the payload and enrichment submissions succeed, no Sentry
        alert is raised and the user is redirected to the thank-you page.
        """
        http_response, mock_sentry = self._submit(
            payload_response={
                "success": True,
                "result": [{"status": "created"}],
            },
            enrichment_response={"success": True},
        )
        mock_sentry.assert_not_called()
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("/thank-you", http_response.headers["Location"])

    def test_both_submissions_fail_single_alert(self):
        """
        When both submissions fail (payload skipped and enrichment
        unsuccessful), a single combined-failure Sentry alert is raised.
        """
        http_response, mock_sentry = self._submit(
            payload_response={
                "success": True,
                "result": [{"status": "skipped"}],
            },
            enrichment_response={"success": False},
        )
        self.assertEqual(mock_sentry.call_count, 1)
        self.assertEqual(
            self._sentry_messages(mock_sentry),
            ["Marketo form 1234 and enrichment payload failed to submit"],
        )
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("contact-form-fail", http_response.headers["Location"])

    def test_payload_succeeds_enrichment_fails_single_alert(self):
        """
        When only the payload submission goes through, exactly one Sentry
        alert is raised, identifying the enrichment submission as the failure.
        """
        http_response, mock_sentry = self._submit(
            payload_response={
                "success": True,
                "result": [{"status": "created"}],
            },
            enrichment_response={"success": False},
        )
        self.assertEqual(mock_sentry.call_count, 1)
        self.assertEqual(
            self._sentry_messages(mock_sentry),
            ["Marketo form 1234 enrichment payload failed"],
        )
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("contact-form-fail", http_response.headers["Location"])

    def test_enrichment_http_error_reports_one_exception_and_redirects(self):
        error = HTTPError("503 Service Unavailable")
        response, report = self._submit(
            {"success": True, "result": [{"status": "created"}]}, error
        )
        report.assert_called_once()
        self.assertIs(report.call_args.kwargs["exception"], error)
        self.assertEqual(response.status_code, 302)
        self.assertIn("contact-form-fail", response.headers["Location"])

    def test_html_injection_attempt_blocked_without_marketo_call(self):
        """
        A submission containing HTML markup (detected structurally via
        nh3, regardless of the exact tag/attribute used) is never forwarded
        to Marketo. The requester is redirected back with a contact-form-
        fail flash message, and no Sentry alert is raised (this endpoint
        is public and can be hit by scanners repeatedly).
        """
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch(
            "webapp.views.marketo_sentry_report"
        ) as mock_sentry:
            http_response = self.client.post(
                "/marketo/submit",
                data={
                    "formid": "1234",
                    "email": "test@example.com",
                    "firstName": "Test",
                    "Comments_from_lead__c": "<svg onload=alert(1)>",
                    **HONEYPOTS,
                },
            )
        mock_submit.assert_not_called()
        mock_sentry.assert_not_called()
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("contact-form-fail", http_response.headers["Location"])

    def test_non_html_injection_attempt_blocked_without_marketo_call(self):
        """
        A submission containing a non-HTML injection signature (path
        traversal, command injection, scanner-domain fingerprint, etc.) is
        matched against the literal MARKETO_INJECTION_PATTERNS list and
        blocked the same way, since nh3 has no HTML to detect there.
        """
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch(
            "webapp.views.marketo_sentry_report"
        ) as mock_sentry:
            http_response = self.client.post(
                "/marketo/submit",
                data={
                    "formid": "1234",
                    "email": "test@example.com",
                    "firstName": "Test",
                    "Comments_from_lead__c": "../../../etc/passwd",
                    **HONEYPOTS,
                },
            )
        mock_submit.assert_not_called()
        mock_sentry.assert_not_called()
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("contact-form-fail", http_response.headers["Location"])

    def _post(self, form_id="1234", user_agent=None, honeypots=None):
        # A honeypot set to None is omitted from the request entirely
        fields = {**HONEYPOTS, **(honeypots or {})}
        fields = {k: v for k, v in fields.items() if v is not None}
        headers = {"User-Agent": user_agent} if user_agent else {}
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch("webapp.views.marketo_sentry_report"):
            mock_submit.side_effect = [
                self._mock_response(
                    {"success": True, "result": [{"status": "created"}]}
                ),
                self._mock_response({"success": True}),
            ]
            http_response = self.client.post(
                "/marketo/submit",
                headers=headers,
                data={
                    "formid": form_id,
                    "email": "test@example.com",
                    "firstName": "Test",
                    **fields,
                },
            )
        return http_response, mock_submit

    def test_scripted_user_agent_blocked_without_marketo_call(self):
        """
        Requests from HTTP libraries / CLI clients are rejected before
        anything is sent to Marketo, regardless of casing.
        """
        for user_agent in (
            "python-requests/2.34.2",
            "Python-Requests/2.31.0",
            "curl/8.4.0",
            "Go-http-client/1.1",
            "Python/3.11 aiohttp/3.9.1",
        ):
            with self.subTest(user_agent=user_agent):
                http_response, mock_submit = self._post(user_agent=user_agent)
                mock_submit.assert_not_called()
                self.assertEqual(http_response.status_code, 400)

    def test_browser_user_agent_not_blocked(self):
        http_response, mock_submit = self._post(
            user_agent=(
                "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:130.0) "
                "Gecko/20100101 Firefox/130.0"
            )
        )
        mock_submit.assert_called()
        self.assertEqual(http_response.status_code, 302)

    # TODO: Uncomment once missing honeypot submissions are blocked again
    # after phased deployment (see webapp/views.py)
    # def test_missing_honeypot_rejected(self):
    #     """
    #     Every form renders the honeypot fields, so submissions that omit
    #     either one, as direct scripted posts do, are rejected.
    #     """
    #     for form_id in ("1234", "2639"):
    #         for honeypots in (
    #             {"name": None, "website": None},
    #             {"name": None},
    #             {"website": None},
    #         ):
    #             with self.subTest(form_id=form_id, honeypots=honeypots):
    #                 http_response, mock_submit = self._post(
    #                     form_id, honeypots=honeypots
    #                 )
    #                 mock_submit.assert_not_called()
    #                 self.assertEqual(http_response.status_code, 400)

    # def test_missing_honeypot_reported_to_sentry(self):
    #     for honeypots, missing in (
    #         ({"name": None, "website": None}, ["name", "website"]),
    #         ({"name": None}, ["name"]),
    #         ({"website": None}, ["website"]),
    #     ):
    #         with self.subTest(honeypots=honeypots):
    #             fields = {**HONEYPOTS, **honeypots}
    #             with patch(
    #                 "webapp.views.marketo_api.submit_form"
    #             ) as mock_submit, patch(
    #                 "webapp.views.marketo_sentry_report"
    #             ) as mock_sentry:
    #                 http_response = self.client.post(
    #                     "/marketo/submit",
    #                     data={
    #                         "formid": "1234",
    #                         **{
    #                             k: v
    #                             for k, v in fields.items()
    #                             if v is not None
    #                         },
    #                     },
    #                 )
    #             mock_submit.assert_not_called()
    #             self.assertEqual(http_response.status_code, 400)
    #             mock_sentry.assert_called_once()
    #             self.assertEqual(
    #                 mock_sentry.call_args.kwargs["missing_fields"], missing
    #             )
    #             self.assertEqual(
    #                 mock_sentry.call_args.kwargs["form_id"], "1234"
    #             )

    def test_filled_honeypot_not_reported_to_sentry(self):
        with patch("webapp.views.marketo_sentry_report") as mock_sentry:
            http_response = self.client.post(
                "/marketo/submit",
                data={"formid": "1234", "name": "bot", "website": "spam"},
            )
        self.assertEqual(http_response.status_code, 400)
        mock_sentry.assert_not_called()

    def test_filled_honeypot_rejected(self):
        for honeypots in (
            {"name": "bot"},
            {"website": "http://spam"},
            {"name": "bot", "website": "http://spam"},
        ):
            with self.subTest(honeypots=honeypots):
                http_response, mock_submit = self._post(honeypots=honeypots)
                mock_submit.assert_not_called()
                self.assertEqual(http_response.status_code, 400)

    def test_empty_honeypot_accepted_and_not_forwarded(self):
        http_response, mock_submit = self._post()
        mock_submit.assert_called()
        self.assertEqual(http_response.status_code, 302)
        lead_fields = mock_submit.call_args_list[0].args[0]["input"][0][
            "leadFormFields"
        ]
        self.assertNotIn("name", lead_fields)
        self.assertNotIn("website", lead_fields)

    def test_thankyoumessage_html_not_blocked(self):
        """
        ``thankyoumessage`` is a template-controlled, non user-typed field
        (listed in MARKETO_NON_LEAD_FIELDS) that legitimately contains HTML
        markup. Its markup must not be treated as an injection attempt, so
        the submission is still forwarded to Marketo and succeeds.
        """
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch(
            "webapp.views.marketo_sentry_report"
        ) as mock_sentry:
            mock_submit.side_effect = [
                self._mock_response(
                    {"success": True, "result": [{"status": "created"}]}
                ),
                self._mock_response({"success": True}),
            ]
            http_response = self.client.post(
                "/marketo/submit",
                data={
                    "formid": "1234",
                    "email": "test@example.com",
                    "firstName": "Test",
                    "thankyoumessage": (
                        "<p>Thanks for <strong>subscribing</strong>!</p>"
                    ),
                    **HONEYPOTS,
                },
            )
        mock_submit.assert_called()
        mock_sentry.assert_not_called()
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("/thank-you", http_response.headers["Location"])

    def test_enrichment_succeeds_payload_skipped_single_alert(self):
        """
        When only the enrichment submission goes through (the payload was
        skipped), exactly one Sentry alert is raised, identifying the payload
        submission as the failure.
        """
        http_response, mock_sentry = self._submit(
            payload_response={
                "success": True,
                "result": [{"status": "skipped"}],
            },
            enrichment_response={"success": True},
        )
        self.assertEqual(mock_sentry.call_count, 1)
        self.assertEqual(
            self._sentry_messages(mock_sentry),
            ["Marketo form 1234 payload failed to submit"],
        )
        self.assertEqual(http_response.status_code, 302)
        self.assertIn("contact-form-fail", http_response.headers["Location"])

    HIDDEN_UTMS = {
        "utm_source": "canonical-com",
        "utm_medium": "referral",
        "utm_campaign": "spring",
        "utm_content": "banner",
        "utm_term": "linux",
    }

    def _submit_cross_domain(self, extra_data, cookie=None):
        """
        POST a form as a cross-domain page would: no utms cookie, with
        hidden utm_* inputs. Returns (payload_fields, enrichment_fields).
        """
        data = {
            "formid": "1234",
            "email": "test@example.com",
            "firstName": "Test",
            **HONEYPOTS,
        }
        data.update(extra_data)
        if cookie:
            # Werkzeug 2.2 signature: (server_name, key, value)
            self.client.set_cookie("localhost", *cookie)
        with patch(
            "webapp.views.marketo_api.submit_form"
        ) as mock_submit, patch("webapp.views.marketo_sentry_report"):
            mock_submit.side_effect = [
                self._mock_response(
                    {"success": True, "result": [{"status": "created"}]}
                ),
                self._mock_response({"success": True}),
            ]
            self.client.post(
                "/marketo/submit",
                data=data,
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
        payload, enriched = [c.args[0] for c in mock_submit.call_args_list]
        return (
            payload["input"][0]["leadFormFields"],
            enriched["input"][0]["leadFormFields"],
        )

    def _assert_no_utms(self, payload_fields, enrichment_fields):
        for fields in (payload_fields, enrichment_fields):
            for key in (*self.HIDDEN_UTMS, "utmcontent"):
                self.assertNotIn(key, fields)
        query = urlparse(enrichment_fields["acquisition_url"]).query
        self.assertFalse([k for k in parse_qs(query) if k.startswith("utm_")])

    def test_cross_domain_form_consent_sends_hidden_utms(self):
        """
        With no cookies, a _cookies_accepted=all form field plus hidden utm_*
        inputs results in the approved UTMs in the enrichment payload
        (utm_content renamed to utmcontent) and the acquisition URL.
        """
        payload_fields, enrichment_fields = self._submit_cross_domain(
            {
                **self.HIDDEN_UTMS,
                "utm_unapproved": "nope",
                "_cookies_accepted": "all",
            }
        )
        self.assertEqual(enrichment_fields["utm_source"], "canonical-com")
        self.assertEqual(enrichment_fields["utm_medium"], "referral")
        self.assertEqual(enrichment_fields["utm_campaign"], "spring")
        self.assertEqual(enrichment_fields["utm_term"], "linux")
        self.assertEqual(enrichment_fields["utmcontent"], "banner")
        self.assertNotIn("utm_content", enrichment_fields)
        self.assertNotIn("utm_unapproved", enrichment_fields)

        acquisition_params = parse_qs(
            urlparse(enrichment_fields["acquisition_url"]).query
        )
        for key, value in self.HIDDEN_UTMS.items():
            self.assertEqual(acquisition_params[key], [value])
        self.assertNotIn("utm_unapproved", acquisition_params)

        # The consent flag is not forwarded to Marketo
        self.assertNotIn("_cookies_accepted", payload_fields)
        self.assertNotIn("_cookies_accepted", enrichment_fields)

    def test_cross_domain_without_consent_strips_hidden_utms(self):
        """
        Hidden utm_* inputs are not forwarded when no consent is supplied
        by either cookie or form.
        """
        payload_fields, enrichment_fields = self._submit_cross_domain(
            dict(self.HIDDEN_UTMS)
        )
        self._assert_no_utms(payload_fields, enrichment_fields)

    def test_cross_domain_non_consenting_form_value_strips_utms(self):
        """
        A form-supplied _cookies_accepted value that isn't a non-essential
        consent value does not unlock UTM forwarding.
        """
        payload_fields, enrichment_fields = self._submit_cross_domain(
            {**self.HIDDEN_UTMS, "_cookies_accepted": "essential"}
        )
        self._assert_no_utms(payload_fields, enrichment_fields)

    def test_denial_cookie_takes_precedence_over_form_consent(self):
        """
        An existing non-consenting _cookies_accepted cookie wins over a
        form field claiming consent, so no UTMs are forwarded.
        """
        payload_fields, enrichment_fields = self._submit_cross_domain(
            {**self.HIDDEN_UTMS, "_cookies_accepted": "all"},
            cookie=("_cookies_accepted", "essential"),
        )
        self._assert_no_utms(payload_fields, enrichment_fields)


if __name__ == "__main__":
    unittest.main()
