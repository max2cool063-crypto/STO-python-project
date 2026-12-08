from django.contrib import admin
from django.conf import settings
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.models import User
from django import forms
from django.utils.safestring import mark_safe
from django.utils.html import format_html
from django.shortcuts import redirect, render
from django.contrib import messages
from django.urls import path
from django.http import StreamingHttpResponse
from datetime import time, date as date_type
import json
import time as time_mod
from .models import (
    Brand, CarModel, Car,
    Station, StationWeeklySchedule, StationSchedule,
    Appointment, AppointmentPhoto,
    StationStaff, UserProfile,
)
from .forms import CarForm, WeeklyScheduleInlineForm, ScheduleInlineForm
from .rsa_registry import REGISTRY_URL, rsa_registry_session

admin.site.site_header = "СТО — Панель управления"
admin.site.site_title = "СТО"
admin.site.index_title = "Управление системой"


class StationWeeklyScheduleInline(admin.TabularInline):
    model = StationWeeklySchedule
    form = WeeklyScheduleInlineForm
    extra = 1
    min_num = 1
    verbose_name = "день"
    verbose_name_plural = "График работы по дням недели"


class StationScheduleInline(admin.TabularInline):
    model = StationSchedule
    form = ScheduleInlineForm
    extra = 0
    verbose_name = "исключение"
    verbose_name_plural = "Исключения на конкретные даты"


class AppointmentPhotoInline(admin.TabularInline):
    model = AppointmentPhoto
    extra = 0
    readonly_fields = ["image_preview"]

    def image_preview(self, obj):
        if obj.image:
            return mark_safe(
                f'<img src="{obj.image.url}" height="80" style="border-radius:8px" />'
            )
        return "—"
    image_preview.short_description = "Фото"


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = ("rsa_id", "name", "address", "phone", "is_active", "fill_holidays_button")
    list_editable = ("is_active",)
    search_fields = ("rsa_id", "name", "address")
    list_filter = ("is_active",)

    fieldsets = (
        ("Основная информация", {"fields": ("name", "rsa_id", "address", "phone", "email", "is_active")}),
        ("Координаты и карта", {"fields": ("latitude", "longitude", "map_preview")}),
        ("Настройки записи", {"fields": ("slot_duration",)}),
        ("Праздники", {"fields": ("fill_holidays_link",)}),
    )
    readonly_fields = ("map_preview", "fill_holidays_link")
    inlines = (StationWeeklyScheduleInline, StationScheduleInline)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "slot_duration":
            kwargs["min_value"] = 1
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path('<int:pk>/fill-holidays/', self.admin_site.admin_view(self.fill_holidays_view), name='station_fill_holidays'),
            path('import-rsa/', self.admin_site.admin_view(self.import_rsa_view), name='station_import_rsa'),
            path('import-rsa-stream/', self.admin_site.admin_view(self.import_rsa_stream), name='station_import_rsa_stream'),
        ]
        return custom + urls

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['import_rsa_url'] = '/admin/booking/station/import-rsa/'
        return super().changelist_view(request, extra_context=extra_context)

    def import_rsa_view(self, request):
        return render(request, "admin/import_rsa.html", {"query": ""})

    def import_rsa_stream(self, request):
        from bs4 import BeautifulSoup
        import requests as req

        address = request.GET.get("address", "").strip()
        max_pages = min(int(request.GET.get("pages", 3)), 128)

        HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

        def import_pages(session):
            created = updated = errors = 0
            stop_reason = ""

            for page in range(1, max_pages + 1):
                yield f"data: {json.dumps({'type': 'progress', 'page': page, 'total_pages': max_pages})}\n\n"

                try:
                    r = session.get(
                        f"{REGISTRY_URL}/search/pto/{page}",
                        params={"otoId": "", "shortName": "", "address": address, "areasOfAccreditation": ""},
                        headers=HEADERS, timeout=(5, 10)
                    )
                    r.raise_for_status()
                    soup = BeautifulSoup(r.text, "html.parser")
                    rows = soup.select("tr.table_row")

                    if not rows:
                        yield f"data: {json.dumps({'type': 'log', 'message': f'📄 Страница {page}: записей нет, остановка'})}\n\n"
                        break

                    yield f"data: {json.dumps({'type': 'log', 'message': f'📄 Страница {page}: найдено {len(rows)} строк'})}\n\n"

                    for i, row in enumerate(rows, 1):
                        status_div = row.select_one(".status")
                        if status_div and "ok" not in status_div.get("class", []):
                            yield f"data: {json.dumps({'type': 'log', 'message': f'  Строка {i}: пропущена (статус не OK)'})}\n\n"
                            continue

                        tds = row.select("td")
                        if len(tds) < 2:
                            yield f"data: {json.dumps({'type': 'log', 'message': f'  Строка {i}: пропущена (нет второй колонки)'})}\n\n"
                            continue

                        rid = tds[1].text.strip()
                        if not rid:
                            yield f"data: {json.dumps({'type': 'log', 'message': f'  Строка {i}: пропущена (пустой номер ОТО)'})}\n\n"
                            continue

                        yield f"data: {json.dumps({'type': 'log', 'message': f'  🔍 Обработка № ОТО {rid}...'})}\n\n"

                        try:
                            request_id = row.get("data-request-id")
                            if not request_id:
                                yield f"data: {json.dumps({'type': 'log', 'message': f'  ⚠️ № {rid}: нет data-request-id'})}\n\n"
                                errors += 1
                                continue

                            dr = session.get(f"{REGISTRY_URL}/modals/pto/{request_id}", headers=HEADERS, timeout=(5, 8))
                            dr.raise_for_status()
                            ds = BeautifulSoup(dr.text, "html.parser")

                            detail = {}
                            for div in ds.select(".leftPanel div"):
                                h4 = div.select_one("h4")
                                p = div.select_one("p") or div.select_one("a")
                                if h4 and p:
                                    k = h4.text.strip()
                                    v = p.text.strip()
                                    if "Полное наименование" in k:
                                        detail["name"] = v
                                    elif k == "Адрес":
                                        detail["address"] = v
                                    elif "Телефон" in k:
                                        detail["phone"] = v
                                    elif "mail" in k.lower():
                                        detail["email"] = v

                            if "name" not in detail or "address" not in detail:
                                yield f"data: {json.dumps({'type': 'log', 'message': f'  ⚠️ № {rid}: не найдено название или адрес'})}\n\n"
                                errors += 1
                                continue

                            tds_modal = ds.select(".popupTable td")
                            if len(tds_modal) >= 2:
                                try:
                                    detail["lat"] = float(tds_modal[0].text.strip().replace(",", "."))
                                    detail["lng"] = float(tds_modal[1].text.strip().replace(",", "."))
                                except ValueError:
                                    detail["lat"] = None
                                    detail["lng"] = None

                            station_name = " ".join(detail["name"].split())
                            station_address = " ".join(detail["address"].split())
                            station = Station.objects.filter(rsa_id=rid).first()

                            if station:
                                station.name = station_name
                                station.address = station_address
                                station.latitude = detail.get("lat")
                                station.longitude = detail.get("lng")
                                station.phone = detail.get("phone", "")
                                station.email = detail.get("email", "")
                                station.save(update_fields=[
                                    "name", "address", "latitude", "longitude",
                                    "phone", "email", "timezone",
                                ])
                                was_created = False
                                msg = f'⏭ Обновлена: {station_name} (№ ОТО: {rid})'
                            else:
                                Station.objects.create(
                                    name=station_name,
                                    address=station_address,
                                    rsa_id=rid,
                                    latitude=detail.get("lat"),
                                    longitude=detail.get("lng"),
                                    phone=detail.get("phone", ""),
                                    email=detail.get("email", ""),
                                )
                                was_created = True
                                msg = f'✅ Создана: {station_name} (№ ОТО: {rid})'

                            if was_created:
                                created += 1
                            else:
                                updated += 1

                            yield f"data: {json.dumps({'type': 'log', 'message': msg})}\n\n"
                            time_mod.sleep(0.3)

                        except req.exceptions.SSLError:
                            # The same registry serves both the list and the detail pages.
                            raise
                        except Exception as e:
                            errors += 1
                            yield f"data: {json.dumps({'type': 'log', 'message': f'  ❌ № {rid}: Ошибка: {str(e)}'})}\n\n"

                except req.exceptions.SSLError:
                    stop_reason = (
                        f"Страница {page}: не удалось установить защищённое соединение с реестром РСА. "
                        "Проверьте цепочку сертификатов реестра и доверенные сертификаты приложения."
                    )
                except Exception as e:
                    stop_reason = f"Ошибка страницы {page}: {e}"

                if stop_reason:
                    errors += 1
                    yield f"data: {json.dumps({'type': 'log', 'message': f'❌ {stop_reason}'})}\n\n"
                    break

            summary = {
                "type": "done",
                "status": "stopped" if stop_reason else "partial" if errors else "complete",
                "created": created,
                "updated": updated,
                "errors": errors,
                "message": f"Создано: {created}, обновлено: {updated}, ошибок: {errors}.",
            }
            yield f"data: {json.dumps(summary)}\n\n"

        def event_stream():
            with rsa_registry_session() as session:
                yield from import_pages(session)

        response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response

    def fill_holidays_view(self, request, pk):
        try:
            import holidays as holidays_lib
        except ImportError:
            messages.error(request, "Библиотека holidays не установлена.")
            return redirect(f"/admin/booking/station/{pk}/change/")

        station = Station.objects.get(pk=pk)
        year = date_type.today().year
        ru_holidays = holidays_lib.Russia(years=year)
        created = skipped = 0
        for hdate, hname in sorted(ru_holidays.items()):
            _, was_created = StationSchedule.objects.get_or_create(
                station=station,
                date=hdate,
                defaults={"work_start": time(0, 0), "work_end": time(0, 0)}
            )
            if was_created:
                created += 1
            else:
                skipped += 1

        if created:
            messages.success(request, f"✅ Добавлено {created} праздничных дней на {year} год")
        if skipped:
            messages.info(request, f"ℹ️ Пропущено {skipped} дней (уже существуют)")
        return redirect(f"/admin/booking/station/{pk}/change/")

    def fill_holidays_button(self, obj):
        if obj.pk:
            return format_html(
                '<a class="button" href="/admin/booking/station/{}/fill-holidays/" '
                'style="background:#417690;color:white;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:12px">'
                '🗓 Праздники {}</a>', obj.pk, date_type.today().year
            )
        return "—"
    fill_holidays_button.short_description = "Праздники"

    def fill_holidays_link(self, obj):
        if obj.pk:
            return format_html(
                '<a class="button" href="/admin/booking/station/{}/fill-holidays/" '
                'style="background:#417690;color:white;padding:8px 16px;border-radius:4px;text-decoration:none">'
                ' Заполнить праздники {} года</a>'
                '<p style="color:#666;margin-top:8px;font-size:12px">'
                'Добавит все российские праздники как выходные в таблицу исключений</p>', obj.pk, date_type.today().year
            )
        return "Сохраните станцию сначала"
    fill_holidays_link.short_description = "Автозаполнение праздников"

    def map_preview(self, obj=None):
        return mark_safe('<div id="map" style="width:100%; height:400px;"></div>')
    map_preview.short_description = "Карта станции"

    class Media:
        js = (
            f"https://api-maps.yandex.ru/2.1/?lang=ru_RU&apikey={settings.YANDEX_MAPS_API_KEY}",
            "booking/js/admin_station_map.js",
        )
        css = {"all": ("booking/css/admin.css",)}


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("station", "start", "end", "client_name", "client_phone", "car", "get_type", "user", "status")
    list_editable = ("status",)
    list_filter = ("station", "car__vehicle_type", "status")
    search_fields = ("name", "phone", "vin")
    ordering = ("start",)
    inlines = [AppointmentPhotoInline]
    date_hierarchy = "start"

    def client_name(self, obj):
        user = getattr(obj, "user", None)
        if user:
            full_name = f"{user.last_name} {user.first_name}".strip()
            if full_name:
                return full_name
        return obj.name
    client_name.short_description = "Клиент"

    def client_phone(self, obj):
        profile = getattr(obj.user, "profile", None) if obj.user else None
        return profile.phone if profile and profile.phone else "—"
    client_phone.short_description = "Телефон"

    def get_type(self, obj):
        return obj.car.get_vehicle_type_display()
    get_type.short_description = "Тип ТС"


class UserAdminChangeForm(UserChangeForm):
    phone = forms.CharField(label="Телефон", max_length=30, required=False)

    class Meta:
        model = User
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            profile = UserProfile.objects.filter(user=self.instance).first()
            self.initial["phone"] = profile.phone if profile else ""


class UserAdminCreationForm(UserCreationForm):
    phone = forms.CharField(label="Телефон", max_length=30, required=False)

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name", "phone")


class UserAdmin(DjangoUserAdmin):
    form = UserAdminChangeForm
    add_form = UserAdminCreationForm
    list_display = ("username", "last_name", "first_name", "email", "phone", "is_staff", "is_active")
    list_display_links = ("username",)
    search_fields = ("username", "email", "first_name", "last_name", "profile__phone")
    ordering = ("username",)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Персональные данные", {"fields": ("last_name", "first_name", "email", "phone")}),
        ("Права доступа", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Важные даты", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("username", "email", "first_name", "last_name", "phone", "password1", "password2"),
        }),
    )

    @admin.display(description="Телефон", ordering="profile__phone")
    def phone(self, obj):
        profile = getattr(obj, "profile", None)
        return profile.phone if profile and profile.phone else "—"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("profile")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        profile, _ = UserProfile.objects.get_or_create(user=obj)
        profile.phone = form.cleaned_data.get("phone", "").strip()
        profile.save(update_fields=["phone"])


admin.site.unregister(User)
admin.site.register(User, UserAdmin)


class CarAdminForm(CarForm):
    """Use the same plate/VIN rules in Django Admin as in client workflows."""

    class Meta(CarForm.Meta):
        model = Car
        fields = "__all__"


@admin.register(Car)
class CarAdmin(admin.ModelAdmin):
    form = CarAdminForm
    list_display = ("owner", "model", "plate_number", "get_vehicle_type", "is_active")
    list_editable = ("is_active",)
    search_fields = ("model__name", "plate_number", "vin")
    list_filter = ("model__brand", "vehicle_type", "is_active")

    def get_vehicle_type(self, obj):
        return obj.get_vehicle_type_display()
    get_vehicle_type.short_description = "Тип ТС"


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)
    ordering = ("name",)


@admin.register(CarModel)
class CarModelAdmin(admin.ModelAdmin):
    list_display = ("name", "brand")
    list_filter = ("brand",)
    search_fields = ("name",)
    ordering = ("brand", "name")


@admin.register(StationStaff)
class StationStaffAdmin(admin.ModelAdmin):
    list_display = ("station", "user", "role", "is_active", "created_by", "created_at")
    list_filter = ("role", "is_active", "station")
    list_editable = ("role", "is_active")
