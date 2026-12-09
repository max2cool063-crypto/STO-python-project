import ssl
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import MaxRetryError


REGISTRY_URL = "https://oto-register.autoins.ru"
# Published at https://support.globalsign.com/ca-certificates/intermediate-certificates/domainssl-intermediate-certificates
_ISSUER_CERTIFICATE = Path(__file__).parent / "certs" / "globalsign-gcc-r46-dv-tls-ca-2025.pem"
_UNABLE_TO_GET_ISSUER_CERT_LOCALLY = 20


def _missing_local_issuer(error):
    # Requests and urllib3 wrap the OpenSSL exception in SSLError and MaxRetryError.
    while isinstance(error, BaseException):
        if isinstance(error, ssl.SSLCertVerificationError):
            return getattr(error, "verify_code", None) == _UNABLE_TO_GET_ISSUER_CERT_LOCALLY
        if isinstance(error, MaxRetryError):
            error = error.reason
        elif error.args:
            error = error.args[0]
        else:
            break
    return False


class _RegistryTLSAdapter(HTTPAdapter):
    def __init__(self):
        super().__init__()
        self._issuer_context = None

    def send(self, request, **kwargs):
        try:
            return super().send(request, **kwargs)
        except requests.exceptions.SSLError as error:
            if request.method != "GET" or self._issuer_context is not None or not _missing_local_issuer(error):
                raise

        # Retry once and reuse the verified pool for the rest of this import.
        # Requests still supplies the trusted roots, including REQUESTS_CA_BUNDLE.
        try:
            context = ssl.create_default_context(cafile=_ISSUER_CERTIFICATE)
        except OSError as error:
            raise requests.exceptions.SSLError("Cannot load the registry issuer certificate") from error
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        self._issuer_context = context
        return super().send(request, **kwargs)

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host, options = super().build_connection_pool_key_attributes(request, verify, cert)
        if self._issuer_context is not None:
            options["ssl_context"] = self._issuer_context
        return host, options


def rsa_registry_session():
    session = requests.Session()
    session.mount(REGISTRY_URL + "/", _RegistryTLSAdapter())
    return session
