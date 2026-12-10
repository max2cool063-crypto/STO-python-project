from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from booking.forms import normalize_ru_phone
from booking.models import StationStaff


def mobile_number(value):
    try:
        number = normalize_ru_phone(value)
    except ValidationError:
        return ""
    return number if number.startswith("+79") else ""


def client_accounts():
    return User.objects.filter(is_active=True, is_staff=False, is_superuser=False).exclude(
        pk__in=StationStaff.objects.values("user_id")
    )


class ClientLoginForm(AuthenticationForm):
    def clean_username(self):
        raw = self.cleaned_data["username"]
        phone = mobile_number(raw)
        if phone:
            account = client_accounts().filter(profile__verified_phone=phone).first()
            if account:
                # A historical numeric staff login can look exactly like a client's
                # mobile. Preserve that exact username when its password matches.
                legacy = User.objects.filter(username=raw).exclude(pk=account.pk).first()
                if legacy and legacy.check_password(self.data.get(self.add_prefix("password"), "")):
                    return raw
                return account.username
        return raw
