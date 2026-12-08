import hashlib
import json
import ssl
from unittest.mock import patch

import requests
from django.contrib import admin
from django.test import RequestFactory, SimpleTestCase, TestCase

from booking.admin import StationAdmin
from booking.models import Station
from booking.rsa_registry import REGISTRY_URL, rsa_registry_session


class RsaRegistryTLSTests(SimpleTestCase):
    def test_registry_supplies_its_missing_issuer_and_requires_a_trusted_root(self):
        with rsa_registry_session() as session:
            request = requests.Request("GET", REGISTRY_URL + "/search/pto/1").prepare()
            adapter = session.get_adapter(request.url)
            self.assertIsNot(adapter, session.get_adapter("https://example.org/"))
            _, options = adapter.build_connection_pool_key_attributes(request, verify=True)
            context = options["ssl_context"]
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertFalse(context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN)
            self.assertIn(
                "b59410f367b986e98e53a9789a6580553a74be515211d9f6ecb6e8a11e83aeaa",
                [hashlib.sha256(cert).hexdigest() for cert in context.get_ca_certs(binary_form=True)],
            )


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
