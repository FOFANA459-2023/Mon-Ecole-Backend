"""Download the free DB-IP City Lite file (CC BY 4.0, https://db-ip.com), published every month:

    python scripts/fetch_geoip.py geoip/city.mmdb      then set GEOIP_PATH=geoip/city.mmdb

Used while the image is built. If the download fails the build goes on: the audit log then shows no places.
"""

import gzip
import os
import shutil
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

URL = "https://download.db-ip.com/free/dbip-city-lite-{month:%Y-%m}.mmdb.gz"


def main(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    this_month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # At the start of a month the new file may not be out yet.
    for month in (this_month, (this_month - timedelta(days=1)).replace(day=1)):
        address = URL.format(month=month)
        request = urllib.request.Request(address, headers={"User-Agent": "mon-ecole-build"})  # noqa: S310
        try:
            with (
                urllib.request.urlopen(request, timeout=120) as answer,  # noqa: S310
                gzip.open(answer) as source,
                partial.open("wb") as out,
            ):
                shutil.copyfileobj(source, out)
        except (OSError, EOFError) as error:
            print(f"{address}: {error}", file=sys.stderr)
            partial.unlink(missing_ok=True)
            continue
        partial.replace(target)
        # The same month gives the same file, so an image layer does not change every day.
        os.utime(target, (month.timestamp(), month.timestamp()))
        print(f"{target}: {month:%Y-%m}, {target.stat().st_size // 1_000_000} MB")
        return
    print("WARNING: no location file; the audit log will not show places.", file=sys.stderr)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
