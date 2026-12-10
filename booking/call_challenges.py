"""Short-lived reservations and one-time grants shared by the web workers."""
import secrets
import time

from django.core.cache import cache
from django.utils.crypto import salted_hmac


TTL = 300
RESTART_DELAY = 60
POLL_DELAY = 4


def _key(kind, identity):
    digest = salted_hmac("booking.call." + kind, identity, algorithm="sha256").hexdigest()
    return f"sto:call:{kind}:{digest}"


def _take(key, limit, ttl=86400):
    if cache.add(key, 1, ttl):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:
        return False


def reserve(phone, client_ip):
    """Only one browser may have a pending provider call for a phone number."""
    slot = _key("phone", phone)
    previous = cache.get(slot)
    if previous and not cache.get(_key("terminal", previous)):
        return None
    if not cache.add(slot + ":cooldown", 1, RESTART_DELAY):
        return None
    if not (_take(_key("ip-hourly", client_ip), 10, 3600) and _take(slot + ":daily", 8)
            and _take("sto:call:daily", 200)):
        return None
    nonce = secrets.token_urlsafe(24)
    # Allow for transit time before the provider's own five-minute clock starts.
    cache.set(slot, nonce, TTL + 15)
    return {"phone": phone, "nonce": nonce, "expires": time.time() + TTL}


def bind_provider_check(state, check_id):
    # A provider transaction must authorize at most one local flow, including
    # when a retry returns an ID that already succeeded in another browser.
    slot = _key("phone", state["phone"])
    if cache.get(slot) != state["nonce"]:
        return False
    if not cache.add(_key("provider-id", check_id), state["nonce"], 2 * TTL + 15):
        return False
    # Start the local expiry at acknowledgement, when the dial numbers exist.
    state["expires"] = time.time() + TTL
    return cache.touch(slot, TTL)


def pending(state):
    return (state["expires"] > time.time()
            and cache.get(_key("phone", state["phone"])) == state["nonce"]
            and not cache.get(_key("terminal", state["nonce"])))


def may_poll(state):
    return cache.add(_key("poll", state["nonce"]), 1, POLL_DELAY)


def finish(state, status):
    return pending(state) and cache.add(_key("terminal", state["nonce"]), status, TTL + 15)


def setup_allowed(state):
    return (state.get("verified") and state["expires"] > time.time()
            and cache.get(_key("terminal", state["nonce"])) == 401)


def claim_setup(state):
    return setup_allowed(state) and cache.add(_key("used", state["nonce"]), 1, TTL)
