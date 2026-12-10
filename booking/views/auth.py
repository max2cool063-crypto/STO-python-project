import logging
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from booking.email_queue import enqueue_mail as send_mail
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.http import require_http_methods
from django.contrib.auth.views import LoginView
from django.core.cache import cache

from booking.account_access import DEACTIVATED_STAFF_MESSAGE, get_station_account_state
from booking.security import LOGIN_IP_RATE_LIMIT, LOGIN_RATE_LIMIT, REGISTRATION_RATE_LIMIT
from booking.input_validation import booking_return_path, validate_user_fields
from booking.phone_auth import ClientLoginForm, mobile_number
from booking.callcheck import call_enabled
from booking.views.call_auth import begin_public

logger = logging.getLogger(__name__)
User = get_user_model()
REGISTRATION_RESPONSE_MESSAGE = (
    "Если адрес можно использовать, инструкция будет отправлена на почту"
)


def _booking_return_query(destination):
    path = booking_return_path(destination)
    return "?" + urlencode({"next": path}) if path else ""


def send_password_setup_email(request, user, *, booking_query=""):
    """Send a one-time password setup/reset link; never put a password in email."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    setup_url = request.build_absolute_uri(
        reverse("set_password", kwargs={"uidb64": uid, "token": token}) + booking_query
    )
    return send_mail(
        "Установите или сбросьте пароль для сервиса СТО",
        (
            "Для вашего аккаунта в сервисе СТО можно установить новый пароль.\n\n"
            f"Перейдите по ссылке: {setup_url}\n\n"
            "Ссылка одноразовая и действует ограниченное время."
        ),
        None,
        [user.email],
        fail_silently=False,
        kind="password", user=user, auth_token=token,
        expires_at=timezone.now() + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT),
    )


def _finish_registration_request(request, user, booking_query, *, delete_on_mail_failure=False):
    """Send the setup link while keeping registration responses non-enumerating."""
    try:
        send_password_setup_email(request, user, booking_query=booking_query)
    except Exception:
        if delete_on_mail_failure:
            user.delete()
        logger.exception("Failed to send password setup email during registration")
        messages.error(request, "Не удалось отправить письмо. Попробуйте позже.")
    else:
        messages.success(request, REGISTRATION_RESPONSE_MESSAGE)
    return redirect(reverse("login") + booking_query)


@require_http_methods(["GET", "POST"])
def register(request, recovery=False):
    booking_query = _booking_return_query(request.GET.get("next"))
    form_url = reverse("password_reset_request" if recovery else "register") + booking_query
    login_url = reverse("login") + booking_query
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()

        if not REGISTRATION_RATE_LIMIT.allowed(request):
            return REGISTRATION_RATE_LIMIT.retry_response()
        REGISTRATION_RATE_LIMIT.hit(request)

        if email and "@" not in email and call_enabled():
            return begin_public(request, email, recovery)
        if not email:
            messages.error(request, "Введите почту или мобильный телефон" if call_enabled() else "Введите email")
            return redirect(form_url)

        try:
            validate_email(email)
            validate_user_fields(email=email)
        except ValidationError:
            messages.error(request, "Некорректный формат email")
            return redirect(form_url)

        user = User.objects.filter(email__iexact=email).order_by("id").first()
        if user:
            return _finish_registration_request(request, user, booking_query)

        if recovery:
            messages.success(request, REGISTRATION_RESPONSE_MESSAGE)
            return redirect(login_url)

        try:
            # Email local-parts allow characters that Django's username regex
            # rejects. Preserve existing email login support; constrain length.
            MaxLengthValidator(User._meta.get_field("username").max_length)(email)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect(form_url)

        # Client accounts use the normalized email as the Django username. If
        # that username was historically assigned to a different identity (for
        # example a station operator whose email field is blank), do not crash
        # with a uniqueness error and do not reveal the collision to the caller.
        if User.objects.filter(username=email).exists():
            logger.warning("Registration username collision for normalized email")
            messages.success(request, REGISTRATION_RESPONSE_MESSAGE)
            return redirect(login_url)

        try:
            with transaction.atomic():
                user = User.objects.create_user(username=email, email=email)
                user.set_unusable_password()
                user.save(update_fields=["password"])
                return _finish_registration_request(request, user, booking_query, delete_on_mail_failure=True)
        except IntegrityError:
            # Two public registration requests for the same new address can pass
            # the initial lookup concurrently. The unique username is the final
            # arbiter; after the winning transaction commits, reuse that account.
            user = User.objects.filter(
                username=email,
                email__iexact=email,
            ).first()
            if user is None:
                logger.warning("Registration identity collision could not be reused")
                messages.success(request, REGISTRATION_RESPONSE_MESSAGE)
                return redirect(login_url)
            return _finish_registration_request(request, user, booking_query)

    return render(request, "registration/register.html", {
        "recovery": recovery, "booking_query": booking_query, "call_enabled": call_enabled(),
    })


@require_http_methods(["GET", "POST"])
def set_password(request, uidb64, token):
    """One-time password setup/reset link."""
    booking_query = _booking_return_query(request.GET.get("next"))
    context = {"booking_query": booking_query}
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if not user or not default_token_generator.check_token(user, token):
        messages.error(request, "Ссылка недействительна или уже использована")
        return redirect(reverse("login") + booking_query)

    if request.method == "POST":
        password = request.POST.get("password", "")
        confirmation = request.POST.get("confirmation", "")

        if password != confirmation:
            messages.error(request, "Пароли не совпадают")
            return render(request, "registration/set_password.html", context)

        try:
            validate_password(password, user)
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
            return render(request, "registration/set_password.html", context)

        user.set_password(password)
        user.save(update_fields=["password"])
        messages.success(request, "Пароль установлен. Теперь можно войти в систему.")
        return redirect(reverse("login") + booking_query)

    return render(request, "registration/set_password.html", context)


class RateLimitedLoginView(LoginView):
    """Django login view with cache-backed per-identity and per-IP limits."""

    template_name = "registration/login.html"
    authentication_form = ClientLoginForm

    def _identity(self):
        raw = self.request.POST.get("username", "")
        return mobile_number(raw) or raw

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["booking_query"] = _booking_return_query(context[self.redirect_field_name])
        context["call_enabled"] = call_enabled()
        return context

    def post(self, request, *args, **kwargs):
        identity = self._identity()
        if not LOGIN_IP_RATE_LIMIT.allowed(request):
            return LOGIN_IP_RATE_LIMIT.retry_response()
        if not LOGIN_RATE_LIMIT.allowed(request, identity):
            return LOGIN_RATE_LIMIT.retry_response()
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        identity = self._identity()
        LOGIN_RATE_LIMIT.hit(self.request, identity)
        LOGIN_IP_RATE_LIMIT.hit(self.request)
        return super().form_invalid(form)

    def form_valid(self, form):
        user = form.get_user()
        has_staff_history, has_active_role = get_station_account_state(user)
        if has_staff_history and not has_active_role:
            form.add_error(None, DEACTIVATED_STAFF_MESSAGE)
            return self.render_to_response(self.get_context_data(form=form))

        # A successful login clears only the identity-specific failure bucket.
        # Aggregate IP failures are retained so an attacker cannot reset a broad
        # credential-stuffing budget by successfully logging into one account.
        cache.delete(LOGIN_RATE_LIMIT._key(self.request, self._identity()))
        return super().form_valid(form)


@login_required
def post_login_redirect(request):
    """
    Умный редирект после входа:
    - Активный сотрудник станции → кабинет станции (или выбор если несколько)
    - Деактивированный сотрудник → выход из сессии
    - Обычный пользователь → клиентский кабинет
    """
    from booking.station_access import get_user_stations

    has_staff_history, has_active_role = get_station_account_state(request.user)
    if has_staff_history:
        if not has_active_role:
            logout(request)
            messages.error(request, DEACTIVATED_STAFF_MESSAGE)
            return redirect("login")

        stations = get_user_stations(request.user)
        if stations.count() == 1:
            return redirect(reverse("station_dashboard", kwargs={"station_id": stations.first().pk}))
        return redirect("station_select")

    return redirect("cabinet")
