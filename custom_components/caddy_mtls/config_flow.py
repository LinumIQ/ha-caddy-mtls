"""The config flow of the Caddy mTLS Proxy integration."""

from .companion.flow import CompanionConfigFlow
from .const import DOMAIN, PRODUCT


class CaddyMtlsConfigFlow(CompanionConfigFlow, domain=DOMAIN):
    """Install, configure and start the Caddy mTLS Proxy app, then add its entry."""

    product = PRODUCT
