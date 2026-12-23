#!/usr/bin/env python3
"""Daily health check for TV Studio One / USA EPG feeds (see tools/epg_feeds.json)."""

from __future__ import annotations

import gzip
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
FEEDS_PATH = TOOLS / "epg_feeds.json"
DEFAULT_CACHE = TOOLS / ".epg_feed_watch_last_good.json"
EPGSHARE_INDEX = "https://epgshare01.online/epgshare01/"
XMLTV_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})")
RIPPER_RE = re.compile(r"epg_ripper_([A-Z0-9]+)\.xml\.gz")

# Feeds the apps do not download but are worth noting when they appear on epgshare01.
WATCH_UNUSED_EPGSHARE = ("RO2", "TR3", "IN2", "IN4")


@dataclass
class FeedMetrics:
    programmes: int
    channels: int
    days_ahead: float

    def as_dict(self) -> dict:
        return {
            "programmes": self.programmes,
            "channels": self.channels,
            "days_ahead": round(self.days_ahead, 2),
        }


@dataclass
class FeedResult:
    feed_id: str
    label: str
    ok: bool
    problems: list[str]
    metrics: FeedMetrics | None
    notes: list[str]


def parse_xmltv_time(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip().split()[0]
    m = XMLTV_RE.match(raw)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups())
    return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)


def gunzip_if_needed(data: bytes) -> bytes:
    if len(data) >= 2 and data[0] == 0x1F and data[1] == 0x8B:
        return gzip.decompress(data)
    return data


def analyse_xmltv(data: bytes) -> FeedMetrics:
    root = ET.fromstring(data)
    channels = {el.attrib.get("id", "") for el in root.findall("channel") if el.attrib.get("id")}
    programmes = root.findall("programme")
    now = datetime.now(timezone.utc)
    latest: datetime | None = None
    for prog in programmes:
        stop = parse_xmltv_time(prog.attrib.get("stop"))
        if stop and (latest is None or stop > latest):
            latest = stop
    days_ahead = 0.0
    if latest:
        days_ahead = max(0.0, (latest - now).total_seconds() / 86400.0)
    return FeedMetrics(programmes=len(programmes), channels=len(channels), days_ahead=days_ahead)


def fetch_bytes(url: str, timeout: int = 120) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "graphe-epg-feed-watch/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        code = getattr(resp, "status", 200) or 200
        return code, resp.read()


def epgshare_index_stems() -> set[str]:
    try:
        _, body = fetch_bytes(EPGSHARE_INDEX, timeout=60)
    except Exception:
        return set()
    return set(RIPPER_RE.findall(body.decode("utf-8", errors="replace")))


def numbered_stems_for_prefix(prefix: str, index: set[str]) -> list[str]:
    out = []
    for stem in index:
        if not stem.startswith(prefix):
            continue
        suffix = stem[len(prefix) :]
        if suffix.isdigit():
            out.append(stem)
    return sorted(out)


def regression(old: dict, new: FeedMetrics) -> list[str]:
    problems: list[str] = []
    for key, cur in new.as_dict().items():
        prev = old.get(key)
        if prev is None:
            continue
        if isinstance(prev, (int, float)) and cur < prev * 0.5:
            problems.append(f"{key} dropped to {cur} (was {prev})")
    return problems


def check_feed(entry: dict, cache: dict, index: set[str]) -> FeedResult:
    feed_id = entry["id"]
    label = entry["label"]
    url = entry["url"]
    min_bytes = int(entry.get("min_bytes", 10_000))
    min_days = float(entry.get("min_days_ahead", 1))
    prefix = entry.get("epgshare_country_prefix")
    problems: list[str] = []
    notes: list[str] = []

    try:
        code, raw = fetch_bytes(url)
    except urllib.error.HTTPError as exc:
        code = exc.code
        raw = b""
        if code == 404 and prefix:
            alt = numbered_stems_for_prefix(prefix, index)
            problems.append(f"HTTP 404 for {label}")
            if alt:
                problems.append(f"epgshare01 now has: {', '.join(alt)}")
            else:
                problems.append("no numbered epgshare01 ripper found for this country prefix")
        else:
            problems.append(f"HTTP {code} for {label}")
        return FeedResult(feed_id, label, False, problems, None, notes)
    except Exception as exc:
        problems.append(f"download failed: {exc}")
        return FeedResult(feed_id, label, False, problems, None, notes)

    if code != 200:
        problems.append(f"HTTP {code}")
        return FeedResult(feed_id, label, False, problems, None, notes)

    if len(raw) < min_bytes:
        problems.append(f"payload too small ({len(raw)} B, need {min_bytes})")

    try:
        xml = gunzip_if_needed(raw)
        metrics = analyse_xmltv(xml)
    except Exception as exc:
        problems.append(f"unreadable XMLTV: {exc}")
        return FeedResult(feed_id, label, False, problems, None, notes)

    if metrics.programmes == 0:
        problems.append("no programmes")
    if metrics.days_ahead < min_days:
        problems.append(f"only {metrics.days_ahead:.1f} days ahead (need {min_days})")

    prev = cache.get(feed_id)
    if prev:
        problems.extend(regression(prev, metrics))

    ok = not problems
    return FeedResult(feed_id, label, ok, problems, metrics, notes)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    if not FEEDS_PATH.is_file():
        print(f"Missing {FEEDS_PATH}", file=sys.stderr)
        return 2

    cache_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CACHE
    config = load_json(FEEDS_PATH)
    feeds = config.get("feeds", [])
    cache = load_json(cache_path) if cache_path.is_file() else {}

    index = epgshare_index_stems()
    results = [check_feed(f, cache, index) for f in feeds]

    ok_count = sum(1 for r in results if r.ok)
    fail_count = len(results) - ok_count
    print(f"EPG feed watch: {ok_count}/{len(results)} healthy, {fail_count} failing\n")

    new_cache = dict(cache)
    for r in results:
        status = "OK" if r.ok else "FAIL"
        line = f"[{status}] {r.label} ({r.feed_id})"
        if r.metrics:
            m = r.metrics
            line += f" — {m.programmes} programmes, {m.channels} channels, {m.days_ahead:.1f}d ahead"
        print(line)
        for p in r.problems:
            print(f"    ! {p}")
        for n in r.notes:
            print(f"    · {n}")
        if r.ok and r.metrics:
            new_cache[r.feed_id] = r.metrics.as_dict()

    cache_path.write_text(json.dumps(new_cache, indent=2) + "\n", encoding="utf-8")
    print(f"\nCache updated: {cache_path}")

    for unused in WATCH_UNUSED_EPGSHARE:
        if unused in index:
            print(f"· epgshare01 lists {unused}.xml.gz but no app uses it yet")

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())