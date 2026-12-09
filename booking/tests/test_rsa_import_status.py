import hashlib
import json
import ssl
from io import BytesIO
from unittest.mock import patch

import requests
from django.contrib import admin
from django.test import RequestFactory, SimpleTestCase, TestCase
from urllib3 import HTTPResponse

from booking.admin import StationAdmin
from booking.models import Station
from booking.rsa_registry import REGISTRY_URL, rsa_registry_session


class RsaRegistryTLSTests(SimpleTestCase):
    url = REGISTRY_URL + "/search/pto/1"

    def setUp(self):
        # Exercise the real exception wrapping in Requests and urllib3 without network access.
        self.send = self.enterContext(patch("urllib3.connectionpool.HTTPSConnectionPool._make_request", autospec=True))
        self.session = self.enterContext(rsa_registry_session())
        self.session.trust_env = False

    @staticmethod
    def certificate_error(code):
        error = ssl.SSLCertVerificationError(1, "certificate verify failed")
        error.verify_code = code
        return error

    @staticmethod
    def success():
        return HTTPResponse(status=200, body=BytesIO(b"ok"), preload_content=False)

    def test_valid_chain_uses_one_standard_request_without_reading_the_file(self):
        self.send.return_value = self.success()
        with patch("booking.rsa_registry._ISSUER_CERTIFICATE", "missing-file.pem"):
            self.assertEqual(self.session.get(self.url).status_code, 200)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[0].cert_reqs, "CERT_REQUIRED")

    def test_missing_issuer_retries_once_and_reuses_the_pool_only_for_this_import(self):
        self.send.side_effect = [self.certificate_error(20), self.success(), self.success(), self.success()]
        self.session.get(self.url, params={"address": "Самара"})
        self.session.get(REGISTRY_URL + "/modals/pto/1")
        with rsa_registry_session() as next_import:
            next_import.trust_env = False
            next_import.get(self.url)

        first, retry, detail, fresh = self.send.call_args_list
        self.assertEqual(first.args[2:], retry.args[2:])
        self.assertIsNone(first.args[0].conn_kw.get("ssl_context"))
        self.assertIsNone(fresh.args[0].conn_kw.get("ssl_context"))
        self.assertIs(retry.args[0], detail.args[0])
        self.assertEqual(retry.args[0].ca_certs, first.args[0].ca_certs)
        context = retry.args[0].conn_kw["ssl_context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertFalse(context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN)
        self.assertIn(
            "b59410f367b986e98e53a9789a6580553a74be515211d9f6ecb6e8a11e83aeaa",
            [hashlib.sha256(cert).hexdigest() for cert in context.get_ca_certs(binary_form=True)],
        )

    def test_expired_self_signed_and_wrong_host_certificates_are_never_retried(self):
        for code in (10, 18, 62):
            with self.subTest(code=code):
                self.send.reset_mock()
                self.send.side_effect = self.certificate_error(code)
                with self.assertRaises(requests.exceptions.SSLError):
                    self.session.get(self.url)
                self.send.assert_called_once()

    def test_missing_issuer_on_other_hosts_does_not_use_the_registry_certificate(self):
        self.send.side_effect = self.certificate_error(20)
        with self.assertRaises(requests.exceptions.SSLError):
            self.session.get("https://example.org/")
        self.send.assert_called_once()

    def test_retry_failure_propagates_without_a_third_attempt(self):
        self.send.side_effect = [self.certificate_error(20), self.certificate_error(20)]
        with self.assertRaises(requests.exceptions.SSLError):
            self.session.get(self.url)
        self.assertEqual(self.send.call_count, 2)


class RsaImportStatusTests(TestCase):
    detail = (
        "<div class='leftPanel'><div><h4>Полное наименование</h4><p>СТО</p></div>"
        "<div><h4>Адрес</h4><p>Самара</p></div></div>"
    )

    @staticmethod
    def page(*ids):
        return "<table>" + "".join(
            f"<tr class='table_row' data-request-id='{rid}'><td></td><td>{rid}</td></tr>"
            for rid in ids
        ) + "</table>"

    def run_import(self, *responses, pages=1):
        def result(body):
            if isinstance(body, Exception):
                return body
            response = requests.Response()
            response.status_code = 200
            response.encoding = "utf-8"
            response._content = body.encode()
            return response

        request = RequestFactory().get("/", {"address": "Самара", "pages": pages})
        with patch("requests.Session.get", side_effect=[result(body) for body in responses]) as get, patch(
            "booking.admin.time_mod.sleep"
        ):
            stream = StationAdmin(Station, admin.site).import_rsa_stream(request)
            events = [json.loads(chunk.decode().removeprefix("data: ")) for chunk in stream.streaming_content]
        self.assertEqual(get.call_count, len(responses))
        self.assertEqual(events[-1]["type"], "done")
        return events

    def test_tls_failure_on_first_page_is_fatal(self):
        events = self.run_import(requests.exceptions.SSLError("untrusted issuer"), pages=3)
        self.assertIn("сертификат", events[-2]["message"])
        self.assertEqual(events[-1]["status"], "stopped")
        self.assertEqual(events[-1]["errors"], 1)
        self.assertEqual(events[-1]["created"], 0)
        self.assertFalse(Station.objects.exists())

    def test_tls_failure_on_detail_stops_and_keeps_already_saved_stations(self):
        events = self.run_import(self.page("1", "2", "3"), self.detail, requests.exceptions.SSLError())
        self.assertEqual(events[-1]["status"], "stopped")
        self.assertEqual(events[-1]["errors"], 1)
        self.assertEqual(events[-1]["created"], 1)
        self.assertEqual(Station.objects.get().rsa_id, "1")

    def test_page_http_error_keeps_updates_and_reports_stopped(self):
        Station.objects.create(name="Старая СТО", rsa_id="1")
        events = self.run_import(self.page("1"), self.detail, requests.HTTPError("503"), pages=2)
        self.assertIn("503", events[-2]["message"])
        self.assertEqual(events[-1]["status"], "stopped")
        self.assertEqual(events[-1]["errors"], 1)
        self.assertEqual(events[-1]["updated"], 1)
        self.assertEqual(Station.objects.get().name, "СТО")

    def test_missing_detail_on_one_row_allows_the_rest_to_finish(self):
        events = self.run_import(self.page("1", "2"), "<html></html>", self.detail)
        self.assertEqual(events[-1]["status"], "partial")
        self.assertEqual(events[-1]["errors"], 1)
        self.assertEqual(events[-1]["created"], 1)
        self.assertEqual(Station.objects.get().rsa_id, "2")

    def test_empty_registry_result_is_a_normal_completion(self):
        summary = self.run_import(self.page())[-1]
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(summary["errors"], 0)
