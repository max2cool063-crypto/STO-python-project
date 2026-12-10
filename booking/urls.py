from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from booking.views.api import (
    brands_api,
    models_api,
    station_slots_api,
    car_api,
    car_by_plate_api,
    brands_with_models_api,
)
from booking.views.auth import RateLimitedLoginView
from booking.views.call_auth import link_phone, set_call_password, verify_call
from booking.views.station_account import station_change_password
from booking.views.station_appointment_create import station_appointment_create
from booking.views.station_appointment_detail import station_appointment_detail
from booking.views.station_appointment_edit import station_appointment_edit
from booking.views.station_calendar import station_day_calendar
from booking.views.station_clients import station_clients, station_car_edit
from booking.views.station_staff_manage import station_staff, station_staff_create_operator, station_staff_edit_profile
from booking.views.notifications import station_notifications, station_notifications_history, station_notification_read, station_notifications_read_all

urlpatterns = [
    path("", views.station_list, name="home"),
    path("api/stations/", views.stations_json, name="stations_json"),
    path("api/station/<int:station_id>/slots/", station_slots_api, name="station_slots_api"),
    path("api/brands/", brands_api, name="brands_api"),
    path("api/models/<int:brand_id>/", models_api, name="models_api"),
    path("api/cars/<int:car_id>/", car_api, name="car_api"),
    path("api/car-by-plate/", car_by_plate_api, name="car_by_plate_api"),
    path("api/brands-with-models/", brands_with_models_api, name="brands_with_models_api"),
    path("station/<int:pk>/book/", views.book_station, name="book_station"),
    path("cabinet/", views.cabinet_dashboard, name="cabinet"),
    path("cabinet/cars/", views.cabinet_cars, name="cabinet_cars"),
    path("cabinet/cars/<int:pk>/edit/", views.cabinet_car_edit, name="cabinet_car_edit"),
    path("cabinet/cars/<int:pk>/delete/", views.cabinet_car_delete, name="cabinet_car_delete"),
    path("cabinet/appointments/", views.cabinet_appointments, name="cabinet_appointments"),
    path("cabinet/appointments/<int:pk>/cancel/", views.cabinet_cancel_appointment, name="cabinet_cancel_appointment"),
    path("cabinet/appointments/<int:pk>/photos.zip/", views.appointment_photos_zip, name="appointment_photos_zip"),
    path("media/appointments/<path:path>", views.protected_media, name="protected_media"),
    path("accounts/register/", views.register, name="register"),
    path("accounts/call/verify/", verify_call, name="call_verify"),
    path("accounts/call/password/", set_call_password, name="call_set_password"),
    path("cabinet/phone/verify/", link_phone, name="call_link_phone"),
    path("accounts/password-reset/", views.register, {"recovery": True}, name="password_reset_request"),
    path("accounts/post-login/", views.post_login_redirect, name="post_login_redirect"),
    path("accounts/set-password/<uidb64>/<token>/", views.set_password, name="set_password"),
    path("cabinet/password/", views.change_password, name="change_password"),
    path("accounts/login/", RateLimitedLoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("station/", views.station_select, name="station_select"),
    path("station/password/", station_change_password, name="station_change_password"),
    path("station/<int:station_id>/", views.station_dashboard, name="station_dashboard"),
    path("station/<int:station_id>/calendar/", station_day_calendar, name="station_day_calendar"),
    path("station/<int:station_id>/appointments/", views.station_appointments, name="station_appointments"),
    path("station/<int:station_id>/appointments/create/", station_appointment_create, name="station_appointment_create"),
    path("station/<int:station_id>/appointments/<int:pk>/status/", views.station_appointment_status, name="station_appointment_status"),
    path("station/<int:station_id>/appointments/<int:pk>/edit/", station_appointment_edit, name="station_appointment_edit"),
    path("station/<int:station_id>/appointments/<int:pk>/", station_appointment_detail, name="station_appointment_detail"),
    path("station/<int:station_id>/appointments/csv/", views.station_appointments_csv, name="station_appointments_csv"),
    path("station/<int:station_id>/schedule/", views.station_schedule, name="station_schedule"),
    path("station/<int:station_id>/slot-blocks/", views.station_slot_blocks, name="station_slot_blocks"),
    path("station/<int:station_id>/clients/", station_clients, name="station_clients"),
    path("station/<int:station_id>/cars/<int:pk>/edit/", station_car_edit, name="station_car_edit"),
    path("station/<int:station_id>/staff/", station_staff, name="station_staff"),
    path("station/<int:station_id>/staff/create-operator/", station_staff_create_operator, name="station_staff_create_operator"),
    path("station/<int:station_id>/staff/<int:member_id>/edit/", station_staff_edit_profile, name="station_staff_edit_profile"),
    path("station/notifications/", station_notifications, name="station_notifications"),
    path("station/notifications/all/", station_notifications_history, name="station_notifications_history"),
    path("station/notifications/<int:pk>/read/", station_notification_read, name="station_notification_read"),
    path("station/notifications/read-all/", station_notifications_read_all, name="station_notifications_read_all"),
]
