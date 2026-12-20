"""Which device did it: the model, the system and the browser, from what the browser says about itself.

A website never learns the personal name of a device ("Fatou's phone"). Recent browsers also leave the model out
of the User-Agent: the site asks for it and sends it along in the X-Device header. iPhones never give theirs.
"""

import re
from urllib.parse import parse_qsl

MAX_LENGTH = 150

# First match wins: most browsers also claim to be Chrome and Safari.
BROWSERS = [
    ("Edge", r"\bEdg(?:e|A|iOS)?/"),
    ("Opera", r"\bOPR/|\bOpera\b"),
    ("Samsung Internet", r"\bSamsungBrowser/"),
    ("Firefox", r"\b(?:Firefox|FxiOS)/"),
    ("Chrome", r"\b(?:Chrome|CriOS|Chromium)/"),
    ("Safari", r"\bSafari/"),
]
_MODEL = re.compile(r"[\w .()+/-]{2,60}")
# "K" is what Chrome puts in place of the real model, next to a version that is always 10.
_ANDROID = re.compile(r"Android (\d+)[\d.]*; (?!K\)|K;|Mobile|Tablet)([^;)]+?)(?: Build/[^;)]*)?[;)]")


def _hints(raw: str) -> dict[str, str]:
    try:
        pairs = dict(parse_qsl(raw[:300], max_num_fields=8))
    except ValueError:
        return {}
    return {key: value.strip() for key, value in pairs.items()}


def _major(version: str) -> str:
    match = re.match(r"\d{1,3}", version)
    return match.group() if match else ""


def _model(name: str) -> str:
    if not _MODEL.fullmatch(name):
        return ""
    return f"Samsung {name}" if re.match(r"(SM|GT)-", name) else name


def _android(user_agent: str, hints: dict[str, str]) -> list[str]:
    known = _ANDROID.search(user_agent)
    model = _model(hints.get("model", "")) or (_model(known.group(2).strip()) if known else "")
    version = _major(hints.get("version", "")) or (known.group(1) if known else "")
    if not version and "Android 10; K" not in user_agent:
        version = _major(user_agent.partition("Android ")[2])
    return [model, f"Android {version}".strip()]


def _system(user_agent: str, hints: dict[str, str]) -> list[str]:
    if "Android" in user_agent:
        return _android(user_agent, hints)
    apple = re.search(r"\b(iPhone|iPad|iPod).*? OS (\d+)(?:_(\d+))?", user_agent)
    if apple:
        version = ".".join(filter(None, [apple.group(2), apple.group(3)]))
        return [apple.group(1), f"iOS {version}" if apple.group(1) != "iPad" else f"iPadOS {version}"]
    if "Macintosh" in user_agent:
        # An iPad presents itself as a Mac; the site can tell by the touch screen.
        return ["iPad" if hints.get("model") == "iPad" else "Mac"]
    if "Windows" in user_agent:
        # Windows 11 still calls itself "NT 10.0"; the version the site asks for is 13 or more.
        version = _major(hints.get("version", ""))
        return [
            f"Windows {11 if int(version) >= 13 else 10}" if version and int(version) >= 10 else "Windows"
        ]
    if "CrOS" in user_agent:
        return ["Chromebook"]
    if "Linux" in user_agent:
        return ["Linux"]
    return []


def describe_device(user_agent: str, hints: str = "") -> str:
    """ "Samsung SM-A145F · Android 14 · Chrome", with whatever is known; empty when nothing is."""
    system = _system(user_agent, _hints(hints))
    if not system:
        return (user_agent.split() or [""])[0][:MAX_LENGTH]
    browser = next((name for name, pattern in BROWSERS if re.search(pattern, user_agent)), "")
    return " · ".join(filter(None, [*system, browser]))[:MAX_LENGTH]
