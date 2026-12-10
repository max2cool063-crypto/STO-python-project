import logging
import time
import uuid
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from booking import sms_codes
from booking.input_validation import booking_return_path
from booking.models import UserProfile
from booking.phone_auth import client_accounts, mobile_number
from booking.security import RateLimit, _client_ip
from booking.sms_transport import SmsDeliveryError, send_code, sms_enabled


SESSION_KEY = "client_sms_challenge"
LINK_LIMIT = RateLimit("sms-link-password", 5, 900)
logger = logging.getLogger(__name__)


def _entry(state):
    if state["purpose"] == "link":
        return reverse("cabinet")
    route = "password_reset_request" if state["purpose"] == "recover" else "register"
    return reverse(route) + _booking_query(state)


def _booking_query(state):
    return "?" + urlencode({"next": state["next"]}) if state.get("next") else ""


def _begin(request, phone, purpose, user, destination, *, link_deadline=None):
    ip = _client_ip(request)
    if not sms_codes.reserve_send(phone, ip):
        pending = request.session.get(SESSION_KEY, {})
        same_request = pending.get("phone") == phone and pending.get("purpose") == purpose
        response = render(request, "registration/sms_verify.html", {
            **_context({"phone": phone, "purpose": purpose, "next": destination}),
            "start_again": not same_request,
            "sms_error": "Лимит запросов. Повторите через минуту или попробуйте позже.",
        }, status=429)
        response["Retry-After"] = str(sms_codes.RESEND_DELAY)
        return response
    state, code = sms_codes.issue(phone)
    state.update(purpose=purpose, next=destination, uid=user.pk if user else None,
                 stamp=user.get_session_auth_hash() if user else "",
                 previous_phone=user.profile.verified_phone if user else None)
    if purpose == "link":
        state["link_deadline"] = link_deadline or time.time() + 2 * sms_codes.CODE_TTL
    request.session.pop(SESSION_KEY, None)
    # Unknown recovery numbers receive the same screen without creating an account.
    if purpose != "recover" or user:
        try:
            send_code(phone, code, client_ip=ip)
        except SmsDeliveryError:
            logger.warning("SMS verification delivery failed")
            if purpose != "recover":
                messages.error(request, "Не удалось отправить СМС. Попробуйте позже.")
                return redirect(_entry(state))
            state["digest"] = ""
    request.session[SESSION_KEY] = state
    return redirect("sms_verify")


def begin_public(request, raw_phone, recovery):
    purpose = "recover" if recovery else "register"
    destination = booking_return_path(request.GET.get("next"))
    phone = mobile_number(raw_phone)
    if not phone or not sms_enabled():
        messages.error(request, "Введите адрес почты или российский мобильный номер для СМС."
                       if sms_enabled() else "Сейчас доступна регистрация и восстановление по почте.")
        return redirect(_entry({"purpose": purpose, "next": destination}))
    if request.user.is_authenticated:
        messages.info(request, "Привязать телефон к своему аккаунту можно в кабинете.")
        return redirect("cabinet")
    user = client_accounts().filter(profile__verified_phone=phone).first()
    return _begin(request, phone, purpose, user, destination)


@sensitive_post_parameters("current_password")
@login_required
@require_POST
def link_phone(request):
    if not sms_enabled() or not client_accounts().filter(pk=request.user.pk).exists():
        return redirect("cabinet")
    phone = mobile_number(request.POST.get("phone"))
    if not phone:
        messages.error(request, "Укажите российский мобильный номер.")
        return redirect("cabinet")
    identity = str(request.user.pk)
    if not LINK_LIMIT.allowed(request, identity):
        return LINK_LIMIT.retry_response()
    if not request.user.check_password(request.POST.get("current_password", "")):
        LINK_LIMIT.hit(request, identity)
        messages.error(request, "Проверьте текущий пароль.")
        return redirect("cabinet")
    return _begin(request, phone, "link", request.user, "")


def _context(state):
    phone = state["phone"]
    return {
        "masked_phone": phone[:2] + " ••• •••-" + phone[-4:-2] + "-" + phone[-2:],
        "linking": state["purpose"] == "link", "recovery": state["purpose"] == "recover",
        "change_url": _entry(state), "booking_query": _booking_query(state),
    }


def _target(state, *, lock=False):
    users = client_accounts()
    if lock:
        users = users.select_for_update()
    user = users.filter(pk=state["uid"]).first()
    if user is None:
        return None
    profiles = UserProfile.objects.select_for_update() if lock else UserProfile.objects
    profile = profiles.get(user=user)
    if profile.verified_phone != state["previous_phone"] or not constant_time_compare(
        state["stamp"], user.get_session_auth_hash()
    ):
        return None
    return user


def _expired(request, state):
    request.session.pop(SESSION_KEY, None)
    messages.error(request, "Запрос больше не действует. Запросите новый код.")
    return redirect(_entry(state) if state else "login")


@never_cache
@sensitive_post_parameters("code")
@require_http_methods(["GET", "POST"])
def verify_code(request):
    state = request.session.get(SESSION_KEY)
    if not state or not sms_enabled():
        return _expired(request, state)
    linking = state["purpose"] == "link"
    if linking and (request.user.pk != state["uid"] or time.time() >= state["link_deadline"]):
        return _expired(request, state)
    if not linking and request.user.is_authenticated:
        return _expired(request, state)
    if state.get("verified"):
        return redirect("sms_set_password")
    context = _context(state)
    if request.method == "GET":
        return render(request, "registration/sms_verify.html", context)
    if request.POST.get("resend"):
        user = _target(state) if state["uid"] else None
        if state["uid"] and not user:
            return _expired(request, state)
        return _begin(request, state["phone"], state["purpose"], user, state["next"],
                      link_deadline=state.get("link_deadline"))
    if not sms_codes.verify(state, request.POST.get("code", "")):
        context["sms_error"] = "Код неверен или истёк. Проверьте цифры или запросите новый код."
        return render(request, "registration/sms_verify.html", context)
    if (state["uid"] and not _target(state)) or (state["purpose"] == "recover" and not state["uid"]):
        return _expired(request, state)
    if linking:
        try:
            with transaction.atomic():
                user = _target(state, lock=True)
                if not user:
                    return _expired(request, state)
                UserProfile.objects.filter(user=user).update(verified_phone=state["phone"])
        except IntegrityError:
            messages.error(request, "Этот номер уже привязан к другому аккаунту.")
        else:
            messages.success(request, "Телефон для входа подтверждён.")
        request.session.pop(SESSION_KEY, None)
        return redirect("cabinet")
    if state["purpose"] == "register" and state["uid"]:
        request.session.pop(SESSION_KEY, None)
        messages.info(request, "Телефон уже подтверждён. Войдите с паролем или воспользуйтесь восстановлением.")
        return redirect(reverse("login") + _booking_query(state))
    request.session.cycle_key()
    request.session[SESSION_KEY] = {**state, "verified": True, "expires": time.time() + sms_codes.CODE_TTL}
    return redirect("sms_set_password")


@never_cache
@sensitive_post_parameters("password", "confirmation")
@require_http_methods(["GET", "POST"])
def set_sms_password(request):
    state = request.session.get(SESSION_KEY)
    if (not state or not state.get("verified") or not sms_enabled() or request.user.is_authenticated
            or not sms_codes.current(state)):
        return _expired(request, state)
    context = {"sms_setup": True, "booking_query": _booking_query(state)}
    if request.method == "GET":
        return render(request, "registration/set_password.html", context)
    try:
        with transaction.atomic():
            if state["purpose"] == "recover":
                user = _target(state, lock=True)
                if not user:
                    return _expired(request, state)
            else:
                user = User(username="client_" + uuid.uuid4().hex)
            password = request.POST.get("password", "")
            if password != request.POST.get("confirmation"):
                raise ValidationError("Пароли не совпадают")
            validate_password(password, user)
            if not sms_codes.claim_setup(state):
                return _expired(request, state)
            user.set_password(password)
            if user.pk:
                user.save(update_fields=["password"])
            else:
                user.save()
                UserProfile.objects.filter(user=user).update(phone=state["phone"], verified_phone=state["phone"])
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
        return render(request, "registration/set_password.html", context)
    except IntegrityError:
        return _expired(request, state)
    request.session.pop(SESSION_KEY, None)
    login(request, user)
    messages.success(request, "Пароль сохранён. Вы вошли в личный кабинет.")
    return redirect(state["next"] or "cabinet")
