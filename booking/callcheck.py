"""Server-side SMS.ru CallCheck client."""
import ipaddress
import re

import requests
from django.conf import settings
from django.views.decorators.debug import sensitive_variables


class CallCheckError(Exception):
    """Provider responses and request parameters are deliberately omitted."""


def call_enabled():
    return settings.CALLCHECK_ENABLED and bool(settings.SMS_RU_API_ID)


@sensitive_variables()
def _post(method, params):
    if not call_enabled():
        raise CallCheckError("Подтверждение звонком отключено")
    try:
        response = requests.post(
            f"https://sms.ru/callcheck/{method}",
            data={**params, "api_id": settings.SMS_RU_API_ID, "json": "1"},
            timeout=(3, 5), allow_redirects=False,
        )
        if response.status_code != 200:
            raise CallCheckError("Сервис проверки звонка недоступен")
        result = response.json()
    except (requests.RequestException, ValueError):
        raise CallCheckError("Сервис проверки звонка недоступен") from None
    if (not isinstance(result, dict) or result.get("status") != "OK"
            or str(result.get("status_code")) != "100"):
        raise CallCheckError("Сервис отклонил запрос проверки звонка")
    return result


def _valid_check_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)


def _dial_number(value):
    if isinstance(value, str) and re.fullmatch(r"\+?[0-9() -]{11,32}", value):
        digits = re.sub(r"[^0-9]", "", value)
        if re.fullmatch(r"[78][0-9]{10}", digits) and not value.startswith("+8"):
            return "+7" + digits[1:]
    raise CallCheckError("Сервис вернул некорректный номер для звонка")


@sensitive_variables()
def start_call(phone, *, client_ip):
    if not isinstance(phone, str) or not re.fullmatch(r"\+79[0-9]{9}", phone):
        raise CallCheckError("Укажите российский мобильный номер")
    params = {"phone": phone[1:]}
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        address = None
    if address is not None and address.is_global and not address.is_multicast:
        params["ip"] = str(address)
    result = _post("add", params)
    if not _valid_check_id(result.get("check_id")):
        raise CallCheckError("Сервис вернул некорректный идентификатор проверки")
    backup = result.get("call_phone2")
    return {
        "check_id": result["check_id"],
        "call_phone": _dial_number(result.get("call_phone")),
        "call_phone2": "" if backup in (None, "") else _dial_number(backup),
    }


@sensitive_variables()
def get_call_status(check_id):
    if not _valid_check_id(check_id):
        raise CallCheckError("Некорректный идентификатор проверки звонка")
    result = _post("status", {"check_id": check_id})
    status = str(result.get("check_status"))
    if status not in {"400", "401", "402"}:
        raise CallCheckError("Сервис вернул неизвестный статус проверки")
    return int(status)
