from datetime import date, datetime, time, timedelta

from bs4 import BeautifulSoup
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from booking.models import Appointment, Brand, Car, CarModel, Station, StationSchedule


class InlineCarBookingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="inline-client")
        self.other = User.objects.create_user(username="other-client")
        self.model = CarModel.objects.create(brand=Brand.objects.create(name="ГАЗ"), name="Соболь")
        self.station = Station.objects.create(name="На Заводской", slot_duration=45)
        self.day = date(2099, 2, 3)
        StationSchedule.objects.create(station=self.station, date=self.day, work_start=time(9), work_end=time(12))
        self.booking_url = reverse("book_station", args=[self.station.pk])
        self.start = self.station.make_local_datetime(self.day, time(9))
        self.data = {
            "car_mode": "new",
            "brand": str(self.model.brand_id),
            "model": str(self.model.pk),
            "plate_number": "А123ВС77",
            "vin": "XTA210990Y1234567",
            "vehicle_type": "TRUCK",
            "booking_date": self.day.isoformat(),
            "start": self.start.isoformat(),
        }
        self.client.force_login(self.user)

    def test_truck_availability_without_a_car_id_matches_duration_saved(self):
        slots_url = reverse("station_slots_api", args=[self.station.pk])
        slots = self.client.get(slots_url, {
            "date": self.day.isoformat(), "car_mode": "new", "vehicle_type": "TRUCK",
        }).json()["slots"]
        self.assertEqual(len(slots), 3)
        for slot in slots:
            self.assertEqual(datetime.fromisoformat(slot["end"]) - datetime.fromisoformat(slot["start"]),
                             timedelta(minutes=90))
        self.assertFalse(Car.objects.exists())

        response = self.client.post(self.booking_url, {**self.data, "start": slots[-1]["start"]})
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        visit = Appointment.objects.get()
        car = Car.objects.get(owner=self.user)
        self.assertEqual(visit.user, self.user)
        self.assertEqual(visit.car, car)
        self.assertEqual(visit.start, datetime.fromisoformat(slots[-1]["start"]))
        self.assertEqual(visit.end, datetime.fromisoformat(slots[-1]["end"]))
        self.assertEqual(car.vehicle_type, "TRUCK")
        self.assertEqual(car.model, self.model)
        self.assertEqual(car.plate_number, self.data["plate_number"])
        self.assertEqual(car.vin, self.data["vin"])
        self.assertEqual(visit.vin, self.data["vin"])

    def test_booking_saves_all_three_region_digits_in_the_garage(self):
        response = self.client.post(self.booking_url, {**self.data, "plate_number": "С845ТУ136"})
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        car = Car.objects.get(owner=self.user)
        self.assertEqual(car.plate_number, "С845ТУ136")
        self.assertEqual(Appointment.objects.get().car, car)

    def test_explicit_new_car_keeps_separate_records_even_if_all_details_match(self):
        car_fields = {
            "model": self.model, "vehicle_type": "TRUCK", "plate_number": self.data["plate_number"],
            "vin": self.data["vin"],
        }
        own = Car.objects.create(owner=self.user, **car_fields)
        foreign = Car.objects.create(owner=self.other, **car_fields)
        response = self.client.post(self.booking_url, self.data)
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        new_car = Appointment.objects.get().car
        self.assertEqual(new_car.owner, self.user)
        self.assertNotIn(new_car.pk, (own.pk, foreign.pk))
        self.assertEqual(Car.objects.filter(owner=self.user, plate_number=own.plate_number).count(), 2)
        self.assertEqual(Car.objects.get(owner=self.other), foreign)

    def test_existing_mode_uses_only_the_selected_car_and_its_vehicle_type(self):
        own = Car.objects.create(owner=self.user, model=self.model, plate_number="Т234ОР63", vehicle_type="CAR")
        response = self.client.post(self.booking_url, {**self.data, "car_mode": "existing", "car": own.pk})
        self.assertRedirects(response, reverse("cabinet_appointments"), fetch_redirect_response=False)
        visit = Appointment.objects.get()
        self.assertEqual(visit.car, own)
        self.assertEqual(visit.duration_minutes, 45)
        self.assertEqual(Car.objects.count(), 1)

    def test_booking_page_offers_only_the_clients_active_cars(self):
        own = Car.objects.create(owner=self.user, model=self.model, plate_number="А123ВС77")
        Car.objects.create(owner=self.user, model=self.model, plate_number="В234СН63", is_active=False)
        Car.objects.create(owner=self.other, model=self.model, plate_number="М345КВ77")
        response = self.client.get(self.booking_url)
        page = BeautifulSoup(response.content, "html.parser")
        options = page.select('#car-select option[value]:not([value=""])')
        self.assertEqual([(option["value"], option["data-plate"]) for option in options],
                         [(str(own.pk), own.plate_number)])
        self.assertNotContains(response, "В234СН63")
        self.assertNotContains(response, "М345КВ77")

    def test_occupied_slot_preserves_draft_without_adding_a_car_and_allows_retry(self):
        other_car = Car.objects.create(owner=self.other, model=self.model, plate_number="Т234ОР63")
        Appointment.objects.create(user=self.other, car=other_car, station=self.station, name="Клиент",
                                   start=self.start, end=self.start)
        response = self.client.post(self.booking_url, self.data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["car_mode"], "new")
        self.assertEqual(response.context["booking_date"], self.data["booking_date"])
        for key in ("brand", "model", "plate_number", "vin", "vehicle_type"):
            self.assertEqual(response.context["inline_car"][key], self.data[key])
        self.assertFalse(Car.objects.filter(owner=self.user).exists())
        self.assertFalse(Appointment.objects.filter(user=self.user).exists())

        retry_data = {**self.data, "start": (self.start + timedelta(minutes=45)).isoformat()}
        retry = self.client.post(self.booking_url, retry_data)
        self.assertRedirects(retry, reverse("cabinet_appointments"), fetch_redirect_response=False)
        self.client.post(self.booking_url, retry_data)
        self.assertEqual(Appointment.objects.get(user=self.user).car, Car.objects.get(owner=self.user))

    def test_invalid_identifiers_and_mismatched_brand_do_not_save_anything(self):
        other_brand = Brand.objects.create(name="УАЗ")
        for field, invalid in (("brand", str(other_brand.pk)), ("model", ""), ("plate_number", "123"),
                               ("vin", "BAD-VIN"), ("vehicle_type", "BUS")):
            with self.subTest(field=field):
                response = self.client.post(self.booking_url, {**self.data, field: invalid})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["car_mode"], "new")
                self.assertFalse(Car.objects.exists())
                self.assertFalse(Appointment.objects.exists())
