import time
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from booking.models import EmailOutbox, Station, StationStaff
from booking.callcheck import CallCheckError


@override_settings(CALLCHECK_ENABLED=True, SMS_RU_API_ID="mock-key",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CallAccountTests(TestCase):
    phone = "+79123456789"
    formatted_phone = "8 (912) 345-67-89"
    password = "Service-booking-P49!"
    new_password = "Other-service-C77!"

    check_id = "test-check-001"
    destination = "+74950000001"
    backup = "+78000000002"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.begin = self.enterContext(patch("booking.views.call_auth.start_call", return_value={
            "check_id": self.check_id, "call_phone": self.destination, "call_phone2": self.backup,
        }))
        self.status = self.enterContext(patch("booking.views.call_auth.get_call_status", return_value=401))

    def start(self, route, *, number=None, client=None, next_url=None):
        url = reverse(route, query={"next": next_url} if next_url else None)
        response = (client or self.client).post(url, {"email": number or self.formatted_phone})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("call_verify"))
        return response.url

    def check(self, page, *, browser=None, json=False, **extra):
        headers = {"accept": "application/json"} if json else {}
        screen = self.client.get(page)
        flow_id = screen.context["flow_id"] if screen.status_code == 200 else ""
        return (browser or self.client).post(page, {"action": "check", "flow_id": flow_id, **extra},
                                             headers=headers)

    def verify(self, page):
        response = self.check(page)
        self.assertRedirects(response, reverse("call_set_password"), fetch_redirect_response=False)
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
        self.begin.assert_called_once_with(self.phone, client_ip="127.0.0.1")
        self.assertFalse(User.objects.exists())
        screen = self.client.get(page)
        self.assertContains(screen, f'href="tel:{self.destination}"')
        self.assertContains(screen, f'href="tel:{self.backup}"')
        self.assertNotContains(screen, self.check_id)
        self.assertNotContains(screen, self.phone)
        self.status.assert_not_called()
        setup = self.verify(page)
        self.status.assert_called_once_with(self.check_id)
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
        self.begin.assert_not_called()

    def test_existing_phone_registration_never_changes_its_password(self):
        user = self.existing()
        page = self.start("register")
        reply = self.check(page)
        self.assertRedirects(reply, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(User.objects.count(), 1)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))

    def test_recovery_requires_the_requesting_browser_a_confirmed_call_and_a_valid_password(self):
        user = self.existing()
        page = self.start("password_reset_request")
        other_browser = Client()
        self.check(page, browser=other_browser, check_id=self.check_id, check_status="401")
        self.status.assert_not_called()
        self.save_password(reverse("call_set_password"), self.new_password, client=other_browser)
        self.assertNotIn(SESSION_KEY, other_browser.session)
        self.assertNotIn(SESSION_KEY, self.client.session)
        setup = self.verify(page)
        self.save_password(setup, "1234")
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))
        self.save_password(setup, self.new_password)
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.new_password))
        self.assertFalse(user.check_password(self.password))
        self.check(page)
        self.save_password(setup, self.password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.new_password))

    def test_unverified_contact_does_not_allow_recovery_or_connect_existing_data(self):
        old = User.objects.create_user("client@example.com", password=self.password)
        old.profile.phone = self.phone
        old.profile.save()
        recovery = self.start("password_reset_request")
        self.assertContains(self.client.get(recovery), f'href="tel:{self.destination}"')
        self.begin.assert_called_once_with(self.phone, client_ip="127.0.0.1")
        self.check(recovery)
        self.save_password(reverse("call_set_password"), self.new_password)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(User.objects.count(), 1)
        # Start an independent registration after clearing the send cooldown.
        cache.clear()
        page = self.start("register")
        setup = self.verify(page)
        self.save_password(setup, self.new_password)
        created = User.objects.exclude(pk=old.pk).get()
        self.assertEqual(created.profile.verified_phone, self.phone)
        old.refresh_from_db()
        self.assertFalse(old.profile.verified_phone)
        self.assertTrue(old.check_password(self.password))

    def test_only_one_request_is_started_and_polling_is_throttled(self):
        page = self.start("register")
        self.check(page, action="restart")
        self.assertEqual(self.begin.call_count, 1)
        self.status.return_value = 400
        for _ in range(2):
            result = self.check(page, json=True, check_status="401", check_id="untrusted-id")
            self.assertEqual(result.json()["status"], "pending")
        self.status.assert_called_once_with(self.check_id)
        self.save_password(reverse("call_set_password"), self.password)
        self.assertFalse(User.objects.exists())

    def test_another_browser_cannot_replace_a_pending_check_for_the_same_phone(self):
        page = self.start("register")
        other = Client()
        denied = other.post(reverse("password_reset_request"), {"email": self.phone})
        self.assertEqual(denied.status_code, 429)
        self.assertEqual(self.begin.call_count, 1)
        self.assertNotContains(denied, self.destination, status_code=429)
        self.verify(page)

    def test_repeated_provider_id_cannot_confirm_a_different_number(self):
        page = self.start("register")
        self.verify(page)
        other = Client()
        other.post(reverse("register"), {"email": "+79990001234"})
        self.assertRedirects(other.get(reverse("call_verify")), reverse("login"),
                             fetch_redirect_response=False)
        self.assertEqual(self.status.call_count, 1)
        self.assertFalse(User.objects.exists())

    def test_status_checks_from_an_old_tab_cannot_confirm_a_new_request(self):
        page = self.start("register")
        first_flow = self.client.get(page).context["flow_id"]
        self.begin.return_value = {"check_id": "replacement-id", "call_phone": self.backup}
        newer = self.start("register", number="+79990001234")
        new_flow = self.client.get(newer).context["flow_id"]
        self.assertNotEqual(first_flow, new_flow)
        self.client.post(page, {"action": "check", "flow_id": first_flow})
        self.status.assert_not_called()
        self.verify(newer)
        self.status.assert_called_once_with("replacement-id")

    def test_automatic_check_and_manual_check_reach_same_setup(self):
        page = self.start("register")
        response = self.check(page, json=True)
        self.assertEqual(response.json()["status"], "confirmed")
        self.assertEqual(response.json()["redirect_url"], reverse("call_set_password"))
        self.assertFalse(User.objects.exists())

    def test_provider_expiry_prevents_setup(self):
        page = self.start("register")
        self.status.return_value = 402
        self.assertEqual(self.check(page, json=True).json()["status"], "expired")
        self.save_password(reverse("call_set_password"), self.password)
        self.assertFalse(User.objects.exists())

    def test_local_expiry_prevents_provider_check(self):
        user = self.existing()
        page = self.start("password_reset_request")
        with patch("booking.call_challenges.time") as clock:
            clock.time.return_value = time.time() + 301
            self.check(page)
            self.save_password(reverse("call_set_password"), self.new_password)
        self.status.assert_not_called()
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_failed_status_check_keeps_existing_password(self):
        user = self.existing()
        page = self.start("password_reset_request")
        self.status.side_effect = CallCheckError("Provider unavailable")
        self.assertEqual(self.check(page, json=True).json()["status"], "unavailable")
        self.save_password(reverse("call_set_password"), self.new_password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_provider_start_failure_does_not_disclose_registered_numbers(self):
        user = self.existing()
        self.begin.side_effect = CallCheckError("Provider unavailable")
        url = reverse("password_reset_request")
        first = self.client.post(url, {"email": self.phone})
        other = Client().post(url, {"email": "+79990006789"})
        self.assertEqual(first.status_code, other.status_code)
        self.assertEqual(first.get("Location"), other.get("Location"))
        self.assertEqual(self.begin.call_count, 2)
        self.save_password(reverse("call_set_password"), self.new_password)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.password))

    def test_optional_backup_number_can_be_absent(self):
        self.begin.return_value = {"check_id": self.check_id, "call_phone": self.destination}
        page = self.start("register")
        screen = self.client.get(page)
        self.assertContains(screen, f'href="tel:{self.destination}"')
        self.assertNotContains(screen, self.backup)
        self.assertNotContains(screen, 'href="tel:"')

    def test_password_changed_in_cabinet_invalidates_pending_reset(self):
        user = self.existing()
        page = self.start("password_reset_request")
        setup = self.verify(page)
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
        link = reverse("call_link_phone")
        self.client.post(link, {**data, "current_password": "incorrect"})
        self.begin.assert_not_called()
        response = self.client.post(link, data)
        self.assertEqual(urlsplit(response.url).path, reverse("call_verify"))
        user.refresh_from_db()
        self.assertEqual(user.profile.verified_phone, self.phone)
        self.begin.assert_called_once_with(new_phone, client_ip="127.0.0.1")
        verified = self.check(response.url)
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

    def test_station_or_admin_accounts_cannot_be_recovered_via_client_calls(self):
        user = self.existing(is_staff=True)
        for privileged in ("admin", "station"):
            with self.subTest(privileged=privileged):
                if privileged == "station":
                    user.is_staff = False
                    user.save(update_fields=["is_staff"])
                    station = Station.objects.create(name="Тестовая станция")
                    StationStaff.objects.create(user=user, station=station,
                                                role=StationStaff.ROLE_OPERATOR, is_active=False)
                cache.clear()
                page = self.start("password_reset_request")
                self.check(page)
                self.save_password(reverse("call_set_password"), self.new_password)
                user.refresh_from_db()
                self.assertTrue(user.check_password(self.password))
                self.assertNotIn(SESSION_KEY, self.client.session)

    def test_linking_cannot_move_another_accounts_verified_phone(self):
        owner = self.existing()
        applicant = User.objects.create_user("other@example.com", password=self.new_password)
        self.client.force_login(applicant)
        response = self.client.post(reverse("call_link_phone"), {
            "phone": self.phone, "current_password": self.new_password,
        })
        self.assertEqual(urlsplit(response.url).path, reverse("call_verify"))
        response = self.check(response.url)
        self.assertRedirects(response, reverse("cabinet"), fetch_redirect_response=False)
        owner.refresh_from_db()
        applicant.refresh_from_db()
        self.assertEqual(owner.profile.verified_phone, self.phone)
        self.assertFalse(applicant.profile.verified_phone)
