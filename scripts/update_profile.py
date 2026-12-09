#!/usr/bin/env python3
"""Refresh public profile metrics; Python standard library only."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
USER = "HublotCheung"
# Explicitly requested by the profile owner; attribution is not authorship.
EXTRA_PROJECTS = {"HublotCheung/agile-sofl-toolchain": "JaredYe04"}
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


def collect_projects(repos, token):
    public = [r for r in repos if not r.get("private", False)]
    projects = {
        r["full_name"].lower(): r for r in public
        if not r.get("fork") and not r.get("archived")
        and r["name"].lower() != USER.lower()
    }
    unavailable = []
    for name in EXTRA_PROJECTS:
        if name.lower() in projects:
            continue
        try:
            repo = json.loads(fetch(f"https://api.github.com/repos/{name}", token))
        except HTTPError as error:
            if error.code != 404:
                raise
            unavailable.append(name)
            continue
        if not isinstance(repo, dict) or not isinstance(repo.get("full_name"), str):
            raise ValueError("Invalid project metadata; preserving previous statistics.")
        # Never publish private repository metadata via this public profile.
        if repo.get("private") or repo.get("archived"):
            unavailable.append(name)
            continue
        projects[repo["full_name"].lower()] = repo
    return public, list(projects.values()), unavailable


def collect_languages(projects, token):
    languages = Counter()
    for repo in projects:
        payload = json.loads(fetch(
            f'https://api.github.com/repos/{repo["full_name"]}/languages', token
        ))
        if not isinstance(payload, dict):
            raise ValueError("Invalid language response; preserving previous statistics.")
        for name, amount in payload.items():
            if not isinstance(name, str) or type(amount) is not int or amount < 0:
                raise ValueError("Invalid language byte count; preserving previous statistics.")
            languages[name] += amount
    return Counter({name: amount for name, amount in languages.items() if amount})


def language_items(languages):
    items = sorted(languages.items(), key=lambda item: (-item[1], item[0]))
    if len(items) > 6:
        items = items[:5] + [("其他语言", sum(n for _, n in items[5:]))]
    return items


def byte_size(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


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
    items = language_items(languages)
    total = sum(languages.values())
    body = text(28, 35, "编程语言分布", fg, 18, 'font-weight="600"')
    body += text(28, 59, "可采集项目 · GitHub Linguist 代码字节占比", muted, 12)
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
        body += text(572, y, f"{fraction:.1%} · {byte_size(count)}", muted, 12, 'text-anchor="end"')
    body += text(138, 163, byte_size(total), fg, 22, 'text-anchor="middle" font-weight="600"')
    body += text(138, 186, "code size", muted, 12, 'text-anchor="middle"')
    if not total:
        body += text(265, 153, "暂无可统计的语言数据", muted)
    return svg(600, 275, theme, "可采集项目的语言代码字节分布", body)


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


def generate(public, projects, unavailable, languages, calendar, now):
    # GitHub's public calendar is date based; retain its UTC day boundaries.
    today = now.astimezone(timezone.utc).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    missing = set(dates) - set(calendar)
    if missing:
        raise ValueError(f"Missing calendar dates: {sorted(missing)}; refusing to replace them with zero.")
    days = {day: calendar[day] for day in dates}
    week = list(days.values())[-7:]
    updated = now.astimezone(timezone(timedelta(hours=8))).strftime("%Y年%m月%d日 %H:%M (UTC+8)")
    total_bytes = sum(languages.values())
    project_count = len(projects) + len(unavailable)
    language_rows = []
    for name, amount in language_items(languages):
        label = name.replace("\n", " ").replace("\r", " ").replace("`", "")[:24]
        filled = round(amount / total_bytes * 20)
        language_rows.append(
            f"{label:<24} {byte_size(amount):>12}  "
            f'{"█" * filled}{"░" * (20 - filled)}  {amount / total_bytes:6.2%}'
        )
    language_text = "\n".join(language_rows) or "暂无 GitHub 可识别的语言数据。"
    unavailable_note = ""
    if unavailable:
        unavailable_note = (
            f"\n<sub>指定项目中有 {len(unavailable)} 个当前无法公开采集："
            + "、".join(escape(name) for name in unavailable)
            + "。它们仍计入统计项目总数，语言代码字节未纳入；不沿用旧值或填零。</sub>\n"
        )
    block = f"""### 📊 **过去七天我的开发活动**

```text
📝 最近七天 · GitHub 公开活动
🌱 贡献次数           {sum(week)} 次
📅 活跃天数           {sum(v > 0 for v in week)} / 7 天

📦 当前仓库与项目快照
📦 公开仓库           {len(public)} 个
🔎 统计项目           {project_count} 个（含指定项目）
📂 可采集项目         {len(projects)} 个
💾 可读代码体积       {byte_size(total_bytes)}
```

<sub>最近七天：{dates[-7]} 至 {dates[-1]}（UTC，含今天）。贡献包含提交、PR、Issue 等，不等同于提交次数；仓库、项目与代码体积为本次采集的当前快照。</sub>
{unavailable_note}

### 📊 **编程语言占比**

```text
💬 当前项目语言 · 代码体积 / 占比
{language_text}
```

{picture("languages", "可采集项目的语言代码字节分布", 600)}

<sub>汇总各可采集项目默认分支的 GitHub Linguist 语言字节数；不是代码行数或编程时长。自动纳入新增的公开非 Fork、非归档项目，排除主页仓库，并包含明确指定的参考项目。</sub>

### 📊 **主页浏览量**

![Profile Views](https://komarev.com/ghpvc/?username={USER}&style=flat&color=blue)

<sub>累计浏览参考值，包含重复访问，不代表独立访客人数。</sub>

📈 **过去 30 天贡献趋势**

{picture("contributions", "过去三十天 GitHub 贡献趋势", 900)}
"""
    if (ROOT / "images/snake-light.svg").exists() and (ROOT / "images/snake-dark.svg").exists():
        block += f'\n{picture("snake", "GitHub 贡献贪吃蛇动画", 900)}\n'
    block += (
        f"\n---\n\n**最后更新**：{updated}\n\n"
        "<sub>每小时第 23 分钟计划自动采集，也支持手动刷新及主页源码变更触发。"
        "GitHub 数据缓存、图片缓存和任务排队可能造成延迟；采集失败时保留上次成功结果。</sub>\n"
    )
    readme_path = ROOT / "README.md"
    original = readme_path.read_text(encoding="utf-8")
    start, end = "<!-- PROFILE:START -->", "<!-- PROFILE:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError("README must contain exactly one ordered PROFILE marker pair.")
    result = original.split(start)[0] + start + "\n" + block + end + original.split(end)[1]
    assets = ROOT / "images"
    assets.mkdir(exist_ok=True)
    rendered = {}
    for theme in THEMES:
        rendered[f"languages-{theme}.svg"] = language_chart(languages, theme)
        rendered[f"contributions-{theme}.svg"] = trend_chart(days, theme)
    for name, content in rendered.items():
        (assets / name).write_text(content, encoding="utf-8")
    readme_path.write_text(result, encoding="utf-8")
    print(
        f"Updated profile: {len(public)} public repositories; "
        f"{len(projects)}/{project_count} readable projects; "
        f"{total_bytes} language bytes; {sum(week)} contributions over 7 days."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, help="Use a verified local public repository snapshot.")
    parser.add_argument("--calendar", type=Path, help="Use a previously fetched public calendar HTML.")
    args = parser.parse_args()
    token = os.environ.get("GH_TOKEN")
    repos = json.loads(args.repositories.read_text()) if args.repositories else collect_repositories(token)
    public, projects, unavailable = collect_projects(repos, token)
    languages = collect_languages(projects, token)
    markup = args.calendar.read_text() if args.calendar else fetch(f"https://github.com/users/{USER}/contributions")
    calendar = CalendarParser()
    calendar.feed(markup)
    generate(public, projects, unavailable, languages, calendar.days(), datetime.now(timezone.utc))


if __name__ == "__main__":
    main()
