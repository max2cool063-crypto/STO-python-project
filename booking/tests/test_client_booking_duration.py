from datetime import date, datetime, time, timedelta, timezone

from django.contrib import admin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase
from django.urls import reverse

from booking.models import Appointment, Brand, Car, CarModel, Station, StationSchedule, StationWeeklySchedule


class ClientBookingDurationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="truck-client@example.com",
            email="truck-client@example.com",
            password="test-password",
        )
        brand = Brand.objects.create(name="GAZ")
        truck_model = CarModel.objects.create(
            brand=brand,
            name="GAZelle Next",
        )
        self.truck = Car.objects.create(
            vehicle_type="TRUCK",
            owner=self.user,
            model=truck_model,
            plate_number="A822KE763",
        )
        self.station = Station.objects.create(name="Truck Duration Station")
        self.target = date(2099, 2, 3)
        StationWeeklySchedule.objects.create(
            station=self.station,
            weekday=self.target.weekday(),
            work_start=time(9, 0),
            work_end=time(13, 0),
        )
        self.client.login(
            username="truck-client@example.com",
            password="test-password",
        )

    def test_client_truck_slots_are_sixty_minutes(self):
        response = self.client.get(
            reverse("station_slots_api", kwargs={"station_id": self.station.id}),
            {"date": self.target.isoformat(), "car": self.truck.id},
        )

        self.assertEqual(response.status_code, 200)
        slots = response.json()["slots"]
        self.assertTrue(slots)

        first = slots[0]
        start = datetime.fromisoformat(first["start"])
        end = datetime.fromisoformat(first["end"])
        self.assertEqual((end - start).total_seconds(), 60 * 60)

    def test_configured_slot_minutes_match_customer_page_api_and_saved_visit(self):
        self.station.slot_duration = 45
        self.station.save(update_fields=["slot_duration"])
        url = reverse("book_station", args=[self.station.pk])
        booking = self.client.get(url)
        self.assertContains(booking, "<span>45 мин</span>", html=True)
        self.assertContains(booking, "<span>90 мин</span>", html=True)
        self.assertContains(booking, "Продолжительность записи — 90 мин.")

        slots = self.client.get(reverse("station_slots_api", args=[self.station.pk]), {
            "date": self.target.isoformat(), "car": self.truck.pk,
        }).json()["slots"]
        first = slots[0]
        duration = datetime.fromisoformat(first["end"]) - datetime.fromisoformat(first["start"])
        self.assertEqual(duration, timedelta(minutes=90))
        response = self.client.post(url, {
            "car": self.truck.pk, "booking_date": self.target.isoformat(), "start": first["start"],
        })
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        self.assertEqual(Appointment.objects.get().duration_minutes, 90)

    def test_zero_minutes_is_rejected_by_admin_model_and_database(self):
        field = admin.site.get_model_admin(Station).formfield_for_dbfield(
            Station._meta.get_field("slot_duration"), RequestFactory().get("/")
        )
        self.assertEqual(field.widget.attrs["min"], 1)
        with self.assertRaises(ValidationError):
            field.clean(0)
        self.station.slot_duration = 0
        with self.assertRaises(ValidationError) as error:
            self.station.full_clean()
        self.assertIn("slot_duration", error.exception.message_dict)
        self.assertEqual(self.station.get_available_slots(self.target), [])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Station.objects.filter(pk=self.station.pk).update(slot_duration=0)

    def test_mismatched_or_empty_calendar_date_does_not_book_an_available_slot(self):
        url = reverse("book_station", args=[self.station.pk])
        start = self.station.make_local_datetime(self.target, time(9))
        for booking_date in ((self.target + timedelta(days=1)).isoformat(), ""):
            with self.subTest(booking_date=booking_date):
                response = self.client.post(url, {
                    "car": self.truck.pk,
                    "start": start.isoformat(),
                    "booking_date": booking_date,
                })
                self.assertRedirects(response, url, fetch_redirect_response=False)
                self.assertFalse(Appointment.objects.exists())

    def test_calendar_date_is_checked_and_saved_in_the_stations_timezone(self):
        self.station.timezone = "Europe/Samara"
        self.station.save(update_fields=["timezone"])
        StationSchedule.objects.create(
            station=self.station, date=self.target, work_start=time(0), work_end=time(2)
        )
        local_start = self.station.make_local_datetime(self.target, time(0, 30))
        response = self.client.post(reverse("book_station", args=[self.station.pk]), {
            "car": self.truck.pk,
            "start": local_start.astimezone(timezone.utc).isoformat(),
            "booking_date": self.target.isoformat(),
        })
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        self.assertEqual(Appointment.objects.get().local_start.isoformat(), local_start.isoformat())
