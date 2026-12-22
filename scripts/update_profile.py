#!/usr/bin/env python3
"""Refresh aggregate metrics for all owned repositories without exposing private names."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
USER = "HublotCheung"
PROJECT_LABELS = {
    "steel-frontier": "Steel Frontier · 钢铁前线",
    "iron-veil": "IRON VEIL",
    "cinderwake": "CINDERWAKE · 烬醒",
}
COLORS = ["#7ce9f5", "#b7a6ff", "#efa6d0", "#9dc8f0", "#bbddc5", "#a4aec6"]
THEMES = {
    "light": ("#111114", "#7ce9f5", "#b7bbce", "#29292e"),
    "dark": ("#111114", "#7ce9f5", "#b7bbce", "#29292e"),
}


def fetch(url, token=None, payload=None):
    headers = {
        "User-Agent": f"{USER}-profile", "Accept-Language": "en",
        "Cache-Control": "no-cache",
    }
    if token and url.startswith("https://api.github.com/"):
        headers.update(Authorization=f"Bearer {token}", Accept="application/vnd.github+json")
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    for attempt in range(3):
        try:
            with urlopen(Request(url, data=data, headers=headers), timeout=30) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(attempt + 1)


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
    if not token:
        raise ValueError("PROFILE_READ_TOKEN is required for all-repository statistics.")
    identity = json.loads(fetch("https://api.github.com/user", token))
    if identity.get("login", "").lower() != USER.lower():
        raise ValueError("The repository read token must belong to the profile owner.")
    repos = []
    page = 1
    while True:
        batch = json.loads(fetch(
            f"https://api.github.com/user/repos?affiliation=owner&visibility=all&per_page=100&page={page}",
            token,
        ))
        if not isinstance(batch, list):
            raise ValueError("Unexpected repository API response.")
        if any(not isinstance(r, dict) or not isinstance(r.get("private"), bool)
               or not isinstance(r.get("name"), str) or not isinstance(r.get("full_name"), str)
               for r in batch):
            raise ValueError("Incomplete repository metadata; retaining the last snapshot.")
        repos.extend(batch)
        if len(batch) < 100:
            return repos
        page += 1


def collect_projects(repos, token):
    public = [r for r in repos if not r.get("private", False)]
    projects = {
        r["full_name"].lower(): r for r in repos
        if r["name"].lower() != USER.lower()
        and r["full_name"].split("/")[0].lower() == USER.lower()
    }
    return public, list(projects.values()), []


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


def collect_calendar(token, now):
    today = now.astimezone(timezone.utc).date()
    start = (today - timedelta(days=29)).isoformat() + "T00:00:00Z"
    end = now.astimezone(timezone.utc).isoformat()
    query = """query($login:String!,$from:DateTime!,$to:DateTime!) {
      user(login:$login) {
        contributionsCollection(from:$from,to:$to) {
          contributionCalendar {
            weeks { contributionDays { date contributionCount } }
          }
        }
      }
    }"""
    response = json.loads(fetch(
        "https://api.github.com/graphql", token,
        {"query": query, "variables": {"login": USER, "from": start, "to": end}},
    ))
    if response.get("errors"):
        raise ValueError("Unable to read authenticated contribution statistics.")
    try:
        weeks = response["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        days = {}
        for week in weeks:
            for day in week["contributionDays"]:
                if type(day["contributionCount"]) is not int or day["contributionCount"] < 0:
                    raise ValueError("Invalid contribution count.")
                days[day["date"]] = day["contributionCount"]
        return days
    except (KeyError, TypeError):
        raise ValueError("Incomplete contribution statistics; retaining the last snapshot.") from None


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
        f'<rect width="{width}" height="{height}" rx="22" fill="{bg}"/>'
        '<g font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Arial,PingFang SC,Microsoft YaHei,sans-serif">'
        f'{body}</g></svg>\n'
    )


def language_chart(languages, theme):
    _, fg, muted, border = THEMES[theme]
    items = language_items(languages)
    total = sum(languages.values())
    body = text(28, 35, "编程语言", fg, 18, 'font-weight="600"')
    body += text(28, 59, "全部项目 · GitHub Linguist 代码字节占比", muted, 12)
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
        body += text(282, y, name, COLORS[i])
        body += text(572, y, f"{fraction:.1%} · {byte_size(count)}", COLORS[i], 12, 'text-anchor="end"')
    body += text(138, 163, byte_size(total), fg, 22, 'text-anchor="middle" font-weight="600"')
    body += text(138, 186, "code size", muted, 12, 'text-anchor="middle"')
    if not total:
        body += text(265, 153, "暂无可统计的语言数据", muted)
    return svg(600, 275, theme, "全部项目的语言代码字节分布", body)


def trend_chart(days, theme):
    _, fg, muted, border = THEMES[theme]
    width, height = 900, 270
    peak = max(4, max(days.values(), default=0))
    peak = int(math.ceil(peak / 4) * 4)
    body = text(28, 36, "过去 30 天", fg, 18, 'font-weight="600"')
    body += text(28, 59, "GitHub 贡献日历 · 包括提交、PR、Issue 等贡献", muted, 12)
    for i in range(5):
        y = 214 - i * 32
        body += f'<path d="M 55 {y} H 870" stroke="{border}"/>'
        body += text(43, y + 4, peak * i // 4, muted, 11, 'text-anchor="end"')
    points = []
    for i, (day, count) in enumerate(days.items()):
        x, y = 62 + i * (795 / 29), 214 - count / peak * 128
        points.append(f"{x:.2f},{y:.2f}")
        body += f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.8" fill="#7ce9f5"><title>{day}: {count}</title></circle>'
        if i in (0, 7, 14, 21, 29):
            body += text(round(x, 2), 237, day[5:], muted, 11, 'text-anchor="middle"')
    body += f'<polyline points="{" ".join(points)}" fill="none" stroke="#7ce9f5" stroke-width="2" stroke-linejoin="round"/>'
    return svg(width, height, theme, "过去三十天 GitHub 贡献趋势", body)


def overview_chart(week, total, project_count, private_count, total_bytes, theme, mobile=False):
    """将真实统计渲染成紧凑的霓虹面板。"""
    _, fg, muted, border = THEMES[theme]
    body = text(28, 35, "一点一滴，持续积累。", fg, 18, 'font-weight="600"')
    body += text(28, 59, "过去 7 天贡献 + 当前项目快照", muted, 12)
    metrics = [
        (str(sum(week)), "近七天贡献", f"{sum(v > 0 for v in week)} / 7 活跃天"),
        (str(total), "全部仓库", f"{total-private_count} 公开 · {private_count} 私有"),
        (str(project_count), "统计项目", "不含个人主页仓库"),
        (byte_size(total_bytes), "可读代码体积", "GitHub Linguist"),
    ]
    for index, (value, label, note) in enumerate(metrics):
        x = 28 + (index % 2 if mobile else index) * 220
        y = (index // 2) * 130 if mobile else 0
        if not mobile and index:
            body += f'<path d="M {x-16} 82 V 179" stroke="{border}"/>'
        body += text(x, y + 120, value, COLORS[index % 2], 36, 'font-weight="500" letter-spacing="-1"')
        body += text(x, y + 150, label, COLORS[index % 2], 14)
        body += text(x, y + 174, note, muted, 12)
    return svg(470 if mobile else 900, 335 if mobile else 206, theme, "开发活动与全部仓库统计", body)


def picture(stem, alt, width, versions):
    mobile = ""
    if stem + "-mobile-dark.svg" in versions:
        for theme in ("dark", "light"):
            name = f"{stem}-mobile-{theme}.svg"
            media = "(max-width: 600px)" + (" and (prefers-color-scheme: dark)" if theme == "dark" else "")
            mobile += f'  <source media="{media}" srcset="images/{name}?v={versions[name]}">\n'
    return (
        '<picture>\n'
        + mobile +
        f'  <source media="(prefers-color-scheme: dark)" srcset="images/{stem}-dark.svg?v={versions[stem+"-dark.svg"]}">\n'
        f'  <img src="images/{stem}-light.svg?v={versions[stem+"-light.svg"]}" alt="{alt}" width="{width}">\n'
        '</picture>'
    )


def project_intro(projects):
    links = []
    for repo in sorted(projects, key=lambda r: r["name"].lower()):
        if (repo.get("private") or repo.get("fork") or repo.get("archived")
                or repo["full_name"].lower().split("/")[0] != USER.lower()):
            continue
        name = PROJECT_LABELS.get(repo["name"], repo["name"])
        name = escape(name).replace("[", "&#91;").replace("]", "&#93;")
        links.append(f'[{name}](https://github.com/{repo["full_name"]})')
    if not links:
        return "在小项目中练习交互、琢磨规则，也慢慢积累自己的开发经验。"
    intro = "在 " + "、".join(links) + " 中，\n练习交互、琢磨规则，也慢慢积累自己的开发经验。"
    rows = []
    games = {"cinderwake", "iron-veil", "steel-frontier"}
    for repo in sorted(projects, key=lambda r: r["name"].lower()):
        if (repo.get("private") or repo.get("fork") or repo.get("archived")
                or repo["full_name"].lower().split("/")[0] != USER.lower()):
            continue
        name = escape(PROJECT_LABELS.get(repo["name"], repo["name"])).replace("|", "&#124;")
        name = name.replace("[", "&#91;").replace("]", "&#93;")
        source = f'https://github.com/{repo["full_name"]}'
        play = f'[点击即玩 ↗](https://hublotcheung.github.io/{repo["name"]}/)' if repo["name"] in games else "探索小项目"
        suffix = f"　{play}" if repo["name"] in games else ""
        rows.append(f"**[{name}]({source})**{suffix}")
    return intro + "\n\n" + "\n\n".join(rows)


def replace_section(original, name, body):
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError(f"README must contain exactly one ordered {name} marker pair.")
    return original.split(start)[0] + start + "\n" + body.rstrip() + "\n" + end + original.split(end)[1]


def skin_snake(source):
    """只替换 Platane 调色板和背景；保留贡献格子、轨迹与动画时间。"""
    palette = {
        "cb": "#29292e", "cs": "#7ce9f5", "ce": "#202027", "c0": "#202027",
        "c1": "#35364f", "c2": "#615c91", "c3": "#b7a6ff", "c4": "#7ce9f5",
    }
    viewbox = re.search(r'<svg\b[^>]*\bviewBox="([-\d.\s]+)"', source)
    if not viewbox or any(not re.search(rf"--{key}\s*:", source) for key in palette):
        return source
    bounds = viewbox.group(1).split()
    if len(bounds) != 4:
        return source
    for key, value in palette.items():
        source = re.sub(rf"(--{key}\s*:)[^;}}]+", rf"\g<1>{value}", source)
    if 'id="profile-snake-background"' not in source:
        x, y, width, height = bounds
        background = (
            f'<rect id="profile-snake-background" x="{x}" y="{y}" '
            f'width="{width}" height="{height}" rx="22" fill="#111114"/>'
        )
        source = re.sub(r"(<svg\b[^>]*>)", lambda match: match.group(1) + background, source, count=1)
    return source


def generate(public, projects, unavailable, languages, calendar, now, all_repositories=None):
    # GitHub's public calendar is date based; retain its UTC day boundaries.
    today = now.astimezone(timezone.utc).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    missing = set(dates) - set(calendar)
    if missing:
        raise ValueError(f"Missing calendar dates: {sorted(missing)}; refusing to replace them with zero.")
    days = {day: calendar[day] for day in dates}
    rendered = {}
    for theme in THEMES:
        rendered[f"languages-{theme}.svg"] = language_chart(languages, theme)
        rendered[f"contributions-{theme}.svg"] = trend_chart(days, theme)
    versions = {name: hashlib.sha256(content.encode()).hexdigest()[:12] for name, content in rendered.items()}
    for theme in THEMES:
        path = ROOT / f"images/snake-{theme}.svg"
        if path.exists():
            rendered[path.name] = skin_snake(path.read_text(encoding="utf-8"))
            versions[path.name] = hashlib.sha256(rendered[path.name].encode()).hexdigest()[:12]
    week = list(days.values())[-7:]
    updated = now.astimezone(timezone(timedelta(hours=8))).strftime("%Y年%m月%d日 %H:%M (UTC+8)")
    total_bytes = sum(languages.values())
    project_count = len(projects) + len(unavailable)
    total_repositories = len(all_repositories) if all_repositories is not None else len(public) + sum(
        bool(r.get("private")) for r in projects
    )
    private_count = total_repositories - len(public)
    for theme in THEMES:
        name = f"overview-{theme}.svg"
        rendered[name] = overview_chart(week, total_repositories, project_count, private_count, total_bytes, theme)
        versions[name] = hashlib.sha256(rendered[name].encode()).hexdigest()[:12]
        mobile_name = f"overview-mobile-{theme}.svg"
        rendered[mobile_name] = overview_chart(week, total_repositories, project_count, private_count, total_bytes, theme, mobile=True)
        versions[mobile_name] = hashlib.sha256(rendered[mobile_name].encode()).hexdigest()[:12]
    language_rows = []
    for name, amount in language_items(languages):
        label = name.replace("\n", " ").replace("\r", " ").replace("`", "")[:24]
        filled = round(amount / total_bytes * 20)
        language_rows.append(
            f"{label:<24} {byte_size(amount):>12}  "
            f'{"█" * filled}{"░" * (20 - filled)}  {amount / total_bytes:6.2%}'
        )
    language_text = "\n".join(language_rows) or "暂无 GitHub 可识别的语言数据。"
    block = f"""<br>

## 开发记录

{picture("overview", f"过去七天贡献 {sum(week)} 次，活跃 {sum(v > 0 for v in week)} 天；{total_repositories} 个仓库，{private_count} 个私有；{project_count} 个项目；代码 {byte_size(total_bytes)}", 900, versions)}

```text
📝 {dates[-7]} — {dates[-1]} · UTC
🌱 贡献次数           {sum(week)} 次
📅 活跃天数           {sum(v > 0 for v in week)} / 7 天

📦 当前仓库与项目快照
📦 全部仓库           {total_repositories} 个
📦 公开仓库           {len(public)} 个
🔒 私有仓库           {private_count} 个
🔎 统计项目           {project_count} 个
💾 可读代码体积       {byte_size(total_bytes)}
```

{picture("languages", "全部项目的语言代码字节分布", 600, versions)}

```text
💬 当前项目语言 · 代码体积 / 占比
{language_text}
```

{picture("contributions", "过去三十天 GitHub 贡献趋势", 900, versions)}
"""
    if (ROOT / "images/snake-light.svg").exists() and (ROOT / "images/snake-dark.svg").exists():
        block += f'\n{picture("snake", "GitHub 贡献贪吃蛇动画", 900, versions)}\n'
    block += f"""
<br>

## 一起交流

欢迎小伙伴们一起互相交流学习。试玩、翻翻源码，也欢迎在项目里留下想法。

[所有项目 ↗](https://github.com/{USER}?tab=repositories)　 [打个招呼 ↗](https://github.com/{USER}/{USER}/issues)

![Profile Views](https://komarev.com/ghpvc/?username={USER}&style=flat-square&color=615c91&label=PROFILE+VIEWS)

---

**最后更新**：{updated}
"""
    readme_path = ROOT / "README.md"
    original = readme_path.read_text(encoding="utf-8")
    result = replace_section(original, "PROJECTS", project_intro(projects))
    result = replace_section(result, "PROFILE", block)
    snapshot = {
        "updated_at": now.astimezone(timezone.utc).isoformat(),
        "public_repositories": len(public),
        "total_repositories": total_repositories,
        "private_repositories": private_count,
        "project_count": project_count,
        "readable_projects": [
            {"name": repo["full_name"], "pushed_at": repo.get("pushed_at")}
            for repo in sorted(projects, key=lambda r: r["full_name"]) if not repo.get("private")
        ],
        "private_project_count": sum(bool(r.get("private")) for r in projects),
        "unavailable_project_count": len(unavailable),
        "language_bytes": dict(sorted(languages.items())),
        "contributions": days,
        "image_versions": versions,
    }
    assets = ROOT / "images"
    assets.mkdir(exist_ok=True)
    for name, content in rendered.items():
        (assets / name).write_text(content, encoding="utf-8")
    data_path = ROOT / "data/profile.json"
    data_path.parent.mkdir(exist_ok=True)
    data_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    readme_path.write_text(result, encoding="utf-8")
    print(
        f"Updated profile: {total_repositories} total repositories; "
        f"{len(public)} public; {private_count} private; "
        f"{len(projects)}/{project_count} readable projects; "
        f"{total_bytes} language bytes; {sum(week)} contributions over 7 days."
    )
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(
                f"### Profile snapshot\n\nUpdated: {snapshot['updated_at']}\n\n"
                f"Public repositories: {len(public)} · Readable projects: {len(projects)} "
                f"· Total projects: {project_count}\n\n"
                + "\n".join(f"- `{repo['full_name']}`" for repo in projects if not repo.get("private")) + "\n"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, help="Use a verified local public repository snapshot.")
    parser.add_argument("--calendar", type=Path, help="Use a previously fetched public calendar HTML.")
    args = parser.parse_args()
    token = os.environ.get("PROFILE_READ_TOKEN") or os.environ.get("GH_TOKEN")
    repos = json.loads(args.repositories.read_text()) if args.repositories else collect_repositories(token)
    public, projects, unavailable = collect_projects(repos, token)
    languages = collect_languages(projects, token)
    now = datetime.now(timezone.utc)
    if args.calendar:
        parser = CalendarParser()
        parser.feed(args.calendar.read_text())
        calendar = parser.days()
    else:
        calendar = collect_calendar(token, now)
    generate(public, projects, unavailable, languages, calendar, now, repos)


if __name__ == "__main__":
    main()
