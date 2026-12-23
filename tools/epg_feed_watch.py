#!/usr/bin/env python3
"""Daily check of the guide (EPG) files that TV Studio One and TV Studio USA download.

Reads tools/epg_feeds.json and, for each feed, downloads it and counts channels, programmes
and how many days ahead it reaches. A feed is reported when it:
  - can't be downloaded (404, timeout) or isn't valid XMLTV,
  - has no programmes, or reaches fewer days ahead than its minimum,
  - has under half the programmes, channels or days ahead it had at the last good check.
For epgshare01 files it also reads the site's file list, so a report can say which
numbered file to switch to (e.g. "BE1 is gone; BE2 exists"), and it notes when a
country gains a new numbered file the apps don't use.

Writes report.md, writes baseline.json (carried between runs by the workflow's cache)
and sets problems=true|false in $GITHUB_OUTPUT. Standard library only.
"""
import datetime as dt
import gzip
import io
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "epg_feeds.json")
BASELINE = os.environ.get("EPG_BASELINE", "baseline.json")
REPORT = os.environ.get("EPG_REPORT", "report.md")
INDEX_URL = "https://epgshare01.online/epgshare01/"
UA = "graphe.one EPG feed watch (+https://graphe.one)"


def fetch(url, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def parse_time(s):
    s = s.strip()
    base = dt.datetime.strptime(s[:14], "%Y%m%d%H%M%S")
    m = re.search(r"([+-])(\d{2})(\d{2})$", s)
    if m:
        off = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        base = base - off if m.group(1) == "+" else base + off
    return base.replace(tzinfo=dt.timezone.utc)


def measure(data):
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    channels, programmes, latest = set(), 0, None
    for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
        if el.tag == "programme":
            programmes += 1
            channels.add(el.get("channel"))
            stop = el.get("stop") or el.get("start")
            if stop:
                try:
                    t = parse_time(stop)
                    latest = t if latest is None or t > latest else latest
                except ValueError:
                    pass
            el.clear()
        elif el.tag == "channel":
            el.clear()
    now = dt.datetime.now(dt.timezone.utc)
    days = round((latest - now).total_seconds() / 86400, 1) if latest else 0.0
    return {"channels": len(channels), "programmes": programmes, "daysAhead": days}


def epgshare_index():
    try:
        _, html = fetch(INDEX_URL, timeout=60)
    except Exception as e:  # the check still runs; it just can't suggest alternatives
        print(f"index unavailable: {e}", file=sys.stderr)
        return None
    stems = set(re.findall(r"epg_ripper_([A-Z]{2}\d+)\.xml\.gz", html.decode("utf-8", "ignore")))
    return stems


def main():
    cfg = json.load(open(CONFIG, encoding="utf-8"))
    default_min = cfg.get("defaultMinDays", 2)
    try:
        baseline = json.load(open(BASELINE, encoding="utf-8"))
    except (OSError, ValueError):
        baseline = {}
    index = epgshare_index()

    problems, notes, rows, new_baseline = [], [], [], dict(baseline)
    for f in cfg["feeds"]:
        name, url = f["name"], f["url"]
        apps = ", ".join(f.get("apps", []))
        min_days = f.get("minDays", default_min)
        try:
            status, data = fetch(url)
            m = measure(data)
        except Exception as e:
            reason = getattr(e, "code", None) and f"HTTP {e.code}" or type(e).__name__
            msg = f"**{name}** ({apps}): can't be downloaded or read ({reason}). `{url}`"
            cc = f.get("epgshare")
            if cc and index is not None:
                others = sorted(s for s in index if s[:2] == cc and s != f.get("stem"))
                msg += (f" epgshare01 now has: {', '.join(others)}." if others
                        else f" epgshare01 has no {cc} file at all now.")
            problems.append(msg)
            rows.append(f"| {name} | failed ({reason}) | | | |")
            continue

        issues = []
        if m["programmes"] == 0:
            issues.append("no programmes")
        if m["daysAhead"] < min_days:
            issues.append(f"only {m['daysAhead']} days ahead (minimum {min_days})")
        last = baseline.get(url)
        if last:
            for k in ("programmes", "channels"):
                if last.get(k) and m[k] < last[k] * 0.5:
                    issues.append(f"{k} fell from {last[k]:,} to {m[k]:,}")
            if last.get("daysAhead", 0) >= 2 and m["daysAhead"] < last["daysAhead"] * 0.5:
                issues.append(f"days ahead fell from {last['daysAhead']} to {m['daysAhead']}")
        if issues:
            problems.append(f"**{name}** ({apps}): " + "; ".join(issues) + f". `{url}`")
        else:
            new_baseline[url] = m  # only a healthy result becomes the new baseline
        rows.append(f"| {name} | {'problem' if issues else 'OK'} | {m['channels']:,} | "
                    f"{m['programmes']:,} | {m['daysAhead']} |")

    if index is not None:
        used = {f.get("stem") for f in cfg["feeds"] if f.get("stem")}
        for f in cfg["feeds"]:
            cc, stem = f.get("epgshare"), f.get("stem")
            if not cc:
                continue
            newer = sorted(s for s in index if s[:2] == cc and s not in used)
            if newer:
                notes.append(f"{f['name']}: the apps use {stem}, and epgshare01 also has {', '.join(newer)}.")

    today = dt.date.today().isoformat()
    out = [f"EPG feed watch, {today}: {len(cfg['feeds'])} feeds checked, "
           f"{len(problems)} with problems.", ""]
    if problems:
        out += ["## Problems", ""] + [f"- {p}" for p in problems] + [""]
    if notes:
        out += ["## Worth knowing (no action needed yet)", ""] + [f"- {n}" for n in notes] + [""]
    out += ["## All feeds", "", "| Feed | State | Channels | Programmes | Days ahead |",
            "|---|---|---|---|---|"] + rows + [""]
    open(REPORT, "w", encoding="utf-8").write("\n".join(out))
    json.dump(new_baseline, open(BASELINE, "w", encoding="utf-8"), indent=1)

    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as fh:
            fh.write(f"problems={'true' if problems else 'false'}\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
