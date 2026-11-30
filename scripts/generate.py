#!/usr/bin/env python3
"""Build the animated SVG cards and README.md for the GitHub profile.

Reads profile.json, pulls live numbers from the GitHub GraphQL API and writes
assets/<card>-{dark,light}.svg plus README.md. Token comes from GH_TOKEN,
GITHUB_TOKEN or the local `gh` CLI.
"""
from __future__ import annotations

import colorsys
import datetime as dt
import io
import json
import os
import pathlib
import random
import subprocess
import urllib.request
from collections import Counter
from xml.sax.saxutils import escape

from PIL import Image, ImageFilter, ImageOps

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "profile.json").read_text())
OUT = ROOT / "assets"
W = 1200
FONT = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,'Liberation Mono',monospace"

PALETTES = {
    "dark": dict(card="#0a0f1e", card2="#0e1428", border="#1d2645", dim="#1c2443",
                 text="#e8ecff", sub="#a9b2d6", muted="#626d96",
                 a1="#8b9cff", a2="#5eead4", a3="#c084fc", neutral="#cdd5ff"),
    "light": dict(card="#fbfcff", card2="#f2f4fc", border="#dde2f2", dim="#dfe4f3",
                  text="#121733", sub="#3e4770", muted="#7a84a8",
                  a1="#4f5fe0", a2="#0d9488", a3="#9333ea", neutral="#2b3266"),
}

LANG_ABBR = {
    "Python": "PY", "TypeScript": "TS", "JavaScript": "JS", "Jupyter Notebook": "NB",
    "C++": "C++", "C": "C", "Shell": "SH", "HTML": "</>", "CSS": "CSS", "Java": "JV",
    "Go": "GO", "Rust": "RS", "Cuda": "CU", "Kotlin": "KT", "Swift": "SW",
}


# ---------------------------------------------------------------- data

def token() -> str:
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(key):
            return os.environ[key]
    return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                          check=True).stdout.strip()


QUERY = """query($login: String!) {
  user(login: $login) {
    avatarUrl
    followers { totalCount }
    repositories(ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false, first: 100,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes { name description url createdAt primaryLanguage { name color } }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}"""


def fetch() -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": CFG["login"]}}).encode(),
        headers={"Authorization": f"bearer {token()}", "User-Agent": "profile-card-generator"},
    )
    with urllib.request.urlopen(req) as resp:
        payload = json.load(resp)
    if payload.get("errors"):
        raise SystemExit(f"GitHub API error: {payload['errors']}")
    return payload["data"]["user"]


def summarize(user: dict) -> dict:
    cal = user["contributionsCollection"]["contributionCalendar"]
    weeks = [w["contributionDays"] for w in cal["weeks"]]
    days = [d for w in weeks for d in w]
    counts = [d["contributionCount"] for d in days]

    longest = run = 0
    for c in counts:
        run = run + 1 if c else 0
        longest = max(longest, run)
    i = len(counts) - 1
    if counts[i] == 0:  # today not started yet: keep yesterday's streak alive
        i -= 1
    current = 0
    while i >= 0 and counts[i]:
        current, i = current + 1, i - 1

    active = sum(1 for c in counts if c)
    repos = user["repositories"]["nodes"]
    langs = Counter(r["primaryLanguage"]["name"] for r in repos if r["primaryLanguage"])
    colors = {r["primaryLanguage"]["name"]: r["primaryLanguage"]["color"] or "#8b9cff"
              for r in repos if r["primaryLanguage"]}
    return dict(
        avatar=user["avatarUrl"],
        followers=user["followers"]["totalCount"],
        repo_count=user["repositories"]["totalCount"],
        repos={r["name"]: r for r in repos},
        langs=langs, lang_colors=colors,
        total=cal["totalContributions"], weeks=weeks, days=days,
        active=active, longest=longest, current=current,
        best=max(days, key=lambda d: d["contributionCount"]),
        last_30=sum(counts[-30:]),
        per_active=round(sum(counts) / active, 1) if active else 0,
    )


# ---------------------------------------------------------------- svg helpers

def esc(text: str) -> str:
    return escape(str(text), {'"': "&quot;"})


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def mix(c1: str, c2: str, t: float) -> str:
    a, b = rgb(c1), rgb(c2)
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def readable(color: str, mode: str) -> str:
    """Lift or sink a language color so it reads on the card background."""
    r, g, b = (x / 255 for x in rgb(color))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = max(l, 0.62) if mode == "dark" else min(l, 0.38)
    return "#" + "".join(f"{round(x * 255):02x}" for x in colorsys.hls_to_rgb(h, l, max(s, 0.45)))


def fmt(n: int) -> str:
    return f"{n:,}"


BASE_CSS = """
.dash{animation:dash 28s linear infinite}
@keyframes dash{to{stroke-dashoffset:-280}}
.rise{animation:rise .9s cubic-bezier(.2,.7,.2,1) backwards}
@keyframes rise{from{opacity:0;transform:translateY(10px)}}
.pulse{animation:pulse 2.4s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:.35}50%{opacity:1}}
.blink{animation:blink 1.1s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
.spin{transform-box:fill-box;transform-origin:center;animation:spin 60s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.twinkle{animation:twinkle 5s ease-in-out infinite}
@keyframes twinkle{0%,100%{opacity:1}50%{opacity:.25}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
"""


def svg(p: dict, h: int, body: str, css: str = "", defs: str = "", label: str = "") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}" '
        f'role="img" aria-label="{esc(label)}" font-family="{FONT}">\n'
        f"<style>{BASE_CSS}{css}</style>\n<defs>{defs}</defs>\n"
        f'<rect x=".5" y=".5" width="{W - 1}" height="{h - 1}" rx="20" fill="{p["card"]}" stroke="{p["border"]}"/>\n'
        f"{body}\n</svg>\n"
    )


def header(p: dict, label: str, title: str) -> str:
    return (
        f'<text x="56" y="64" font-size="13" letter-spacing="3" fill="{p["muted"]}">{esc(label.upper())}</text>'
        f'<text x="56" y="112" font-size="34" fill="{p["text"]}">{esc(title)}</text>'
        f'<line class="dash" x1="56" y1="148" x2="{W - 56}" y2="148" stroke="{p["dim"]}" stroke-dasharray="6 8"/>'
    )


def wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + [line] if line else lines


def aurora(p: dict, h: int) -> tuple[str, str, str]:
    """Soft drifting color fields behind a card."""
    defs = (
        '<filter id="blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="70"/></filter>'
        f'<clipPath id="cardclip"><rect width="{W}" height="{h}" rx="20"/></clipPath>'
    )
    css = (
        ".drift1{animation:drift1 18s ease-in-out infinite alternate}"
        "@keyframes drift1{to{transform:translate(-120px,40px)}}"
        ".drift2{animation:drift2 22s ease-in-out infinite alternate}"
        "@keyframes drift2{to{transform:translate(140px,-30px)}}"
    )
    o = 0.16 if p is PALETTES["dark"] else 0.10
    body = (
        f'<g clip-path="url(#cardclip)" filter="url(#blur)">'
        f'<ellipse class="drift1" cx="{W * .72:.0f}" cy="{h * .35:.0f}" rx="260" ry="150" fill="{p["a1"]}" opacity="{o}"/>'
        f'<ellipse class="drift2" cx="{W * .25:.0f}" cy="{h * .95:.0f}" rx="300" ry="120" fill="{p["a3"]}" opacity="{o * .7:.2f}"/>'
        f'<ellipse class="drift1" cx="{W * .45:.0f}" cy="{h * .05:.0f}" rx="220" ry="90" fill="{p["a2"]}" opacity="{o * .6:.2f}"/>'
        "</g>"
    )
    return body, css, defs


# ---------------------------------------------------------------- cards

def load_portrait(avatar_url: str) -> Image.Image:
    """The cut-out photo from profile.json (RGBA, transparent background), else the GitHub avatar."""
    if CFG.get("portrait"):
        return Image.open(ROOT / CFG["portrait"]).convert("RGBA")
    sep = "&" if "?" in avatar_url else "?"
    with urllib.request.urlopen(f"{avatar_url}{sep}s=460") as resp:
        return Image.open(io.BytesIO(resp.read())).convert("RGBA")


def portrait(p: dict, mode: str, img: Image.Image, box: tuple[int, int, int, int]) -> tuple[str, str]:
    """Photo as an ASCII glyph matrix with a scanning light wave."""
    x0, y0, bw, bh = box
    cols = 92
    cell = bw / cols
    rows = int(bh / cell)
    # center-crop to the box aspect (keep the top: that's where the face is)
    ar = bw / bh
    if img.width / img.height > ar:
        nw = round(img.height * ar)
        img = img.crop(((img.width - nw) // 2, 0, (img.width + nw) // 2, img.height))
    else:
        nh = round(img.width / ar)
        img = img.crop((0, 0, img.width, nh))
    # sharpen at full size so eyes, brows and mouth survive the downsample
    gray_full = ImageOps.grayscale(img.convert("RGB")).filter(ImageFilter.UnsharpMask(radius=3, percent=180, threshold=2))
    alpha = img.getchannel("A").resize((cols, rows), Image.LANCZOS)
    gray = gray_full.resize((cols, rows), Image.LANCZOS)
    # equalize over subject pixels only: each glyph's brightness is its rank within the person
    subject = sorted(g for g, a in zip(gray.tobytes(), alpha.tobytes()) if a > 128) or [0, 255]
    rank = {}
    for i, g in enumerate(subject):
        rank.setdefault(g, i / max(1, len(subject) - 1))
    levels = sorted(rank)

    def level(g: int) -> float:
        nearest = min(levels, key=lambda k: abs(k - g))
        return rank[nearest]
    ramp = " .:-=+*#%@"
    step = 0.045
    sweep = rows * step
    dur = sweep + 2.5
    top, bottom = rgb(p["a1"]), rgb(p["a2"])

    groups = []
    for r in range(rows):
        glyphs = []
        tint = "#" + "".join(f"{round(a + (b - a) * (r / rows) ** 1.6):02x}" for a, b in zip(top, bottom))
        for c in range(cols):
            a = alpha.getpixel((c, r)) / 255
            if a < .5:
                continue
            lum = level(gray.getpixel((c, r)))
            ink = lum if mode == "dark" else 1 - lum  # dark mode: light = dense; light mode: dark = dense
            ink = .12 + .88 * ink ** (1.15 if mode == "dark" else .8)
            floor = .3 if mode == "dark" else .5
            idx = max(1, min(len(ramp) - 1, round(ink * (len(ramp) - 1))))
            glyphs.append(
                f'<text x="{x0 + (c + .5) * cell:.1f}" fill-opacity="{floor + (1 - floor) * ink:.2f}">{ramp[idx]}</text>'
            )
        if glyphs:
            groups.append(
                f'<g class="sr" fill="{tint}" transform="translate(0 {y0 + (r + .8) * cell:.1f})" style="animation-delay:{r * step:.2f}s">'
                + "".join(glyphs) + "</g>"
            )
    end = sweep / dur * 100
    css = (
        f".sr{{opacity:.62;animation:sr {dur:.2f}s ease-out infinite}}"
        f"@keyframes sr{{0%{{opacity:.62}}4%{{opacity:1}}22%,100%{{opacity:.62}}}}"
        f".scan{{opacity:0;animation:scan {dur:.2f}s linear infinite}}"
        f"@keyframes scan{{0%{{transform:translateY(0);opacity:0}}1%{{opacity:.9}}{end:.1f}%{{transform:translateY({bh}px);opacity:.9}}{end + .1:.1f}%,100%{{opacity:0}}}}"
    )
    body = (
        f'<g font-size="{cell * 1.35:.1f}" text-anchor="middle" font-weight="700">' + "".join(groups) + "</g>"
        f'<rect class="scan" x="{x0}" y="{y0}" width="{bw}" height="2" fill="{p["a2"]}" opacity=".9"/>'
        f'<rect class="scan" x="{x0}" y="{y0 - 18}" width="{bw}" height="18" fill="url(#scanfade)"/>'
    )
    return body, css


def hero(p: dict, mode: str, d: dict, avatar: Image.Image) -> str:
    h = 640
    glow, glow_css, glow_defs = aurora(p, h)
    l1, l2 = CFG["wordmark"]
    size = 92
    span = max(len(l1), len(l2)) * size * .6
    defs = glow_defs + (
        f'<linearGradient id="wm" gradientUnits="userSpaceOnUse" x1="56" x2="{56 + span:.0f}" spreadMethod="repeat">'
        f'<stop offset="0" stop-color="{p["a1"]}"/><stop offset=".35" stop-color="{p["a2"]}"/>'
        f'<stop offset=".7" stop-color="{p["a3"]}"/><stop offset="1" stop-color="{p["a1"]}"/>'
        f'<animateTransform attributeName="gradientTransform" type="translate" from="0 0" to="{span:.0f} 0" dur="9s" repeatCount="indefinite"/>'
        "</linearGradient>"
        f'<linearGradient id="scanfade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{p["a2"]}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{p["a2"]}" stop-opacity=".25"/></linearGradient>'
    )

    def word(text: str, y: int) -> str:
        depth = 8
        layers = []
        for i in range(depth, 0, -1):
            shade = mix(p["card"], p["a1"], .18 + .32 * (1 - i / depth))
            layers.append(f'<text x="{56 + i * 1.5:.1f}" y="{y + i * 1.5:.1f}" fill="{shade}">{esc(text)}</text>')
        layers.append(f'<text x="56" y="{y}" fill="url(#wm)" stroke="{p["card"]}" stroke-width=".6">{esc(text)}</text>')
        return "".join(layers)

    box = (764, 94, 380, 380)
    face, face_css = portrait(p, mode, avatar, box)
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    role = CFG["role_line"]
    cursor_x = 56 + len(role) * 18 * .6 + 8

    stats = [("Repositories", d["repo_count"]), ("Contributions", d["total"]),
             ("Active days", d["active"]), ("Followers", d["followers"])]
    col = (W - 112) / 4
    stat_svg = "".join(
        f'<g class="rise" style="animation-delay:{.4 + i * .12:.2f}s">'
        f'<text x="{56 + i * col:.0f}" y="542" font-size="12" letter-spacing="2.5" fill="{p["muted"]}">{label.upper()}</text>'
        f'<circle class="pulse" style="animation-delay:{i * .6:.1f}s" cx="{56 + (i + 1) * col - 28:.0f}" cy="538" r="3" fill="{p["a1"]}"/>'
        f'<text x="{56 + i * col:.0f}" y="594" font-size="36" fill="{p["text"]}">{fmt(value)}</text></g>'
        for i, (label, value) in enumerate(stats)
    )

    body = (
        glow
        + f'<text x="56" y="64" font-size="13" letter-spacing="3" fill="{p["muted"]}">{esc(CFG["login"].upper())} / LIVING IDENTITY</text>'
        + f'<text x="{W - 56}" y="64" font-size="13" text-anchor="end" fill="{p["muted"]}">@{esc(CFG["login"])}</text>'
        # orbit rings behind the portrait
        + f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="206" fill="none" stroke="{p["border"]}" stroke-dasharray="2 7"/>'
        + f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="188" fill="none" stroke="{p["a1"]}" stroke-opacity=".18"/>'
        + f'<g class="spin" style="animation-duration:24s"><circle cx="{cx:.0f}" cy="{cy:.0f}" r="206" fill="none" stroke="none"/>'
        + f'<circle cx="{cx:.0f}" cy="{cy - 206:.0f}" r="4" fill="{p["a2"]}"/></g>'
        + face
        # identity text
        + f'<text class="rise" x="56" y="152" font-size="13" letter-spacing="3" fill="{p["a2"]}">HELLO, WORLD. I\'M</text>'
        + f'<g class="rise" style="animation-delay:.15s" font-size="{size}" font-weight="800">{word(l1, 252)}{word(l2, 350)}</g>'
        + f'<g class="rise" style="animation-delay:.3s"><text x="56" y="414" font-size="18" fill="{p["sub"]}">{esc(role)}</text>'
        + f'<rect class="blink" x="{cursor_x:.0f}" y="399" width="10" height="18" fill="{p["a2"]}"/>'
        + f'<text x="56" y="444" font-size="14" fill="{p["muted"]}">{esc(CFG["location"])}</text></g>'
        + f'<line x1="56" y1="500" x2="{W - 56}" y2="500" stroke="{p["dim"]}"/>'
        + stat_svg
    )
    return svg(p, h, body, glow_css + face_css, defs, f"{CFG['display_name']} animated ASCII portrait and wordmark")


def highlights(p: dict, mode: str, d: dict) -> str:
    items = CFG["highlights"][:3]
    col = (W - 112) / 3
    wrapped = [wrap(it["text"], 34) for it in items]
    h = 330 + 24 * max(len(w) for w in wrapped) + 40
    css = (".slide{animation:slide 4s ease-in-out infinite alternate}"
           "@keyframes slide{to{transform:translateX(110px)}}")
    body = header(p, "Current focus", "What I'm building toward")
    for i, (it, lines) in enumerate(zip(items, wrapped)):
        x = 56 + i * col
        desc = "".join(f'<text x="{x:.0f}" y="{334 + j * 24}" font-size="15" fill="{p["sub"]}">{esc(t)}</text>'
                       for j, t in enumerate(lines))
        body += (
            f'<g class="rise" style="animation-delay:{.2 + i * .18:.2f}s">'
            f'<text x="{x:.0f}" y="234" font-size="48" fill="{p["a1"]}">{i + 1:02d}</text>'
            f'<line x1="{x:.0f}" y1="262" x2="{x + col - 56:.0f}" y2="262" stroke="{p["dim"]}"/>'
            f'<rect class="slide" style="animation-delay:{i * .7:.1f}s" x="{x:.0f}" y="261" width="40" height="2" fill="{p["a2"]}"/>'
            f'<text x="{x:.0f}" y="300" font-size="21" fill="{p["text"]}">{esc(it["title"])}</text>'
            f"{desc}</g>"
        )
    return svg(p, h, body, css, label="Current focus areas")


def stack(p: dict, mode: str, d: dict) -> str:
    top = d["langs"].most_common(8)
    total = sum(d["langs"].values())
    per_row, gap = 4, 20
    cw = (W - 112 - gap * (per_row - 1)) / per_row
    ch = 128
    rows = (len(top) + per_row - 1) // per_row
    h = 180 + rows * (ch + gap) + 24
    css = (".bar{transform-box:fill-box;transform-origin:left;"
           "animation:grow 1.4s cubic-bezier(.2,.7,.2,1) backwards}"
           "@keyframes grow{from{transform:scaleX(0)}}")
    body = header(p, "Toolbox", "The languages behind the work")
    for i, (name, n) in enumerate(top):
        x = 56 + (i % per_row) * (cw + gap)
        y = 180 + (i // per_row) * (ch + gap)
        color = readable(d["lang_colors"].get(name, p["a1"]), mode)
        share = n / total
        abbr = LANG_ABBR.get(name, name[:2].upper())
        delay = .15 + i * .1
        body += (
            f'<g class="rise" style="animation-delay:{delay:.2f}s">'
            f'<rect x="{x:.0f}" y="{y}" width="{cw:.0f}" height="{ch}" rx="14" fill="{p["card2"]}" stroke="{p["border"]}"/>'
            f'<rect x="{x + 20:.0f}" y="{y + 20}" width="38" height="34" rx="8" fill="{color}" fill-opacity=".14" stroke="{color}" stroke-opacity=".5"/>'
            f'<text x="{x + 39:.0f}" y="{y + 42}" font-size="12" font-weight="700" text-anchor="middle" fill="{color}">{esc(abbr)}</text>'
            f'<text x="{x + 20:.0f}" y="{y + 82}" font-size="17" fill="{p["text"]}">{esc(name)}</text>'
            f'<text x="{x + 20:.0f}" y="{y + 102}" font-size="12" fill="{p["muted"]}">{share:.0%} of public repos</text>'
            f'<rect x="{x + 20:.0f}" y="{y + 112}" width="{cw - 40:.0f}" height="3" rx="1.5" fill="{p["dim"]}"/>'
            f'<rect class="bar" style="animation-delay:{delay + .3:.2f}s" x="{x + 20:.0f}" y="{y + 112}" width="{max(4, (cw - 40) * share / (top[0][1] / total)):.0f}" height="3" rx="1.5" fill="{color}"/>'
            "</g>"
        )
    return svg(p, h, body, css, label="Most used languages")


def projects(p: dict, mode: str, d: dict) -> str:
    items = [it for it in CFG["projects"] if it["repo"] in d["repos"]][:6]
    h = 520
    rnd = random.Random(7)
    stars = "".join(
        f'<circle class="twinkle" style="animation-delay:{rnd.uniform(0, 5):.1f}s;animation-duration:{rnd.uniform(3, 7):.1f}s" '
        f'cx="{rnd.uniform(40, W - 40):.0f}" cy="{rnd.uniform(170, h - 30):.0f}" r="{rnd.choice([.8, 1, 1.3]):.1f}" fill="{p["sub"]}" opacity=".5"/>'
        for _ in range(70)
    )
    n = len(items)
    xs = [140 + i * (W - 280) / max(1, n - 1) for i in range(n)]
    ys = [300 if i % 2 == 0 else 238 for i in range(n)]
    css = (".flow{animation:flow 3s linear infinite}@keyframes flow{to{stroke-dashoffset:-24}}"
           ".halo{transform-box:fill-box;transform-origin:center;animation:halo 3.2s ease-out infinite}"
           "@keyframes halo{0%{transform:scale(.85);opacity:.6}100%{transform:scale(1.35);opacity:0}}")
    links = "".join(
        f'<path class="flow" d="M{xs[i]:.0f} {ys[i]} Q{(xs[i] + xs[i + 1]) / 2:.0f} {min(ys[i], ys[i + 1]) - 60} {xs[i + 1]:.0f} {ys[i + 1]}" '
        f'fill="none" stroke="{p["a1"]}" stroke-opacity=".4" stroke-dasharray="4 8"/>'
        for i in range(n - 1)
    )
    nodes = ""
    for i, it in enumerate(items):
        repo = d["repos"][it["repo"]]
        lang = (repo["primaryLanguage"] or {}).get("name", "Code")
        color = readable((repo["primaryLanguage"] or {}).get("color") or p["a1"], mode)
        r = 38 if i == 0 else 30
        x, y = xs[i], ys[i]
        nodes += (
            f'<g class="rise" style="animation-delay:{.2 + i * .15:.2f}s">'
            f'<circle class="halo" style="animation-delay:{i * .5:.1f}s" cx="{x:.0f}" cy="{y}" r="{r + 6}" fill="none" stroke="{color}"/>'
            f'<circle class="spin" cx="{x:.0f}" cy="{y}" r="{r + 12}" fill="none" stroke="{p["border"]}" stroke-dasharray="3 6"/>'
            f'<circle cx="{x:.0f}" cy="{y}" r="{r}" fill="{p["card2"]}" stroke="{color}" stroke-opacity=".7"/>'
            f'<text x="{x:.0f}" y="{y + 5}" font-size="{15 if i == 0 else 13}" font-weight="700" text-anchor="middle" fill="{color}">{esc(LANG_ABBR.get(lang, lang[:2].upper()))}</text>'
            f'<text x="{x:.0f}" y="{y + r + 40}" font-size="15" text-anchor="middle" fill="{p["text"]}">{esc(it.get("label", it["repo"]))}</text>'
            f'<text x="{x:.0f}" y="{y + r + 60}" font-size="12" text-anchor="middle" fill="{p["muted"]}">{esc(lang)} · {repo["createdAt"][:4]}</text>'
            "</g>"
        )
    body = header(p, "Project constellation", "Things I've built and shipped") + stars + links + nodes
    return svg(p, h, body, css, label="Featured projects")


def stats(p: dict, mode: str, d: dict) -> str:
    h = 420
    weekly = [sum(x["contributionCount"] for x in w) for w in d["weeks"]]
    peak = max(weekly) or 1
    x0, x1, y0, y1 = 56, W - 56, 300, 380
    pts = [(x0 + i * (x1 - x0) / (len(weekly) - 1), y1 - (y1 - y0) * v / peak) for i, v in enumerate(weekly)]
    line = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    area = line + f" L{x1} {y1} L{x0} {y1} Z"
    best = d["best"]
    items = [("Last 30 days", fmt(d["last_30"])), ("Longest streak", f"{d['longest']}d"),
             ("Best day", fmt(best["contributionCount"])), ("Per active day", str(d["per_active"]))]
    col = (W - 112) / 4
    defs = (f'<linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{p["a1"]}" stop-opacity=".35"/>'
            f'<stop offset="1" stop-color="{p["a1"]}" stop-opacity="0"/></linearGradient>')
    css = (".draw{stroke-dasharray:1;animation:draw 2.4s .5s cubic-bezier(.4,0,.2,1) backwards}"
           "@keyframes draw{from{stroke-dashoffset:1}}"
           ".fade{animation:rise 1.2s 1.6s backwards}")
    body = header(p, "Profile signal", "Momentum, week by week")
    for i, (label, value) in enumerate(items):
        x = 56 + i * col
        body += (f'<g class="rise" style="animation-delay:{.15 + i * .12:.2f}s">'
                 f'<text x="{x:.0f}" y="222" font-size="40" fill="{p["text"]}">{esc(value)}</text>'
                 f'<text x="{x:.0f}" y="252" font-size="12" letter-spacing="2.5" fill="{p["muted"]}">{label.upper()}</text></g>')
    lx, ly = pts[-1]
    body += (
        f'<path class="fade" d="{area}" fill="url(#area)"/>'
        f'<path class="draw" d="{line}" pathLength="1" fill="none" stroke="{p["a1"]}" stroke-width="2" stroke-linejoin="round"/>'
        f'<circle class="pulse" cx="{lx:.1f}" cy="{ly:.1f}" r="4.5" fill="{p["a2"]}"/>'
        f'<text x="{x0}" y="404" font-size="11" fill="{p["muted"]}">52 WEEKS AGO</text>'
        f'<text x="{x1}" y="404" font-size="11" text-anchor="end" fill="{p["muted"]}">THIS WEEK</text>'
    )
    return svg(p, h, body, css, defs, "Contribution momentum")


def heatmap(p: dict, mode: str, d: dict) -> str:
    weeks = d["weeks"]
    h = 440
    pitch_x = (W - 112) / len(weeks)
    pitch_y = 24
    gx, gy = 56 + pitch_x / 2, 206
    nonzero = sorted(c["contributionCount"] for w in weeks for c in w if c["contributionCount"])
    cuts = [nonzero[int(len(nonzero) * q)] for q in (.25, .5, .75)] if nonzero else [1, 2, 3]
    rnd = random.Random(11)
    dots = []
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    starts = [(wi, names[int(w[0]["date"][5:7]) - 1]) for wi, w in enumerate(weeks)
              if wi == 0 or w[0]["date"][5:7] != weeks[wi - 1][0]["date"][5:7]]
    # a partial first month crowds the next label: keep whichever label has room
    months = [m for i, m in enumerate(starts) if i + 1 == len(starts) or starts[i + 1][0] - m[0] >= 3]
    for wi, week in enumerate(weeks):
        for day in week:
            dow = dt.date.fromisoformat(day["date"]).isoweekday() % 7
            x, y = gx + wi * pitch_x, gy + dow * pitch_y
            c = day["contributionCount"]
            if not c:
                dots.append(f'<circle cx="{x:.1f}" cy="{y}" r="1.4" fill="{p["muted"]}" opacity=".35"/>')
                continue
            lvl = sum(c > k for k in cuts)
            r = (2.6, 3.6, 4.8, 6.4)[lvl]
            op = (.45, .65, .85, 1)[lvl]
            fill = p["a2"] if lvl == 3 else p["a1"]
            glow = ' filter="url(#glow)"' if lvl == 3 else ""
            dots.append(f'<circle class="twinkle" style="animation-delay:{rnd.uniform(0, 5):.1f}s" cx="{x:.1f}" cy="{y}" r="{r}" fill="{fill}" opacity="{op}"{glow}/>')
    defs = '<filter id="glow" x="-200%" y="-200%" width="500%" height="500%"><feGaussianBlur stdDeviation="2.5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
    css = (".uline{transform-box:fill-box;transform-origin:left;animation:uline 3s ease-in-out infinite alternate}"
           "@keyframes uline{from{transform:scaleX(.2)}to{transform:scaleX(1)}}")
    month_svg = "".join(f'<text x="{gx + wi * pitch_x - 4:.0f}" y="186" font-size="11" fill="{p["muted"]}">{m}</text>' for wi, m in months)
    body = (
        header(p, "Contribution energy", "Every day leaves a trace") + month_svg
        + '<g class="rise" style="animation-delay:.2s">' + "".join(dots) + "</g>"
        + f'<rect class="uline" x="56" y="378" width="110" height="2" fill="{p["a1"]}"/>'
        + f'<text x="56" y="410" font-size="13" fill="{p["muted"]}">{fmt(d["total"])} contributions in the last year · bigger, brighter dots mark busier days</text>'
    )
    return svg(p, h, body, css, defs, "Contribution heatmap")


def experience(p: dict, mode: str, d: dict) -> str:
    """Vertical timeline, newest first, in the order given in profile.json."""
    items = CFG["experience"]
    lx, cx = 56, 300          # dates column, content column
    line_x = cx - 32
    top, row = 196, 92
    wrapped = [wrap(it["text"], int((W - 56 - cx) / 8.4)) for it in items]
    heights = [row + 20 * (len(w) - 1) for w in wrapped]
    h = top + sum(heights) + 10
    css = (".vline{transform-box:fill-box;transform-origin:top;"
           "animation:vgrow 1.8s .2s cubic-bezier(.4,0,.2,1) backwards}@keyframes vgrow{from{transform:scaleY(0)}}"
           ".ring{transform-box:fill-box;transform-origin:center;animation:ring 2.6s ease-out infinite}"
           "@keyframes ring{0%{transform:scale(.6);opacity:.8}100%{transform:scale(2.2);opacity:0}}")
    body = header(p, "Experience", "Where the work happened")
    last_y = top + sum(heights[:-1])
    body += (f'<line x1="{line_x}" y1="{top}" x2="{line_x}" y2="{last_y}" stroke="{p["dim"]}" stroke-width="2"/>'
             f'<line class="vline" x1="{line_x}" y1="{top}" x2="{line_x}" y2="{last_y}" stroke="{p["a1"]}" stroke-width="2" stroke-opacity=".55"/>')
    y = top
    for i, (it, lines) in enumerate(zip(items, wrapped)):
        current = "now" in it["dates"]
        color = p["a2"] if current else p["a1"]
        org_x = cx + (len(it["role"]) + 3) * 20 * .6
        desc = "".join(f'<text x="{cx}" y="{y + 32 + j * 20}" font-size="14" fill="{p["sub"]}">{esc(t)}</text>'
                       for j, t in enumerate(lines))
        body += (
            f'<g class="rise" style="animation-delay:{.3 + i * .18:.2f}s">'
            f'<text x="{lx}" y="{y + 5}" font-size="12" letter-spacing="2" fill="{p["muted"]}">{esc(it["dates"].upper())}</text>'
            + (f'<circle class="ring" style="animation-delay:{i * .8:.1f}s" cx="{line_x}" cy="{y}" r="7" fill="none" stroke="{color}"/>' if current else "")
            + f'<circle cx="{line_x}" cy="{y}" r="7" fill="{p["card"]}" stroke="{color}" stroke-width="2"/>'
            f'<circle cx="{line_x}" cy="{y}" r="3" fill="{color}"/>'
            f'<text x="{cx}" y="{y + 7}" font-size="20" fill="{p["text"]}">{esc(it["role"])}</text>'
            f'<text x="{org_x:.0f}" y="{y + 7}" font-size="16" fill="{color}">{esc(it["org"])}</text>'
            f"{desc}</g>"
        )
        y += heights[i]
    return svg(p, h, body, css, label="Work experience timeline")


def social(p: dict, mode: str, d: dict) -> str:
    links = CFG["links"]
    h = 150
    gap = 20
    pw = min(300, (W - 112 - gap * (len(links) - 1)) / len(links))
    start = (W - (len(links) * pw + (len(links) - 1) * gap)) / 2
    css = (".shine{animation:shine 4.5s ease-in-out infinite}"
           "@keyframes shine{0%,60%{transform:translateX(-80px);opacity:0}70%{opacity:.5}100%{transform:translateX(320px);opacity:0}}")
    defs = (f'<linearGradient id="sh" x1="0" x2="1"><stop offset="0" stop-color="{p["a2"]}" stop-opacity="0"/>'
            f'<stop offset=".5" stop-color="{p["a2"]}" stop-opacity=".35"/><stop offset="1" stop-color="{p["a2"]}" stop-opacity="0"/></linearGradient>')
    body = ""
    for i, link in enumerate(links):
        x = start + i * (pw + gap)
        body += (
            f'<g class="rise" style="animation-delay:{.1 + i * .15:.2f}s">'
            f'<clipPath id="pc{i}"><rect x="{x:.0f}" y="45" width="{pw:.0f}" height="60" rx="30"/></clipPath>'
            f'<rect x="{x:.0f}" y="45" width="{pw:.0f}" height="60" rx="30" fill="{p["card2"]}" stroke="{p["border"]}"/>'
            f'<g clip-path="url(#pc{i})"><rect class="shine" style="animation-delay:{i * 1.2:.1f}s" x="{x:.0f}" y="45" width="80" height="60" fill="url(#sh)"/></g>'
            f'<circle cx="{x + 30:.0f}" cy="75" r="16" fill="{p["a1"]}" fill-opacity=".15" stroke="{p["a1"]}" stroke-opacity=".5"/>'
            f'<text x="{x + 30:.0f}" y="80" font-size="13" font-weight="700" text-anchor="middle" fill="{p["a1"]}">{esc(link.get("mark", link["label"][:2]))}</text>'
            f'<text x="{x + 58:.0f}" y="72" font-size="16" fill="{p["text"]}">{esc(link["label"])}</text>'
            f'<text x="{x + 58:.0f}" y="91" font-size="11" fill="{p["muted"]}">{esc(link["handle"])}</text>'
            f'<text x="{x + pw - 30:.0f}" y="81" font-size="16" text-anchor="middle" fill="{p["a2"]}">↗</text>'
            "</g>"
        )
    return svg(p, h, body, css, defs, "Contact links")


def divider(p: dict, mode: str, d: dict) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="24" viewBox="0 0 420 24" role="img" aria-label="divider">'
        "<style>.tw{transform-box:fill-box;transform-origin:center;animation:tw 3s ease-in-out infinite}"
        "@keyframes tw{0%,100%{transform:scale(.7) rotate(0);opacity:.5}50%{transform:scale(1.15) rotate(45deg);opacity:1}}"
        "@media (prefers-reduced-motion:reduce){*{animation:none!important}}</style>"
        f'<defs><linearGradient id="dl" x1="0" x2="1"><stop offset="0" stop-color="{p["a1"]}" stop-opacity="0"/>'
        f'<stop offset=".5" stop-color="{p["a1"]}"/><stop offset="1" stop-color="{p["a1"]}" stop-opacity="0"/></linearGradient></defs>'
        f'<rect x="24" y="11.5" width="372" height="1" fill="url(#dl)"/>'
        f'<path class="tw" d="M12 6 L13.6 10.4 L18 12 L13.6 13.6 L12 18 L10.4 13.6 L6 12 L10.4 10.4 Z" fill="{p["a2"]}"/>'
        f'<path class="tw" style="animation-delay:1.5s" d="M408 6 L409.6 10.4 L414 12 L409.6 13.6 L408 18 L406.4 13.6 L402 12 L406.4 10.4 Z" fill="{p["a2"]}"/>'
        "</svg>\n"
    )


# ---------------------------------------------------------------- readme

def pic(name: str, alt: str, width: str = "100%") -> str:
    return (f'<picture>\n  <source media="(prefers-color-scheme: light)" srcset="assets/{name}-light.svg" />\n'
            f'  <img src="assets/{name}-dark.svg" width="{width}" alt="{esc(alt)}" />\n</picture>')


def readme(d: dict) -> str:
    div = f'<p align="center">\n{pic("divider", "", "420")}\n</p>'
    link_row = " &nbsp;·&nbsp; ".join(f'<a href="{esc(l["url"])}">{esc(l["label"])}</a>' for l in CFG["links"])
    langs = [name for name, _ in d["langs"].most_common(8)]
    cells = []
    for it in CFG["projects"]:
        repo = d["repos"].get(it["repo"])
        if not repo:
            continue
        lang = (repo["primaryLanguage"] or {}).get("name", "")
        blurb = it.get("blurb") or repo["description"] or ""
        cells.append(f'<td width="50%" valign="top">\n<a href="{repo["url"]}"><b>{esc(repo["name"])}</b></a><br/>\n'
                     f"<sub>{esc(blurb)}</sub><br/>\n<sub><code>{esc(lang)}</code></sub>\n</td>")
    rows = "\n".join(f"<tr>\n{''.join(cells[i:i + 2])}\n</tr>" for i in range(0, len(cells), 2))
    focus = " · ".join(f"`{t}`" for t in CFG["focus_tags"])
    extra = " ".join(f"<code>{esc(t)}</code>" for t in CFG.get("toolbox_extra", []))
    wins = "\n".join(f"- {a}" for a in CFG.get("achievements", []))
    return f"""<div align="center">

{pic("hero", f"{CFG['display_name']} animated ASCII portrait and wordmark")}

<p><strong>{esc(CFG["headline"])}</strong> · {esc(CFG["location"])}</p>
<p><em>“{esc(CFG["quote"])}”</em></p>
<p>{link_row}</p>

</div>

{div}

## {CFG["about_title"]}

{CFG["about"]}

**Focus:** {focus}

<sub><b>LIVE SIGNAL</b> &nbsp; {d["repo_count"]} public repos · {fmt(d["total"])} contributions this year · {d["active"]} active days · {d["followers"]} followers</sub>

{div}

## Experience

{pic("experience", "Work experience timeline")}

{div}

## Focus

{pic("highlights", "Current focus areas")}

{div}

## Toolbox

{pic("stack", "Most used languages")}

<p align="center"><sub>{" · ".join(langs)} · picked for the problem, not the hype</sub></p>

<p align="center">{extra}</p>

{div}

## Projects

{pic("projects", "Featured projects")}

<table>
{rows}
</table>

{div}

## Wins along the way

{wins}

{div}

## Momentum

{pic("stats", "Contribution momentum")}

{div}

## Contribution trail

{pic("heatmap", "Contribution heatmap")}

<p align="center"><sub>{d["current"]} day current streak · {d["longest"]} day longest streak · {d["active"]} active days</sub></p>

{div}

<div align="center">

<sub>KEEP IN TOUCH</sub>

## {CFG["contact_title"]}

{CFG["contact_text"]}

{pic("social", "Contact links")}

<p>{link_row}</p>

<sub>{esc(CFG["display_name"])} · cards refresh daily from live GitHub data</sub>

</div>
"""


def main() -> None:
    data = summarize(fetch())
    avatar = load_portrait(data["avatar"])
    OUT.mkdir(exist_ok=True)
    for mode, p in PALETTES.items():
        cards = {
            "hero": hero(p, mode, data, avatar),
            "highlights": highlights(p, mode, data),
            "stack": stack(p, mode, data),
            "projects": projects(p, mode, data),
            "stats": stats(p, mode, data),
            "heatmap": heatmap(p, mode, data),
            "experience": experience(p, mode, data),
            "social": social(p, mode, data),
            "divider": divider(p, mode, data),
        }
        for name, content in cards.items():
            (OUT / f"{name}-{mode}.svg").write_text(content)
    (ROOT / "README.md").write_text(readme(data))
    print(f"wrote {len(list(OUT.glob('*.svg')))} cards and README.md")


if __name__ == "__main__":
    main()
