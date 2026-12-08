import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.timezone import is_aware

from booking.forms import BookingCarForm, PhotosUploadForm
from booking.input_validation import safe_parse_date, safe_parse_datetime
from booking.models import Appointment, AppointmentPhoto, Brand, Car, CarModel, Station, UserProfile
from booking.notifications import create_station_staff_notifications, notify_client_booked, notify_station_staff_booked
from booking.timezones import station_localdate

logger = logging.getLogger(__name__)


def _render_booking_form(request, station):
    cars = Car.objects.filter(owner=request.user, is_active=True).select_related("model__brand")
    default_mode = "existing" if cars else "new"
    car_mode = request.POST.get("car_mode")
    today = station.local_date()
    booking_date = safe_parse_date(request.POST.get("booking_date")) or today
    inline_car = {
        field: request.POST.get(field, "")
        for field in ("brand", "model", "plate_number", "vehicle_type", "vin")
    }
    brands = Brand.objects.order_by("name")
    selected_models = CarModel.objects.none()
    if inline_car["brand"]:
        brand = next((item for item in brands if str(item.pk) == inline_car["brand"]), None)
        if brand:
            selected_models = brand.models.order_by("name")
    return render(request, "booking/book_station.html", {
        "station": station,
        "truck_minutes": station.visit_minutes("TRUCK"),
        "cars": cars,
        "brands": brands,
        "selected_models": selected_models,
        "inline_car": inline_car,
        "car_mode": car_mode if car_mode in {"new", "existing"} else default_mode,
        "selected_car_id": request.POST.get("car", ""),
        "booking_date": booking_date.isoformat(),
        "today": today,
        "other_stations": Station.objects.filter(is_active=True).exclude(pk=station.pk).order_by("name"),
    })


def _booking_error(request, station, *errors):
    for error in errors:
        messages.error(request, error)
    if "car_mode" not in request.POST:
        return redirect(request.path)
    if request.FILES.getlist("photos"):
        messages.info(request, "Перед повторной отправкой прикрепите фотографии ещё раз.")
    return _render_booking_form(request, station)


@login_required
def book_station(request, pk):
    station = get_object_or_404(Station, pk=pk, is_active=True)
    if request.method != "POST":
        return _render_booking_form(request, station)

    start = safe_parse_datetime(request.POST.get("start"))
    if not start:
        return _booking_error(request, station, "Некорректная дата или время")
    if not is_aware(start):
        start = station.make_local_datetime(start.date(), start.time())
    if start < timezone.now():
        return _booking_error(request, station, "Нельзя записаться в прошлое")

    car_mode = request.POST.get("car_mode", "existing")
    if car_mode == "new":
        form = BookingCarForm(request.POST)
        if not form.is_valid():
            errors = [
                f"{form[field].label}: {message}"
                for field, field_errors in form.errors.items()
                for message in field_errors
            ]
            return _booking_error(request, station, *errors)
        car = form.save(commit=False)
        car.owner = request.user
    elif car_mode == "existing":
        car_id = request.POST.get("car", "")
        if not car_id and "car_mode" in request.POST:
            return _booking_error(request, station, "Выберите автомобиль из гаража")
        if not car_id.isdecimal() or len(car_id) > 19:
            raise Http404
        car = get_object_or_404(Car, pk=car_id, owner=request.user, is_active=True)
    else:
        return _booking_error(request, station, "Выберите автомобиль из гаража или добавьте новый")

    files = request.FILES.getlist("photos")
    photo_errors = PhotosUploadForm.validate_photos(files)
    if photo_errors:
        return _booking_error(request, station, *photo_errors)

    try:
        with transaction.atomic():
            station = Station.objects.select_for_update().get(pk=station.pk)
            booking_date = request.POST.get("booking_date")
            if booking_date is not None and booking_date != station_localdate(station, start).isoformat():
                raise ValidationError("Время записи не соответствует выбранной дате. Выберите время ещё раз.")
            if car_mode == "new":
                car.save()
            profile, _ = UserProfile.objects.get_or_create(user=request.user)
            appointment = Appointment.objects.create(
                station=station,
                user=request.user,
                car=car,
                start=start,
                end=start,
                name=f"{request.user.last_name or ''} {request.user.first_name or ''}".strip() or request.user.username,
                phone=profile.phone,
                vin=car.vin,
            )
            for f in files:
                AppointmentPhoto.objects.create(appointment=appointment, image=f)

            notify_station_staff_booked(appointment)
            notify_client_booked(appointment)
            transaction.on_commit(lambda: create_station_staff_notifications(appointment), robust=True)

    except ValidationError as exc:
        return _booking_error(request, station, "; ".join(exc.messages))
    except Exception:
        logger.exception("Failed client booking for station %s", station.pk)
        return _booking_error(request, station, "Не удалось создать запись. Проверьте данные и выбранное время.")

    messages.success(request, "Вы успешно записались на ТО")
    return redirect("cabinet_appointments")
