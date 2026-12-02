#!/usr/bin/env python3
"""Refresh public profile metrics; Python standard library only."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
USER = "HublotCheung"
COLORS = ["#3b82f6", "#14b8a6", "#f59e0b", "#a78bfa", "#f472b6", "#94a3b8"]
THEMES = {
    "light": ("#ffffff", "#1f2937", "#64748b", "#e2e8f0"),
    "dark": ("#0d1117", "#e6edf3", "#919bab", "#30363d"),
}


def fetch(url, token=None):
    headers = {"User-Agent": f"{USER}-profile", "Accept-Language": "en"}
    if token:
        headers.update(Authorization=f"Bearer {token}", Accept="application/vnd.github+json")
    with urlopen(Request(url, headers=headers), timeout=45) as response:
        return response.read().decode("utf-8")


class CalendarParser(HTMLParser):
    """Join GitHub's dated calendar cells to their exact-count tooltips."""

    def __init__(self):
        super().__init__()
        self.cells = {}
        self.counts = {}
        self.target = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "td" and attrs.get("data-date"):
            self.cells[attrs["id"]] = attrs["data-date"]
        if tag == "tool-tip":
            self.target = attrs.get("for")
            self.parts = []

    def handle_data(self, value):
        if self.target:
            self.parts.append(value)

    def handle_endtag(self, tag):
        if tag == "tool-tip" and self.target:
            match = re.match(r"(No|[\d,]+) contributions?\b", "".join(self.parts).strip())
            if match:
                value = match.group(1)
                self.counts[self.target] = 0 if value == "No" else int(value.replace(",", ""))
            self.target = None

    def days(self):
        if not self.cells or any(key not in self.counts for key in self.cells):
            raise ValueError("GitHub calendar markup changed or contains missing counts; preserving existing files.")
        return dict(sorted((day, self.counts[key]) for key, day in self.cells.items()))


def collect_repositories(token):
    repos = []
    page = 1
    while True:
        batch = json.loads(fetch(
            f"https://api.github.com/users/{USER}/repos?type=owner&per_page=100&page={page}",
            token,
        ))
        if not isinstance(batch, list):
            raise ValueError("Unexpected repository API response.")
        repos.extend(batch)
        if len(batch) < 100:
            return repos
        page += 1


def text(x, y, value, color, size=14, extra=""):
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" {extra}>{escape(str(value))}</text>'


def svg(width, height, theme, title, body):
    bg, fg, muted, border = THEMES[theme]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">'
        f'<title id="title">{escape(title)}</title>'
        f'<rect x=".5" y=".5" width="{width-1}" height="{height-1}" rx="12" fill="{bg}" stroke="{border}"/>'
        '<g font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Arial,PingFang SC,Microsoft YaHei,sans-serif">'
        f'{body}</g></svg>\n'
    )


def language_chart(languages, theme):
    _, fg, muted, border = THEMES[theme]
    items = sorted(languages.items(), key=lambda item: (-item[1], item[0]))
    if len(items) > 6:
        items = items[:5] + [("Other", sum(n for _, n in items[5:]))]
    total = sum(languages.values())
    body = text(28, 35, "编程语言分布", fg, 18, 'font-weight="600"')
    body += text(28, 59, "公开原创仓库 · 按主要语言计数", muted, 12)
    body += f'<circle cx="138" cy="163" r="65" fill="none" stroke="{border}" stroke-width="25"/>'
    offset = 0
    for i, (name, count) in enumerate(items):
        fraction = count / total
        perimeter = 2 * math.pi * 65
        body += (
            f'<circle cx="138" cy="163" r="65" fill="none" stroke="{COLORS[i]}" stroke-width="25" '
            f'stroke-dasharray="{fraction*perimeter:.3f} {perimeter:.3f}" '
            f'stroke-dashoffset="{-offset*perimeter:.3f}" transform="rotate(-90 138 163)"/>'
        )
        offset += fraction
        y = 105 + i * 27
        body += f'<circle cx="267" cy="{y-5}" r="5" fill="{COLORS[i]}"/>'
        body += text(282, y, name, fg)
        body += text(555, y, f"{fraction:.1%} · {count}", muted, 13, 'text-anchor="end"')
    body += text(138, 163, total, fg, 30, 'text-anchor="middle" font-weight="600"')
    body += text(138, 186, "repositories", muted, 12, 'text-anchor="middle"')
    if not total:
        body += text(265, 153, "暂无可统计的语言数据", muted)
    return svg(600, 275, theme, "公开原创仓库的主要语言分布", body)


def trend_chart(days, theme):
    _, fg, muted, border = THEMES[theme]
    width, height = 900, 270
    peak = max(4, max(days.values(), default=0))
    peak = int(math.ceil(peak / 4) * 4)
    body = text(28, 36, "过去 30 天贡献趋势", fg, 18, 'font-weight="600"')
    body += text(28, 59, "GitHub 公开贡献日历 · 包括提交、PR、Issue 等贡献", muted, 12)
    for i in range(5):
        y = 214 - i * 32
        body += f'<path d="M 55 {y} H 870" stroke="{border}"/>'
        body += text(43, y + 4, peak * i // 4, muted, 11, 'text-anchor="end"')
    points = []
    for i, (day, count) in enumerate(days.items()):
        x, y = 62 + i * (795 / 29), 214 - count / peak * 128
        points.append(f"{x:.2f},{y:.2f}")
        body += f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.2" fill="#3b82f6"><title>{day}: {count}</title></circle>'
        if i in (0, 7, 14, 21, 29):
            body += text(round(x, 2), 237, day[5:], muted, 11, 'text-anchor="middle"')
    body += f'<polyline points="{" ".join(points)}" fill="none" stroke="#3b82f6" stroke-width="2.5" stroke-linejoin="round"/>'
    return svg(width, height, theme, "过去三十天 GitHub 贡献趋势", body)


def picture(stem, alt, width):
    return (
        '<picture>\n'
        f'  <source media="(prefers-color-scheme: dark)" srcset="images/{stem}-dark.svg">\n'
        f'  <img src="images/{stem}-light.svg" alt="{alt}" width="{width}">\n'
        '</picture>'
    )


def generate(repos, calendar, now):
    # GitHub's public calendar is date based; retain its UTC day boundaries.
    today = now.astimezone(timezone.utc).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    missing = set(dates) - set(calendar)
    if missing:
        raise ValueError(f"Missing calendar dates: {sorted(missing)}; refusing to replace them with zero.")
    days = {day: calendar[day] for day in dates}
    week = list(days.values())[-7:]
    public = [r for r in repos if not r.get("private", False)]
    source = [r for r in public if not r.get("fork") and not r.get("archived") and r["name"].lower() != USER.lower()]
    languages = Counter(r["language"] for r in source if r.get("language"))
    updated = now.astimezone(timezone(timedelta(hours=8))).strftime("%Y年%m月%d日 %H:%M (UTC+8)")
    block = f"""### 📊 **过去七天我的 GitHub 活动**

```text
🌱 贡献次数           {sum(week)} 次
📅 活跃天数           {sum(v > 0 for v in week)} / 7 天
📦 公开仓库           {len(public)} 个
🔎 原创项目仓库       {len(source)} 个
```

<sub>最近七天：{dates[-7]} 至 {dates[-1]}（UTC，含今天）。贡献数来自 GitHub 公开日历；仓库数为当前总量。</sub>

### 📊 **编程语言占比**

{picture("languages", "公开原创仓库的主要语言分布", 600)}

<sub>按各公开原创项目的主要语言计数，排除 Fork、归档仓库和主页仓库；不代表代码量或编程时长。</sub>

### 👀 **主页浏览量**

![Profile Views](https://komarev.com/ghpvc/?username={USER}&style=flat&color=blue)

### 📈 **过去 30 天贡献趋势**

{picture("contributions", "过去三十天 GitHub 贡献趋势", 900)}
"""
    if (ROOT / "images/snake-light.svg").exists() and (ROOT / "images/snake-dark.svg").exists():
        block += f'\n### 🐍 **让每一次贡献留下轨迹**\n\n{picture("snake", "GitHub 贡献贪吃蛇动画", 900)}\n'
    block += f"\n---\n\n**最后更新**：{updated}\n"
    readme_path = ROOT / "README.md"
    original = readme_path.read_text(encoding="utf-8")
    start, end = "<!-- PROFILE:START -->", "<!-- PROFILE:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError("README must contain exactly one ordered PROFILE marker pair.")
    result = original.split(start)[0] + start + "\n" + block + end + original.split(end)[1]
    assets = ROOT / "images"
    assets.mkdir(exist_ok=True)
    for theme in THEMES:
        (assets / f"languages-{theme}.svg").write_text(language_chart(languages, theme), encoding="utf-8")
        (assets / f"contributions-{theme}.svg").write_text(trend_chart(days, theme), encoding="utf-8")
    readme_path.write_text(result, encoding="utf-8")
    print(f"Updated profile: {len(public)} public repositories; {sum(week)} contributions over 7 days.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, help="Use a verified local public repository snapshot.")
    parser.add_argument("--calendar", type=Path, help="Use a previously fetched public calendar HTML.")
    args = parser.parse_args()
    repos = json.loads(args.repositories.read_text()) if args.repositories else collect_repositories(os.environ.get("GH_TOKEN"))
    markup = args.calendar.read_text() if args.calendar else fetch(f"https://github.com/users/{USER}/contributions")
    calendar = CalendarParser()
    calendar.feed(markup)
    generate(repos, calendar.days(), datetime.now(timezone.utc))


if __name__ == "__main__":
    main()
