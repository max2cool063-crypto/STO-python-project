from datetime import date, datetime, time, timedelta, timezone

from django.contrib.auth.models import User
from django.test import TestCase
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
