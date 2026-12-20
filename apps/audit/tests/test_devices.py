"""The device named in the audit log, from what a browser says about itself."""

import pytest

from apps.audit.devices import describe_device

CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/143.0.0.0 Mobile Safari/537.36"
)
CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/143.0.0.0 Safari/537.36"
)
MAC_SAFARI = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.5 Safari/605.1.15"
)


@pytest.mark.parametrize(
    ("user_agent", "hints", "expected"),
    [
        (
            CHROME_ANDROID,
            "platform=Android&version=14.0.0&model=SM-A145F",
            "Samsung SM-A145F · Android 14 · Chrome",
        ),
        (CHROME_ANDROID, "platform=Android&version=13&model=TECNO+KG5", "TECNO KG5 · Android 13 · Chrome"),
        # Chrome hides the model and always says "Android 10; K" here: better nothing than something wrong.
        (CHROME_ANDROID, "", "Android · Chrome"),
        (
            "Mozilla/5.0 (Linux; Android 12; Infinix X6816 Build/SP1A) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/99.0.4844.88 Mobile Safari/537.36",
            "",
            "Infinix X6816 · Android 12 · Chrome",
        ),
        (
            "Mozilla/5.0 (Android 13; Mobile; rv:140.0) Gecko/140.0 Firefox/140.0",
            "",
            "Android 13 · Firefox",
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
            "",
            "iPhone · iOS 17.5 · Safari",
        ),
        (MAC_SAFARI, "", "Mac · Safari"),
        (MAC_SAFARI, "model=iPad", "iPad · Safari"),
        (CHROME_WINDOWS, "platform=Windows&version=15.0.0", "Windows 11 · Chrome"),
        (CHROME_WINDOWS, "platform=Windows&version=10.0.0", "Windows 10 · Chrome"),
        (CHROME_WINDOWS + " Edg/143.0.0.0", "", "Windows · Edge"),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", "", "Linux · Firefox"),
        ("python-requests/2.34.2", "", "python-requests/2.34.2"),
        ("", "", ""),
    ],
)
def test_names_the_device(user_agent, hints, expected):
    assert describe_device(user_agent, hints) == expected


@pytest.mark.parametrize(
    "hints",
    ["%%%", "model=" + "A" * 5000, "model=<script>alert(1)</script>", "version=abc&model=%00%0A", "&&=;"],
)
def test_survives_anything_sent_as_a_hint(hints):
    label = describe_device(CHROME_ANDROID, hints)
    assert label.endswith("Android · Chrome")
    assert len(label) <= 150
    assert "<" not in label and "\n" not in label and "\x00" not in label
