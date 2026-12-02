#!/usr/bin/env python3
"""Publish only weekly durations and language totals from WakaTime."""

import base64
from datetime import datetime, timezone
from html import escape
import json
import math
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
URL = "https://api.wakatime.com/api/v1/users/current/stats/last_7_days"


def seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Missing or invalid activity duration.")
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid activity duration.")
    return float(value)


def duration(value):
    minutes = int(seconds(value) // 60)
    if value and not minutes:
        return "不足 1 分钟"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 小时 {minutes} 分钟" if hours else f"{minutes} 分钟"


def safe_text(value):
    return escape(str(value)).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def render(payload, now):
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("is_up_to_date") is not True:
        raise ValueError("WakaTime is still calculating; previous statistics were preserved.")
    total = seconds(data.get("total_seconds_including_other_language"))
    average = seconds(data.get("daily_average_including_other_language"))
    languages = data.get("languages")
    if not isinstance(languages, list):
        raise ValueError("Language statistics are not available.")
    rows = []
    for item in languages:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("Invalid language statistics.")
        amount = seconds(item.get("total_seconds"))
        if amount:
            rows.append((item["name"], amount))
    if total > 0 and not rows:
        raise ValueError("Activity exists but language statistics are unavailable.")
    if abs(sum(value for _, value in rows) - total) > max(1, total * 0.01):
        raise ValueError("Incomplete language totals; previous statistics were preserved.")
    zone_name = data.get("timezone")
    if not isinstance(zone_name, str):
        raise ValueError("Missing WakaTime time zone.")
    zone = ZoneInfo(zone_name)
    start = datetime.fromisoformat(data["start"].replace("Z", "+00:00")).astimezone(zone)
    end = datetime.fromisoformat(data["end"].replace("Z", "+00:00")).astimezone(zone)
    # WakaTime supplies the period; it normally excludes today for last_7_days.
    note = "包含今天" if data.get("is_including_today") else "不含今天"
    period = f"{start:%Y-%m-%d} — {end:%Y-%m-%d} · {safe_text(zone_name)} · {note}"
    block = f"""<p align="center">
  <b>{duration(total)}</b> 的编程记录 &nbsp; · &nbsp; 日均 <b>{duration(average)}</b>
</p>

"""
    if not total:
        block += "🌱 已连接 WakaTime，这个统计周期还没有编程记录。慢慢积累，从下一次练习开始。\n"
    else:
        rows.sort(key=lambda item: (-item[1], item[0]))
        if len(rows) > 6:
            rows = rows[:5] + [("其他语言（合计）", sum(value for _, value in rows[5:]))]
        block += "| 语言 | 时间 | 占比 |\n| :--- | ---: | ---: |\n"
        for name, amount in rows:
            block += f"| {safe_text(name)} | {duration(amount)} | {amount / total:.1%} |\n"
    block += f"""
<sub>{period}。来源：WakaTime 的编辑器活动记录，包含 Other，不等同于电脑使用时长。</sub>

<sub>同步于 {now.astimezone(timezone.utc):%Y-%m-%d %H:%M UTC}</sub>
"""
    return block


def replace_block(original, block):
    start, end = "<!-- WAKATIME:START -->", "<!-- WAKATIME:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError("README must contain exactly one ordered WAKATIME marker pair.")
    return original.split(start)[0] + start + "\n" + block + end + original.split(end)[1]


def main():
    key = os.environ.get("WAKATIME_API_KEY", "").strip()
    if not key:
        print("WAKATIME_API_KEY is not configured; preserving the existing section.")
        return
    # Credentials stay in an HTTPS header, never in URLs, output or generated files.
    auth = base64.b64encode(key.encode()).decode()
    request = Request(URL, headers={
        "Authorization": f"Basic {auth}",
        "Accept": "application/json",
        "User-Agent": "HublotCheung-profile",
    })
    try:
        with urlopen(request, timeout=45) as response:
            if response.status == 202:
                print("::warning::WakaTime is calculating. Previous statistics were preserved.")
                return
            payload = json.load(response)
        block = render(payload, datetime.now(timezone.utc))
        path = ROOT / "README.md"
        original = path.read_text(encoding="utf-8")
        path.write_text(replace_block(original, block), encoding="utf-8")
    except HTTPError as error:
        print(f"::warning::WakaTime returned HTTP {error.code}; previous statistics were preserved.")
        sys.exit(1)
    except (URLError, TimeoutError, ValueError, KeyError, TypeError, OSError):
        # Do not print remote payloads: they may include private project information.
        print("::warning::WakaTime data is unavailable or incomplete; previous statistics were preserved.")
        sys.exit(1)
    print("Updated WakaTime durations and language totals.")


if __name__ == "__main__":
    main()
