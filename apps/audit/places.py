"""Roughly where an address is: the city and country, looked up in a file on this server (DB-IP City Lite, put
in the image by scripts/fetch_geoip.py). Nobody's address is sent anywhere. Mobile networks often answer with
the operator's city, so this is a hint, never a proof. Without the file there is simply no place.
"""

import ipaddress
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import maxminddb
from django.conf import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Place:
    city: str = ""
    country: str = ""  # two letters (ISO 3166): the site writes the name in the reader's language


@lru_cache(maxsize=1)
def _reader():
    path = settings.GEOIP_PATH
    if not path:
        return None
    if not Path(path).is_file():
        logger.warning("No location file at %s: the audit log will not show places.", path)
        return None
    try:
        return maxminddb.open_database(path)
    except (OSError, ValueError, maxminddb.InvalidDatabaseError):
        logger.exception("The location file cannot be read")
        return None


@lru_cache(maxsize=4096)
def locate(address: str | None) -> Place:
    try:
        if not address or not ipaddress.ip_address(address).is_global:
            return Place()
        reader = _reader()
        found = reader.get(address) if reader is not None else None
    except (ValueError, maxminddb.InvalidDatabaseError):
        return Place()
    if not isinstance(found, dict):
        return Place()
    city = ((found.get("city") or {}).get("names") or {}).get("en") or ""
    country = (found.get("country") or {}).get("iso_code") or ""
    return Place(str(city)[:100], str(country)[:2])
