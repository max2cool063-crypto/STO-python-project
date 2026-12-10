import ipaddress
import logging
import re

import requests
from django.conf import settings
from django.views.decorators.debug import sensitive_variables


logger = logging.getLogger(__name__)


class SmsDeliveryError(Exception):
    """Safe for error reporting. Provider responses may contain personal data."""


def sms_enabled():
    if settings.SMS_BACKEND == "console":
        return settings.DEBUG
    return settings.SMS_BACKEND == "smsru" and bool(settings.SMS_RU_API_ID)


@sensitive_variables()
def send_code(phone, code, *, client_ip):
    if not sms_enabled():
        raise SmsDeliveryError("Отправка СМС отключена")
    if not re.fullmatch(r"\+79[0-9]{9}", phone) or not re.fullmatch(r"[0-9]{6}", code):
        raise SmsDeliveryError("Некорректный номер или код СМС")

    if settings.SMS_BACKEND == "console":
        logger.info("Тестовая СМС для номера ••••%s. Код %s", phone[-4:], code)
        return

    number = phone[1:]
    payload = {
        "api_id": settings.SMS_RU_API_ID,
        "to": number,
        "msg": f"Код для to-mobile.ru: {code}. Никому не сообщайте.",
        "json": "1",
    }
    if settings.SMS_RU_SENDER:
        payload["from"] = settings.SMS_RU_SENDER
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        address = None
    if address is not None and address.is_global and not address.is_multicast:
        payload["ip"] = str(address)

    try:
        response = requests.post(
            "https://sms.ru/sms/send", data=payload, timeout=(3, 5), allow_redirects=False
        )
        if response.status_code != 200:
            raise SmsDeliveryError("Сервис отправки СМС недоступен")
        result = response.json()
    except (requests.RequestException, ValueError):
        raise SmsDeliveryError("Сервис отправки СМС недоступен") from None

    recipients = result.get("sms") if isinstance(result, dict) else None
    recipient = recipients.get(number) if isinstance(recipients, dict) else None
    if not (
        isinstance(recipient, dict)
        and result.get("status") == "OK" and result.get("status_code") == 100
        and recipient.get("status") == "OK" and recipient.get("status_code") == 100
    ):
        raise SmsDeliveryError("Сервис отклонил отправку СМС")
