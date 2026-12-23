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
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
USER = "HublotCheung"
PROJECT_LABELS = {
    "steel-frontier": "Steel Frontier",
    "iron-veil": "IRON VEIL",
    "cinderwake": "CINDERWAKE",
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
        items = sorted(items[:5] + [("Other", sum(n for _, n in items[5:]))],
                       key=lambda item: (-item[1], item[0]))
    return items


def byte_size(value):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1000


def text(x, y, value, color, size=14, extra=""):
    if size >= 17 and color in COLORS:
        return neon_text(x, y, value, color, size, extra)
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" {extra}>{escape(str(value))}</text>'


def mix_rgb(a, b, t):
    channels = (round(int(a[i:i+2], 16)*(1-t) + int(b[i:i+2], 16)*t) for i in (1, 3, 5))
    return "#" + "".join(f"{v:02x}" for v in channels)


def phosphor(color):
    # A slanted reflection across the letter face, not a stripe down each stroke.
    stops = (("0", mix_rgb(color, "#14308a", .35)), (".32", color),
             (".48", mix_rgb(color, "#d9fffb", .55)), (".78", color),
             ("1", mix_rgb(color, "#342870", .23)))
    return (f'<linearGradient id="face-{color[1:]}" x1="0%" y1="80%" x2="95%" y2="0%">'
            + "".join(f'<stop offset="{s}" stop-color="{c}"/>' for s,c in stops) + '</linearGradient>')


def neon_text(x, y, value, color, size=14, extra="", weight=400):
    """Keep the colored glyph and its typography, without any glow copies."""
    label = escape(str(value))
    base = f'x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" {extra}'
    return (
        f'<text {base} fill="url(#face-{color[1:]})" stroke="{color}" stroke-width=".24" paint-order="stroke">{label}</text>'
    )


def neon_bar(x1, y, x2, width=2.2):
    line = f"M {x1} {y} H {x2}"
    return (
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="18" opacity=".22" '
        'filter="url(#halo-wide)"/>'
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="7" opacity=".6" '
        'filter="url(#halo-mid)"/>'
        f'<path d="{line}" fill="none" stroke="url(#neon-line)" stroke-width="{width}"/>'
    )


def svg(width, height, theme, title, body):
    bg, fg, muted, border = THEMES[theme]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">'
        f'<title id="title">{escape(title)}</title>'
        '<defs>'
        f'{"".join(phosphor(c) for c in COLORS)}'
        '<radialGradient id="aura-cyan"><stop stop-color="#36bdd9" stop-opacity=".045"/>'
        '<stop offset="1" stop-color="#36bdd9" stop-opacity="0"/></radialGradient>'
        '<radialGradient id="aura-violet"><stop stop-color="#946af0" stop-opacity=".05"/>'
        '<stop offset="1" stop-color="#946af0" stop-opacity="0"/></radialGradient>'
        f'<linearGradient id="neon-line" gradientUnits="userSpaceOnUse" x1="28" y1="0" x2="{width-28}" y2="0"><stop stop-color="#3eeaff"/>'
        '<stop offset=".55" stop-color="#b7a6ff"/><stop offset="1" stop-color="#efa6d0"/></linearGradient>'
        '<linearGradient id="area" x1="0" y1="0" x2="0" y2="1">'
        '<stop stop-color="#7ce9f5" stop-opacity=".22"/><stop offset="1" stop-color="#b7a6ff" stop-opacity="0"/></linearGradient>'
        f'<filter id="halo-wide" filterUnits="userSpaceOnUse" x="-100" y="-100" width="{width+200}" height="{height+200}">'
        '<feGaussianBlur stdDeviation="9"/></filter>'
        f'<filter id="halo-mid" filterUnits="userSpaceOnUse" x="-100" y="-100" width="{width+200}" height="{height+200}">'
        '<feGaussianBlur stdDeviation="3.2"/></filter>'
        f'<filter id="halo-tight" filterUnits="userSpaceOnUse" x="-100" y="-100" width="{width+200}" height="{height+200}">'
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
        f'<g font-family="{FONT}" font-weight="400" style="font-variant-numeric:tabular-nums">'
        f'{body}</g></svg>\n'
    )


def language_chart(languages, theme, mobile=False):
    _, fg, muted, border = THEMES[theme]
    items = language_items(languages)
    total = sum(languages.values())
    width = 470 if mobile else 900
    cx, cy, radius = (235, 168, 70) if mobile else (158, 195, 70)
    body = text(28, 35, "Languages", fg, 18)
    body += text(28, 59, "All projects · Code bytes reported by GitHub Linguist", muted, 12)
    body += f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{border}" stroke-width="17"/>'
    legend_x, right, heading_y = (34, 442, 276) if mobile else (338, 872, 88)
    body += text(legend_x+15, heading_y, "Language", muted, 12)
    body += text(right-88, heading_y, "Code", muted, 12, 'text-anchor="end"')
    body += text(right, heading_y, "Share", muted, 12, 'text-anchor="end"')
    offset = 0
    perimeter = 2 * math.pi * radius
    for i, (name, count) in enumerate(items):
        fraction = count / total
        dash = (f'stroke-dasharray="{fraction*perimeter:.3f} {perimeter:.3f}" '
                f'stroke-dashoffset="{-offset*perimeter:.3f}" transform="rotate(-90 {cx} {cy})"')
        # Reuse the typography's exact gradient stops and direction.
        body += (f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" '
                 f'stroke="url(#face-{COLORS[i][1:]})" stroke-width="17" {dash}/>')
        offset += fraction
        x, y = legend_x, (302 if mobile else 116) + i*(40 if mobile else 38)
        body += f'<circle cx="{x}" cy="{y-5}" r="4" fill="{COLORS[i]}"/>'
        body += text(x+15, y, name, "#d4d9e5", 14, 'font-weight="400"')
        body += neon_text(right, y, f"{fraction:.2%}", COLORS[i], 14, 'text-anchor="end"')
        body += text(right-88, y, byte_size(count), muted, 12, 'text-anchor="end"')
        track = right-x-15
        body += f'<rect x="{x+15}" y="{y+9}" width="{track}" height="4" rx="2" fill="#202431"/>'
        body += (f'<rect class="language-bar" data-language="{escape(name,quote=True)}" data-bytes="{count}" '
                 f'x="{x+15}" y="{y+9}" width="{track*fraction:.3f}" height="4" rx="2" fill="url(#face-{COLORS[i][1:]})"/>')
    body += neon_text(cx, cy, byte_size(total), fg, 24, 'text-anchor="middle"')
    body += text(cx, cy+23, "code size", muted, 12, 'text-anchor="middle"')
    if not total:
        body += text(49 if mobile else 353, 302 if mobile else 154, "No language data available", muted)
    return svg(width, 550 if mobile else 354, theme, "Code bytes by language across all projects", body)


def trend_chart(days, theme, mobile=False):
    _, fg, muted, border = THEMES[theme]
    width, height = (470, 270) if mobile else (900, 270)
    end_x = width - 43
    span = end_x - 62
    peak = max(4, max(days.values(), default=0))
    peak = int(math.ceil(peak / 4) * 4)
    body = text(28, 35, "Last 30 days", fg, 18)
    body += text(28, 59, "GitHub contributions · Commits, pull requests and issues", muted, 12)
    for i in range(5):
        y = 214 - i * 32
        body += f'<path d="M 55 {y} H {width-30}" stroke="{border}" opacity=".65"/>'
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
    body += "".join(dots)
    return svg(width, height, theme, "GitHub contributions over the last 30 days", body)


def overview_chart(week, total, project_count, private_count, total_bytes, languages, theme, mobile=False):
    """将真实统计渲染成紧凑的霓虹面板。"""
    _, fg, muted, border = THEMES[theme]
    body = text(28, 35, "A little progress, every day", fg, 18)
    body += text(28, 59, "Last 7 days of contributions + current project snapshot", muted, 12)
    metrics = [
        (str(sum(week)), "7-day contributions", f"{sum(v > 0 for v in week)} / 7 active days"),
        (str(total), "All repositories", f"{total-private_count} public · {private_count} private"),
        (str(project_count), "Projects tracked", "Excludes this profile"),
        (byte_size(total_bytes), "Readable code", "GitHub Linguist"),
    ]
    for index, (value, label, note) in enumerate(metrics):
        if mobile:
            x, y = 28 + (index % 2) * 220, (index // 2) * 130
        else:
            x, y = 28 + index * 220, 0
            if index:
                body += f'<path d="M {x-16} 82 V 179" stroke="{border}" opacity=".6"/>'
        body += neon_text(x, y + 120, value, COLORS[index % 2], 36, 'letter-spacing="-1"')
        body += text(x, y + 150, label, COLORS[index % 2], 14)
        body += text(x, y + 174, note, muted, 12)
    return svg(470 if mobile else 900, 335 if mobile else 206, theme, "Development activity and repository statistics", body)


def picture(stem, alt, width, versions, joined=False):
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
        f'  <img src="images/{stem}-light.svg?v={versions[stem+"-light.svg"]}" alt="{alt}" width="{width}"'
        + (' align="top"' if joined else '') + '>\n'
        '</picture>'
    )


def about_robot(width):
    """One shared 32-second timeline keeps gestures, eyes and sleep in sync."""
    styles = (
        '@keyframes robot-drift{0%,100%{transform:translate(0,0)}'
        '35%{transform:translate(0,-1.6px)}70%{transform:translate(.4px,-.6px)}}'
        '@keyframes robot-move{0%,18%,45%,48%,66%,100%{transform:translate(0,0) rotate(0deg)}'
        '9%,16%{transform:translate(0,-.5px) rotate(-3deg)}'
        '22%,30%,38%{transform:translate(-4px,0) rotate(-20deg)}'
        '26%,34%,42%{transform:translate(4px,0) rotate(20deg)}'
        '24%,28%,32%,36%,40%{transform:translate(0,1.5px) rotate(0deg)}'
        '51%,57%,63%{transform:translate(0,-2px) rotate(0deg)}'
        '54%,60%{transform:translate(0,0) rotate(0deg)}'
        '72%,86%{transform:translate(0,1px) rotate(3deg)}'
        '91%,95%{transform:translate(0,-.5px) rotate(0deg)}}'
        '@keyframes robot-nod{0%,18%,45%,66%,94%,100%{transform:rotate(0deg)}'
        '10%,16%{transform:rotate(-3deg)}'
        '23%,31%,39%{transform:rotate(8deg)}27%,35%,43%{transform:rotate(-8deg)}'
        '51%,57%,63%{transform:rotate(-2deg)}'
        '73%,86%{transform:translateY(1px) rotate(8deg)}90%{transform:rotate(-2deg)}}'
        '@keyframes robot-eyelids{0%,5%,6.1%,15%,16.1%,16.3%,17.4%,27%,28.1%,'
        '39%,40.1%,52%,53.1%,63%,64.1%,69%,92%,100%{transform:scaleY(1)}'
        '5.4%,15.4%,16.7%,27.4%,39.4%,52.4%,63.4%,90.5%{transform:scaleY(.12)}'
        '73%,87%{transform:scaleY(.12)}89%{transform:scaleY(.8)}}'
        '@keyframes robot-left-arm{0%,18%,45%,48%,66%,70%,89%,100%{transform:rotate(0deg)}'
        '22%,30%,38%{transform:rotate(80deg) scale(1.65)}'
        '26%,34%,42%{transform:rotate(-55deg) scale(1.35)}'
        '51%,57%,63%{transform:rotate(70deg)}54%,60%{transform:rotate(0deg)}'
        '74%,85%{transform:rotate(-12deg)}}'
        '@keyframes robot-right-arm{0%,7%,18%,45%,48%,66%,70%,89%,100%{transform:rotate(0deg) scale(1)}'
        '9%,13%,17%{transform:rotate(-50deg) scale(1.35)}'
        '11%,15%{transform:rotate(-85deg) scale(1.35)}'
        '22%,30%,38%{transform:rotate(55deg) scale(1.35)}'
        '26%,34%,42%{transform:rotate(-80deg) scale(1.65)}'
        '51%,57%,63%{transform:rotate(-70deg)}54%,60%{transform:rotate(0deg)}'
        '74%,85%{transform:rotate(12deg)}}'
        '@keyframes robot-left-foot{0%,18%,45%,48%,66%,100%{transform:rotate(0deg)}'
        '22%,30%,38%{transform:translate(-3px,-4px) rotate(45deg)}'
        '26%,34%,42%{transform:translate(1px,0) rotate(-28deg)}'
        '51%,57%,63%{transform:translateX(-1.5px) rotate(24deg)}54%,60%{transform:rotate(0deg)}}'
        '@keyframes robot-right-foot{0%,18%,45%,48%,66%,100%{transform:rotate(0deg)}'
        '22%,30%,38%{transform:translate(-1px,0) rotate(28deg)}'
        '26%,34%,42%{transform:translate(3px,-4px) rotate(-45deg)}'
        '51%,57%,63%{transform:translateX(1.5px) rotate(-24deg)}54%,60%{transform:rotate(0deg)}}'
        '@keyframes robot-sleep{0%,70%,91%,100%{opacity:0;transform:translateY(1px)}'
        '76%,85%{opacity:.75;transform:translateY(-1px)}}'
        '.robot-drift{animation:robot-drift 4.8s ease-in-out infinite}'
        '.robot-motion{animation:robot-move 32s ease-in-out infinite}'
        '.robot-head{animation:robot-nod 32s ease-in-out infinite}'
        '.robot-eyes{transform-box:fill-box;transform-origin:center;animation:robot-eyelids 32s linear infinite}'
        '.robot-left-arm{animation:robot-left-arm 32s ease-in-out infinite}'
        '.robot-right-arm{animation:robot-right-arm 32s ease-in-out infinite}'
        '.robot-left-foot{animation:robot-left-foot 32s ease-in-out infinite}'
        '.robot-right-foot{animation:robot-right-foot 32s ease-in-out infinite}'
        '.robot-z{opacity:0;animation:robot-sleep 32s ease-in-out infinite}'
        '@media(prefers-reduced-motion:reduce){#about-robot *{animation:none!important}'
        '.robot-z{opacity:0!important}}'
    )
    return (
        '<defs><linearGradient id="robot-shell" x1="0" y1="0" x2="1" y2="1">'
        '<stop stop-color="#d9edf2"/><stop offset=".55" stop-color="#9fbbd0"/>'
        '<stop offset="1" stop-color="#b7a6df"/></linearGradient></defs>'
        f'<style>{styles}</style>'
        f'<g id="about-robot" transform="translate({width-54} 36)" aria-hidden="true">'
        '<g class="robot-drift"><g class="robot-motion"><g class="robot-head">'
        '<path d="M 0 -16 V -21" stroke="#9fbbd0" stroke-width="1.5"/>'
        '<circle cy="-23" r="2.5" fill="#7ce9f5"/>'
        '<rect x="-18" y="-8" width="4" height="8" rx="2" fill="#b7a6df"/>'
        '<rect x="14" y="-8" width="4" height="8" rx="2" fill="#9fbbd0"/>'
        '<rect x="-15" y="-16" width="30" height="23" rx="8" fill="url(#robot-shell)"/>'
        '<rect x="-11.5" y="-12" width="23" height="15" rx="5" fill="#111a28"/>'
        '<g class="robot-eyes"><rect x="-7" y="-7" width="4" height="5" rx="2" fill="#7ce9f5"/>'
        '<rect x="3" y="-7" width="4" height="5" rx="2" fill="#b7a6ff"/></g></g>'
        '<rect x="-3" y="7" width="6" height="3" rx="1" fill="#91aabd"/>'
        '<rect x="-10" y="10" width="20" height="12" rx="5" fill="url(#robot-shell)"/>'
        '<rect x="-4" y="13.5" width="8" height="3" rx="1.5" fill="#243647"/>'
        '<g transform="translate(-10 13)"><g class="robot-left-arm">'
        '<path d="M 0 0 L -8 3" stroke="#9fbbd0" stroke-width="3" stroke-linecap="round"/></g></g>'
        '<g transform="translate(10 13)"><g class="robot-right-arm">'
        '<path d="M 0 0 L 8 3" stroke="#9fbbd0" stroke-width="3" stroke-linecap="round"/>'
        '<circle cx="8" cy="3" r="1.8" fill="#d9edf2"/></g></g>'
        '<g transform="translate(-4.5 20)"><g class="robot-left-foot">'
        '<rect x="-2.5" y="1" width="5" height="3" rx="1.5" fill="#9fbbd0"/></g></g>'
        '<g transform="translate(4.5 20)"><g class="robot-right-foot">'
        '<rect x="-2.5" y="1" width="5" height="3" rx="1.5" fill="#b7a6df"/></g></g>'
        '</g>'
        '<g class="robot-z" fill="#b7bbce" font-weight="400">'
        '<text x="21" y="-12" font-size="8">z</text><text x="27" y="-20" font-size="6">z</text>'
        '</g></g></g>'
    )


def identity_panel(mobile=False, about=False):
    width = 470 if mobile else 900
    if about:
        lines = [
            "Hi, I'm Hublot, a beginner in software development.",
            "I enjoy making little games and experimenting with fun projects.",
            "Starting with small games, I turn ideas into code and learn to get the details right.",
            "Still learning, always curious. Feedback and shared learning are always welcome.",
        ]
        if mobile:
            lines = ["Hi, I'm Hublot, a beginner in software development.",
                     "I enjoy making little games",
                     "and experimenting with fun projects.",
                     "I turn ideas into code, one small game at a time,",
                     "learning to get the details right along the way.",
                     "Still learning, always curious.",
                     "Feedback and shared learning are always welcome."]
        body = text(28, 35, "About me", "#7ce9f5", 18)
        body += about_robot(width)
        for i, line in enumerate(lines):
            y = (70+i*25+(10 if i>=1 else 0)+(8 if i>=5 else 0)) if mobile else (70,104,132,166)[i]
            body += text(28, y, line, "#e8eaf4" if i==0 else "#b7bbce", 15 if mobile else 16)
        return svg(width, 274 if mobile else 202, "dark", "About Hublot", body)
    head = (
        '<linearGradient id="type" x1="0%" y1="80%" x2="100%" y2="10%">'
        '<stop stop-color="#70e6f4"/><stop offset=".38" stop-color="#b9f5ff"/>'
        '<stop offset=".56" stop-color="#dadcfb"/><stop offset="1" stop-color="#ae9cff"/></linearGradient>'
        '<linearGradient id="line"><stop stop-color="#08090d" stop-opacity="0"/>'
        '<stop offset=".25" stop-color="#73d7ed"/><stop offset=".52" stop-color="#b1a3ff"/>'
        '<stop offset=".77" stop-color="#d39bbd"/><stop offset="1" stop-color="#08090d" stop-opacity="0"/>'
        '</linearGradient>'
        '<filter id="arc-halo" filterUnits="userSpaceOnUse" x="0" y="0" width="1200" height="580">'
        '<feGaussianBlur stdDeviation="22"/></filter>'
        '<filter id="soft" filterUnits="userSpaceOnUse" x="0" y="0" width="1200" height="580">'
        '<feGaussianBlur stdDeviation="8"/></filter>'
        '<filter id="core" filterUnits="userSpaceOnUse" x="0" y="0" width="1200" height="580">'
        '<feGaussianBlur stdDeviation="2"/></filter>'
    )
    def arc(path):
        return (
            f'<g fill="none" stroke="url(#line)" stroke-linecap="round">'
            f'<path d="{path}" stroke-width="46" opacity=".16" filter="url(#arc-halo)"/>'
            f'<path d="{path}" stroke-width="18" opacity=".26" filter="url(#soft)"/>'
            f'<path d="{path}" stroke-width="6" opacity=".5" filter="url(#core)"/>'
            f'<path d="{path}" stroke-width="1.5"/></g>'
        )
    if mobile:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="580" viewBox="0 0 600 580" '
            'role="img" aria-labelledby="title">'
            '<title id="title">Hublot Cheung — A little slow, a little fast</title>'
            f'<defs>{head}<clipPath id="clip"><rect width="600" height="580" rx="28"/></clipPath></defs>'
            '<g clip-path="url(#clip)"><rect width="600" height="580" fill="#08090d"/>'
            f'<g text-anchor="middle" font-family="{FONT}">'
            '<text x="300" y="86" fill="#a0a1aa" font-size="13" letter-spacing="2.2">'
            'GAMES. IDEAS. LITTLE EXPERIMENTS</text>'
            '<text x="300" y="205" fill="url(#type)" font-size="88" font-weight="600" letter-spacing="-3">Hublot</text>'
            '<text x="300" y="300" fill="url(#type)" font-size="88" font-weight="600" letter-spacing="-3">Cheung</text>'
            '<text x="300" y="373" fill="#e2e2e9" font-size="27" letter-spacing="-.6">A little slow, a little fast</text>'
            '<text x="300" y="419" fill="#9a9ba6" font-size="15">Learning to build things worth playing</text>'
            '<text x="300" y="550" fill="#81838f" font-size="10" letter-spacing="1.5">© HUBLOT CHEUNG</text>'
            '</g>'
            f'{arc("M 70 503 Q 300 454 530 503")}'
            '</g></svg>\n'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="530" viewBox="0 0 1200 530" '
        'role="img" aria-labelledby="title">'
        '<title id="title">Hublot Cheung — A little slow, a little fast</title>'
        f'<defs>{head}<clipPath id="clip"><rect width="1200" height="530" rx="28"/></clipPath></defs>'
        '<g clip-path="url(#clip)"><rect width="1200" height="530" fill="#08090d"/>'
        f'<g text-anchor="middle" font-family="{FONT}">'
        '<text x="600" y="107" fill="#a0a1aa" font-size="15" letter-spacing="3.5">'
        'GAMES. IDEAS. LITTLE EXPERIMENTS</text>'
        '<text x="600" y="232" fill="url(#type)" font-size="108" font-weight="500" letter-spacing="-2" word-spacing="6">Hublot Cheung</text>'
        '<text x="600" y="298" fill="#e2e2e9" font-size="30" font-weight="400" letter-spacing="-.5">A little slow, a little fast</text>'
        '<text x="600" y="348" fill="#9a9ba6" font-size="17">Learning to build things worth playing</text>'
        '<text x="600" y="498" fill="#81838f" font-size="10" letter-spacing="1.5">© HUBLOT CHEUNG</text>'
        '</g>'
        f'{arc("M 235 441 Q 600 391 965 441")}'
        '</g></svg>\n'
    )


def visible_projects(projects):
    return [r for r in sorted(projects, key=lambda r: r["name"].lower())
            if not (r.get("private") or r.get("fork") or r.get("archived"))
            and r["full_name"].split("/")[0].lower() == USER.lower()]


def project_type(repo):
    return "Game" if repo["name"] in PROJECT_LABELS else "Tool" if repo["name"] == "pupu-studio" else "Project"


def project_card(projects, theme, mobile=False):
    visible = visible_projects(projects)
    width, row = (470, 64) if mobile else (900, 56)
    body = text(28, 35, "Small games & experiments", COLORS[0], 18)
    body += text(28, 59, "A little learning with every project", "#b7bbce", 12)
    for i, repo in enumerate(visible):
        name = PROJECT_LABELS.get(repo["name"], repo["name"])
        limit = 22 if mobile else 54
        label = name if len(name)<=limit else name[:limit-1]+"…"
        y = 98+i*row
        body += text(28, y, f"{i+1:02d}", "#b7bbce", 12)
        body += text(62, y, label, "#d4d9e5", 15, 'font-weight="400"')
        body += text(62, y+18, project_type(repo), "#b7bbce", 11)
        for center, caption, fill, ink in ((width*.73, "Play ↗", "#142d35", COLORS[0]),
                                          (width*.91, "Source ↗", "#272238", COLORS[1])):
            if center==width*.73 and repo["name"] not in PROJECT_LABELS:
                continue
            button_width = 74 if mobile else 106
            body += f'<rect x="{center-button_width/2}" y="{y-10}" width="{button_width}" height="30" rx="9" fill="{fill}"/>'
            body += text(center, y+10, caption, ink, 13, 'text-anchor="middle"')
        if i<len(visible)-1:
            body += f'<path d="M 0 {78+(i+1)*row-.5} H {width}" stroke="#29292e"/>'
    for x in (width*.64,width*.82):
        body += f'<path d="M {x} 78 V {78+len(visible)*row}" stroke="#29292e"/>'
    if not visible:
        body += text(28, 98, "New projects are on the way", "#b7bbce", 14)
    return svg(width, 102+max(1,len(visible))*row, theme,
               "Games and projects: "+", ".join(PROJECT_LABELS.get(r["name"],r["name"]) for r in visible), body)


def project_slices(projects, theme, mobile=False):
    """Adjacent linked image slices reproduce one card within GitHub's README rules."""
    source = project_card(projects, theme, mobile)
    width, row = (470, 64) if mobile else (900, 56)
    visible = visible_projects(projects)
    def crop(x, y, w, h):
        return re.sub(r'<svg\b[^>]*>', f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
                      f'viewBox="{x} {y} {w} {h}" preserveAspectRatio="none" '
                      + ('style="background:#08090d" ' if h == row else '')
                      + f'role="img" aria-labelledby="title">', source, count=1)
    pieces = {"projects-top": crop(0, 0, width, 78)}
    for i, repo in enumerate(visible):
        key = hashlib.sha256(repo["full_name"].encode()).hexdigest()[:12]
        for label, start, size in (("name", 0, .64), ("play", .64, .18), ("source", .82, .18)):
            pieces[f"projects-link-{key}-{label}"] = crop(round(start*width,2),78+i*row,round(size*width,2),row)
    pieces["projects-bottom"] = crop(0,78+len(visible)*row,width,24)
    return pieces


def project_intro(projects, versions=None):
    visible = visible_projects(projects)
    if not visible:
        return "Learning interaction design and game rules through small projects."
    if versions is None:
        return "\n".join(f'[{escape(PROJECT_LABELS.get(r["name"],r["name"]))}](https://github.com/{r["full_name"]})'
                         for r in visible)
    def image(stem, alt, size):
        return re.sub(r">\s+<", "><", picture(stem, escape(alt, quote=True), size, versions, joined=True))
    rows = [image("projects-top","Games and projects", "100%")]
    for repo in visible:
        name = PROJECT_LABELS.get(repo["name"], repo["name"])
        source = f'https://github.com/{repo["full_name"]}'
        game = repo["name"] in PROJECT_LABELS
        destination = f'https://hublotcheung.github.io/{repo["name"]}/' if game else source
        key = hashlib.sha256(repo["full_name"].encode()).hexdigest()[:12]
        prefix = f"projects-link-{key}-"
        main = image(prefix+"name",f"{name} · {project_type(repo)}","64%")
        play = image(prefix+"play", f"Play {name}" if game else " ", "18%")
        if game:
            play = f'<a href="{destination}" title="{escape(f"Play {name} in your browser",quote=True)}">{play}</a>'
        code = f'<a href="{source}" title="{escape(f"View source code for {name}",quote=True)}">{image(prefix+"source",f"Source: {name}","18%")}</a>'
        rows.append(main+play+code)
    rows.append(image("projects-bottom"," ", "100%"))
    return '<p>\n'+"<br>".join(rows)+'\n</p>'


def snake_motion(source, segment=0):
    """Read grouped CSS time stops, sort chronologically and retain the loop endpoint."""
    match = re.search(rf"@keyframes s{segment}\{{(.*?)\}}\.s\.s{segment}", source, re.S)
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


def particle_effects(source, trail=None):
    """Release traveling sparks from the trailing edge of the last visible cell."""
    stops, duration = snake_tail_motion(source) if trail is None else trail
    if not stops:
        return '<g id="snake-particles"/>'
    rng = random.Random(7426)
    styles, marks = [], []
    count = max(1, math.ceil(duration / .12))
    for i in range(count):
        birth = i / count
        x, y = motion_point(stops, birth)
        prev = motion_point(stops, max(0, birth-.002/duration))
        dx, dy = x-prev[0], y-prev[1]
        dist = math.hypot(dx, dy)
        if dist < 1e-6 or dist > 6.5:
            continue  # No new trail at rest, during reset, or when the tail index changes.
        tx, ty = dx/dist, dy/dist
        x, y = x-2*tx, y-2*ty
        start = birth * 100
        before = max(0, start - .001)
        for j in range(5):
            name = f"spark{i}_{j}"
            angle = rng.uniform(-1.05, 1.05)
            speed = rng.uniform(14, 48)
            back, side = math.cos(angle)*speed, math.sin(angle)*speed
            vx, vy = -tx*back-ty*side, -ty*back+tx*side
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
    # Bite pulses share the cell's actual disappearance time, including grouped selectors.
    for i, (birth, (x, y)) in enumerate(snake_food_events(source)):
        start = birth * 100
        end = min(100, start + .42 / duration * 100)
        styles.append(
            f'@keyframes bite{i}{{0%,{start-.0001:.4f}%{{opacity:0;transform:scale(.25)}}'
            f'{start:.4f}%{{opacity:.85;transform:scale(.45)}}'
            f'{end:.4f}%,100%{{opacity:0;transform:scale(3.6)}}}}'
        )
        marks.append(
            f'<g transform="translate({x:.2f} {y:.2f})"><circle class="bite" r="2.4" fill="none" '
            f'stroke="#7ce9f5" stroke-width="1" data-born="{birth*duration:.4f}" '
            f'style="opacity:0;animation:bite{i} {duration}s linear infinite"/></g>'
        )
    return '<style>' + "".join(styles) + '</style><g id="snake-particles" aria-hidden="true">' + "".join(marks) + '</g>'


SNAKE_INITIAL = 3
SNAKE_GHOST = 4


def snake_food_events(source, with_level=False):
    """One event per colored contribution cell when its fill becomes empty."""
    try:
        root = ElementTree.fromstring(source)
    except ElementTree.ParseError:
        return []
    events = []
    for cell in root.iter():
        classes = cell.get("class", "").split()
        if cell.tag.rsplit("}", 1)[-1] != "rect" or "c" not in classes:
            continue
        for name in classes:
            if name == "c":
                continue
            match = re.search(rf"@keyframes {re.escape(name)}\{{(.*?)\}}\.c\.{re.escape(name)}\{{",
                              source, re.S)
            if not match:
                continue
            times = []
            for selectors in re.findall(r"([\d.% ,]+)\{fill:var\(--ce\)\}", match[1]):
                times.extend(float(value) / 100 for value in re.findall(r"([\d.]+)%", selectors))
            if times:
                event = (min(times), (float(cell.get("x", 0))+6, float(cell.get("y", 0))+6))
                level = re.search(r"fill:var\(--c([1-4])\)", match[1])
                events.append((*event, int(level[1]) if level else 1) if with_level else event)
                break
    return sorted(events)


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


def snake_history(source, steps):
    # Preserve upstream starting positions rather than stacking all cells on the head.
    initial = [steps[0][1]]
    for k in range(1, SNAKE_INITIAL):
        stops, _ = snake_motion(source, k)
        initial.append(stops[0][1] if stops else (initial[0][0]+16*k, initial[0][1]))
    return list(reversed(initial[1:])) + [point for _, point in steps]


def snake_tail_motion(source):
    steps, duration = snake_steps(source)
    if not steps:
        return [], 0
    history = snake_history(source, steps)
    births = [t for t, _ in snake_food_events(source)]
    # Include both sides of each growth transition. Otherwise interpolation starts
    # following the new tail too early and cuts across corners between grid steps.
    phases = sorted({t for t, _ in steps} | set(births) | {max(0,t-1e-7) for t in births})
    tail, i = [], 0
    for t in phases:
        while i+2 < len(steps) and steps[i+1][0] <= t:
            i += 1
        eaten = sum(b <= t for b in births)
        a, b = history[max(0,i-eaten)], history[max(0,i+1-eaten)]
        w = (t-steps[i][0])/(steps[i+1][0]-steps[i][0])
        tail.append((t, tuple(v+(u-v)*w for v,u in zip(a,b))))
    return tail, duration


def snake_body_layers(source, trail=None):
    """Three distinct starting cells; only real food events reveal new body cells."""
    steps, duration = snake_steps(source)
    if len(steps) < 2:
        return ""
    meals = snake_food_events(source, with_level=True)
    events = [(t, point) for t, point, _ in meals]
    count = SNAKE_INITIAL + len(events)
    styles, marks = [], []
    history = snake_history(source, steps)

    def position(index, offset):
        index = max(0, index - offset + SNAKE_INITIAL - 1)
        return history[index]

    def frames(offset):
        return "".join(
            f"{step[0]*100:.4f}%{{transform:translate({position(i, offset)[0]:.1f}px,"
            f"{position(i, offset)[1]:.1f}px)}}"
            for i, step in enumerate(steps)
        )

    # Rotate the face inside its moving carrier; travel and local acting never
    # compete for the same SVG transform. Keep the last direction while idle.
    def keyframes(name, values):
        styles.append('@keyframes '+name+'{'+''.join(
            f'{t*100:.6f}%{{{v}}}' for t,v in sorted(values.items()))+'}')

    facing = {}
    last = None
    for (phase, (x,y)), (_, (u,v)) in zip(steps, steps[1:]):
        if (x,y) != (u,v):
            angle = round(math.degrees(math.atan2(v-y, u-x)))
            if last != angle:
                facing[phase] = f'transform:rotate({angle}deg)'
                last = angle
    facing.setdefault(0, next(iter(facing.values()), 'transform:rotate(0deg)'))
    facing[1] = f'transform:rotate({last or 0}deg)'
    keyframes('face-turn', facing)
    rest = 'transform:scale(1)'
    jaw = {0:rest, 1:rest}
    waves = [{0:'filter:brightness(1)', 1:'filter:brightness(1)'} for _ in range(3)]
    for i, (t, _, level) in enumerate(meals):
        prev = meals[i-1][0] if i else 0
        nxt = meals[i+1][0] if i+1<len(meals) else 1
        # At most one grid step of anticipation even on faster calendars.
        before = max((s for s,_ in steps if s < t-.0002), default=0)
        lead = min(.10/duration, (t-prev)*.45, t-before)
        recover = min(.12/duration, (nxt-t)*.45)
        jaw.update({t-lead:rest, t-lead*.32:'transform:scale(1.16,.93)',
                    t:'transform:scale(.88,1.12)', t+recover:rest})
        # Compress the wave before the next meal instead of stacking flashes.
        span = min(.34/duration, (nxt-t)*.94)
        for j,wave in enumerate(waves):
            start = t + span*(.04+j*.22)
            wave.update({start:'filter:brightness(1)',
                         start+span*.17:f'filter:brightness({1+(.17+.07*level)*(1-j*.18):.3f})',
                         start+span*.48:'filter:brightness(1)'})
    if meals:
        keyframes('jaw-bite', jaw)
        for j,wave in enumerate(waves,1):
            keyframes(f'neck-wave{j}',wave)
    for k in range(count-1, -1, -1):
        styles.append(f"@keyframes snake-body{k}{{{frames(k)}}}")
        born = 0 if k < SNAKE_INITIAL else events[k-SNAKE_INITIAL][0]
        visible = 1 if not born else 0
        growth = ""
        if born:
            styles.append(f"@keyframes snake-grow{k}{{0%{{opacity:0}}"
                          f"{born*100:.4f}%,100%{{opacity:1}}}}")
            growth = f",snake-grow{k} {duration}s steps(1,end) infinite"
        # Shared spacing updates at each bite: even a three-cell snake spans the palette.
        dark, pale = "#6654c8", "#aff8f3"
        fill = mix_rgb(dark, pale, min(1, k/(SNAKE_INITIAL-1)))
        x, y = position(0, k)
        if k == 0:
            jaw_style = f'animation:jaw-bite {duration}s linear infinite' if meals else ''
            marks.append(
                f'<g class="snake-head" data-index="0" data-born="0.000000" transform="translate({x} {y})" '
                f'style="animation:snake-body0 {duration}s linear infinite"><g class="snake-facing" '
                f'style="{facing[0]};animation:face-turn {duration}s steps(1,end) infinite">'
                f'<g class="snake-jaw" style="{jaw_style}"><rect x="-6.5" y="-6.5" width="13" height="13" '
                f'rx="5" fill="{dark}"/></g></g></g>')
            continue
        if meals and k<=3:
            growth += f',neck-wave{k} {duration}s linear infinite'
        marks.append(
            f'<rect class="snake-cell" data-index="{k}" data-born="{born:.6f}" '
            f'x="-6.5" y="-6.5" width="13" height="13" rx="3.2" fill="{fill}" '
            f'transform="translate({x} {y})" style="opacity:{visible};'
            f'x:calc(-6.5px + {k} * var(--taper-step,2.25px));'
            f'y:calc(-6.5px + {k} * var(--taper-step,2.25px));'
            f'width:calc(13px - {2*k} * var(--taper-step,2.25px));'
            f'height:calc(13px - {2*k} * var(--taper-step,2.25px));'
            f'fill:color-mix(in srgb,{pale} calc({k} * var(--tone-step,50%)),{dark});'
            f'animation:snake-body{k} {duration}s linear infinite{growth}"/>'
        )
    # Sample the actual growing tail's history, never a fixed maximum body length.
    tail, _ = snake_tail_motion(source) if trail is None else trail
    ghosts = []
    for j in range(SNAKE_GHOST):
        ghost_frames = []
        delay = (j+1)*.045/duration
        phases = sorted({0.,1.} | {t+delay for t, _ in tail if t+delay<1})
        for phase in phases:
            x, y = motion_point(tail, max(0, phase-delay))
            ghost_frames.append(f"{phase*100:.7f}%{{transform:translate({x:.2f}px,{y:.2f}px)}}")
        styles.append(f"@keyframes snake-ghost{j}{{{''.join(ghost_frames)}}}")
        styles.append(f"@keyframes snake-fade{j}{{0%{{opacity:0}}"
                      f"2%,100%{{opacity:{.18/(j+1):.3f}}}}}")
        ghosts.append(
            '<rect class="snake-ghost" x="-2" y="-2" width="4" height="4" rx="2" '
            f'fill="#aff8f3" filter="url(#halo-tight)" style="opacity:0;'
            f'animation:snake-ghost{j} {duration}s linear infinite,snake-fade{j} {duration}s linear infinite"/>'
        )
    spacing = "".join(f'{t*100:.4f}%{{--tone-step:{100/(SNAKE_INITIAL+i):.8f}%;--taper-step:{4.5/(SNAKE_INITIAL+i):.8f}px}}'
                      for i, (t, _) in enumerate(events))
    styles.append('@keyframes snake-tone{0%{--tone-step:50%;--taper-step:2.25px}'+spacing+
                  f'100%{{--tone-step:{100/(count-1):.8f}%;--taper-step:{4.5/(count-1):.8f}px}}}}')
    styles.append(f'.snake-body-layer{{animation:snake-tone {duration}s steps(1,end) infinite}}'
                  '@media(prefers-reduced-motion:reduce){.snake-body-layer{animation:none!important}}')
    return ("<style>" + "".join(styles) + "</style>"
            f'<g class="snake-body-layer" data-initial-length="3" data-food-count="{len(events)}" aria-hidden="true">'
            + "".join(ghosts) + "".join(marks) + "</g>")


def replace_section(original, name, body):
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) > original.index(end):
        raise ValueError(f"README must contain exactly one ordered {name} marker pair.")
    return original.split(start)[0] + start + "\n" + body.rstrip() + "\n" + end + original.split(end)[1]


def calendar_annotations(source, end_day, mobile=False):
    """Label months only when the grid geometry agrees with the dated UTC snapshot."""
    root = ElementTree.fromstring(source)
    cells = sorted((float(c.get("x")), float(c.get("y")))
                   for c in root.iter() if "c" in c.get("class","").split())
    if not cells:
        return source
    end = datetime.fromisoformat(end_day).date()
    start = end-timedelta(days=len(cells)-1)
    first_row = (start.weekday()+1)%7
    mapping = {}
    for i, (x,y) in enumerate(cells):
        day = start+timedelta(days=i)
        if abs(y-(2+16*((day.weekday()+1)%7)))>.01 or abs(x-(cells[0][0]+16*((i+first_row)//7)))>.01:
            return source
        mapping[(x,y)] = day
    months = ("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec")
    labels, last_x = [], -1000
    for (x,y), day in mapping.items():
        if day.day==1 and x-last_x >= (115 if mobile else 42):
            label = months[day.month-1]
            if day.month==1:
                label += f" '{day.year%100:02d}"
            labels.append(text(x, -21, label, "#b7bbce", 18 if mobile else 10))
            last_x=x
    def dated(match):
        tag = match[0]
        cell = ElementTree.fromstring(tag)
        day = mapping.get((float(cell.get("x")),float(cell.get("y"))))
        return tag[:-2]+f'><title>{day.isoformat()}</title></rect>' if day else tag
    source = re.sub(r'<rect\b[^>]*class="c(?: [^"]*)?"[^>]*/>', dated, source)
    weekday_size = 18 if mobile else 10
    weekdays = "".join(text(-9, 8+16*row+weekday_size*.35, label, "#b7bbce", weekday_size,
                           'text-anchor="end"')
                       for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")))
    return source.replace("</svg>", '<g id="calendar-months" aria-label="Calendar months">'
                          +"".join(labels)+'</g><g id="calendar-weekdays" aria-label="Days of the week">'
                          +weekdays+"</g></svg>")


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
    if days:
        source = calendar_annotations(source, max(days), mobile)
    trail = snake_tail_motion(source)
    effects = particle_effects(source, trail)
    body_layer = snake_body_layers(source, trail)
    source = source.replace("</svg>", effects + body_layer + "</svg>")
    source = source.replace("</svg>", (
        f'<style>{".s{opacity:0;filter:none;stroke:none}" if body_layer else ""}.u{{height:3px;opacity:.38}}'
        '@media(prefers-reduced-motion:reduce){.s,.c,.u{animation:none!important}'
        '.snake-cell,.snake-ghost,.snake-head{animation:none!important;opacity:0!important}'
        '.snake-cell[data-born="0.000000"],.snake-head{opacity:1!important}'
        '.snake-facing,.snake-jaw{animation:none!important}'
        '#snake-particles{display:none}.particle,.bite{animation:none!important}}</style></svg>'
    ))
    width, height = (470, 450) if mobile else (900, 445)
    body = text(28, 35, "Contribution snake", "#7ce9f5", 18)
    body += text(28, 59, "30-day activity · Annual public contribution grid", "#b7bbce", 12)
    if days:
        counts = list(days.values())
        metrics = [(sum(counts), "Contributions"), (sum(n > 0 for n in counts), "Active days"),
                   (max(counts, default=0), "Daily peak")]
        for i, (value, label) in enumerate(metrics):
            x = 28 + i * ((width-56)/3)
            body += neon_text(x, 107, value, COLORS[i], 30)
            body += text(x, 133, label, "#d0d3e2", 12 if mobile else 14)
        body += text(28, 157, "From · UTC", "#b7bbce", 11)
        body += text(28, 178, min(days), "#d4d9e5", 14)
        body += text(width/2+10, 157, "Through · UTC", "#b7bbce", 11)
        body += text(width/2+10, 178, max(days), "#d4d9e5", 14)
    body += text(28, 210, "Past year · Public contribution cells", "#d0d3e2", 12)
    # Nested viewBox preserves all original coordinates and avoids clipping moving segments.
    grid_y, grid_h = (218, 103) if mobile else (218, 185)
    grid_viewbox = viewbox.group(1)
    if 'id="calendar-weekdays"' in source:
        vx, vy, vw, vh = map(float, bounds)
        axis_left = min(vx, -60)
        grid_viewbox = f"{axis_left:g} {vy:g} {vw+vx-axis_left:g} {vh:g}"
    source = re.sub(r'<svg\b[^>]*>', (
        f'<svg x="20" y="{grid_y}" width="{width-40}" height="{grid_h}" '
        f'viewBox="{grid_viewbox}" xmlns="http://www.w3.org/2000/svg">'
    ), source, count=1)
    # Keep a non-rendered original for exact repeatable restyling, including upstream CSS.
    body += f'<metadata id="snake-source">{escape(raw)}</metadata>' + source
    footer = 347 if mobile else 411
    body += text(28, footer, "Intensity", "#d0d3e2", 12)
    body += text(98, footer, "Low", "#b7bbce", 12)
    for i, key in enumerate(("ce", "c1", "c2", "c3", "c4")):
        body += f'<rect x="{130+i*20}" y="{footer-11}" width="13" height="13" rx="3" fill="{palette[key]}" stroke="#44485c"/>'
    body += text(237, footer, "High", "#b7bbce", 12)
    body += text(28 if mobile else 340, 377 if mobile else footer,
                 "Progress bar: cells eaten during this loop", "#b7bbce", 12)
    if mobile:
        body += text(28, 406, "Looping animation · Not a live score", "#b7bbce", 12)
    return svg(width, height, "dark", "Neon contribution snake and contribution statistics", body)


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
            for stem, content in project_slices(projects, theme, mobile).items():
                rendered[f"{stem}{suffix}-{theme}.svg"] = content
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
    updated = now.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M (UTC+8)")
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
    language_text = "\n".join(language_rows) or "No language data reported by GitHub."
    block = f"""## Development log

{picture("overview", f"{sum(week)} contributions over 7 days; {sum(v > 0 for v in week)} active days; {total_repositories} repositories, {private_count} private; {project_count} projects; {byte_size(total_bytes)} of code", 900, versions)}

{dates[-7]} — {dates[-1]} · UTC

{picture("languages", escape("Code bytes by language: " + language_text.replace(chr(10), "; "), quote=True), 900, versions)}

{picture("contributions", "GitHub contributions over the last 30 days", 900, versions)}
"""
    if (ROOT / "images/snake-light.svg").exists() and (ROOT / "images/snake-dark.svg").exists():
        block += f'\n{picture("snake", f"Neon contribution snake: {sum(days.values())} contributions in 30 days, {sum(v > 0 for v in days.values())} active days, daily peak {max(days.values())}. Annual public cells and 30-day statistics use different scopes.", 900, versions)}\n'
    block += f"""
## Let's connect

Let's share ideas and learn together. Try a game, explore the source, or leave your thoughts in a project.

[All projects ↗](https://github.com/{USER}?tab=repositories) · [Say hello ↗](https://github.com/{USER}/{USER}/issues)

![Profile Views](https://komarev.com/ghpvc/?username={USER}&style=flat-square&color=615c91&label=PROFILE+VIEWS)

---

**Last updated**: {updated}
"""
    readme_path = ROOT / "README.md"
    original = readme_path.read_text(encoding="utf-8")
    result = replace_section(original, "PROJECTS", project_intro(projects, versions))
    result = replace_section(result, "PROFILE", block)
    if "<!-- IDENTITY:START -->" in original:
        result = replace_section(result, "IDENTITY", picture(
            "identity", "Hublot Cheung — A beginner who enjoys little games and fun projects. A little slow, a little fast",
            "100%", versions))
    if "<!-- ABOUT:START -->" in original:
        result = replace_section(result, "ABOUT", picture(
            "about", "Hi, I'm Hublot, a beginner in software development. I enjoy making little games and fun projects. "
            "I turn ideas into code and learn to get the details right. Still learning, always curious. "
            "Feedback and shared learning are always welcome.", 900, versions))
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
    # Retire only the previous generator's per-project cards.
    for obsolete in assets.glob("project-*.svg"):
        if re.fullmatch(r"project-[0-9a-f]{12}(?:-mobile)?-(?:dark|light)\.svg", obsolete.name):
            obsolete.unlink()
    for obsolete in assets.glob("projects*.svg"):
        if obsolete.name not in rendered and re.fullmatch(
                r"projects(?:-link-[0-9a-f]{12}-(?:name|play|source))?(?:-mobile)?-(?:dark|light)\.svg",
                obsolete.name):
            obsolete.unlink()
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
