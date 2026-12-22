#!/usr/bin/env python3
"""Refresh aggregate metrics for all owned repositories without exposing private names."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from html.parser import HTMLParser
import hashlib
import json
import math
import os
from pathlib import Path
import re
import random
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
    "light": ("#08090d", "#7ce9f5", "#b7bbce", "#29292e"),
    "dark": ("#08090d", "#7ce9f5", "#b7bbce", "#29292e"),
}
# Apple system stack: SF Pro for Latin/digits, PingFang SC regular for Chinese.
FONT = ("-apple-system,BlinkMacSystemFont,'SF Pro Text','SF Pro Display','Helvetica Neue',"
        "'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif")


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
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1000


def text(x, y, value, color, size=14, extra=""):
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" {extra}>{escape(str(value))}</text>'


def neon_text(x, y, value, color, size=14, extra="", weight=500):
    """Layered lamp: wide bloom, tight bloom and a crisp painted core."""
    label = escape(str(value))
    base = f'x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" {extra}'
    return (
        f'<text {base} fill="{color}" opacity=".46" filter="url(#halo-wide)">{label}</text>'
        f'<text {base} fill="{color}" opacity=".82" filter="url(#halo-mid)">{label}</text>'
        f'<text {base} fill="{color}" opacity=".75" filter="url(#halo-tight)">{label}</text>'
        f'<text {base} fill="{color}" stroke="#f4ffff" stroke-width=".55" stroke-opacity=".5">{label}</text>'
    )


def neon_bar(x1, y, x2, width=2.2):
    line = f"M {x1} {y} H {x2}"
    return (
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="18" opacity=".1" '
        'filter="url(#halo-wide)"/>'
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="7" opacity=".3" '
        'filter="url(#halo-mid)"/>'
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="{width}"/>'
        f'<path d="{line}" fill="none" stroke="#f4ffff" stroke-width=".6" opacity=".72"/>'
    )


def svg(width, height, theme, title, body):
    bg, fg, muted, border = THEMES[theme]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">'
        f'<title id="title">{escape(title)}</title>'
        '<defs>'
        '<radialGradient id="aura-cyan"><stop stop-color="#36bdd9" stop-opacity=".045"/>'
        '<stop offset="1" stop-color="#36bdd9" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="aura-violet"><stop stop-color="#946af0" stop-opacity=".05"/>'
        '<stop offset="1" stop-color="#946af0" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="neon-line" gradientUnits="userSpaceOnUse" x1="28" y1="0" x2="{width-28}" y2="0"><stop stop-color="#3eeaff"/>'
        '<stop offset=".55" stop-color="#b7a6ff"/><stop offset="1" stop-color="#efa6d0"/></linearGradient>'
        '<linearGradient id="area" x1="0" y1="0" x2="0" y2="1">'
        '<stop stop-color="#7ce9f5" stop-opacity=".22"/><stop offset="1" stop-color="#b7a6ff" stop-opacity="0"/></linearGradient>'
        '<filter id="halo-wide" x="-60%" y="-60%" width="220%" height="220%">'
        '<feGaussianBlur stdDeviation="9"/></filter>'
        '<filter id="halo-mid" x="-60%" y="-60%" width="220%" height="220%">'
        '<feGaussianBlur stdDeviation="3.2"/></filter>'
        '<filter id="halo-tight" x="-40%" y="-40%" width="180%" height="180%">'
        '<feGaussianBlur stdDeviation="1.1"/></filter>'
        f'<clipPath id="panel-clip"><rect width="{width}" height="{height}" rx="22"/></clipPath>'
        '</defs>'
        '<g clip-path="url(#panel-clip)">'
        f'<rect width="{width}" height="{height}" rx="22" fill="{bg}"/>'
        f'<ellipse cx="{width*.3}" cy="{height}" rx="{width*.52}" ry="{height*.8}" fill="url(#aura-cyan)"/>'
        f'<ellipse cx="{width*.8}" cy="{height*.92}" rx="{width*.46}" ry="{height*.9}" fill="url(#aura-violet)"/>'
        f'{neon_bar(28, height-14, width-28)}'
        '</g>'
        f'<rect x=".5" y=".5" width="{width-1}" height="{height-1}" rx="22" fill="none" stroke="#282a38"/>'
        f'<g font-family="{FONT}">'
        f'{body}</g></svg>\n'
    )


def language_chart(languages, theme, mobile=False):
    _, fg, muted, border = THEMES[theme]
    items = language_items(languages)
    total = sum(languages.values())
    if mobile:
        body = text(28, 36, "编程语言", fg, 19)
        body += text(28, 61, f"全部项目 · {byte_size(total)} · GitHub Linguist", muted, 12)
        for i, (name, count) in enumerate(items):
            y = 102 + i * 48
            bar = 414 * count / total
            body += text(28, y, name, COLORS[i], 15)
            body += text(442, y, f"{count/total:.2%} · {byte_size(count)}", COLORS[i], 14, 'text-anchor="end"')
            body += f'<rect x="28" y="{y+10}" width="414" height="8" rx="4" fill="{border}"/>'
            body += (f'<rect x="28" y="{y+10}" width="{bar:.2f}" height="8" rx="4" fill="{COLORS[i]}" '
                     'opacity=".16" filter="url(#halo-mid)"/>')
            body += f'<rect x="28" y="{y+13}" width="{bar:.2f}" height="2.4" rx="1.2" fill="{COLORS[i]}"/>'
            body += f'<rect x="28" y="{y+13.4}" width="{bar:.2f}" height=".8" rx=".4" fill="#f4ffff" opacity=".5"/>'
        if not total:
            body += text(28, 105, "暂无可统计的语言数据", muted)
        return svg(470, 410, theme, "全部项目的语言代码字节分布", body)
    body = text(28, 35, "编程语言", fg, 18)
    body += text(28, 59, "全部项目 · GitHub Linguist 代码字节占比", muted, 12)
    body += f'<circle cx="138" cy="163" r="65" fill="none" stroke="{border}" stroke-width="7"/>'
    offset = 0
    perimeter = 2 * math.pi * 65
    for i, (name, count) in enumerate(items):
        fraction = count / total
        dash = (f'stroke-dasharray="{fraction*perimeter:.3f} {perimeter:.3f}" '
                f'stroke-dashoffset="{-offset*perimeter:.3f}" transform="rotate(-90 138 163)"')
        body += (f'<circle cx="138" cy="163" r="65" fill="none" stroke="{COLORS[i]}" stroke-width="20" '
                 f'opacity=".13" filter="url(#halo-wide)" {dash}/>')
        body += (f'<circle cx="138" cy="163" r="65" fill="none" stroke="{COLORS[i]}" stroke-width="9" '
                 f'opacity=".55" filter="url(#halo-mid)" {dash}/>')
        body += (f'<circle cx="138" cy="163" r="65" fill="none" stroke="{COLORS[i]}" stroke-width="6" {dash}/>')
        body += (f'<circle cx="138" cy="163" r="65" fill="none" stroke="#f4ffff" stroke-width="1.1" '
                 f'opacity=".45" {dash}/>')
        offset += fraction
        y = 105 + i * 27
        body += f'<circle cx="267" cy="{y-5}" r="8" fill="{COLORS[i]}" opacity=".2" filter="url(#halo-mid)"/>'
        body += f'<circle cx="267" cy="{y-5}" r="4" fill="{COLORS[i]}"/>'
        body += text(282, y, name, COLORS[i])
        body += text(572, y, f"{fraction:.2%} · {byte_size(count)}", COLORS[i], 12, 'text-anchor="end"')
    body += neon_text(138, 163, byte_size(total), fg, 22, 'text-anchor="middle"')
    body += text(138, 186, "code size", muted, 12, 'text-anchor="middle"')
    if not total:
        body += text(265, 153, "暂无可统计的语言数据", muted)
    return svg(600, 275, theme, "全部项目的语言代码字节分布", body)


def trend_chart(days, theme, mobile=False):
    _, fg, muted, border = THEMES[theme]
    width, height = (470, 270) if mobile else (900, 270)
    end_x = width - 43
    span = end_x - 62
    peak = max(4, max(days.values(), default=0))
    peak = int(math.ceil(peak / 4) * 4)
    body = text(28, 36, "过去 30 天", fg, 18)
    body += text(28, 59, "GitHub 贡献日历 · 包括提交、PR、Issue 等贡献", muted, 12)
    for i in range(5):
        y = 214 - i * 32
        body += f'<path d="M 55 {y} H {width-30}" stroke="{border}"/>'
        body += text(43, y + 4, peak * i // 4, muted, 11, 'text-anchor="end"')
    points = []
    dots = []
    for i, (day, count) in enumerate(days.items()):
        x, y = 62 + i * (span / 29), 214 - count / peak * 128
        points.append(f"{x:.2f},{y:.2f}")
        dots.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="6" fill="#7ce9f5" opacity=".14" '
                    'filter="url(#halo-mid)"/>')
        dots.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.5" fill="#bffaff"><title>{day}: {count}</title></circle>')
        if i in (0, 7, 14, 21, 29):
            body += text(round(x, 2), 237, day[5:], muted, 11, 'text-anchor="middle"')
    body += f'<polygon points="62,214 {" ".join(points)} {end_x},214" fill="url(#area)"/>'
    joined = " ".join(points)
    body += (f'<polyline points="{joined}" fill="none" stroke="url(#neon-line)" stroke-width="9" '
             'opacity=".18" stroke-linejoin="round" filter="url(#halo-wide)"/>')
    body += (f'<polyline points="{joined}" fill="none" stroke="url(#neon-line)" stroke-width="3.4" '
             'opacity=".5" stroke-linejoin="round" filter="url(#halo-mid)"/>')
    body += (f'<polyline points="{joined}" fill="none" stroke="url(#neon-line)" stroke-width="1.9" '
             'stroke-linejoin="round"/>')
    body += (f'<polyline points="{joined}" fill="none" stroke="#f4ffff" stroke-width=".5" '
             'opacity=".55" stroke-linejoin="round"/>')
    body += "".join(dots)
    return svg(width, height, theme, "过去三十天 GitHub 贡献趋势", body)


def code_donut(cx, cy, radius, languages, total_bytes, theme, size=15):
    """Compact language split ring with the readable code size in its centre."""
    _, fg, muted, border = THEMES[theme]
    items = language_items(languages)
    total = sum(languages.values()) or 1
    body = f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{border}" stroke-width="7"/>'
    perimeter = 2 * math.pi * radius
    offset = 0
    for i, (_, count) in enumerate(items):
        fraction = count / total
        dash = (f'stroke-dasharray="{fraction*perimeter:.3f} {perimeter:.3f}" '
                f'stroke-dashoffset="{-offset*perimeter:.3f}" transform="rotate(-90 {cx} {cy})"')
        body += (f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{COLORS[i]}" stroke-width="17" '
                 f'opacity=".18" filter="url(#halo-wide)" {dash}/>')
        body += (f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{COLORS[i]}" stroke-width="7" {dash}/>')
        body += (f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="#f4ffff" stroke-width="1" '
                 f'opacity=".5" {dash}/>')
        offset += fraction
    body += neon_text(cx, cy + size * .36, byte_size(total_bytes), fg, size, 'text-anchor="middle"')
    return body


def overview_chart(week, total, project_count, private_count, total_bytes, languages, theme, mobile=False):
    """将真实统计渲染成紧凑的霓虹面板。"""
    _, fg, muted, border = THEMES[theme]
    body = text(28, 35, "一点一滴，持续积累。", fg, 18)
    body += text(28, 59, "过去 7 天贡献 + 当前项目快照", muted, 12)
    metrics = [
        (str(sum(week)), "近七天贡献", f"{sum(v > 0 for v in week)} / 7 活跃天"),
        (str(total), "全部仓库", f"{total-private_count} 公开 · {private_count} 私有"),
        (str(project_count), "统计项目", "不含个人主页仓库"),
    ]
    for index, (value, label, note) in enumerate(metrics):
        if mobile:
            x, y = 28 + (index % 2) * 220, (index // 2) * 130
        else:
            x, y = 28 + index * 190, 0
            if index:
                body += f'<path d="M {x-16} 82 V 179" stroke="{border}" opacity=".6"/>'
        body += neon_text(x, y + 120, value, COLORS[index % 2], 36, 'letter-spacing="-1"')
        body += text(x, y + 150, label, COLORS[index % 2], 14)
        body += text(x, y + 174, note, muted, 12)
    if mobile:
        body += code_donut(288, 242, 30, languages, total_bytes, theme, 11)
        body += text(248, 286, "可读代码体积", COLORS[1], 14)
    else:
        body += f'<path d="M 620 82 V 179" stroke="{border}" opacity=".6"/>'
        body += code_donut(748, 122, 40, languages, total_bytes, theme, 15)
        body += text(748, 184, "可读代码体积", COLORS[1], 14, 'text-anchor="middle"')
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


def identity_panel(mobile=False, about=False):
    width = 470 if mobile else 900
    if about:
        lines = [
            "你好，我是 Hublot，一名软件开发初学者。",
            "喜欢设计一些有意思的小游戏，也喜欢折腾好玩的小项目。",
            "从小游戏开始，把想法一点点写成代码，也在每一次尝试中，学习把细节做好。",
            "所知尚浅，保持好奇。欢迎指教，也欢迎一起交流学习。",
        ]
        if mobile:
            lines = [lines[0], "喜欢设计一些有意思的小游戏，", "也喜欢折腾好玩的小项目。",
                     "从小游戏开始，把想法一点点写成代码，", "也在每一次尝试中，学习把细节做好。",
                     "所知尚浅，保持好奇。", "欢迎指教，也欢迎一起交流学习。"]
        body = text(28, 33, "关于我", "#7ce9f5", 17)
        for i, line in enumerate(lines):
            body += text(28, 63 + i * 25, line, "#d4d9e5", 15 if mobile else 16)
        return svg(width, 246 if mobile else 169, "dark", "关于 Hublot", body)
    head = (
        '<linearGradient id="type" x2="0" y2="1"><stop stop-color="#fff"/>'
        '<stop offset="1" stop-color="#c4c6ce"/></linearGradient>'
        '<linearGradient id="line"><stop stop-color="#08090d" stop-opacity="0"/>'
        '<stop offset=".25" stop-color="#73d7ed"/><stop offset=".52" stop-color="#b1a3ff"/>'
        '<stop offset=".77" stop-color="#d39bbd"/><stop offset="1" stop-color="#08090d" stop-opacity="0"/>'
        '</linearGradient>'
        '<radialGradient id="blue"><stop stop-color="#48b9e0" stop-opacity=".18"/>'
        '<stop offset="1" stop-color="#48b9e0" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="violet"><stop stop-color="#9364f0" stop-opacity=".2"/>'
        '<stop offset="1" stop-color="#9364f0" stop-opacity="0"/></radialGradient>'
        '<filter id="soft"><feGaussianBlur stdDeviation="8"/></filter>'
        '<filter id="core"><feGaussianBlur stdDeviation="2"/></filter>'
    )
    if mobile:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="580" viewBox="0 0 600 580" '
            'role="img" aria-labelledby="title">'
            '<title id="title">Hublot Cheung. A little slow, a little fast.</title>'
            f'<defs>{head}<clipPath id="clip"><rect width="600" height="580" rx="28"/></clipPath></defs>'
            '<g clip-path="url(#clip)"><rect width="600" height="580" fill="#08090d"/>'
            '<ellipse cx="320" cy="548" rx="280" ry="135" fill="url(#violet)"/>'
            f'<g text-anchor="middle" font-family="{FONT}">'
            '<text x="300" y="86" fill="#a0a1aa" font-size="13" letter-spacing="2.2">'
            'GAMES. IDEAS. LITTLE EXPERIMENTS.</text>'
            '<text x="300" y="205" fill="url(#type)" font-size="88" font-weight="600" letter-spacing="-3">Hublot</text>'
            '<text x="300" y="300" fill="url(#type)" font-size="88" font-weight="600" letter-spacing="-3">Cheung.</text>'
            '<text x="300" y="373" fill="#e2e2e9" font-size="27" letter-spacing="-.6">A little slow, a little fast.</text>'
            '<text x="300" y="419" fill="#9a9ba6" font-size="15">Learning to build things worth playing.</text>'
            '<text x="300" y="550" fill="#81838f" font-size="10" letter-spacing="1.5">© HUBLOT CHEUNG</text>'
            '</g>'
            '<path d="M 70 503 Q 300 454 530 503" stroke="url(#line)" stroke-width="16" opacity=".26" '
            'filter="url(#soft)" fill="none"/>'
            '<path d="M 70 503 Q 300 454 530 503" stroke="url(#line)" stroke-width="5.5" opacity=".5" '
            'filter="url(#core)" fill="none"/>'
            '<path d="M 70 503 Q 300 454 530 503" stroke="url(#line)" stroke-width="1.4" fill="none"/>'
            '<path d="M 70 503 Q 300 454 530 503" stroke="#f4ffff" stroke-width=".5" opacity=".5" fill="none"/>'
            '</g></svg>\n'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="530" viewBox="0 0 1200 530" '
        'role="img" aria-labelledby="title">'
        '<title id="title">Hublot Cheung. A little slow, a little fast.</title>'
        f'<defs>{head}<clipPath id="clip"><rect width="1200" height="530" rx="28"/></clipPath></defs>'
        '<g clip-path="url(#clip)"><rect width="1200" height="530" fill="#08090d"/>'
        '<ellipse cx="480" cy="501" rx="345" ry="124" fill="url(#blue)"/>'
        '<ellipse cx="733" cy="500" rx="335" ry="147" fill="url(#violet)"/>'
        f'<g text-anchor="middle" font-family="{FONT}">'
        '<text x="600" y="107" fill="#a0a1aa" font-size="15" letter-spacing="3.5">'
        'GAMES. IDEAS. LITTLE EXPERIMENTS.</text>'
        '<text x="600" y="224" fill="url(#type)" font-size="92" font-weight="600" letter-spacing="-4">Hublot Cheung.</text>'
        '<text x="600" y="298" fill="#e2e2e9" font-size="30" font-weight="400" letter-spacing="-.5">A little slow, a little fast.</text>'
        '<text x="600" y="348" fill="#9a9ba6" font-size="17">Learning to build things worth playing.</text>'
        '<text x="600" y="498" fill="#81838f" font-size="10" letter-spacing="1.5">© HUBLOT CHEUNG</text>'
        '</g>'
        '<path d="M 235 441 Q 600 391 965 441" stroke="url(#line)" stroke-width="18" opacity=".26" '
        'filter="url(#soft)" fill="none"/>'
        '<path d="M 235 441 Q 600 391 965 441" stroke="url(#line)" stroke-width="6" opacity=".5" '
        'filter="url(#core)" fill="none"/>'
        '<path d="M 235 441 Q 600 391 965 441" stroke="url(#line)" stroke-width="1.5" fill="none"/>'
        '<path d="M 235 441 Q 600 391 965 441" stroke="#f4ffff" stroke-width=".5" opacity=".5" fill="none"/>'
        '</g></svg>\n'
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
    rows = ['<table width="100%">']
    games = {"cinderwake", "iron-veil", "steel-frontier"}
    for repo in sorted(projects, key=lambda r: r["name"].lower()):
        if (repo.get("private") or repo.get("fork") or repo.get("archived")
                or repo["full_name"].lower().split("/")[0] != USER.lower()):
            continue
        name = escape(PROJECT_LABELS.get(repo["name"], repo["name"])).replace("|", "&#124;")
        name = name.replace("[", "&#91;").replace("]", "&#93;")
        source = f'https://github.com/{repo["full_name"]}'
        play = f'[点击即玩 ↗](https://hublotcheung.github.io/{repo["name"]}/)' if repo["name"] in games else "探索小项目"
        destination = f'https://hublotcheung.github.io/{repo["name"]}/' if repo["name"] in games else source
        action = "点击即玩 ↗" if repo["name"] in games else "探索小项目 ↗"
        rows.append(f'<tr><td width="65%"><a href="{source}">{name}</a></td>'
                    f'<td><a href="{destination}">{action}</a></td></tr>')
    return intro + "\n\n" + "\n".join(rows + ["</table>"])


def snake_motion(source):
    """Read grouped CSS time stops, sort chronologically and retain the loop endpoint."""
    match = re.search(r"@keyframes s0\{(.*?)\}\.s\.s0", source, re.S)
    duration = re.search(r"\.s\{[^}]*?([\d.]+)ms", source)
    if not match or not duration:
        return [], 0
    stops = {}
    for selectors, x, y in re.findall(
        r"([\d.% ,]+)\{transform:translate\(([-\d.]+)px,([-\d.]+)px\)\}", match.group(1)
    ):
        for value in re.findall(r"([\d.]+)%", selectors):
            stops[float(value) / 100] = (float(x) + 8, float(y) + 8)
    if not stops:
        return [], 0
    stops.setdefault(1.0, stops[min(stops)])
    return sorted(stops.items()), float(duration.group(1)) / 1000


def motion_point(stops, phase):
    for (a, start), (b, end) in zip(stops, stops[1:]):
        if a <= phase <= b:
            blend = (phase - a) / (b - a)
            return tuple(start[j] + (end[j] - start[j]) * blend for j in (0, 1))
    return stops[-1][1]


def particle_effects(source):
    """Emit at sampled world positions; each spark has its own velocity and lifetime."""
    stops, duration = snake_motion(source)
    if not stops:
        return '<g id="snake-particles"/>'
    rng = random.Random(7426)
    styles, marks = [], []
    count = max(1, math.ceil(duration / .12))
    for i in range(count):
        birth = i / count
        x, y = motion_point(stops, birth)
        start = birth * 100
        before = max(0, start - .001)
        # A short ring marks the exact cell being eaten.
        ring_life = min(.42, duration * (1 - birth))
        ring_end = (birth + ring_life / duration) * 100
        styles.append(
            f'@keyframes bite{i}{{0%,{before:.3f}%{{opacity:0;transform:scale(.25)}}'
            f'{start:.3f}%{{opacity:.7;transform:scale(.45)}}'
            f'{ring_end:.3f}%,100%{{opacity:0;transform:scale(3.6)}}}}'
        )
        marks.append(
            f'<g transform="translate({x:.2f} {y:.2f})"><circle class="bite" r="2.4" fill="none" '
            f'stroke="#bffaff" stroke-width=".8" style="opacity:0;animation:bite{i} {duration}s linear infinite"/></g>'
        )
        for j in range(5):
            name = f"spark{i}_{j}"
            angle = rng.uniform(0, math.tau)
            speed = rng.uniform(18, 66)
            vx, vy = math.cos(angle) * speed, math.sin(angle) * speed
            lifetime = min(rng.uniform(1.0, 1.6), duration * (1 - birth))
            middle = (birth + lifetime * .3 / duration) * 100
            death = (birth + lifetime / duration) * 100
            dx, dy = vx * lifetime, vy * lifetime + 10 * lifetime**2
            radius = rng.uniform(1.8, 3.4)
            styles.append(
                f'@keyframes {name}{{0%,{before:.4f}%{{opacity:0;transform:translate(0px,0px) scale(.3)}}'
                f'{start:.4f}%{{opacity:1;transform:translate(0px,0px) scale(1)}}'
                f'{middle:.4f}%{{opacity:.78;transform:translate({dx*.3:.2f}px,{dy*.3:.2f}px) scale(.7)}}'
                f'{death:.4f}%,100%{{opacity:0;transform:translate({dx:.2f}px,{dy:.2f}px) scale(.05)}}}}'
            )
            marks.append(
                f'<g transform="translate({x:.2f} {y:.2f})"><circle class="particle" r="{radius:.2f}" '
                f'fill="{COLORS[(i+j)%3] if j < 4 else "#eaffff"}" data-born="{birth*duration:.4f}" data-life="{lifetime:.4f}" '
                f'style="opacity:0;animation:{name} {duration}s linear infinite"/></g>'
            )
    return '<style>' + "".join(styles) + '</style><g id="snake-particles" aria-hidden="true">' + "".join(marks) + '</g>'


SNAKE_BODY = 10
SNAKE_GHOST = 4


def snake_steps(source):
    """Split the head path into real 16px cell steps; long glides become many cells."""
    stops, duration = snake_motion(source)
    if len(stops) < 2 or duration <= 0:
        return [], 0
    steps = [(stops[0][0], stops[0][1])]
    for (a, pa), (b, pb) in zip(stops, stops[1:]):
        distance = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        divisions = max(1, int(round(distance / 16)))
        for index in range(1, divisions + 1):
            ratio = index / divisions
            steps.append((round(a + (b - a) * ratio, 6),
                          (round(pa[0] + (pb[0] - pa[0]) * ratio, 1),
                           round(pa[1] + (pb[1] - pa[1]) * ratio, 1))))
    return steps, duration


def snake_body_layers(source):
    """Draw head, growing body and a body-thick gradient tail from the same step timeline."""
    steps, duration = snake_steps(source)
    if len(steps) < SNAKE_BODY + SNAKE_GHOST:
        return ""
    count = len(steps)
    styles, marks = [], []

    def frames(offset):
        return "".join(
            f"{step[0]*100:.2f}%{{transform:translate({steps[max(0, i-offset)][1][0]:.1f}px,"
            f"{steps[max(0, i-offset)][1][1]:.1f}px)}}"
            for i, step in enumerate(steps)
        )

    def grow(name, born, visible=1):
        if born > .01:
            styles.append(f"@keyframes {name}{{0%,{max(0, born-.2):.2f}%{{opacity:0}}"
                          f"{born:.2f}%,100%{{opacity:{visible}}}}}")
        else:
            styles.append(f"@keyframes {name}{{0%,100%{{opacity:{visible}}}}}")

    styles.append(f"@keyframes snake-head{{{frames(0)}}}")
    marks.append(
        f'<g class="snake-head" style="animation:snake-head {duration}s linear infinite">'
        '<rect x="-6.5" y="-6.5" width="13" height="13" rx="4" fill="#eaffff"/>'
        '<rect x="-3" y="-3" width="6" height="6" rx="1.8" fill="#bffaff" opacity=".6"/>'
        '</g>'
    )
    for k in range(1, SNAKE_BODY):
        styles.append(f"@keyframes snake-body{k}{{{frames(k)}}}")
        # Classic growth: three cells at spawn, then one more every two bites.
        grow(f"snake-grow{k}", steps[max(0, (k - 2) * 2)][0] * 100)
        if k <= 2:
            fill, alpha = "#dffcff", .96
        elif k <= 5:
            fill, alpha = "#7ce9f5", .92
        elif k <= 7:
            fill, alpha = "#b7a6ff", .88
        else:
            fill, alpha = "#efa6d0", max(.42, .82 - (k - 7) * .13)
        marks.append(
            f'<rect class="snake-cell" x="-6.5" y="-6.5" width="13" height="13" rx="3.2" fill="{fill}" '
            f'fill-opacity="{alpha:.2f}" style="opacity:0;animation:snake-body{k} {duration}s linear infinite,'
            f'snake-grow{k} {duration}s linear infinite"/>'
        )
    # The tail keeps the body width but fades through violet into the dark.
    for j in range(SNAKE_GHOST):
        offset = SNAKE_BODY + j
        styles.append(f"@keyframes snake-ghost{j}{{{frames(offset)}}}")
        born = steps[min(count - 1, offset)][0] * 100
        alpha = max(.06, .32 - j * .07)
        grow(f"snake-fade{j}", born, f"{alpha:.3f}")
        fill = "#efa6d0" if j >= SNAKE_GHOST - 3 else "#b7a6ff"
        marks.append(
            f'<rect class="snake-ghost" x="-6.5" y="-6.5" width="13" height="13" rx="3.2" fill="{fill}" '
            f'style="opacity:0;animation:snake-ghost{j} {duration}s linear infinite,'
            f'snake-fade{j} {duration}s linear infinite"/>'
        )
    return ("<style>" + "".join(styles) + "</style>"
            '<g class="snake-body-layer" aria-hidden="true">' + "".join(marks) + "</g>")


def replace_section(original, name, body):
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError(f"README must contain exactly one ordered {name} marker pair.")
    return original.split(start)[0] + start + "\n" + body.rstrip() + "\n" + end + original.split(end)[1]


def skin_snake(source, days=None, mobile=False):
    """为原始轨迹添加粒子与仪表；统计独立标明时间窗口和数据口径。"""
    previous = re.search(r"<!--SNAKE:START-->(.*?)<!--SNAKE:END-->", source, re.S)
    if previous:
        source = previous.group(1)
    metadata = re.search(r'<metadata id="snake-source">(.*?)</metadata>', source, re.S)
    if metadata:
        source = unescape(metadata.group(1))
    source = re.sub(r'<rect id="profile-snake-background"[^>]*/>', "", source)
    palette = {
        "cb": "#303343", "cs": "#7ce9f5", "ce": "#171c28", "c0": "#171c28",
        "c1": "#484d7e", "c2": "#8175ca", "c3": "#b7a6ff", "c4": "#7ce9f5",
    }
    viewbox = re.search(r'<svg\b[^>]*\bviewBox="([-\d.\s]+)"', source)
    if not viewbox or any(not re.search(rf"--{key}\s*:", source) for key in palette):
        return source
    bounds = viewbox.group(1).split()
    if len(bounds) != 4:
        return source
    raw = source
    for key, value in palette.items():
        source = re.sub(rf"(--{key}\s*:)[^;}}]+", rf"\g<1>{value}", source)
    effects = particle_effects(source)
    body_layer = snake_body_layers(source)
    source = source.replace("</svg>", body_layer + effects + "</svg>")
    source = source.replace("</svg>", (
        '<style>.s{opacity:0;filter:none;stroke:none}.u{height:3px;opacity:.38}'
        '@media(prefers-reduced-motion:reduce){.s,.c,.u{animation:none!important}'
        '.snake-cell,.snake-ghost,.snake-head{animation:none!important;opacity:0}'
        '#snake-particles{display:none}.particle,.bite{animation:none!important}}</style></svg>'
    ))
    width, height = (470, 430) if mobile else (900, 425)
    body = text(28, 36, "贡献贪吃蛇", "#e8eaf4", 19)
    body += text(28, 60, "NEON PARTICLE / 霓虹粒子轨迹", "#b7bbce", 12)
    if days:
        counts = list(days.values())
        metrics = [(sum(counts), "近 30 天贡献"), (sum(n > 0 for n in counts), "近 30 天活跃日"),
                   (max(counts, default=0), "近 30 天单日最高")]
        for i, (value, label) in enumerate(metrics):
            x = 28 + i * (148 if mobile else 285)
            body += neon_text(x, 107, value, COLORS[i], 30)
            body += text(x, 133, label, "#d0d3e2", 12 if mobile else 14)
        body += text(28, 159, f"{min(days)} — {max(days)} · UTC", "#b7bbce", 12)
    body += text(28, 190, "过去一年 · 公开贡献格子", "#d0d3e2", 12)
    # Nested viewBox preserves all original coordinates and avoids clipping moving segments.
    grid_y, grid_h = (198, 103) if mobile else (198, 185)
    source = re.sub(r'<svg\b[^>]*>', (
        f'<svg x="20" y="{grid_y}" width="{width-40}" height="{grid_h}" '
        f'viewBox="{viewbox.group(1)}" xmlns="http://www.w3.org/2000/svg">'
    ), source, count=1)
    # Keep a non-rendered original for exact repeatable restyling, including upstream CSS.
    body += f'<metadata id="snake-source">{escape(raw)}</metadata>' + source
    footer = 327 if mobile else 391
    body += text(28, footer, "贡献强度", "#d0d3e2", 12)
    body += text(98, footer, "低", "#b7bbce", 12)
    for i, key in enumerate(("ce", "c1", "c2", "c3", "c4")):
        body += f'<rect x="{121+i*20}" y="{footer-11}" width="13" height="13" rx="3" fill="{palette[key]}" stroke="#44485c"/>'
    body += text(229, footer, "高", "#b7bbce", 12)
    body += text(28 if mobile else 340, 357 if mobile else footer,
                 "底部色条：本轮已吞食格子的累计进度", "#b7bbce", 12)
    if mobile:
        body += text(28, 386, "动画循环播放 · 非实时得分", "#b7bbce", 12)
    return svg(width, height, "dark", "霓虹贡献贪吃蛇与真实贡献统计", body)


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
        for mobile in (False, True):
            suffix = "-mobile" if mobile else ""
            rendered[f"identity{suffix}-{theme}.svg"] = identity_panel(mobile)
            rendered[f"about{suffix}-{theme}.svg"] = identity_panel(mobile, about=True)
        rendered[f"languages-{theme}.svg"] = language_chart(languages, theme)
        rendered[f"contributions-{theme}.svg"] = trend_chart(days, theme)
        rendered[f"languages-mobile-{theme}.svg"] = language_chart(languages, theme, mobile=True)
        rendered[f"contributions-mobile-{theme}.svg"] = trend_chart(days, theme, mobile=True)
    versions = {name: hashlib.sha256(content.encode()).hexdigest()[:12] for name, content in rendered.items()}
    for theme in THEMES:
        path = ROOT / f"images/snake-{theme}.svg"
        if path.exists():
            rendered[path.name] = skin_snake(path.read_text(encoding="utf-8"), days)
            versions[path.name] = hashlib.sha256(rendered[path.name].encode()).hexdigest()[:12]
            mobile_name = f"snake-mobile-{theme}.svg"
            rendered[mobile_name] = skin_snake(path.read_text(encoding="utf-8"), days, mobile=True)
            versions[mobile_name] = hashlib.sha256(rendered[mobile_name].encode()).hexdigest()[:12]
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
        rendered[name] = overview_chart(week, total_repositories, project_count, private_count,
                                        total_bytes, languages, theme)
        versions[name] = hashlib.sha256(rendered[name].encode()).hexdigest()[:12]
        mobile_name = f"overview-mobile-{theme}.svg"
        rendered[mobile_name] = overview_chart(week, total_repositories, project_count, private_count,
                                               total_bytes, languages, theme, mobile=True)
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
    block = f"""## 开发记录

{picture("overview", f"过去七天贡献 {sum(week)} 次，活跃 {sum(v > 0 for v in week)} 天；{total_repositories} 个仓库，{private_count} 个私有；{project_count} 个项目；代码 {byte_size(total_bytes)}", 900, versions)}

{dates[-7]} — {dates[-1]} · UTC

{picture("languages", escape("全部项目的语言代码字节分布：" + language_text.replace(chr(10), "；"), quote=True), 900, versions)}

{picture("contributions", "过去三十天 GitHub 贡献趋势", 900, versions)}
"""
    if (ROOT / "images/snake-light.svg").exists() and (ROOT / "images/snake-dark.svg").exists():
        block += f'\n{picture("snake", f"GitHub 霓虹粒子贡献贪吃蛇；近30天贡献 {sum(days.values())}，活跃 {sum(v > 0 for v in days.values())} 天，单日最高 {max(days.values())}。年度公开格子与近30天统计口径不同。", 900, versions)}\n'
    block += f"""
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
    if "<!-- IDENTITY:START -->" in original:
        result = replace_section(result, "IDENTITY", picture(
            "identity", "Hublot Cheung — 初级开发者，喜欢小游戏和有趣的小项目。A little slow, a little fast.",
            "100%", versions))
    if "<!-- ABOUT:START -->" in original:
        result = replace_section(result, "ABOUT", picture(
            "about", "你好，我是 Hublot，一名软件开发初学者。喜欢设计一些有意思的小游戏，也喜欢折腾好玩的小项目。"
            "从小游戏开始，把想法一点点写成代码，也在每一次尝试中，学习把细节做好。"
            "所知尚浅，保持好奇。欢迎指教，也欢迎一起交流学习。", 900, versions))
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
