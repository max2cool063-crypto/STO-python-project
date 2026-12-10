import time
from unittest.mock import patch
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from booking.models import EmailOutbox, Station, StationStaff
from booking.sms_codes import CODE_TTL
from booking.sms_transport import SmsDeliveryError


@override_settings(DEBUG=True, SMS_BACKEND="console",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SmsAccountTests(TestCase):
    phone = "+79123456789"
    formatted_phone = "8 (912) 345-67-89"
    password = "Service-booking-P49!"
    new_password = "Other-service-C77!"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.send = self.enterContext(patch("booking.views.sms.send_code"))

    def start(self, route, *, number=None, client=None, next_url=None):
        url = reverse(route, query={"next": next_url} if next_url else None)
        response = (client or self.client).post(url, {"email": number or self.formatted_phone})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("sms_verify"))
        return response.url

    def last_code(self, phone=None):
        self.assertIsNotNone(self.send.call_args, "The delivery backend was not called")
        number, code = self.send.call_args.args
        self.assertEqual(number, phone or self.phone)
        self.assertRegex(code, r"^[0-9]{6}$")
        return code

    def verify(self, page, code):
        response = self.client.post(page, {"code": code})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("sms_set_password"))
        return response.url

    def save_password(self, page, password, *, client=None):
        return (client or self.client).post(page, {"password": password, "confirmation": password})

    def existing(self, **attrs):
        user = User.objects.create_user("client@example.com", "client@example.com", self.password, **attrs)
        profile = user.profile
        profile.phone = profile.verified_phone = self.phone
        profile.save()
        return user

    def test_registration_preserves_the_booking_and_login_handles_all_number_formats(self):
        station = Station.objects.create(name="Тестовая станция")
        booking = reverse("book_station", args=[station.pk])
        page = self.start("register", next_url=booking)
        self.assertFalse(User.objects.exists())
        screen = self.client.get(page)
        self.assertContains(screen, 'autocomplete="one-time-code"')
        self.assertNotContains(screen, self.phone)
        setup = self.verify(page, self.last_code())
        saved = self.save_password(setup, self.password)
        self.assertRedirects(saved, booking, fetch_redirect_response=False)
        user = User.objects.get()
        self.assertEqual(user.email, "")
        self.assertEqual(user.profile.phone, self.phone)
        self.assertEqual(user.profile.verified_phone, self.phone)
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        self.assertFalse(EmailOutbox.objects.exists())
        for form in (self.phone, self.formatted_phone, "9123456789", "79123456789"):
            with self.subTest(form=form):
                browser = Client()
                browser.post(reverse("login"), {"username": form, "password": self.password})
                self.assertEqual(int(browser.session[SESSION_KEY]), user.pk)

    def test_email_registration_still_uses_the_email_link(self):
        address = "123.client@example.com"
        response = self.client.post(reverse("register"), {"email": address})
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertEqual(EmailOutbox.objects.get(kind="password").user.email, address)
        self.send.assert_not_called()

    def test_existing_phone_registration_never_changes_its_password(self):
        user = self.existing()
        page = self.start("register")
        reply = self.client.post(page, {"code": self.last_code()})
        self.assertRedirects(reply, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(User.objects.count(), 1)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))

    def test_recovery_only_changes_password_after_code_and_valid_password(self):
        user = self.existing()
        page = self.start("password_reset_request")
        code = self.last_code()
        other_browser = Client()
        other_browser.post(page, {"code": code})
        self.save_password(reverse("sms_set_password"), self.new_password, client=other_browser)
        self.assertNotIn(SESSION_KEY, other_browser.session)
        self.assertNotIn(SESSION_KEY, self.client.session)
        setup = self.verify(page, code)
        self.save_password(setup, "1234")
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))
        self.save_password(setup, self.new_password)
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.new_password))
        self.assertFalse(user.check_password(self.password))
        self.client.post(page, {"code": code})
        self.save_password(setup, self.password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.new_password))

    def test_unverified_contact_does_not_allow_recovery_or_connect_existing_data(self):
        old = User.objects.create_user("client@example.com", password=self.password)
        old.profile.phone = self.phone
        old.profile.save()
        recovery = self.start("password_reset_request")
        screen = self.client.get(recovery)
        self.assertContains(screen, 'autocomplete="one-time-code"')
        self.send.assert_not_called()
        self.assertEqual(User.objects.count(), 1)
        # Start an independent registration after clearing the send cooldown.
        cache.clear()
        page = self.start("register")
        setup = self.verify(page, self.last_code())
        self.save_password(setup, self.new_password)
        created = User.objects.exclude(pk=old.pk).get()
        self.assertEqual(created.profile.verified_phone, self.phone)
        old.refresh_from_db()
        self.assertFalse(old.profile.verified_phone)
        self.assertTrue(old.check_password(self.password))

    def test_resend_is_limited_and_code_has_a_finite_attempt_budget(self):
        page = self.start("register")
        code = self.last_code()
        self.client.post(page, {"resend": "1"})
        self.assertEqual(self.send.call_count, 1)
        wrong = "999999" if code != "999999" else "000000"
        for _ in range(5):
            self.client.post(page, {"code": wrong})
        self.client.post(page, {"code": code})
        self.save_password(reverse("sms_set_password"), self.password)
        self.assertFalse(User.objects.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_code_expires_before_password_recovery(self):
        user = self.existing()
        page = self.start("password_reset_request")
        code = self.last_code()
        with patch("booking.sms_codes.time") as clock:
            clock.time.return_value = time.time() + CODE_TTL + 1
            self.client.post(page, {"code": code})
            self.save_password(reverse("sms_set_password"), self.new_password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_recovery_delivery_failure_has_same_public_reply_as_an_unknown_number(self):
        user = self.existing()
        self.send.side_effect = SmsDeliveryError("Provider unavailable")
        page = self.start("password_reset_request")
        failed = self.client.get(page)
        self.assertEqual(failed.status_code, 200)
        visible = BeautifulSoup(failed.content, "html.parser").get_text(" ", strip=True)
        self.assertIn("Введите код из СМС", visible)
        # Another number with the same visible suffix allows a direct text comparison.
        other_browser = Client()
        unknown_page = self.start("password_reset_request", number="+79990006789", client=other_browser)
        unknown = other_browser.get(unknown_page)
        self.assertEqual(unknown_page, page)
        self.assertEqual(unknown.status_code, failed.status_code)
        self.assertEqual(BeautifulSoup(unknown.content, "html.parser").get_text(" ", strip=True), visible)
        self.assertEqual(self.send.call_count, 1)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))

    def test_password_changed_in_cabinet_invalidates_pending_reset(self):
        user = self.existing()
        page = self.start("password_reset_request")
        setup = self.verify(page, self.last_code())
        signed_in = Client()
        signed_in.force_login(user)
        changed = "Cabinet-password-S81!"
        signed_in.post(reverse("change_password"), {
            "current_password": self.password, "new_password": changed, "confirm_password": changed,
        })
        self.save_password(setup, self.new_password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(changed))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_numeric_staff_login_and_identical_client_number_accept_their_own_passwords(self):
        customer = self.existing()
        operator = User.objects.create_user("89123456789", password="Existing-operator-L34!")
        station = Station.objects.create(name="Тестовая станция")
        StationStaff.objects.create(user=operator, station=station, role=StationStaff.ROLE_OPERATOR)
        self.client.post(reverse("login"), {"username": operator.username, "password": "Existing-operator-L34!"})
        self.assertEqual(int(self.client.session[SESSION_KEY]), operator.pk)
        other_browser = Client()
        other_browser.post(reverse("login"), {"username": operator.username, "password": self.password})
        self.assertEqual(int(other_browser.session[SESSION_KEY]), customer.pk)

    def test_email_customer_can_link_and_replace_a_login_phone_after_password_confirmation(self):
        user = self.existing()
        self.client.force_login(user)
        new_phone = "+79991112233"
        data = {"phone": "9991112233", "current_password": self.password}
        link = reverse("sms_link_phone")
        self.client.post(link, {**data, "current_password": "incorrect"})
        self.send.assert_not_called()
        response = self.client.post(link, data)
        self.assertEqual(urlsplit(response.url).path, reverse("sms_verify"))
        user.refresh_from_db()
        self.assertEqual(user.profile.verified_phone, self.phone)
        verified = self.client.post(response.url, {"code": self.last_code(new_phone)})
        self.assertRedirects(verified, reverse("cabinet"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertEqual(user.profile.verified_phone, new_phone)
        browser = Client()
        browser.post(reverse("login"), {"username": self.phone, "password": self.password})
        self.assertNotIn(SESSION_KEY, browser.session)
        browser.post(reverse("login"), {"username": new_phone, "password": self.password})
        self.assertEqual(int(browser.session[SESSION_KEY]), user.pk)
        email_browser = Client()
        email_browser.post(reverse("login"), {"username": user.email, "password": self.password})
        self.assertEqual(int(email_browser.session[SESSION_KEY]), user.pk)

    def test_station_or_admin_accounts_cannot_be_recovered_via_client_sms(self):
        user = self.existing(is_staff=True)
        self.start("password_reset_request")
        self.send.assert_not_called()
        cache.clear()
        user.is_staff = False
        user.save(update_fields=["is_staff"])
        station = Station.objects.create(name="Тестовая станция")
        StationStaff.objects.create(user=user, station=station, role=StationStaff.ROLE_OPERATOR, is_active=False)
        self.start("password_reset_request")
        self.send.assert_not_called()
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))

    def test_linking_cannot_move_another_accounts_verified_phone(self):
        owner = self.existing()
        applicant = User.objects.create_user("other@example.com", password=self.new_password)
        self.client.force_login(applicant)
        response = self.client.post(reverse("sms_link_phone"), {
            "phone": self.phone, "current_password": self.new_password,
        })
        self.assertEqual(urlsplit(response.url).path, reverse("sms_verify"))
        response = self.client.post(response.url, {"code": self.last_code()})
        self.assertRedirects(response, reverse("cabinet"), fetch_redirect_response=False)
        owner.refresh_from_db()
        applicant.refresh_from_db()
        self.assertEqual(owner.profile.verified_phone, self.phone)
        self.assertFalse(applicant.profile.verified_phone)
