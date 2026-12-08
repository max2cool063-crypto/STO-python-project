import ssl
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter


REGISTRY_URL = "https://oto-register.autoins.ru"
# Published at https://support.globalsign.com/ca-certificates/intermediate-certificates/domainssl-intermediate-certificates
_ISSUER_CERTIFICATE = Path(__file__).parent / "certs" / "globalsign-gcc-r46-dv-tls-ca-2025.pem"


class _RegistryTLSAdapter(HTTPAdapter):
    def __init__(self):
        super().__init__()
        # The registry omits its intermediate. Requests supplies the root bundle
        # (including REQUESTS_CA_BUNDLE overrides) when it verifies the connection.
        self.context = ssl.create_default_context(cafile=_ISSUER_CERTIFICATE)
        self.context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host, options = super().build_connection_pool_key_attributes(request, verify, cert)
        options["ssl_context"] = self.context
        return host, options


def rsa_registry_session():
    session = requests.Session()
    session.mount(REGISTRY_URL + "/", _RegistryTLSAdapter())
    return session
