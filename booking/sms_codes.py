"""Short-lived SMS challenges. Only the browser that requested a code may use it."""
import secrets
import time

from django.core.cache import cache
from django.utils.crypto import constant_time_compare, salted_hmac


CODE_TTL = 300
RESEND_DELAY = 60
MAX_ATTEMPTS = 5


def _digest(namespace, value):
    return salted_hmac("booking.sms." + namespace, value, algorithm="sha256").hexdigest()


def _phone_key(phone):
    return "sto:sms:" + _digest("phone", phone)


def _take(key, limit, ttl):
    if cache.add(key, 1, ttl):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:
        return False  # Key expired between add and incr. A later request may retry.


def reserve_send(phone, client_ip):
    key = _phone_key(phone)
    return (
        _take("sto:sms:ip:" + _digest("ip", client_ip), 10, 3600)
        and cache.add(key + ":cooldown", 1, RESEND_DELAY)
        and _take(key + ":daily", 8, 86400)
        and _take("sto:sms:daily", 200, 86400)
    )


def issue(phone):
    nonce = secrets.token_hex(24)
    code = f"{secrets.randbelow(1_000_000):06d}"
    cache.set(_phone_key(phone) + ":latest", nonce, 2 * CODE_TTL)
    state = {
        "phone": phone, "nonce": nonce, "digest": _digest(nonce, code),
        "expires": time.time() + CODE_TTL,
    }
    return state, code


def current(state):
    return state["expires"] > time.time() and cache.get(_phone_key(state["phone"]) + ":latest") == state["nonce"]


def verify(state, code):
    if not current(state):
        return False
    key = "sto:sms:challenge:" + state["nonce"]
    if not _take(key + ":attempts", MAX_ATTEMPTS, CODE_TTL):
        return False
    return (
        len(code) == 6 and code.isascii() and code.isdigit()
        and constant_time_compare(state["digest"], _digest(state["nonce"], code))
        and cache.add(key + ":verified", 1, CODE_TTL)
    )


def claim_setup(state):
    return current(state) and cache.add("sto:sms:used:" + state["nonce"], 1, CODE_TTL)
