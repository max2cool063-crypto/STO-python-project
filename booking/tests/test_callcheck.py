from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from booking.callcheck import CallCheckError, call_enabled, get_call_status, start_call


@override_settings(CALLCHECK_ENABLED=True, SMS_RU_API_ID="test-key")
class CallCheckTests(SimpleTestCase):
    phone = "+79990001234"
    check_id = "201737-542"
    accepted = {"status": "OK", "status_code": 100}

    def setUp(self):
        self.post = self.enterContext(patch("booking.callcheck.requests.post"))
        self.post.return_value.status_code = 200
        self.started = {
            **self.accepted, "check_id": self.check_id, "call_phone": "+78005008275",
        }
        self.post.return_value.json.return_value = self.started

    def test_creates_the_check_using_post_and_normalizes_only_the_returned_numbers(self):
        self.post.return_value.json.return_value = {
            **self.started, "call_phone": "8 (800) 500-82-75", "call_phone2": "74955008275",
            "call_phone_html": "<a>untrusted content</a>",
        }
        self.assertTrue(call_enabled())
        self.assertEqual(start_call(self.phone, client_ip="93.184.216.34"), {
            "check_id": self.check_id, "call_phone": "+78005008275", "call_phone2": "+74955008275",
        })
        self.post.assert_called_once_with("https://sms.ru/callcheck/add", data={
            "phone": self.phone[1:], "ip": "93.184.216.34", "api_id": "test-key", "json": "1",
        }, timeout=(3, 5), allow_redirects=False)

    def test_optional_second_number_and_client_ip(self):
        for client_ip in ("unknown", "127.0.0.1", "172.16.0.1", None, "::1"):
            with self.subTest(ip=client_ip):
                self.assertEqual(start_call(self.phone, client_ip=client_ip)["call_phone2"], "")
                self.assertNotIn("ip", self.post.call_args.kwargs["data"])

    def test_reads_the_dedicated_status_for_this_check(self):
        for wire_status in ("400", 401, "402"):
            with self.subTest(wire_status=wire_status):
                self.post.return_value.json.return_value = {**self.accepted, "check_status": wire_status}
                self.assertEqual(get_call_status(self.check_id), int(wire_status))
                self.post.assert_called_with("https://sms.ru/callcheck/status", data={
                    "check_id": self.check_id, "json": "1", "api_id": "test-key",
                }, timeout=(3, 5), allow_redirects=False)

    def test_malformed_or_unsuccessful_replies_do_not_confirm(self):
        for body in (
            [], self.accepted, {**self.accepted, "check_status": "OK"},
            {**self.accepted, "check_status": "403"},
            {"status": "ERROR", "status_code": 100, "check_status": 401},
            {"status": "OK", "status_code": 400, "check_status": 401},
        ):
            with self.subTest(body=body), self.assertRaises(CallCheckError):
                self.post.return_value.json.return_value = body
                get_call_status(self.check_id)

    def test_rejects_invalid_destination_or_check_id_without_network_access(self):
        for phone in ("+74441234567", self.phone + "," + self.phone, self.phone + "\n"):
            with self.subTest(phone=phone), self.assertRaises(CallCheckError):
                start_call(phone, client_ip="")
        for check_id in (None, "", "a" * 129, "wrong/value"):
            with self.subTest(check_id=check_id), self.assertRaises(CallCheckError):
                get_call_status(check_id)
        self.post.assert_not_called()

    def test_rejects_invalid_numbers_or_missing_check_id_from_provider(self):
        for fields in ({"check_id": ""}, {"call_phone": ""}, {"call_phone": "tel:+78005008275"},
                       {"call_phone": "+78005008275;ext=5"}, {"call_phone2": "12345"}):
            with self.subTest(fields=fields), self.assertRaises(CallCheckError):
                self.post.return_value.json.return_value = {**self.started, **fields}
                start_call(self.phone, client_ip="")

    def test_configuration_is_explicit_and_never_enables_a_debug_shortcut(self):
        for enabled, key in ((False, "test-key"), (True, "")):
            with self.subTest(enabled=enabled), override_settings(
                CALLCHECK_ENABLED=enabled, SMS_RU_API_ID=key, DEBUG=True,
            ):
                self.assertFalse(call_enabled())
                with self.assertRaises(CallCheckError):
                    start_call(self.phone, client_ip="")
                with self.assertRaises(CallCheckError):
                    get_call_status(self.check_id)
        self.post.assert_not_called()

    def test_transport_errors_never_leak_provider_details_or_retry(self):
        bad_json = Mock(status_code=200)
        bad_json.json.side_effect = ValueError("sensitive provider body")
        self.post.side_effect = [requests.Timeout("sensitive provider detail"), Mock(status_code=307), bad_json]
        for _ in range(3):
            with self.assertRaises(CallCheckError) as exc:
                start_call(self.phone, client_ip="")
            self.assertNotIn("sensitive", str(exc.exception))
            self.assertNotIn("test-key", str(exc.exception))
            self.assertNotIn(self.phone, str(exc.exception))
        self.assertEqual(self.post.call_count, 3)
