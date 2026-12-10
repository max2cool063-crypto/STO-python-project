from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from booking.sms_transport import SmsDeliveryError, send_code, sms_enabled


@override_settings(SMS_BACKEND="smsru", SMS_RU_API_ID="test-api-key", SMS_RU_SENDER="")
class SmsTransportTests(SimpleTestCase):
    phone = "+79990001234"
    code = "012345"
    accepted = {"status": "OK", "status_code": 100}

    def setUp(self):
        self.post = self.enterContext(patch("booking.sms_transport.requests.post"))
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {
            **self.accepted, "sms": {self.phone[1:]: self.accepted}
        }

    @override_settings(SMS_RU_SENDER="ApprovedName")
    def test_posts_one_code_in_the_request_body(self):
        self.assertTrue(sms_enabled())
        send_code(self.phone, self.code, client_ip="93.184.216.34")
        self.post.assert_called_once()
        args, kwargs = self.post.call_args
        self.assertEqual(args, ("https://sms.ru/sms/send",))
        self.assertEqual(kwargs["data"]["to"], self.phone[1:])
        self.assertEqual(kwargs["data"]["api_id"], "test-api-key")
        self.assertEqual(kwargs["data"]["from"], "ApprovedName")
        self.assertEqual(kwargs["data"]["ip"], "93.184.216.34")
        self.assertEqual(kwargs["data"]["json"], "1")
        self.assertIn(self.code, kwargs["data"]["msg"])
        self.assertFalse(kwargs["allow_redirects"])
        self.assertIsNotNone(kwargs["timeout"])

    def test_omits_optional_sender_and_nonpublic_ip(self):
        for client_ip in ("unknown", "172.16.0.1", "127.0.0.1", "::1", None):
            with self.subTest(client_ip=client_ip):
                send_code(self.phone, self.code, client_ip=client_ip)
                payload = self.post.call_args.kwargs["data"]
                self.assertNotIn("ip", payload)
                self.assertNotIn("from", payload)

    def test_disabled_or_incomplete_configuration_cannot_send_or_print_a_code(self):
        for backend, debug, key in (
            ("disabled", True, "unused"), ("console", False, "unused"),
            ("smsru", False, ""), ("unknown", True, "unused"),
        ):
            with self.subTest(backend=backend), self.settings(SMS_BACKEND=backend, DEBUG=debug, SMS_RU_API_ID=key):
                self.assertFalse(sms_enabled())
                with self.assertNoLogs("booking.sms_transport"), self.assertRaises(SmsDeliveryError):
                    send_code(self.phone, self.code, client_ip="")
        self.post.assert_not_called()

    @override_settings(SMS_BACKEND="console", DEBUG=True)
    def test_local_code_is_visible_only_in_the_debug_log_and_number_is_masked(self):
        self.assertTrue(sms_enabled())
        with self.assertLogs("booking.sms_transport", level="INFO") as captured:
            send_code(self.phone, self.code, client_ip="")
        self.assertIn(self.code, captured.output[0])
        self.assertNotIn(self.phone, captured.output[0])
        self.post.assert_not_called()

    def test_rejects_invalid_destinations_and_codes_before_contacting_provider(self):
        for phone, code in (
            ("+74441234567", self.code), (self.phone + "," + self.phone, self.code),
            ("+79990001234\n", self.code), (self.phone, "1e0001"), (self.phone, "０１２３４５"),
        ):
            with self.subTest(phone=phone, code=code), self.assertRaises(SmsDeliveryError):
                send_code(phone, code, client_ip="")
        self.post.assert_not_called()

    def test_requires_success_for_the_requested_recipient(self):
        responses = [
            [], dict(self.accepted), {"status": "ERROR", "status_code": 207, "sms": {}},
            {**self.accepted, "sms": {"79998887777": self.accepted}},
            {**self.accepted, "sms": {self.phone[1:]: {"status": "ERROR", "status_code": 207}}},
        ]
        for body in responses:
            with self.subTest(body=body), self.assertRaises(SmsDeliveryError):
                self.post.return_value.json.return_value = body
                send_code(self.phone, self.code, client_ip="")
        self.assertEqual(self.post.call_count, len(responses))

    def test_network_failure_redirect_and_invalid_json_are_safe_and_never_retried(self):
        bad_json = Mock(status_code=200)
        bad_json.json.side_effect = ValueError("provider echoed secret")
        self.post.side_effect = [requests.Timeout("provider echoed secret"), Mock(status_code=307), bad_json]
        for _ in range(3):
            with self.assertNoLogs("booking.sms_transport"), self.assertRaises(SmsDeliveryError) as error:
                send_code(self.phone, self.code, client_ip="")
            self.assertNotIn("secret", str(error.exception))
            self.assertNotIn(self.phone, str(error.exception))
            self.assertNotIn(self.code, str(error.exception))
        self.assertEqual(self.post.call_count, 3)
