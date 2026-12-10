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
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from booking import call_challenges
from booking.callcheck import CallCheckError, call_enabled, get_call_status, start_call
from booking.input_validation import booking_return_path
from booking.models import UserProfile
from booking.phone_auth import client_accounts, mobile_number
from booking.security import RateLimit, _client_ip


SESSION_KEY = "client_call_challenge"
LINK_LIMIT = RateLimit("call-link-password", 5, 900)
logger = logging.getLogger(__name__)


def _entry(state):
    if state["purpose"] == "link":
        return reverse("cabinet")
    route = "password_reset_request" if state["purpose"] == "recover" else "register"
    return reverse(route) + _booking_query(state)


def _booking_query(state):
    return "?" + urlencode({"next": state["next"]}) if state.get("next") else ""


def _begin(request, phone, purpose, user, destination, *, link_deadline=None):
    previous = request.session.get(SESSION_KEY)
    uid = user.pk if user else None
    if (previous and previous["phone"] == phone and previous["purpose"] == purpose
            and previous["uid"] == uid and previous["next"] == destination
            and (purpose != "link" or time.time() < previous["link_deadline"])
            and call_challenges.pending(previous)):
        return redirect("call_verify")
    ip = _client_ip(request)
    state = call_challenges.reserve(phone, ip)
    if state is None:
        same_page = previous and previous["phone"] == phone and previous["purpose"] == purpose
        context = _context(previous if same_page else {"phone": phone, "purpose": purpose, "next": destination})
        response = render(request, "registration/call_verify.html", {
            **context, "start_again": not same_page, "can_check": False,
            "call_error": "Попробуйте позже. Если вы уже запросили звонок, вернитесь на страницу той проверки.",
        }, status=429)
        response["Retry-After"] = str(call_challenges.RESTART_DELAY)
        return response
    try:
        # A recovery request has the same visible behavior for any valid mobile.
        state.update(start_call(phone, client_ip=ip))
        if not call_challenges.bind_provider_check(state, state["check_id"]):
            raise CallCheckError("Проверка звонка уже использована")
    except CallCheckError:
        logger.warning("Call verification could not be started")
        messages.error(request, "Не удалось запросить номер для звонка. Попробуйте позже.")
        return redirect(_entry({"purpose": purpose, "next": destination}))
    state.update(purpose=purpose, next=destination, uid=uid,
                 stamp=user.get_session_auth_hash() if user else "",
                 previous_phone=user.profile.verified_phone if user else None)
    if purpose == "link":
        state["link_deadline"] = link_deadline or time.time() + 2 * call_challenges.TTL
    request.session[SESSION_KEY] = state
    return redirect("call_verify")


def begin_public(request, raw_phone, recovery):
    purpose = "recover" if recovery else "register"
    destination = booking_return_path(request.GET.get("next"))
    phone = mobile_number(raw_phone)
    if not phone or not call_enabled():
        messages.error(request, "Введите адрес почты или российский мобильный номер для звонка."
                       if call_enabled() else "Сейчас доступна регистрация и восстановление по почте.")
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
    if not call_enabled() or not client_accounts().filter(pk=request.user.pk).exists():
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
        "flow_id": state.get("nonce"), "call_phone": state.get("call_phone"),
        "call_phone2": state.get("call_phone2"),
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
    messages.error(request, "Проверка завершена. Запросите новый номер для звонка.")
    return _go(request, _entry(state) if state else reverse("login"), status="invalid")


def _wants_json(request):
    return request.method == "POST" and "application/json" in request.headers.get("Accept", "")


def _go(request, url, status="confirmed"):
    if _wants_json(request):
        return JsonResponse({"status": status, "redirect_url": url})
    return redirect(url)


def _screen(request, state, status, message=""):
    if _wants_json(request):
        return JsonResponse({"status": status})
    return render(request, "registration/call_verify.html", {
        **_context(state), "call_error": message, "can_check": status in {"pending", "unavailable"},
    })


def _confirmed(request, state):
    if state["uid"] and not _target(state):
        return _expired(request, state)
    if state["purpose"] == "recover" and not state["uid"]:
        request.session.pop(SESSION_KEY, None)
        messages.info(request, "К этому номеру пока не привязан клиентский кабинет.")
        return _go(request, reverse("login") + _booking_query(state))
    if state["purpose"] == "link":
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
        return _go(request, reverse("cabinet"))
    if state["purpose"] == "register" and state["uid"]:
        request.session.pop(SESSION_KEY, None)
        messages.info(request, "Телефон уже подтверждён. Войдите с паролем или воспользуйтесь восстановлением.")
        return _go(request, reverse("login") + _booking_query(state))
    request.session.cycle_key()
    request.session[SESSION_KEY] = {**state, "verified": True, "expires": time.time() + call_challenges.TTL}
    return _go(request, reverse("call_set_password"))


@never_cache
@require_http_methods(["GET", "POST"])
def verify_call(request):
    state = request.session.get(SESSION_KEY)
    if not state or not call_enabled():
        return _expired(request, state)
    if state["purpose"] == "link":
        if request.user.pk != state["uid"] or time.time() >= state["link_deadline"]:
            return _expired(request, state)
    elif request.user.is_authenticated:
        return _expired(request, state)
    if request.method == "POST" and request.POST.get("flow_id") != state["nonce"]:
        return _screen(request, state, "invalid", "Открыта старая проверка. Обновите страницу.")
    if state.get("verified"):
        return _go(request, reverse("call_set_password"))

    active = call_challenges.pending(state)
    if request.method == "POST" and request.POST.get("action") == "restart":
        if active:
            return redirect("call_verify")
        user = _target(state) if state["uid"] else None
        if state["uid"] and not user:
            return _expired(request, state)
        return _begin(request, state["phone"], state["purpose"], user, state["next"],
                      link_deadline=state.get("link_deadline"))
    if not active:
        return _screen(request, state, "expired", "Срок проверки истёк. Запросите номер заново.")
    if request.method == "GET":
        return _screen(request, state, "pending")
    if request.POST.get("action") != "check":
        return _screen(request, state, "invalid", "Обновите страницу и повторите проверку.")
    if not call_challenges.may_poll(state):
        return _screen(request, state, "pending", "Ожидаем звонок. Проверьте ещё раз через несколько секунд.")

    try:
        result = get_call_status(state["check_id"])
    except CallCheckError:
        return _screen(request, state, "unavailable", "Не удалось получить результат звонка. Попробуйте ещё раз.")
    if result == 400:
        return _screen(request, state, "pending", "Звонок пока не поступил.")
    if result == 401 and call_challenges.finish(state, 401):
        return _confirmed(request, state)
    if result == 402:
        call_challenges.finish(state, 402)
    return _screen(request, state, "expired", "Проверка завершена. Запросите номер заново.")


@never_cache
@sensitive_post_parameters("password", "confirmation")
@require_http_methods(["GET", "POST"])
def set_call_password(request):
    state = request.session.get(SESSION_KEY)
    if (not state or not call_enabled() or request.user.is_authenticated
            or not call_challenges.setup_allowed(state)):
        return _expired(request, state)
    context = {"call_setup": True, "booking_query": _booking_query(state)}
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
            if not call_challenges.claim_setup(state):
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
