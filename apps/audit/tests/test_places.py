"""The approximate place of an address, from a file on our own server."""

import pytest

from apps.audit import places
from apps.audit.places import Place, locate

ROWS = {
    "41.223.48.10": {"city": {"names": {"en": "Conakry"}}, "country": {"iso_code": "GN"}},
    "41.57.80.1": {"country": {"iso_code": "LR"}},
}


class FakeReader:
    def get(self, address):
        if address == "41.223.48.99":
            raise ValueError("damaged file")
        return ROWS.get(address)


@pytest.fixture
def reader(monkeypatch):
    locate.cache_clear()
    monkeypatch.setattr(places, "_reader", FakeReader)
    yield
    locate.cache_clear()


def test_city_and_country(reader):
    assert locate("41.223.48.10") == Place("Conakry", "GN")
    assert locate("41.57.80.1") == Place("", "LR")


@pytest.mark.parametrize(
    "address", [None, "", "not an address", "127.0.0.1", "192.168.1.4", "::1", "8.8.8.8", "41.223.48.99"]
)
def test_no_place_rather_than_an_error(reader, address):
    assert locate(address) == Place()


def test_without_the_file_there_is_no_place(settings, tmp_path):
    for path in ("", str(tmp_path / "missing.mmdb"), __file__):
        settings.GEOIP_PATH = path
        places._reader.cache_clear()
        locate.cache_clear()
        assert locate("41.223.48.10") == Place()
    places._reader.cache_clear()
    locate.cache_clear()
