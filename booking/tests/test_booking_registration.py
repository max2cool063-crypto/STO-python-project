from datetime import date, time
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from booking.models import Appointment, Brand, Car, CarModel, EmailOutbox, Station, StationSchedule


class BookingRegistrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_new_client_can_book_the_selected_station_after_opening_email_in_another_browser(self):
        station = Station.objects.create(name="Техосмотр на Олимпийской")
        booking_url = reverse("book_station", args=[station.pk])
        login = self.client.get(booking_url, follow=True)
        page = BeautifulSoup(login.content, "html.parser")
        registration_links = [
            link["href"] for link in page.select("a[href]")
            if urlsplit(link["href"]).path == reverse("register")
        ]
        self.assertTrue(registration_links)
        self.assertEqual(len(set(registration_links)), 1)

        email = "new-client@example.com"
        registration_url = registration_links[0]
        self.assertEqual(self.client.get(registration_url).status_code, 200)
        self.client.post(registration_url, {"email": email})
        message = EmailOutbox.objects.get(kind=EmailOutbox.Kind.PASSWORD)
        setup_url = next(word for word in message.body.split() if word.startswith("http"))

        other_browser = Client()
        self.assertEqual(other_browser.get(setup_url).status_code, 200)
        password = "Vehicle-service-42!"
        password_saved = other_browser.post(setup_url, {"password": password, "confirmation": password})
        self.assertEqual(password_saved.status_code, 302)
        self.assertEqual(urlsplit(password_saved.url).path, reverse("login"))
        model = CarModel.objects.create(brand=Brand.objects.create(name="Lada"), name="Vesta")
        booking = other_browser.post(password_saved.url, {"username": email, "password": password}, follow=True)
        self.assertEqual(booking.request["PATH_INFO"], booking_url)
        self.assertContains(booking, station.name)

        self.assertEqual(booking.context["car_mode"], "new")
        page = BeautifulSoup(booking.content, "html.parser")
        self.assertIsNotNone(page.select_one('form [name="plate_number"]'))
        self.assertFalse(Car.objects.exists())

        day = date(2099, 2, 3)
        StationSchedule.objects.create(station=station, date=day, work_start=time(9), work_end=time(12))
        slots = other_browser.get(reverse("station_slots_api", args=[station.pk]), {
            "date": day.isoformat(), "car_mode": "new", "vehicle_type": "CAR",
        }).json()["slots"]
        confirmed = other_browser.post(booking_url, {
            "car_mode": "new", "brand": model.brand_id, "model": model.pk, "plate_number": "А123ВС77",
            "vehicle_type": "CAR", "booking_date": day.isoformat(), "start": slots[0]["start"],
        })
        self.assertRedirects(confirmed, reverse("cabinet_appointments"))
        appointment = Appointment.objects.get()
        self.assertEqual(appointment.station_id, station.pk)
        self.assertEqual(appointment.user.email, email)
        self.assertEqual(appointment.car, Car.objects.get(owner=appointment.user))
        self.assertEqual(appointment.car.model, model)
        self.assertFalse(appointment.car.vin)

    def test_an_unrelated_destination_is_not_added_to_the_setup_email(self):
        registration_url = reverse("register", query={"next": reverse("cabinet_cars")})
        response = self.client.post(registration_url, {"email": "another-client@example.com"})
        self.assertRedirects(response, reverse("login"))
        message = EmailOutbox.objects.get(kind=EmailOutbox.Kind.PASSWORD)
        setup_url = next(word for word in message.body.split() if word.startswith("http"))
        self.assertFalse(urlsplit(setup_url).query)
