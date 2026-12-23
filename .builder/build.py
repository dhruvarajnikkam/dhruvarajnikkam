#!/usr/bin/env python3
"""
GitHub profile README builder: "The Impact Report" (neon aurora design: skills board, operating loop, nature journey, repo shelf).

    python3 build.py           rebuild everything in profile-repo/ (+ preview.html)
    python3 build.py --slots   build slots-preview/ showing WHERE each image goes
    python3 build.py --check   validate profile.json only (writes nothing)
    python3 build.py --ban "word"   add a private word to the blocklist (stored only as a hash)
    python3 build.py --sync    also pull your public GitHub repos into the Builds shelf
    (GitHub runs `build.py --sync --out .` by itself every day: see SETUP.md, "Repos fill themselves")

Reads   profile.json    the ONLY file you normally edit
        assets-input/   your photos + generated images (names in ASSET_PROMPTS.md)
Writes  profile-repo/README.md, profile-repo/assets/*.svg

Images are embedded inside the SVG pages, so they appear inside the design.
No third-party packages. Python 3.8+. Read AGENTS.md before changing anything.
"""
import base64
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(ROOT, "profile.json")
INPUT_ASSETS = os.path.join(ROOT, "assets-input")
SLOTS = "--slots" in sys.argv
CHECK = "--check" in sys.argv
SYNC = "--sync" in sys.argv
OUT_ARG = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv[:-1] else None  # used by the GitHub Action
OUT = os.path.abspath(OUT_ARG) if OUT_ARG else os.path.join(ROOT, "slots-preview" if SLOTS else "profile-repo")
REPO_CACHE = os.path.join(ROOT, "repos-cache.json")
OUT_ASSETS = os.path.join(OUT, "assets")
OUT_WF = os.path.join(OUT, ".github", "workflows")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
PLACEHOLDER_USER = "YOUR_GITHUB_USERNAME"
SERIF = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"  # neon: clean sans everywhere
MONO = "'JetBrains Mono','SF Mono',SFMono-Regular,Menlo,Consolas,monospace"
DISPLAY = "Inter,'SF Pro Display',-apple-system,BlinkMacSystemFont,'Segoe UI','Helvetica Neue',Arial,sans-serif"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
W = 1200
WARN = []

IMAGE_SLOTS = [
    ("photo-portrait", "Cover page, glass frame", "YOUR real photo · 3:4 · 900×1200"),
    ("photo-stage", "Wins page, photo frame", "Real photo of you on stage · 1:1 · 1000×1000"),
    ("character-hi", "01 What I bring, top right (waving)", "Cartoon of you waving · transparent PNG · 1000×1000"),
    ("character-nature", "04 What I'm growing, beside the tree (holding a sapling)", "Cartoon of you with a plant · transparent PNG · 1000×1000"),
    ("signature", "Footer sign-off", "Your handwritten signature · PNG ~900×300"),
]
SLOT_INFO = {k: (a, b) for k, a, b in IMAGE_SLOTS}

REQUIRED = ["github_username", "name", "monogram", "cover", "links", "value", "method", "wins",
            "growing", "ventures", "builds", "projects", "proof_log", "tools", "leadership", "learning",
            "footer", "settings", "banned_hashes", "theme"]

ALIASES = {"terracotta": "primary", "coral": "bloom", "green": "primary", "leaf": "primary",
           "indigo": "secondary", "teal": "secondary", "river": "secondary", "blue": "secondary",
           "mustard": "highlight", "saffron": "highlight", "sun": "highlight", "gold": "highlight",
           "pink": "bloom", "rose": "bloom", "purple": "lavender", "violet": "lavender"}


# ================================================================ helpers
def x(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def md_cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def plain(s):
    return str(s).replace("**", "")


def wrap(text, width, size, factor=0.52, max_lines=None, where=""):
    maxc = max(6, int(width / (size * factor)))
    lines, cur = [], ""
    for w in str(text).split():
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= maxc:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if max_lines and len(lines) > max_lines:
        WARN.append("Text was cut to fit (%s): %r. Shorten it in profile.json." % (where or "?", text))
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines or [""]


def T(x_, y_, s, size, fill, fam="sans", weight=None, italic=False, anchor=None, ls=None, extra=""):
    a = ['x="%g"' % x_, 'y="%g"' % y_, 'class="%s"' % fam, 'font-size="%g"' % size, 'fill="%s"' % fill]
    if weight:
        a.append('font-weight="%s"' % weight)
    if italic and False:  # neon design: no italics
        a.append('font-style="italic"')
    if anchor:
        a.append('text-anchor="%s"' % anchor)
    if ls is not None:
        a.append('letter-spacing="%g"' % ls)
    if extra:
        a.append(extra)
    return "<text %s>%s</text>" % (" ".join(a), x(s))


def TL(lines, x_, y_, lh, size, fill, fam="sans", weight=None, italic=False, anchor=None):
    a = ['x="%g"' % x_, 'y="%g"' % y_, 'class="%s"' % fam, 'font-size="%g"' % size, 'fill="%s"' % fill]
    if weight:
        a.append('font-weight="%s"' % weight)
    if italic and False:  # neon design: no italics
        a.append('font-style="italic"')
    if anchor:
        a.append('text-anchor="%s"' % anchor)
    spans = "".join('<tspan x="%g" dy="%g">%s</tspan>' % (x_, 0 if i == 0 else lh, x(l)) for i, l in enumerate(lines))
    return "<text %s>%s</text>" % (" ".join(a), spans)


def col(t, name):
    """Colour by name from the theme (primary, secondary, highlight, bloom, lavender, ink) or a raw hex."""
    name = ALIASES.get(name, name)
    return t.get(name, name if str(name).startswith("#") else t["ink"])


def shield(label, color, logo="", style="for-the-badge"):
    label = label.replace("-", "--").replace("_", "__")
    url = "https://img.shields.io/badge/%s-%s?style=%s" % (quote(label), color.lstrip("#"), style)
    if logo:
        url += "&logo=%s&logoColor=white" % quote(logo)
    return url


def load_images():
    out = {}
    if not os.path.isdir(INPUT_ASSETS):
        return out
    for f in sorted(os.listdir(INPUT_ASSETS)):
        stem, ext = os.path.splitext(f)
        ext = ext.lower()
        if ext not in IMAGE_EXTS:
            continue
        path = os.path.join(INPUT_ASSETS, f)
        src, tmp, mime = path, None, {".png": "image/png", ".jpg": "image/jpeg",
                                      ".jpeg": "image/jpeg", ".webp": "image/webp"}[ext]
        if os.path.getsize(path) > 300 * 1024 and shutil.which("sips"):
            fmt = "png" if ext == ".png" else "jpeg"
            fd, tmp = tempfile.mkstemp(suffix="." + fmt)
            os.close(fd)
            cmd = ["sips", "-Z", "1000", "-s", "format", fmt]
            if fmt == "jpeg":
                cmd += ["-s", "formatOptions", "80"]
            r = subprocess.run(cmd + [path, "--out", tmp], capture_output=True)
            if r.returncode == 0:
                src, mime = tmp, "image/" + fmt
        with open(src, "rb") as fh:
            data = fh.read()
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
        if len(data) > 700 * 1024:
            WARN.append("%s is still %.0f KB after resizing; compress it so the page loads fast." % (f, len(data) / 1024.0))
        if stem not in SLOT_INFO and stem != "social-preview":
            WARN.append("assets-input/%s has an unknown name; it is not used. Valid names: %s" % (f, ", ".join(SLOT_INFO)))
        out[stem] = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())
    return out


# ================================================================ SVG base
def svg_open(Wd, H, label):
    return ['<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="%s">'
            % (Wd, H, Wd, H, x(label)), "<title>%s</title>" % x(label)]


CSS = """<style>
.serif{font-family:__SERIF__}.sans{font-family:__SANS__}.display{font-family:__DISPLAY__}.mono{font-family:__MONO__}
.rise{animation:rise .9s cubic-bezier(.2,.7,.2,1) both}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:translateY(0)}}
.pop{transform-box:fill-box;transform-origin:center;animation:pop .6s cubic-bezier(.3,1.6,.5,1) both}
@keyframes pop{from{transform:scale(0)}to{transform:scale(1)}}
.spin{transform-box:fill-box;transform-origin:center;animation:spin 30s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.spinf{transform-box:view-box;animation:spinf 9s linear infinite}
@keyframes spinf{to{transform:rotate(360deg)}}
.spinr{transform-box:view-box;animation:spinr 14s linear infinite}
@keyframes spinr{to{transform:rotate(-360deg)}}
.tw{animation:tw 3.2s ease-in-out infinite}
@keyframes tw{50%{opacity:.15}}
.flow{animation:flow 1.1s linear infinite}
@keyframes flow{to{stroke-dashoffset:-24}}
.drawp{stroke-dasharray:100;animation:drawp 1.8s ease both}
@keyframes drawp{from{stroke-dashoffset:100}to{stroke-dashoffset:0}}
.pulse{transform-box:fill-box;transform-origin:center;animation:pulse 2.4s ease-in-out infinite}
@keyframes pulse{50%{transform:scale(1.06)}}
.bob{transform-box:fill-box;transform-origin:center;animation:bob 6s ease-in-out infinite}
@keyframes bob{50%{transform:translateY(-5px)}}
.sway{animation:bob 7s ease-in-out infinite}
.grow{transform-box:fill-box;transform-origin:left center;animation:grow 1.6s cubic-bezier(.2,.7,.2,1) both}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
.glow{animation:glow 2.6s ease-in-out infinite}
@keyframes glow{50%{opacity:.35}}
.flick{animation:flick 7s linear infinite}
@keyframes flick{0%,90%,100%{opacity:1}91%{opacity:.35}92%{opacity:1}94%{opacity:.6}95%{opacity:1}}
.scan{animation:scan 6s cubic-bezier(.5,0,.5,1) infinite}
@keyframes scan{from{transform:translateX(-200px)}to{transform:translateX(1250px)}}
.sweep{animation:sweep 3.6s ease-in infinite}
@keyframes sweep{from{transform:translateY(0);opacity:.9}to{transform:translateY(var(--d,60px));opacity:0}}
.blink{animation:blink 1.1s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
.eye{transform-box:fill-box;transform-origin:center;animation:eye 4.6s infinite}@keyframes eye{0%,93%,100%{transform:scaleY(1)}96%{transform:scaleY(.1)}}
.d1{animation:d1 16s ease-in-out infinite alternate}@keyframes d1{to{transform:translate(90px,60px)}}
.d2{animation:d2 20s ease-in-out infinite alternate}@keyframes d2{to{transform:translate(-110px,50px)}}
.d3{animation:d3 13s ease-in-out infinite alternate}@keyframes d3{to{transform:translate(70px,-80px)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
</style>"""


def style():
    return CSS.replace("__MONO__", MONO).replace("__SERIF__", SERIF).replace("__SANS__", SANS).replace("__DISPLAY__", DISPLAY)


def paper_defs(t):
    """Shared defs for every page: clip, soft glow, aurora blur, dot grid, gradients."""
    return ('<clipPath id="pg"><rect width="100%%" height="100%%" rx="24"/></clipPath>'
            '<filter id="glow" x="-30%%" y="-30%%" width="160%%" height="160%%"><feGaussianBlur stdDeviation="1.2" result="b"/>'
            '<feComponentTransfer in="b" result="c"><feFuncA type="linear" slope=".25"/></feComponentTransfer>'
            '<feMerge><feMergeNode in="c"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
            '<filter id="blur" x="-60%%" y="-60%%" width="220%%" height="220%%"><feGaussianBlur stdDeviation="46"/></filter>'
            '<filter id="shadow" x="-20%%" y="-20%%" width="140%%" height="150%%">'
            '<feDropShadow dx="0" dy="14" stdDeviation="18" flood-color="#3A1FA8" flood-opacity=".13"/></filter>'
            '<filter id="cshadow" x="-30%%" y="-30%%" width="160%%" height="170%%">'
            '<feDropShadow dx="0" dy="24" stdDeviation="28" flood-color="%(primary)s" flood-opacity=".35"/></filter>'
            '<pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.1" fill="%(hill2)s"/></pattern>'
            '<linearGradient id="neon" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="1200" y2="0"><stop offset="0" stop-color="%(secondary)s"/><stop offset=".35" stop-color="%(primary)s"/><stop offset=".7" stop-color="%(bloom)s"/><stop offset="1" stop-color="%(highlight)s"/></linearGradient>'
            '<linearGradient id="edge" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="%(secondary)s"/><stop offset=".4" stop-color="%(primary)s"/><stop offset=".75" stop-color="%(bloom)s"/><stop offset="1" stop-color="%(highlight)s"/>'
            '<animateTransform attributeName="gradientTransform" type="rotate" values="0 .5 .5;360 .5 .5" dur="8s" repeatCount="indefinite"/></linearGradient>'
            '<linearGradient id="ng" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="%(primary)s"/><stop offset=".55" stop-color="%(bloom)s"/><stop offset="1" stop-color="%(highlight)s"/></linearGradient>'
            '<linearGradient id="ngA" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="700" y2="0" spreadMethod="reflect">'
            '<stop offset="0" stop-color="%(primary)s"/><stop offset=".35" stop-color="%(bloom)s"/><stop offset=".7" stop-color="%(highlight)s"/><stop offset="1" stop-color="%(secondary)s"/>'
            '<animateTransform attributeName="gradientTransform" type="translate" values="0 0;700 0" dur="7s" repeatCount="indefinite"/></linearGradient>'
            '<linearGradient id="fade" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="%(primary)s" stop-opacity="0"/><stop offset=".5" stop-color="%(bloom)s"/><stop offset="1" stop-color="%(primary)s" stop-opacity="0"/></linearGradient>'
            '<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF" stop-opacity=".92"/><stop offset="1" stop-color="#FFFFFF" stop-opacity=".72"/></linearGradient>'
            % t)


def blobs(spec, opacity=1.0):
    """Aurora: big blurred colour clouds drifting slowly. spec = [(cx, cy, r, color, anim), ...]."""
    o = ['<g filter="url(#blur)" opacity="%g">' % opacity]
    for (cx, cy, r, c, a) in spec:
        o.append('<g class="%s"><circle cx="%g" cy="%g" r="%g" fill="%s"/></g>' % (a, cx, cy, r, c))
    o.append("</g>")
    return "".join(o)


def paper_bg(Wd, H, t):
    return ('<rect width="%d" height="%d" fill="%s"/>' % (Wd, H, t["paper"])
            + blobs([(Wd * .92, 20, 230, t["primary"], "d1"), (Wd * .7, -60, 170, t["bloom"], "d2"),
                     (60, H + 20, 230, t["secondary"], "d3"), (Wd * .35, H + 80, 150, t["highlight"], "d2")], .32)
            + '<rect width="%d" height="%d" fill="url(#grid)" opacity=".55"/>' % (Wd, H))


def paper_border(Wd, H, t):
    return '<rect x=".75" y=".75" width="%g" height="%g" rx="24" fill="none" stroke="%s"/>' % (Wd - 1.5, H - 1.5, t["rule"])


def bignum(num, Wd, t, y=168):
    """Huge outlined chapter numeral, editorial style, top-right."""
    return ('<text class="display" x="%d" y="%d" font-size="180" font-weight="800" text-anchor="end" letter-spacing="-8" fill="none" stroke="url(#ng)" stroke-width="1.6" opacity=".35">%02d</text>'
            % (Wd - 40, y, num))


def pill(x0, y0, text, t, color=None, size=12.5, dot=True):
    """Glass pill label with a gradient rim and a live dot."""
    w = len(text) * (size * .6 + 1.8) + (46 if dot else 30)
    o = ['<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="url(#glass)" stroke="url(#edge)" stroke-width="1.4"/>' % (x0, y0, w, size * 2.5, size * 1.25)]
    tx = x0 + 14
    if dot:
        o.append('<circle class="glow" cx="%g" cy="%g" r="4" fill="%s"/>' % (x0 + 18, y0 + size * 1.25, color or t["bloom"]))
        tx = x0 + 30
    o.append(T(tx, y0 + size * 1.25 + size * .36, text, size, color or t["ink"], "mono", 700, ls=1.8))
    return "".join(o), w


def chapter_header(t, num, kicker, title, subtitle, y=60, big=True):
    o = [bignum(num, W, t)] if big else []
    o.append('<g class="rise">')
    o.append(pill(54, y - 22, "%02d — %s" % (num, kicker.upper()), t, t["primary"])[0])
    o.append(T(54, y + 56, title, 44, t["ink"], "display", 800, ls=-1.5))
    if subtitle:
        o.append(T(56, y + 90, subtitle, 18, t["muted"], "sans"))
    o.append("</g>")
    return o


# ================================================================ aurora kit
def particles(x0, x1, y0, y1, n, colors, rnd):
    o = []
    for _ in range(n):
        o.append('<circle class="tw" style="animation-delay:-%.1fs;animation-duration:%.1fs" cx="%.1f" cy="%.1f" r="%.1f" fill="%s"/>'
                 % (rnd.uniform(0, 5), rnd.uniform(2.4, 5.5), rnd.uniform(x0, x1), rnd.uniform(y0, y1), rnd.uniform(1, 2.4), rnd.choice(colors)))
    return "".join(o)


def aurora_panel(x0, y0, w, h, t, clip=None):
    """Living aurora fill (photo fallback / footer)."""
    c = ' clip-path="url(#%s)"' % clip if clip else ""
    s = min(w, h)
    return ('<g%s><rect x="%g" y="%g" width="%g" height="%g" fill="%s"/>' % (c, x0, y0, w, h, t["primary"])
            + blobs([(x0 + w * .15, y0 + h * .15, s * .55, t["secondary"], "d1"), (x0 + w * .9, y0 + h * .25, s * .5, t["bloom"], "d2"),
                     (x0 + w * .75, y0 + h * .95, s * .55, t["highlight"], "d3"), (x0 + w * .2, y0 + h * .9, s * .45, t["lavender"], "d1"),
                     (x0 + w * .5, y0 + h * .5, s * .3, t["bloom"], "d3")])
            + "</g>")


def badge(cx, cy, r, text, t, fill, fg, center="✦", center_size=28, pid="bp"):
    """Rotating credibility seal: white glass disc, animated gradient rim, text on a circle."""
    rr = r - 20
    circ = 2 * math.pi * rr
    fs = max(9.5, min(13.5, (circ - 6) / (max(1, len(text)) * 0.72)))
    o = ['<g transform="translate(%g %g)">' % (cx, cy)]
    o.append('<path id="%s" d="M %g 0 a %g %g 0 1 1 %g 0 a %g %g 0 1 1 %g 0" fill="none"/>' % (pid, -rr, rr, rr, 2 * rr, rr, rr, -2 * rr))
    o.append('<circle r="%g" fill="#FFFFFF" filter="url(#shadow)"/>' % r)
    o.append('<circle r="%g" fill="none" stroke="url(#edge)" stroke-width="4"/>' % (r - 2))
    o.append('<circle r="%g" fill="none" stroke="%s" stroke-dasharray="2 6"/>' % (rr - 14, t["hill2"]))
    o.append('<g class="spin"><circle r="%g" fill="none"/>' % (r + 6))
    o.append('<text class="mono" font-size="%.1f" font-weight="700" fill="%s" textLength="%.1f" lengthAdjust="spacing"><textPath href="#%s" xlink:href="#%s">%s</textPath></text>'
             % (fs, fg, circ - 6, pid, pid, x(text)))
    o.append("</g>")
    o.append(T(0, center_size * 0.36, center, center_size, "url(#ng)", "display", 800, anchor="middle"))
    o.append("</g>")
    return "\n".join(o)


def orbit(cx, cy, r, color, n=0, s=0, delay=0.0):
    o = ['<g transform="translate(%g %g)">' % (cx, cy)]
    o.append('<circle r="%g" fill="none" stroke="#FFFFFF" stroke-opacity=".5"/>' % r)
    o.append('<g class="spinf"><circle r="%g" fill="none" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" stroke-dasharray="%.1f 999"/>'
             '<circle cx="%g" cy="0" r="4" fill="#FFFFFF"/></g>' % (r, 2 * math.pi * r * .22, r))
    o.append("</g>")
    return "".join(o)


def image_or_slot(stem, imgs, x0, y0, w, h, t, clip_id=None, fallback=None, aspect="xMidYMid slice"):
    clip = ' clip-path="url(#%s)"' % clip_id if clip_id else ""
    if stem in imgs:
        return ('<image x="%g" y="%g" width="%g" height="%g" preserveAspectRatio="%s" href="%s" xlink:href="%s"%s/>'
                % (x0, y0, w, h, aspect, imgs[stem], imgs[stem], clip))
    if SLOTS:
        where, spec = SLOT_INFO.get(stem, ("", ""))
        cx, cy = x0 + w / 2.0, y0 + h / 2.0
        small = w < 200
        o = ['<g%s>' % clip]
        o.append('<rect x="%g" y="%g" width="%g" height="%g" fill="#FFFDF2"/>' % (x0, y0, w, h))
        o.append('<rect x="%g" y="%g" width="%g" height="%g" fill="none" stroke="%s" stroke-width="3" stroke-dasharray="10 8"/>'
                 % (x0 + 6, y0 + 6, w - 12, h - 12, t["bloom"]))
        o.append(T(cx, cy - 18, "IMAGE SLOT", 11 if small else 14, t["bloom"], "sans", 800, anchor="middle", ls=2))
        o.append(T(cx, cy + 6, stem, 12 if small else 20, t["ink"], "display", 800, anchor="middle"))
        if not small:
            for i, l in enumerate(wrap(spec, w - 24, 13)):
                o.append(T(cx, cy + 30 + i * 16, l, 13, t["muted"], "sans", anchor="middle"))
        o.append("</g>")
        return "\n".join(o)
    return fallback or ""


# ================================================================ pages
def cover_svg(p, imgs):
    t, c = p["theme"], p["cover"]
    rnd = random.Random(11)
    H = 720
    fx0, fy0, fw, fh = 772, 112, 360, 470
    o = svg_open(W, H, "%s · %s" % (p["name"], c["kicker"]))
    o.append('<defs>%s<clipPath id="frame"><rect x="%d" y="%d" width="%d" height="%d" rx="28"/></clipPath>'
             '<linearGradient id="mg" x1="0" y1="0" x2="1" y2="0"><stop offset=".36" stop-color="%s"/><stop offset=".66" stop-color="%s" stop-opacity="0"/></linearGradient></defs>' % (paper_defs(t), fx0, fy0, fw, fh, t["paper"], t["paper"]))
    o.append(style())
    o.append('<g clip-path="url(#pg)">')
    o.append('<rect width="%d" height="%d" fill="%s"/>' % (W, H, t["paper"]))
    o.append('<rect width="%d" height="%d" fill="url(#grid)" opacity=".6"/>' % (W, H))
    # aurora field on the right, fading into the paper on the left
    o.append(blobs([
        (1080, 90, 250, t["primary"], "d1"), (1180, 420, 230, t["bloom"], "d2"), (820, 640, 240, t["highlight"], "d3"),
        (760, 170, 200, t["secondary"], "d2"), (980, 380, 170, t["lavender"], "d1")], .95))
    o.append('<rect width="%d" height="%d" fill="url(#mg)"/>' % (W, H))
    o.append(blobs([(-40, -60, 200, t["secondary"], "d3"), (300, 780, 170, t["bloom"], "d1")], .25))

    # masthead
    o.append(T(56, 52, c["masthead_left"], 12, t["ink"], "mono", 700, ls=3.5))
    o.append('<path d="M56 70H560" stroke="%s"/>' % t["rule"])
    chip, cw_ = pill(fx0 + fw - 210, 50, "%s  ·  %s" % (p["monogram"], c["masthead_right"]), t, t["bloom"], 11.5)
    o.append('<g class="bob">%s</g>' % chip)

    # left: kicker, name, deck, numbers
    o.append('<g class="rise" style="animation-delay:.05s">%s</g>' % pill(54, 108, c["kicker"].upper(), t, t["primary"], 12)[0])
    words = p["name"].split()
    l1, l2 = words[0], " ".join(words[1:])
    o.append('<g class="rise" style="animation-delay:.15s">%s</g>' % T(46, 262, l1, 118, t["ink"], "display", 800, ls=-5))
    o.append('<g class="rise" style="animation-delay:.3s"><text x="46" y="376" class="display" font-size="118" font-weight="800" letter-spacing="-5" fill="url(#ngA)">%s<tspan fill="%s">.</tspan></text></g>'
             % (x(l2), t["ink"]))
    o.append('<g class="rise" style="animation-delay:.45s">%s</g>'
             % TL(wrap(c["deck"], 640, 25, 0.5, 2, "cover.deck"), 56, 440, 36, 25, t["muted"], "sans", 500))
    y0 = 528
    for i, cl in enumerate(c["cover_lines"][:3]):
        cx = 56 + i * 226
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (0.65 + 0.15 * i))
        o.append('<rect x="%d" y="%d" width="206" height="136" rx="20" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (cx, y0, t["rule"]))
        o.append('<rect x="%d" y="%d" width="40" height="4" rx="2" fill="%s"/>' % (cx + 20, y0, col(t, cl.get("color", "primary"))))
        o.append(T(cx + 20, y0 + 58, cl["big"], 44, col(t, cl.get("color", "primary")), "display", 800, ls=-1.5))
        o.append(TL(wrap(cl["text"], 170, 13.5, 0.52, 3, "cover line"), cx + 20, y0 + 86, 19, 13.5, t["muted"], "sans", 500))
        o.append("</g>")

    # portrait frame: glass mat + photo/aurora + animated gradient rim + coloured glow
    o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="36" fill="#FFFFFF" fill-opacity=".55" stroke="#FFFFFF" filter="url(#cshadow)"/>' % (fx0 - 14, fy0 - 14, fw + 28, fh + 28))
    fb = (aurora_panel(fx0, fy0, fw, fh, t, "frame")
          + '<g clip-path="url(#frame)">' + orbit(fx0 + fw / 2.0, fy0 + fh * .44, 120, "#fff")
          + T(fx0 + fw / 2.0, fy0 + fh * .44 + 34, p["monogram"], 96, "#FFFFFF", "display", 800, anchor="middle", ls=-4)
          + "</g>")
    o.append(image_or_slot("photo-portrait", imgs, fx0, fy0, fw, fh, t, "frame", fb))
    o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="28" fill="none" stroke="url(#edge)" stroke-width="3"/>' % (fx0, fy0, fw, fh))
    o.append(particles(720, 1180, 90, 690, 16, ["#FFFFFF", t["highlight"]], rnd))
    o.append(badge(fx0 + 10, fy0 + fh - 10, 80, c["badge_text"], t, "#FFFFFF", t["ink"]))
    o.append("</g>")
    o.append(paper_border(W, H, t))
    o.append("</svg>")
    return "\n".join(o)


# ================================================================ neon accents (inner pages)
def lleaf(xx, yy, ang, s, color, sw=1.5, fill_op=.14, pop=None):
    """Glowing diamond marker (bullets, timeline ticks). Name kept for compatibility."""
    d = max(3.0, s * .3)
    g = ('<g transform="translate(%.1f %.1f) rotate(45)"><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" fill-opacity="%g" stroke="%s" stroke-width="%g" filter="url(#glow)"/></g>'
         % (xx + d, yy, -d, -d, 2 * d, 2 * d, color, min(1, fill_op * 3), color, sw))
    if pop is not None:
        g = '<g class="pop" style="animation-delay:%.2fs">%s</g>' % (pop, g)
    return g


def signal(x0, y, x1, color, delay=0.0):
    """A neon pulse line that draws itself, with a point of light running along it."""
    w = x1 - x0
    b = x0 + w * .55
    d = ("M%g %g H%g l8 -6 l7 12 l9 -34 l10 52 l8 -30 l6 6 H%g"
         % (x0, y, b, x1))
    o = ['<path class="drawp" pathLength="100" style="animation-delay:%.2fs;animation-duration:2.2s" d="%s" fill="none" stroke="%s" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" filter="url(#glow)"/>' % (delay, d, color)]
    o.append('<circle r="3.5" fill="#FFFFFF" filter="url(#glow)"><animateMotion dur="3.2s" repeatCount="indefinite" path="%s"/></circle>' % d)
    return "".join(o)


def orbit(cx, cy, r, color, n=0, s=0, delay=0.0):
    """Orbit emblem: two rings, a light arc and satellites circling."""
    o = ['<g transform="translate(%g %g)">' % (cx, cy)]
    o.append('<circle r="%g" fill="none" stroke="%s" stroke-opacity=".4"/>' % (r, color))
    o.append('<circle r="%g" fill="none" stroke="%s" stroke-opacity=".3" stroke-dasharray="3 6"/>' % (r * .72, color))
    o.append('<g class="spinf"><circle r="%g" fill="none" stroke="%s" stroke-width="2.4" stroke-linecap="round" stroke-dasharray="%.1f 999" filter="url(#glow)"/>'
             '<circle cx="%g" cy="0" r="3.5" fill="#FFFFFF" filter="url(#glow)"/></g>' % (r, color, 2 * math.pi * r * .22, r))
    o.append('<g class="spinr"><circle cx="0" cy="%g" r="2.6" fill="%s" filter="url(#glow)"/></g>' % (-r * .72, color))
    o.append("</g>")
    return "".join(o)


def rings(cx, cy, n, color, gap=26, delay=0.0):
    o = ['<g opacity=".5">']
    for k in range(n):
        r = 22 + k * gap + (k % 3) * 2
        o.append('<circle class="drawp" pathLength="100" style="animation-delay:%.2fs;animation-duration:2.4s" cx="%g" cy="%g" r="%g" fill="none" stroke="%s" stroke-width="%g"/>'
                 % (delay + .15 * k, cx, cy, r, color, 1.2 if k % 2 else .8))
    o.append("</g>")
    return "".join(o)


GLYPH_ALIAS = {"sprout": "growth", "tree": "network", "mushroom": "pause", "flower": "broadcast", "fern": "chip"}


def glyph(kind, cx, cy, s, color, delay=0.0):
    """Neon line icon standing on (cx, cy). kinds: growth, network, pause, broadcast, chip
    (old plant names sprout/tree/mushroom/flower/fern still work)."""
    kind = GLYPH_ALIAS.get(kind, kind)
    sl = 'stroke="%s" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' % color
    st = 'fill="none" ' + sl
    o = ['<g transform="translate(%g %g) scale(%g)"><g class="sway" style="animation-delay:-%.1fs" filter="url(#glow)">' % (cx, cy, s, delay)]
    if kind == "network":
        nodes = [(0, -56), (-20, -34), (20, -34), (-10, -10), (14, -10)]
        for a, b in ((0, 1), (0, 2), (1, 3), (2, 4), (1, 2), (3, 4)):
            o.append('<path d="M%g %gL%g %g" %s stroke-opacity=".7"/>' % (nodes[a] + nodes[b] + (st,)))
        for k, (nx, ny) in enumerate(nodes):
            o.append('<circle class="tw" style="animation-delay:-%.1fs" cx="%g" cy="%g" r="4.5" fill="%s"/>' % (k * .6, nx, ny, color))
    elif kind == "pause":
        pts = " ".join("%.1f,%.1f" % (24 * math.cos(math.pi / 3 * k), -32 + 24 * math.sin(math.pi / 3 * k)) for k in range(6))
        o.append('<polygon points="%s" fill="%s" fill-opacity=".1" %s/>' % (pts, color, sl))
        o.append('<path d="M-6 -42V-22M6 -42V-22" %s stroke-width="3.2"/>' % st.replace('stroke-width="2" ', ''))
    elif kind == "broadcast":
        o.append('<circle cx="0" cy="-32" r="5" fill="%s"/>' % color)
        for k, rr in enumerate((12, 21, 30)):
            o.append('<path class="glow" style="animation-delay:%.1fs" d="M%g %g A%g %g 0 0 0 %g %g M%g %g A%g %g 0 0 1 %g %g" %s/>'
                     % (k * .3, -rr * .7, -32 - rr * .7, rr, rr, -rr * .7, -32 + rr * .7, rr * .7, -32 - rr * .7, rr, rr, rr * .7, -32 + rr * .7, st))
    elif kind == "chip":
        o.append('<rect x="-17" y="-49" width="34" height="34" rx="5" fill="%s" fill-opacity=".1" %s/>' % (color, sl))
        o.append('<rect class="glow" x="-7" y="-39" width="14" height="14" rx="2" fill="%s"/>' % color)
        for k in (-9, 0, 9):
            o.append('<path d="M%g -49V-56M%g -15V-8M-17 %gH-24M17 %gH24" %s/>' % (k, k, -32 + k, -32 + k, st))
    else:  # growth
        for k, (bx, bh) in enumerate(((-21, 12), (-7, 20), (7, 30))):
            o.append('<rect x="%g" y="%g" width="10" height="%g" rx="2" fill="%s" fill-opacity="%.2f" %s/>' % (bx, -10 - bh, bh, color, .12 + .1 * k, sl))
        o.append('<path d="M-24 -36L-8 -44L2 -40L20 -58M12 -58H20V-50" %s/>' % st)
    o.append("</g></g>")
    return "".join(o)


def hairline(Wd, H, t):
    """Thin neon rule at the bottom of inner pages."""
    y = H - 34
    return ('<path d="M56 %dH%d" stroke="url(#neon)" stroke-opacity=".55"/>' % (y, Wd - 56)
            + '<rect class="scan" x="-200" y="%g" width="200" height="2" fill="url(#fade)"/>' % (y - 1)
            + lleaf(Wd / 2.0 - 5, y, 0, 14, t["primary"], 1.3, .3))


def page_close(o, Wd, H, t, rule=True):
    if rule:
        o.append(hairline(Wd, H, t))
    o.append("</g>")
    o.append(paper_border(Wd, H, t))
    o.append("</svg>")
    return "\n".join(o)


def page_open(Wd, H, label, t, extra_defs=""):
    o = svg_open(Wd, H, label)
    o.append("<defs>%s%s</defs>" % (paper_defs(t), extra_defs))
    o.append(style())
    o.append('<g clip-path="url(#pg)">')
    o.append(paper_bg(Wd, H, t))
    return o


# ================================================================ logos (logos/*.svg from simpleicons.org, CC0)
LOGO_DIR = os.path.join(ROOT, "logos")


def load_logos():
    out, brands = {}, {}
    bp = os.path.join(LOGO_DIR, "brands.json")
    if os.path.exists(bp):
        with open(bp, encoding="utf-8") as fh:
            brands = json.load(fh)
    if os.path.isdir(LOGO_DIR):
        for f in sorted(os.listdir(LOGO_DIR)):
            if f.endswith(".svg"):
                with open(os.path.join(LOGO_DIR, f), encoding="utf-8") as fh:
                    ds = re.findall(r'<path[^>]*\sd="([^"]+)"', fh.read())
                out[f[:-4]] = (ds, brands.get(f[:-4], "#0E1030"))
    return out


LOGOS = load_logos()


def logo(slug, cx, cy, size, color=None):
    """Brand logo centred on (cx, cy). Falls back to '' when the slug is not in logos/."""
    if slug not in LOGOS:
        return ""
    ds, hexc = LOGOS[slug]
    c = color
    if not c:
        c = "#0E1030" if hexc.upper() in ("#FFFFFF", "#FFF", "#FEFEFE") else hexc
    return '<g transform="translate(%g %g) scale(%g)">%s</g>' % (
        cx - size / 2.0, cy - size / 2.0, size / 24.0, "".join('<path d="%s" fill="%s"/>' % (d, c) for d in ds))


# ================================================================ characters (vector fallback; replace with art via image slots)
def character(cx, by, s, t, pose="wave"):
    """Friendly cartoon of the owner, standing on (cx, by). pose: wave | plant."""
    skin, hair, tee, shirt = "#B9785A", "#1C1B2E", "#17192C", "#3B4166"
    o = ['<g transform="translate(%g %g) scale(%g)"><g class="bob">' % (cx, by, s)]
    o.append('<ellipse cx="0" cy="2" rx="62" ry="7" fill="%s" opacity=".12"/>' % t["ink"])
    if pose == "wave":
        o.append('<path d="M-46 -58 Q-60 -30 -55 -6" fill="none" stroke="%s" stroke-width="17" stroke-linecap="round"/>' % shirt)
    o.append('<path d="M-58 0 C-58 -48 -42 -76 0 -78 C42 -76 58 -48 58 0 Z" fill="%s"/>' % shirt)
    o.append('<path d="M-16 -76 Q0 -66 16 -76 L16 0 L-16 0 Z" fill="%s"/>' % tee)
    o.append('<path d="M-16 -76 L-6 -36 M16 -76 L6 -36" stroke="#2A2F52" stroke-width="3" stroke-linecap="round"/>')
    o.append('<path d="M-10 -98 h20 v20 q-10 8 -20 0z" fill="%s"/>' % skin)
    o.append('<circle cx="-30" cy="-122" r="6.5" fill="%s"/><circle cx="30" cy="-122" r="6.5" fill="%s"/>' % (skin, skin))
    o.append('<ellipse cx="0" cy="-124" rx="30" ry="33" fill="%s"/>' % skin)
    o.append('<path d="M-31 -118 C-37 -150 -18 -166 4 -164 C26 -163 37 -146 31 -118 C28 -134 20 -141 8 -142 '
             'C-4 -151 -22 -142 -31 -118Z" fill="%s"/>' % hair)
    o.append('<path d="M-6 -160 C4 -176 26 -170 22 -154 C16 -162 6 -162 -6 -160Z" fill="%s"/>' % hair)
    o.append('<path d="M-17 -134 q6 -4 12 -1 M5 -135 q6 -3 12 1" stroke="%s" stroke-width="2.6" fill="none" stroke-linecap="round"/>' % hair)
    o.append('<ellipse class="eye" cx="-11" cy="-124" rx="3.2" ry="4.2" fill="%s"/><ellipse class="eye" cx="11" cy="-124" rx="3.2" ry="4.2" fill="%s"/>' % (hair, hair))
    o.append('<circle cx="-19" cy="-112" r="5" fill="%s" opacity=".25"/><circle cx="19" cy="-112" r="5" fill="%s" opacity=".25"/>' % (t["bloom"], t["bloom"]))
    o.append('<path d="M-10 -108 Q0 -99 10 -108" stroke="%s" stroke-width="2.6" fill="none" stroke-linecap="round"/>' % hair)
    if pose == "wave":
        o.append('<path d="M44 -60 Q64 -74 72 -98" fill="none" stroke="%s" stroke-width="17" stroke-linecap="round"/>' % shirt)
        o.append('<g><animateTransform attributeName="transform" type="rotate" values="-14 72 -98;16 72 -98;-14 72 -98" dur="1.4s" repeatCount="indefinite"/>'
                 '<path d="M72 -98 L70 -132" stroke="%s" stroke-width="13" stroke-linecap="round"/>'
                 '<circle cx="70" cy="-140" r="11" fill="%s"/><path d="M62 -147 l-3 -7 M68 -150 l-1 -8 M74 -150 l1 -8 M79 -146 l4 -6" stroke="%s" stroke-width="4" stroke-linecap="round"/></g>'
                 % (skin, skin, skin))
    else:  # plant: holding a potted sapling
        leaf_c = t["hill3"]
        o.append('<g><animateTransform attributeName="transform" type="rotate" values="-6 0 -46;7 0 -46;-6 0 -46" dur="3.2s" repeatCount="indefinite"/>'
                 '<path d="M0 -46 Q-3 -70 2 -92" stroke="%s" stroke-width="3.5" fill="none" stroke-linecap="round"/>'
                 '<path d="M1 -78 C-14 -96 -34 -88 -34 -80 C-22 -72 -8 -72 1 -78Z" fill="%s"/>'
                 '<path d="M2 -88 C14 -108 34 -102 36 -94 C24 -84 10 -84 2 -88Z" fill="%s" opacity=".85"/></g>' % (leaf_c, leaf_c, leaf_c))
        o.append('<path d="M-26 -48 H26 L19 -8 H-19 Z" fill="#E2703A"/><rect x="-29" y="-54" width="58" height="9" rx="3" fill="#F08A55"/>')
        for sx in (-1, 1):
            o.append('<path d="M%d -60 Q%d -44 %d -30" fill="none" stroke="%s" stroke-width="17" stroke-linecap="round"/>' % (46 * sx, 48 * sx, 28 * sx, shirt))
            o.append('<circle cx="%d" cy="-28" r="10" fill="%s"/>' % (26 * sx, skin))
    o.append("</g></g>")
    return "".join(o)


def bubble(x0, y0, text, t, size=15, tail="right"):
    w = len(text) * size * .52 + 36
    h = size * 2.6
    tx = x0 + w if tail == "right" else x0
    td = ("M%g %g l14 8 l-14 4z" % (tx - 2, y0 + h * .45)) if tail == "right" else ("M%g %g l-14 8 l14 4z" % (tx + 2, y0 + h * .45))
    return ('<g class="pop" style="animation-delay:.8s"><rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#FFFFFF" stroke="url(#edge)" stroke-width="1.6" filter="url(#shadow)"/>'
            '<path d="%s" fill="#FFFFFF"/>%s</g>' % (x0, y0, w, h, h / 2.0, td, T(x0 + 18, y0 + h / 2.0 + size * .36, text, size, t["ink"], "sans", 700)))


# ================================================================ 01 · What I bring (skills + logos)
def chips(items, x0, y0, maxw, t, color, size=12.5, step=34):
    o, xx, yy = [], x0, y0
    for it in items:
        w = len(it) * size * .5 + 22
        if xx + w > x0 + maxw and xx > x0:
            xx, yy = x0, yy + step
        o.append('<rect x="%g" y="%g" width="%g" height="26" rx="13" fill="%s" fill-opacity=".08" stroke="%s" stroke-opacity=".35"/>' % (xx, yy, w, color, color))
        o.append(T(xx + 11, yy + 17.5, it, size, t["ink"], "sans", 600))
        xx += w + 8
    return "".join(o), yy + 26


# default (stage 0..1 left->right, ambiguity 0..1 bottom->top) per mandate; override with "x"/"y" in JSON
DEFAULT_POS = [(0.18, 0.66), (0.70, 0.74), (0.30, 0.26), (0.84, 0.22)]  # one mandate per quadrant
QUADS = ("SWEET SPOT", "SCALE OR KILL", "SELL THE STORY", "RUN AT SCALE")


def mandate_band_v5(v, mandates, t, ty):
    H = 424
    o = ['<g class="rise" style="animation-delay:.6s">']
    o.append('<style>.ring{transform-box:fill-box;transform-origin:center;animation:ring 2.8s ease-out infinite}'
             '@keyframes ring{0%{transform:scale(1);opacity:.55}100%{transform:scale(2.1);opacity:0}}</style>')
    o.append('<rect x="48" y="%d" width="%d" height="%d" rx="22" fill="url(#glass)" stroke="url(#edge)" stroke-width="1.4" filter="url(#shadow)"/>' % (ty, W - 96, H))
    o.append('<rect x="70" y="%d" width="44" height="4" rx="2" fill="url(#ng)"/>' % ty)
    o.append(T(72, ty + 44, v.get("band_title", "EXHIBIT 1 · WHERE I CREATE THE MOST VALUE"), 13, t["primary"], "mono", 700, ls=2.5))
    o.append(T(72, ty + 72, v.get("band_note", "Hand me the mandate: outcomes I can own from day one."), 17, t["ink"], "display", 700, ls=-.2))

    # ---------------- matrix
    x0, y0, w, h = 128, ty + 108, 466, 226
    mx, my = x0 + w / 2.0, y0 + h / 2.0
    o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="#FFFFFF" fill-opacity=".7" stroke="%s"/>' % (x0, y0, w, h, t["rule"]))
    # sweet-spot glow (top-left quadrant)
    o.append('<rect x="%d" y="%d" width="%g" height="%g" rx="10" fill="url(#ng)" fill-opacity=".10"/>' % (x0 + 4, y0 + 4, w / 2.0 - 6, h / 2.0 - 6))
    o.append('<rect class="glow" x="%d" y="%d" width="%g" height="%g" rx="10" fill="none" stroke="url(#ng)" stroke-width="1.4" stroke-dasharray="4 5"/>' % (x0 + 4, y0 + 4, w / 2.0 - 6, h / 2.0 - 6))
    o.append('<path d="M%g %dV%d M%d %gH%d" stroke="%s" stroke-width="1.2"/>' % (mx, y0, y0 + h, x0, my, x0 + w, t["hill2"]))
    # quadrant labels
    ql = [(x0 + 16, y0 + 26, t["primary"], 1), (mx + 16, y0 + 26, t["muted"], .75),
          (x0 + 16, y0 + h - 14, t["muted"], .75), (mx + 16, y0 + h - 14, t["muted"], .75)]
    for (qx, qy, qc, op), lab in zip(ql, QUADS):
        o.append('<g opacity="%g">%s</g>' % (op, T(qx, qy, lab, 12, qc, "mono", 700, ls=1.5)))
    o.append(T(x0 + 16, y0 + 44, "zero to one, highest ambiguity", 12, t["muted"], "sans", 600))
    # axes
    o.append('<path d="M%d %dV%d" stroke="%s" stroke-width="1.4"/><path d="M%d %d l-4 8 h8z" fill="%s"/>' % (x0 - 14, y0 + h, y0 - 2, t["ink"], x0 - 14, y0 - 8, t["ink"]))
    o.append('<path d="M%d %dH%d" stroke="%s" stroke-width="1.4"/><path d="M%d %d l-8 -4 v8z" fill="%s"/>' % (x0 - 14, y0 + h + 14, x0 + w + 2, t["ink"], x0 + w + 8, y0 + h + 14, t["ink"]))
    o.append('<g transform="translate(%d %g) rotate(-90)">%s</g>' % (x0 - 26, my, T(0, 0, "AMBIGUITY", 12, t["ink"], "mono", 700, anchor="middle", ls=2)))
    o.append(T(x0 - 30, y0 + 8, "HIGH", 12, t["muted"], "mono", 600, anchor="end"))
    o.append(T(x0 - 30, y0 + h, "LOW", 12, t["muted"], "mono", 600, anchor="end"))
    for k, lab in enumerate(("Idea", "Validate", "Launch", "Scale")):
        o.append(T(x0 + w * (k + .5) / 4.0, y0 + h + 36, lab, 12.5, t["muted"], "sans", 600, anchor="middle"))
    o.append(T(x0 + w, y0 + h + 56, "STAGE", 12, t["ink"], "mono", 700, anchor="end", ls=2))

    # nodes + trajectory
    pts = []
    for k, m in enumerate(mandates):
        dx, dy = DEFAULT_POS[k % len(DEFAULT_POS)]
        px = x0 + 24 + (w - 48) * float(m.get("x", dx))
        py = y0 + h - 24 - (h - 48) * float(m.get("y", dy))
        pts.append((px, py))
    if False and len(pts) > 1:  # trajectory off: nodes sit one per quadrant
        d = "M%g %g" % pts[0]
        for a, b in zip(pts, pts[1:]):
            cx_ = (a[0] + b[0]) / 2.0
            d += " C%g %g %g %g %g %g" % (cx_, a[1], cx_, b[1], b[0], b[1])
        o.append('<path class="drawp" pathLength="100" style="animation-delay:.9s" d="%s" fill="none" stroke="url(#neon)" stroke-width="2.4" stroke-linecap="round" opacity=".55"/>' % d)
        o.append('<path class="flow" d="%s" fill="none" stroke="%s" stroke-width="2" stroke-dasharray="3 9" stroke-linecap="round" opacity=".7"/>' % (d, t["primary"]))
    colors = [t["primary"], t["bloom"], t["secondary"], t["highlight"]]
    for k, (px, py) in enumerate(pts):
        c = colors[k % 4]
        o.append('<g class="pop" style="animation-delay:%.2fs">' % (1.1 + .2 * k))
        o.append('<circle class="ring" style="animation-delay:%.1fs" cx="%g" cy="%g" r="16" fill="none" stroke="%s" stroke-width="2"/>' % (k * .7, px, py, c))
        o.append('<circle cx="%g" cy="%g" r="24" fill="%s" fill-opacity=".14"/>' % (px, py, c))
        o.append('<circle cx="%g" cy="%g" r="16" fill="%s"/>' % (px, py, c))
        o.append('<circle cx="%g" cy="%g" r="16" fill="none" stroke="#FFFFFF" stroke-width="2"/>' % (px, py))
        o.append(T(px, py + 5, str(k + 1), 14, "#FFFFFF", "display", 800, anchor="middle"))
        o.append("</g>")

    # ---------------- legend
    lx, lw = 650, W - 72 - 650
    o.append(T(lx, ty + 104, "MANDATE", 12, t["muted"], "mono", 700, ls=2))
    o.append(T(lx + lw, ty + 104, "EVIDENCE ✓", 12, t["muted"], "mono", 700, anchor="end", ls=2))
    o.append('<path d="M%d %dH%d" stroke="%s" stroke-width="1.2"/>' % (lx, ty + 116, lx + lw, t["ink"]))
    rh = 218.0 / max(1, len(mandates))
    for k, m in enumerate(mandates):
        ry = ty + 116 + k * rh
        c = colors[k % 4]
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (1.0 + .15 * k))
        o.append('<circle cx="%d" cy="%g" r="12" fill="%s" fill-opacity=".12"/>' % (lx + 12, ry + 24, c))
        o.append(T(lx + 12, ry + 29, str(k + 1), 13, c, "display", 800, anchor="middle"))
        tl = wrap(m["title"], lw - 40, 16, .53, 1, "mandate")
        o.append(TL(tl, lx + 36, ry + 29, 20, 16, t["ink"], "display", 750))
        if m.get("proof"):
            pl = wrap(m["proof"], lw - 56, 12.5, .52, 1, "mandate proof")
            o.append(T(lx + 36, ry + 47, "✓", 12.5, c, "sans", 800))
            o.append(TL(pl, lx + 52, ry + 47, 16, 12.5, t["muted"], "sans", 600))
        o.append("</g>")
        if k < len(mandates) - 1:
            o.append('<path d="M%d %gH%d" stroke="%s"/>' % (lx, ry + rh, lx + lw, t["rule"]))

    o.append(T(72, ty + H - 20, "Exhibit 1. Positioning is self-assessed; proof points are from the resume.", 12, t["muted"], "sans", 500))
    o.append("</g>")
    return o, H


def mandate_band(v, mandates, t, ty, bh):
    """'Hand me the mandate': outcomes a team can hand over, each with resume-backed proof."""
    o = ['<g class="rise" style="animation-delay:.6s">']
    o.append('<rect x="48" y="%d" width="%d" height="%d" rx="22" fill="url(#glass)" stroke="url(#edge)" stroke-width="1.4" filter="url(#shadow)"/>' % (ty, W - 96, bh))
    o.append('<rect x="70" y="%d" width="44" height="4" rx="2" fill="url(#ng)"/>' % ty)
    o.append(T(72, ty + 46, v.get("band_title", "HAND ME THE MANDATE"), 13, t["primary"], "mono", 700, ls=2.5))
    o.append(T(W - 72, ty + 46, v.get("band_note", ""), 15, t["muted"], "sans", 500, anchor="end"))
    n, gap = len(mandates), 14
    tw = (W - 140 - gap * (n - 1)) / float(n)
    y, th = ty + 70, bh - 92
    colors = [t["primary"], t["bloom"], t["secondary"], t["highlight"]]
    for k, m in enumerate(mandates):
        tx, c = 70 + k * (tw + gap), col(t, m.get("color", "")) if m.get("color") else colors[k % 4]
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (.75 + .12 * k))
        o.append('<rect x="%g" y="%d" width="%g" height="%d" rx="16" fill="#FFFFFF" stroke="%s"/>' % (tx, y, tw, th, t["rule"]))
        o.append('<rect x="%g" y="%d" width="%g" height="3" rx="1.5" fill="%s"/>' % (tx + 18, y, 30, c))
        o.append(T(tx + 18, y + 38, "%02d" % (k + 1), 22, "url(#ng)", "display", 800))
        o.append('<g class="nudge2" style="animation-delay:-%.1fs">%s</g>' % (k * .5, T(tx + tw - 20, y + 36, "→", 18, c, "sans", 700, anchor="end")))
        ml = wrap(m["title"], tw - 36, 16, .53, 2, "mandate")
        o.append(TL(ml, tx + 18, y + 66, 21, 16, t["ink"], "display", 750))
        if m.get("proof"):
            pl = wrap(m["proof"], tw - 50, 12.5, .52, 2, "mandate proof")
            py = y + th - 18 - (len(pl) - 1) * 16
            o.append(T(tx + 18, py, "✓", 12.5, c, "sans", 800))
            o.append(TL(pl, tx + 34, py, 16, 12.5, t["muted"], "sans", 600))
        o.append("</g>")
    o.append('<style>.nudge2{animation:nudge2 2.4s ease-in-out infinite}@keyframes nudge2{50%{transform:translateX(4px)}}</style>')
    o.append("</g>")
    return o


def value_svg(p, imgs, num):
    t, v = p["theme"], p["value"]
    caps = v["capabilities"][:4]
    tools = p["tools"][:9]
    top, gap = 214, 16
    n = max(1, len(caps))
    cw = (W - 96 - gap * (n - 1)) / float(n)
    ch = 0
    for c in caps:  # measure: title + chips + proof
        tl = wrap(c["title"], cw - 44, 21, .55, 2)
        _, chip_end = domains(c.get("domains", [])[:4], 0, top + 104 + (len(tl) - 1) * 25 + 26, cw - 44, t, "#000")
        pl = wrap(c.get("proof", ""), cw - 70, 12.5, .52, 2) if c.get("proof") else []
        ch = max(ch, chip_end - top + 34 + len(pl) * 17 + 24)
    ty = top + ch + 28
    mandates = v.get("mandates", [])[:4] if v.get("band", "mandates") == "mandates" else []
    bh = 424 if mandates else 156
    H = ty + bh + 66
    o = page_open(W, H, v["title"], t)
    o += chapter_header(t, num, v.get("kicker", "What I bring"), v["title"], v.get("subtitle", ""), big=False)
    o.append(image_or_slot("character-hi", imgs, 930, 18, 240, 196, t, None, character(1040, 200, .95, t, "wave"), "xMidYMax meet"))
    if v.get("hello"):
        o.append(bubble(1000 - (len(v["hello"]) * 15 * .52 + 36) - 8, 52, v["hello"], t))
    for i, c in enumerate(caps):
        cx = 48 + i * (cw + gap)
        color = col(t, c.get("color", "primary"))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (.1 + .12 * i))
        o.append('<rect x="%g" y="%d" width="%g" height="%d" rx="22" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (cx, top, cw, ch, t["rule"]))
        o.append('<rect x="%g" y="%d" width="44" height="4" rx="2" fill="%s"/>' % (cx + 22, top, color))
        o.append('<circle cx="%g" cy="%d" r="25" fill="%s" fill-opacity=".1"/>' % (cx + 47, top + 48, color))
        o.append(glyph(c.get("icon", "growth"), cx + 47, top + 48 + 19, .62, color, i))
        tl = wrap(c["title"], cw - 44, 21, .55, 2, "capability title")
        o.append(TL(tl, cx + 22, top + 104, 25, 21, t["ink"], "display", 800))
        cy0 = top + 104 + (len(tl) - 1) * 25 + 26
        ch_svg, _ = domains(c.get("domains", [])[:4], cx + 22, cy0, cw - 44, t, color)
        o.append(ch_svg)
        if c.get("proof"):
            pl = wrap(c["proof"], cw - 70, 12.5, .52, 2, "capability proof")
            py = top + ch - 22 - (len(pl) - 1) * 17
            o.append('<path d="M%g %gH%g" stroke="%s" stroke-dasharray="2 4"/>' % (cx + 22, py - 22, cx + cw - 22, color))
            o.append(T(cx + 22, py, "✓", 13, color, "sans", 800))
            o.append(TL(pl, cx + 40, py, 17, 12.5, t["muted"], "sans", 600))
        o.append("</g>")
    if mandates:
        o += mandate_band_v5(v, mandates, t, ty)[0]
        return page_close(o, W, H, t)
    # the stack (shown only when value.band is "stack")
    o.append('<g class="rise" style="animation-delay:.6s">')
    o.append('<rect x="48" y="%d" width="%d" height="156" rx="22" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (ty, W - 96, t["rule"]))
    o.append('<rect x="70" y="%d" width="44" height="4" rx="2" fill="url(#ng)"/>' % ty)
    o.append(T(74, ty + 62, v.get("stack_title", "THE STACK"), 13, t["primary"], "mono", 700, ls=2.5))
    o.append(TL(wrap(v.get("stack_note", ""), 190, 15, .5, 3), 74, ty + 90, 21, 15, t["muted"], "sans", 500))
    nt = max(1, len(tools))
    step = min(104, (W - 96 - 280) / float(nt))
    for k, tl_ in enumerate(tools):
        tx = 310 + k * step
        o.append('<g class="bob" style="animation-delay:-%.1fs">' % (k * .7))
        o.append('<rect x="%g" y="%d" width="68" height="68" rx="20" fill="#FFFFFF" stroke="%s" filter="url(#shadow)"/>' % (tx, ty + 24, t["rule"]))
        lg = logo(tl_.get("logo", ""), tx + 34, ty + 58, 32)
        if not lg:
            ini = "".join(w[0] for w in tl_["name"].split()[:2]).upper()
            lg = T(tx + 34, ty + 66, ini, 22, "url(#ng)", "display", 800, anchor="middle")
        o.append(lg)
        o.append("</g>")
        o.append(TL(wrap(tl_["name"], step - 6, 11.5, .55, 2, "tool name"), tx + 34, ty + 112, 14, 11.5, t["ink"], "sans", 600, anchor="middle"))
    o.append("</g>")
    return page_close(o, W, H, t)


# ================================================================ 02 · How I turn ideas into outcomes (operating loop)
def method_svg_v5(p, num):
    t = p["theme"]
    M = p["method"]
    st = M["stages"][:5]
    n = len(st)
    H = 760
    o = page_open(W, H, M["title"], t,
                    '<linearGradient id="fun" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="%s" stop-opacity=".10"/>'
                    '<stop offset=".6" stop-color="%s" stop-opacity=".10"/><stop offset="1" stop-color="%s" stop-opacity=".22"/></linearGradient>'
                    % (t["secondary"], t["primary"], t["bloom"]))
    o.append('<style>.gp{transform-box:fill-box;transform-origin:center;animation:gp 2.6s ease-in-out infinite}'
             '@keyframes gp{50%{transform:scale(1.18)}}'
             '.ring{transform-box:fill-box;transform-origin:center;animation:ring 2.4s ease-out infinite}'
             '@keyframes ring{from{transform:scale(1);opacity:.6}to{transform:scale(1.9);opacity:0}}</style>')
    o += chapter_header(t, num, M.get("kicker", "How I work"), M["title"], M.get("subtitle", ""))

    # exhibit header row
    o.append('<g class="rise" style="animation-delay:.1s">')
    o.append(T(56, 202, M.get("exhibit", ""), 12.5, t["primary"], "mono", 700, ls=2))
    o.append(T(W - 56, 202, M.get("exhibit_meta", ""), 12, t["muted"], "mono", 600, ls=1.5, anchor="end"))
    o.append('<path d="M56 212H%d" stroke="%s"/>' % (W - 56, t["rule"]))
    o.append("</g>")

    # geometry
    gap, x0 = 36, 48
    cw = (W - 96 - gap * (n - 1)) / float(n)
    gx = [x0 + (k + 1) * cw + k * gap + gap / 2.0 for k in range(n - 1)]
    cy, fx0, fx1, h0, h1 = 278, 48, 1058, 44, 9
    ox = 1112

    def hh(xx):
        f = min(max((xx - fx0) / float(fx1 - fx0), 0), 1)
        f = f * f * (3 - 2 * f)
        return h0 + (h1 - h0) * f

    # funnel
    top = " ".join("L%.1f %.1f" % (xx, cy - hh(xx)) for xx in range(fx0, fx1 + 1, 22))
    bot = " ".join("L%.1f %.1f" % (xx, cy + hh(xx)) for xx in range(fx1, fx0 - 1, -22))
    fpath = "M%d %.1f %s %s Z" % (fx0, cy - h0, top, bot)
    o.append('<path class="rise" d="%s" fill="url(#fun)" stroke="%s"/>' % (fpath, t["hill2"]))
    o.append('<path d="M%d %d H%d" stroke="url(#ng)" stroke-width="1.4" stroke-dasharray="3 6" class="flow" opacity=".7"/>' % (fx0 + 8, cy, ox))

    # idea dots: 12 lanes; lanes are killed at gates, survivors converge to the outcome
    offs = [-.86, -.62, -.38, -.14, .14, .38, .62, .86, -.74, .74, -.26, .26]
    kill_at = [0, 0, 1, 0, 2, 1, 0, 1, 2, 3, 3, None]   # gate index or None (reaches the outcome)
    palette = [t["secondary"], t["primary"], t["bloom"], t["highlight"], t["lavender"]]
    speed = 170.0  # px per second
    for k, (of, ka) in enumerate(zip(offs, kill_at)):
        end = gx[ka] if ka is not None else fx1
        pts = ["%.1f %.1f" % (xx, cy + of * hh(xx) * .82) for xx in list(range(fx0 + 6, int(end), 18)) + [end]]
        d = "M" + " L".join(pts)
        if ka is None:
            d += " L%d %d" % (ox, cy)
            length = ox - fx0
        else:
            ex, ey = end, cy + of * hh(end) * .82
            d += " Q%.1f %.1f %.1f %.1f" % (ex + 14, ey, ex + 22, cy + hh(end) + 30)
            length = end - fx0 + 50
        dur = length / speed
        c = palette[k % 5]
        begin = (k * 1.37) % dur
        if ka is None:
            o.append('<circle r="5.5" fill="url(#ng)" stroke="#FFFFFF" stroke-width="1.5">'
                     '<animateMotion dur="%.2fs" begin="-%.2fs" repeatCount="indefinite" path="%s"/></circle>' % (dur, begin, d))
        else:
            o.append('<circle r="3.4" fill="%s"><animateMotion dur="%.2fs" begin="-%.2fs" repeatCount="indefinite" path="%s"/>'
                     '<animate attributeName="opacity" values="0;.9;.9;0" keyTimes="0;.06;.82;1" dur="%.2fs" begin="-%.2fs" repeatCount="indefinite"/></circle>'
                     % (c, dur, begin, d, dur, begin))

    # gates
    for g, x_ in enumerate(gx):
        o.append('<path d="M%.1f %d V%d" stroke="%s" stroke-dasharray="2 5" stroke-opacity=".9"/>' % (x_, 228, 362 + 228, t["hill2"]))
        o.append('<g class="pop" style="animation-delay:%.2fs">' % (.5 + .15 * g))
        o.append(T(x_, 224, "GATE %d" % (g + 1), 12, t["ink"], "mono", 700, anchor="middle", ls=1))
        o.append('<g class="gp" style="animation-delay:-%.1fs"><rect x="%.1f" y="%d" width="20" height="20" rx="3" transform="rotate(45 %.1f %d)" fill="#FFFFFF" stroke="url(#ng)" stroke-width="2.2" filter="url(#shadow)"/></g>'
                 % (g * .6, x_ - 10, cy - 10, x_, cy))
        o.append('<circle cx="%.1f" cy="%d" r="3" fill="%s"/>' % (x_, cy, t["primary"]))
        o.append(T(x_ - 4, 344, M.get("gate_go", "GO"), 12, t["secondary"], "mono", 800, anchor="end"))
        o.append(T(x_, 344, "/", 12, t["muted"], "mono", 600, anchor="middle"))
        o.append(T(x_ + 4, 344, M.get("gate_kill", "KILL"), 12, t["bloom"], "mono", 800))
        o.append("</g>")

    # outcome orb
    o.append(blobs([(ox, cy, 60, t["bloom"], "d2")], .35))
    o.append('<circle class="ring" cx="%d" cy="%d" r="24" fill="none" stroke="%s" stroke-width="2.5"/>' % (ox, cy, t["bloom"]))
    o.append('<circle class="pulse" cx="%d" cy="%d" r="24" fill="url(#ngA)" filter="url(#cshadow)"/>' % (ox, cy))
    o.append('<path d="M%d %d l5 5 l9 -10" fill="none" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>' % (ox - 7, cy))
    o.append(T(ox, cy + 46, M.get("outcome", "OUTCOME"), 12, t["ink"], "mono", 800, anchor="middle", ls=2))

    # stage cards
    ty, th = 362, 228
    for i, s in enumerate(st):
        cx = x0 + i * (cw + gap)
        c = col(t, s.get("color", "primary"))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (.3 + .12 * i))
        o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" rx="18" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (cx, ty, cw, th, t["rule"]))
        o.append('<rect x="%.1f" y="%d" width="34" height="4" rx="2" fill="%s"/>' % (cx + 18, ty, c))
        o.append(T(cx + 18, ty + 42, "%02d" % (i + 1), 26, "url(#ng)", "display", 800, ls=-.5))
        o.append('<circle cx="%.1f" cy="%d" r="20" fill="%s" fill-opacity=".1"/>' % (cx + cw - 36, ty + 32, c))
        o.append(glyph(s.get("icon", "growth"), cx + cw - 36, ty + 32 + 15, .48, c, i))
        o.append(T(cx + 18, ty + 76, s["name"], 21, t["ink"], "display", 800, ls=-.4))
        o.append(T(cx + 18, ty + 102, "KEY QUESTION", 12, c, "mono", 700, ls=1.2))
        ql = wrap(s.get("question", ""), cw - 36, 14.5, .56, 2, "method question")
        o.append(TL(ql, cx + 18, ty + 122, 19, 14.5, t["ink"], "sans", 650))
        o.append('<path d="M%.1f %dH%.1f" stroke="%s" stroke-dasharray="2 4"/>' % (cx + 18, ty + th - 76, cx + cw - 18, c))
        o.append(T(cx + 18, ty + th - 54, "OUTPUT", 12, t["muted"], "mono", 700, ls=1.2))
        al = wrap(s.get("output", ""), cw - 36, 13.5, .55, 2, "method output")
        o.append(TL(al, cx + 18, ty + th - 33, 18, 13.5, t["ink"], "sans", 600))
        o.append("</g>")

    # so-what row
    ry = 616
    o.append('<g class="rise" style="animation-delay:1s">')
    o.append('<rect x="48" y="%d" width="560" height="80" rx="18" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (ry, t["rule"]))
    o.append('<rect x="60" y="%d" width="4" height="44" rx="2" fill="url(#ng)"/>' % (ry + 18))
    o.append(T(78, ry + 30, "SO WHAT", 12, t["primary"], "mono", 700, ls=2))
    o.append(TL(wrap(M.get("so_what", ""), 520, 15, .49, 2, "method so-what"), 78, ry + 56, 20, 15, t["ink"], "sans", 700))
    kx = 624
    o.append('<rect x="%d" y="%d" width="%d" height="80" rx="18" fill="#FFFFFF" stroke="%s" stroke-opacity=".45" filter="url(#shadow)"/>' % (kx, ry, W - 48 - kx, t["bloom"]))
    o.append('<g transform="translate(%d %d)"><circle r="16" fill="%s" fill-opacity=".12"/><path d="M-6 -6 L6 6 M6 -6 L-6 6" stroke="%s" stroke-width="2.6" stroke-linecap="round"/></g>' % (kx + 36, ry + 40, t["bloom"], t["bloom"]))
    o.append(T(kx + 66, ry + 30, M.get("kill_title", "KILL DISCIPLINE"), 12, t["bloom"], "mono", 700, ls=2))
    o.append(TL(wrap(M.get("kill_line", ""), W - 48 - kx - 90, 15, .5, 2, "kill line"), kx + 66, ry + 56, 20, 15, t["ink"], "sans", 600))
    o.append("</g>")
    o.append(T(56, H - 28, M.get("source", ""), 12, t["muted"], "mono", 500))
    return page_close(o, W, H, t, rule=False)


def method_svg(p, num):
    t, M = p["theme"], p["method"]
    st = M["stages"][:6]
    n = max(3, len(st))
    H, cx, cy, R = 650, 868, 372, 180
    period = 2.0 * n
    o = page_open(W, H, M["title"], t)
    o.append('<style>.np{transform-box:fill-box;transform-origin:center;animation:np %gs ease-out infinite}'
             '@keyframes np{0%%{transform:scale(1);opacity:.7}%g%%{transform:scale(1.9);opacity:0}100%%{opacity:0}}</style>' % (period, 100.0 / n))
    o += chapter_header(t, num, M.get("kicker", "How I work"), M["title"], M.get("subtitle", ""))
    # stage list
    for i, s in enumerate(st):
        y = 236 + i * 70
        c = col(t, s.get("color", "primary"))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (.15 + .1 * i))
        o.append('<circle cx="74" cy="%d" r="18" fill="%s"/>' % (y - 7, c))
        o.append(T(74, y - 2, "%02d" % (i + 1), 13, "#FFFFFF", "mono", 700, anchor="middle"))
        o.append(T(106, y, s["name"], 22, t["ink"], "display", 800, ls=-.5))
        o.append(T(106, y + 23, wrap(s["line"], 440, 14.5, .5, 1, "method line")[0], 14.5, t["muted"], "sans", 500))
        o.append("</g>")
    if M.get("loop_note"):
        o.append(T(56, 236 + len(st) * 70 + 14, "↺  " + M["loop_note"], 15.5, t["primary"], "sans", 700))
    # the wheel
    o.append(blobs([(cx, cy, 150, t["primary"], "d1"), (cx + 70, cy + 40, 110, t["bloom"], "d2"), (cx - 80, cy - 30, 100, t["secondary"], "d3")], .22))
    o.append('<circle cx="%d" cy="%d" r="%d" fill="none" stroke="%s" stroke-width="16" stroke-opacity=".7"/>' % (cx, cy, R, t["rule"]))
    o.append('<circle cx="%d" cy="%d" r="%d" fill="none" stroke="url(#edge)" stroke-width="2.5"/>' % (cx, cy, R))
    for k in range(n):
        a = math.radians(-90 + 360.0 * (k + .5) / n)
        ax, ay = cx + R * math.cos(a), cy + R * math.sin(a)
        o.append('<path d="M-5 -6 L3 0 L-5 6" transform="translate(%.1f %.1f) rotate(%.1f)" fill="none" stroke="%s" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" opacity=".55"/>'
                 % (ax, ay, math.degrees(a) + 90, t["ink"]))
    a0, a1 = math.radians(-90 - 55), math.radians(-90)
    arc = "M%.1f %.1f A%d %d 0 0 1 %.1f %.1f" % (cx + R * math.cos(a0), cy + R * math.sin(a0), R, R, cx + R * math.cos(a1), cy + R * math.sin(a1))
    o.append('<g><animateTransform attributeName="transform" type="rotate" from="0 %d %d" to="360 %d %d" dur="%gs" repeatCount="indefinite"/>'
             '<path d="%s" fill="none" stroke="url(#ng)" stroke-width="7" stroke-linecap="round"/>'
             '<circle cx="%d" cy="%d" r="7" fill="#FFFFFF" stroke="%s" stroke-width="3"/></g>' % (cx, cy, cx, cy, period, arc, cx, cy - R, t["bloom"]))
    for k, s in enumerate(st):
        a = math.radians(-90 + 360.0 * k / n)
        nx, ny = cx + R * math.cos(a), cy + R * math.sin(a)
        c = col(t, s.get("color", "primary"))
        o.append('<circle class="np" style="animation-delay:%gs" cx="%.1f" cy="%.1f" r="38" fill="none" stroke="%s" stroke-width="3"/>' % (k * 2.0, nx, ny, c))
        o.append('<circle cx="%.1f" cy="%.1f" r="38" fill="#FFFFFF" stroke="%s" stroke-width="3" filter="url(#shadow)"/>' % (nx, ny, c))
        o.append(glyph(s.get("icon", "growth"), nx, ny + 19, .6, c, k))
        o.append('<circle cx="%.1f" cy="%.1f" r="12" fill="%s"/>' % (nx + 28, ny - 28, c))
        o.append(T(nx + 28, ny - 24, "%d" % (k + 1), 11, "#FFFFFF", "mono", 700, anchor="middle"))
    o.append('<circle cx="%d" cy="%d" r="96" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (cx, cy, t["rule"]))
    o.append(T(cx, cy - 24, M.get("center_top", "IDEA"), 14, t["muted"], "mono", 700, anchor="middle", ls=3))
    o.append('<path d="M%d %d v18 m-6 -6 l6 6 l6 -6" fill="none" stroke="%s" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>' % (cx, cy - 12, t["muted"]))
    o.append(T(cx, cy + 40, M.get("center_bottom", "OUTCOME"), 26, "url(#ng)", "display", 800, anchor="middle", ls=-.5))
    return page_close(o, W, H, t)


# ================================================================ 04 · The path so far (nature + green tech)
def leaf2(xx, yy, ang, s, color, pop=None):
    d = "M0 0 C%.1f %.1f %.1f %.1f %.1f 0 C%.1f %.1f %.1f %.1f 0 0Z" % (s * .3, -s * .45, s * .8, -s * .38, s, s * .8, s * .38, s * .3, s * .45)
    g = ('<g transform="translate(%.1f %.1f) rotate(%.1f)"><path d="%s" fill="%s"/><path d="M2 0H%.1f" stroke="#FFFFFF" stroke-opacity=".55" stroke-width="1"/></g>'
         % (xx, yy, ang, d, color, s * .85))
    if pop is not None:
        g = '<g class="pop" style="animation-delay:%.2fs">%s</g>' % (pop, g)
    return g


def butterfly(path, c1, c2, dur, delay=0):
    return ('<g><animateMotion dur="%gs" begin="-%gs" repeatCount="indefinite" rotate="0" path="%s"/>'
            '<g class="flap"><ellipse cx="-6" cy="-3" rx="7" ry="9" fill="%s"/><ellipse cx="6" cy="-3" rx="7" ry="9" fill="%s"/>'
            '<ellipse cx="-5" cy="7" rx="4.5" ry="5.5" fill="%s"/><ellipse cx="5" cy="7" rx="4.5" ry="5.5" fill="%s"/></g>'
            '<rect x="-1.3" y="-8" width="2.6" height="18" rx="1.3" fill="#1C1B2E"/></g>' % (dur, delay, path, c1, c1, c2, c2))


def bird(path, dur, delay, color, s=1.0):
    return ('<g><animateMotion dur="%gs" begin="-%gs" repeatCount="indefinite" path="%s"/><g transform="scale(%g)"><path class="flapb" d="M-12 0 Q-6 -8 0 0 Q6 -8 12 0" fill="none" stroke="%s" stroke-width="2.4" stroke-linecap="round"/></g></g>'
            % (dur, delay, path, s, color))


def pine(xb, yb, s, color, delay):
    return ('<g class="sway" style="animation-delay:-%.1fs"><rect x="%g" y="%g" width="%g" height="%g" rx="2" fill="#6B4F3A"/>'
            '<path d="M%g %g L%g %g L%g %g Z M%g %g L%g %g L%g %g Z" fill="%s"/></g>'
            % (delay, xb - 3 * s, yb - 16 * s, 6 * s, 16 * s,
               xb - 22 * s, yb - 14 * s, xb, yb - 60 * s, xb + 22 * s, yb - 14 * s,
               xb - 17 * s, yb - 36 * s, xb, yb - 76 * s, xb + 17 * s, yb - 36 * s, color))


def hill_path(x0, x1, base, amp, bottom, phase, step=160):
    pts, xx = [], x0
    while xx <= x1 + step:
        pts.append((xx, base - amp * (0.5 + 0.5 * math.sin(xx / step * 1.7 + phase))))
        xx += step
    d = "M%g %g L%.1f %.1f" % (x0, bottom, pts[0][0], pts[0][1])
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        d += " Q%.1f %.1f %.1f %.1f" % (ax + (bx - ax) / 2.0, ay, bx, by)
    return d + " L%g %g Z" % (x1 + step, bottom)


def domains(items, x0, y0, maxw, t, color, draw=True):
    """Elegant domain list: accent bar + bold line, hairline dividers. Returns (svg, end_y)."""
    o, yy = [], y0
    for k, it in enumerate(items):
        lines = wrap(it, maxw - 16, 14, .52, 2, "capability domain")
        if k:
            o.append('<path d="M%g %gH%g" stroke="%s" stroke-opacity=".8"/>' % (x0, yy - 10, x0 + maxw, t["rule"]))
        o.append('<rect x="%g" y="%g" width="3" height="%g" rx="1.5" fill="%s"/>' % (x0, yy - 1, len(lines) * 18 - 2, color))
        o.append(TL(lines, x0 + 14, yy + 12, 18, 14, t["ink"], "sans", 650))
        yy += len(lines) * 18 + 20
    return "".join(o), yy - 20


# ================================================================ 04 · What I'm growing (roots → impact branches)
def rabbit(xb, yb, s, color):
    return ('<g transform="translate(%g %g) scale(%g)"><g class="hop">'
            '<ellipse cx="0" cy="-14" rx="17" ry="13" fill="%s"/><circle cx="15" cy="-26" r="9" fill="%s"/>'
            '<ellipse cx="12" cy="-44" rx="3.6" ry="11" fill="%s" transform="rotate(-12 12 -44)"/><ellipse cx="19" cy="-43" rx="3.4" ry="10" fill="%s" transform="rotate(14 19 -43)"/>'
            '<circle cx="-16" cy="-16" r="5" fill="#FFFFFF"/><circle cx="18" cy="-28" r="1.6" fill="#1C1B2E"/></g></g>' % (xb, yb, s, color, color, color, color))


def perched_bird(xb, yb, s, color, t):
    return ('<g transform="translate(%g %g) scale(%g)"><g class="peck">'
            '<ellipse cx="0" cy="-8" rx="11" ry="8" fill="%s"/><circle cx="9" cy="-15" r="6" fill="%s"/>'
            '<path d="M14 -15 l6 2 l-6 2z" fill="%s"/><circle cx="10" cy="-16" r="1.4" fill="#1C1B2E"/>'
            '<path d="M-10 -8 l-9 -4 l2 7z" fill="%s"/></g></g>' % (xb, yb, s, color, color, t["highlight"], color))


def grow_svg(p, imgs, num):
    t, G = p["theme"], p["growing"]
    green = t["hill3"]
    br = G["branches"][:5]
    roots = G["roots"][:4]
    GY, H = 600, 780
    o = page_open(W, H, G["title"], t, '<linearGradient id="trunk" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#6B4F3A"/><stop offset="1" stop-color="#8A6A4E"/></linearGradient>'
                  '<linearGradient id="soil" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="%s" stop-opacity=".22"/><stop offset="1" stop-color="%s" stop-opacity=".05"/></linearGradient>' % (green, t["primary"]))
    o.append('<style>.flap{transform-box:fill-box;transform-origin:center;animation:flap .28s ease-in-out infinite alternate}@keyframes flap{to{transform:scaleX(.25)}}'
             '.flapb{transform-box:fill-box;transform-origin:center;animation:flapb .5s ease-in-out infinite alternate}@keyframes flapb{to{transform:scaleY(-.6)}}'
             '.hop{animation:hop 2.4s ease-in-out infinite}@keyframes hop{0%,60%,100%{transform:translateY(0)}75%{transform:translateY(-12px)}}'
             '.peck{transform-box:fill-box;transform-origin:50% 100%;animation:peck 3s ease-in-out infinite}@keyframes peck{0%,80%,100%{transform:rotate(0)}88%{transform:rotate(18deg)}}'
             '.sap{animation:sap 3s linear infinite}@keyframes sap{to{stroke-dashoffset:-60}}</style>')
    o += chapter_header(t, num, G.get("kicker", "What I'm growing"), G["title"], G.get("subtitle", ""))
    o.append(bird("M-40 230 C300 190 800 250 1260 170", 28, 0, t["ink"], .8))
    o.append(bird("M-40 260 C400 230 800 260 1260 210", 34, 9, t["ink"], .6))

    # soil + ground
    o.append('<rect x="0" y="%d" width="%d" height="%d" fill="url(#soil)"/>' % (GY, W, H - GY))
    o.append('<path d="%s" fill="%s" fill-opacity=".35"/>' % (hill_path(0, W, GY + 6, 10, GY + 30, 1.3, 140), green))
    # roots: from the trunk base down to each root label, with sap pulses flowing up
    rx = [W * (k + .5) / len(roots) for k in range(len(roots))] if roots else []
    for k, (r_, xx) in enumerate(zip(roots, rx)):
        d = "M%g %d C%g %d %g %d %g %d" % (600 + (k - 1.5) * 8, GY, 600 + (k - 1.5) * 30, GY + 60, xx, GY + 40, xx, GY + 104)
        o.append('<path class="drawp" pathLength="100" style="animation-delay:%.2fs" d="%s" fill="none" stroke="#7A5A42" stroke-width="4" stroke-linecap="round" stroke-opacity=".55"/>' % (.2 + .15 * k, d))
        o.append('<path class="sap" style="animation-delay:-%.1fs" d="%s" fill="none" stroke="url(#ng)" stroke-width="3" stroke-linecap="round" stroke-dasharray="6 24"/>' % (k * .7, d))
        lw = len(r_) * (12 * .6 + 1.8) + 30
        o.append('<g class="rise" style="animation-delay:%.2fs">%s</g>' % (.6 + .1 * k, pill(xx - lw / 2.0, GY + 108, r_.upper(), t, green, 12, dot=False)[0]))
    o.append(T(56, GY + 70, G.get("roots_label", "ROOTED IN"), 12, t["muted"], "mono", 700, ls=3))

    # trunk + canopy
    o.append('<path d="M576 %d C584 %d 586 420 560 380 L590 392 L596 330 L604 330 L610 392 L640 380 C614 420 616 %d 624 %d Z" fill="url(#trunk)"/>' % (GY + 4, GY - 80, GY - 80, GY + 4))
    o.append(blobs([(600, 300, 120, green, "d1"), (520, 330, 80, "#34D399", "d2"), (680, 330, 80, t["secondary"], "d3"), (600, 240, 70, t["lavender"], "d2")], .55))
    canopy = [(600, 290, 74, green), (530, 320, 56, "#34D399"), (670, 320, 56, "#22C08A"), (565, 250, 52, "#2FD39B"), (640, 252, 50, "#1FB487"), (600, 340, 50, "#3FDFA6")]
    for k, (cx_, cy_, r_, c_) in enumerate(canopy):
        o.append('<g class="pop" style="animation-delay:%.2fs"><circle cx="%d" cy="%d" r="%d" fill="%s" fill-opacity=".92"/></g>' % (.3 + .1 * k, cx_, cy_, r_, c_))
    rnd = random.Random(44)
    for k in range(16):
        a = rnd.uniform(0, 2 * math.pi)
        rr = rnd.uniform(30, 105)
        lx, ly = 600 + rr * math.cos(a), 300 + rr * .8 * math.sin(a)
        o.append(leaf2(lx, ly, rnd.uniform(0, 360), rnd.uniform(9, 14), rnd.choice(["#FFFFFF", "#A7F3D0", "#6EE7B7"]), 1 + .06 * k))
    for k, (fx, fy) in enumerate(((548, 262), (652, 300), (590, 228), (690, 280), (520, 300))):
        fc = [t["bloom"], t["highlight"], t["lavender"], "#FFFFFF", t["bloom"]][k]
        o.append('<g class="pop" style="animation-delay:%.2fs">' % (2.2 + .25 * k) + "".join(
            '<circle cx="%.1f" cy="%.1f" r="3.6" fill="%s"/>' % (fx + 5 * math.cos(i * 1.2566), fy + 5 * math.sin(i * 1.2566), fc) for i in range(5))
            + '<circle cx="%d" cy="%d" r="2.6" fill="%s"/></g>' % (fx, fy, t["highlight"] if fc != t["highlight"] else "#FFFFFF"))
    o.append(perched_bird(640, 218, 1.0, t["secondary"], t))

    # branches → impact cards (3 left, 2 right + call to action)
    slots = [("L", 200), ("R", 200), ("L", 330), ("R", 330), ("L", 460)]
    cw_, chh = 300, 112
    for k, b in enumerate(br):
        side, y = slots[k]
        c = col(t, b.get("color", "primary"))
        cx0 = 48 if side == "L" else W - 48 - cw_
        ex = cx0 + cw_ if side == "L" else cx0
        ey = y + chh / 2.0
        sx = 586 if side == "L" else 614
        sy = min(max(ey, 270), 420)
        d = "M%g %g C%g %g %g %g %g %g" % (sx, sy, (sx + ex) / 2.0, sy - 30, (sx + ex) / 2.0, ey, ex, ey)
        o.append('<path class="drawp" pathLength="100" style="animation-delay:%.2fs" d="%s" fill="none" stroke="#7A5A42" stroke-width="3.5" stroke-linecap="round" stroke-opacity=".7"/>' % (.8 + .2 * k, d))
        mx_ = (sx + ex) / 2.0
        o.append(leaf2(mx_, (sy + ey) / 2.0 - 12, -60 if side == "R" else -120, 14, green, 1.4 + .2 * k))
        o.append(leaf2(mx_ + (20 if side == "R" else -20), (sy + ey) / 2.0 - 4, 40 if side == "R" else 140, 12, "#34D399", 1.5 + .2 * k))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (1.0 + .2 * k))
        o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="18" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (cx0, y, cw_, chh, t["rule"]))
        o.append('<rect x="%d" y="%d" width="4" height="%d" rx="2" fill="%s"/>' % (cx0, y + 22, chh - 44, c))
        o.append('<circle cx="%d" cy="%d" r="16" fill="%s" fill-opacity=".12"/>' % (cx0 + 36, y + 34, c))
        o.append(leaf2(cx0 + 28, y + 38, -40, 16, c))
        o.append(T(cx0 + 62, y + 40, b["title"], 17, t["ink"], "display", 800, ls=-.3))
        o.append(TL(wrap(b.get("note", ""), cw_ - 48, 13.5, .52, 2, "growing note"), cx0 + 24, y + 70, 19, 13.5, t["muted"], "sans", 500))
        o.append("</g>")
    # call to action card (right, bottom)
    if G.get("cta"):
        cx0, y = W - 48 - cw_, 460
        o.append('<g class="rise" style="animation-delay:2s"><rect x="%d" y="%d" width="%d" height="%d" rx="18" fill="url(#ngA)" filter="url(#shadow)"/>' % (cx0, y, cw_, chh))
        o.append(T(cx0 + 24, y + 34, G.get("cta_title", "LET'S GROW IT TOGETHER"), 11.5, "#FFFFFF", "mono", 700, ls=2))
        o.append(TL(wrap(G["cta"], cw_ - 48, 15, .5, 3, "growing cta"), cx0 + 24, y + 60, 20, 15, "#FFFFFF", "sans", 700))
        o.append("</g>")
    # ground life
    o.append(image_or_slot("character-nature", imgs, 690, GY - 176, 170, 180, t, None, character(770, GY + 2, .72, t, "plant"), "xMidYMax meet"))
    o.append(rabbit(430, GY + 4, 1.0, "#C9B8A6"))
    for k, fx in enumerate((120, 180, 300, 360, 880, 960, 1060, 1120)):
        fc = [t["bloom"], t["highlight"], t["lavender"], "#FFFFFF"][k % 4]
        o.append('<g class="sway" style="animation-delay:-%.1fs"><path d="M%d %d q3 -12 0 -22" stroke="%s" stroke-width="2" fill="none"/>' % (k * .6, fx, GY + 6, green)
                 + "".join('<circle cx="%.1f" cy="%.1f" r="3.4" fill="%s"/>' % (fx + 5 * math.cos(i * 1.2566), GY - 18 + 5 * math.sin(i * 1.2566), fc) for i in range(5))
                 + '<circle cx="%d" cy="%d" r="2.6" fill="%s"/></g>' % (fx, GY - 18, t["highlight"] if fc != t["highlight"] else "#FFFFFF"))
    o.append(butterfly("M380 560 C420 470 520 520 480 420 C440 330 360 420 380 560Z", t["bloom"], t["highlight"], 16))
    o.append(butterfly("M780 520 C860 430 900 520 840 470 C780 420 720 470 780 520Z", t["lavender"], t["secondary"], 13, 4))
    # trunk message ribbon
    if G.get("trunk"):
        tw_ = len(G["trunk"]) * 14 * .52 + 40
        o.append('<g class="pop" style="animation-delay:1.8s"><rect x="%g" y="%d" width="%g" height="34" rx="17" fill="#FFFFFF" stroke="url(#edge)" stroke-width="1.6" filter="url(#shadow)"/>%s</g>'
                 % (600 - tw_ / 2.0, GY + 34, tw_, T(600, GY + 56, G["trunk"], 14, t["ink"], "sans", 700, anchor="middle")))
    return page_close(o, W, H, t, rule=False)


# ================================================================ 06 · Builds & repos
# ================================================================ 07 · Pressure-tested (radar of the rooms I've been tested in)
def tested_svg(p, num):
    t, P = p["theme"], p["tested"]
    rooms = P["rooms"][:6]
    H, cx, cy = 780, 600, 452
    radii = [92, 162, 232]
    period = 8.0
    o = page_open(W, H, P["title"], t, '<radialGradient id="core" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="%s" stop-opacity="0"/></radialGradient>'
                  '<linearGradient id="sweep" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="%s" stop-opacity="0"/><stop offset="1" stop-color="%s" stop-opacity=".34"/></linearGradient>' % (t["primary"], t["primary"], t["bloom"]))
    o.append('<style>.ping{transform-box:fill-box;transform-origin:center;animation:ping %.1fs ease-out infinite}'
             '@keyframes ping{0%%{transform:scale(.6);opacity:0}2%%{opacity:.9}18%%{transform:scale(3.2);opacity:0}100%%{opacity:0}}'
             '.lit{animation:lit %.1fs ease-out infinite}@keyframes lit{0%%{opacity:.15}3%%{opacity:1}30%%{opacity:.35}100%%{opacity:.15}}</style>' % (period, period))
    o += chapter_header(t, num, P.get("kicker", "Pressure-tested"), P["title"], P.get("subtitle", ""))
    # radar disc + rings
    o.append('<circle cx="%d" cy="%d" r="%d" fill="#FFFFFF" fill-opacity=".55" stroke="url(#edge)" stroke-width="1.6" filter="url(#shadow)"/>' % (cx, cy, radii[-1] + 18))
    for k, r in enumerate(radii):
        o.append('<circle cx="%d" cy="%d" r="%d" fill="none" stroke="%s" stroke-dasharray="%s"/>' % (cx, cy, r, t["hill2"], "3 6" if k < 2 else "none"))
    for a in range(0, 360, 30):
        ra = math.radians(a)
        o.append('<path d="M%g %gL%g %g" stroke="%s" stroke-opacity=".6"/>' % (cx + 26 * math.sin(ra), cy - 26 * math.cos(ra), cx + (radii[-1] + 18) * math.sin(ra), cy - (radii[-1] + 18) * math.cos(ra), t["hill1"]))
    for k, lab in enumerate(P.get("ring_labels", [])[:3]):
        lw = len(lab) * 10.5 * .62 + 16
        o.append('<rect x="%g" y="%d" width="%g" height="18" rx="9" fill="%s"/>' % (cx - lw / 2.0, cy + radii[k] - 9, lw, t["paper"]))
        o.append(T(cx, cy + radii[k] + 4, lab, 10.5, t["muted"], "mono", 700, anchor="middle", ls=1.5))
    # rotating sweep (leading edge points up at t=0, turns clockwise)
    R = radii[-1] + 16
    wedge = "M%d %d L%g %g A%d %d 0 0 1 %d %d Z" % (cx, cy, cx + R * math.sin(math.radians(-55)), cy - R * math.cos(math.radians(-55)), R, R, cx, cy - R)
    o.append('<g><path d="%s" fill="url(#sweep)"/><path d="M%d %dV%d" stroke="url(#ng)" stroke-width="2.4" stroke-linecap="round"/>'
             '<animateTransform attributeName="transform" type="rotate" from="0 %d %d" to="360 %d %d" dur="%gs" repeatCount="indefinite"/></g>'
             % (wedge, cx, cy, cy - R, cx, cy, cx, cy, period))
    # core
    o.append('<circle cx="%d" cy="%d" r="58" fill="url(#core)"/>' % (cx, cy))
    o.append('<g class="pulse"><circle cx="%d" cy="%d" r="34" fill="url(#ngA)"/></g>' % (cx, cy))
    o.append(T(cx, cy + 8, p.get("monogram", "DN"), 22, "#FFFFFF", "display", 800, anchor="middle", ls=-.5))
    # rooms: nodes on the rings + cards left/right, lit as the sweep passes
    left, right = [], []
    for k, rm in enumerate(rooms):
        a = float(rm.get("angle", k * 60 + 30)) % 360
        r = radii[min(max(int(rm.get("ring", 2)), 1), 3) - 1]
        nx, ny = cx + r * math.sin(math.radians(a)), cy - r * math.cos(math.radians(a))
        (right if a < 180 else left).append((ny, nx, a, rm, k))
    cw_, ch_ = 292, 112
    rows = [214, 364, 514, 664]
    for side, items in (("R", sorted(right, key=lambda z: z[0])), ("L", sorted(left, key=lambda z: z[0]))):
        ys = rows[:3] if len(items) == 3 else ([250, 430] if len(items) == 2 else [rows[0] + 40 * (4 - len(items)) + 150 * i for i in range(len(items))])
        for (ny, nx, a, rm, k), y in zip(items, ys):
            c = col(t, rm.get("color", ["primary", "bloom", "secondary", "highlight", "lavender", "primary"][k % 6]))
            delay = a / 360.0 * period
            x0 = 48 if side == "L" else W - 48 - cw_
            ex = x0 + cw_ if side == "L" else x0
            my = y + ch_ / 2.0
            elbow = ex + (26 if side == "L" else -26)
            o.append('<path class="drawp" pathLength="100" style="animation-delay:%.2fs" d="M%g %g L%g %g L%g %g" fill="none" stroke="%s" stroke-width="1.3" stroke-dasharray="3 4" stroke-opacity=".7"/>'
                     % (.6 + .1 * k, nx, ny, elbow, my, ex, my, c))
            o.append('<circle class="ping" style="animation-delay:%.2fs" cx="%g" cy="%g" r="7" fill="none" stroke="%s" stroke-width="2"/>' % (delay, nx, ny, c))
            o.append('<g class="pop" style="animation-delay:%.2fs"><circle cx="%g" cy="%g" r="9" fill="#FFFFFF" stroke="%s" stroke-width="2.4"/><circle cx="%g" cy="%g" r="4" fill="%s"/></g>' % (.5 + .1 * k, nx, ny, c, nx, ny, c))
            o.append('<g class="rise" style="animation-delay:%.2fs">' % (.4 + .12 * k))
            o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="18" fill="url(#glass)" stroke="%s" filter="url(#shadow)"/>' % (x0, y, cw_, ch_, t["rule"]))
            o.append('<rect class="lit" style="animation-delay:%.2fs" x="%d" y="%d" width="%d" height="%d" rx="18" fill="none" stroke="%s" stroke-width="2"/>' % (delay, x0, y, cw_, ch_, c))
            o.append('<rect x="%d" y="%d" width="4" height="%d" rx="2" fill="%s"/>' % (x0, y + 22, ch_ - 44, c))
            o.append(T(x0 + 24, y + 34, rm["label"].upper(), 12, c, "mono", 700, ls=2))
            o.append(T(x0 + cw_ - 22, y + 34, "0%d" % (k + 1), 12, t["muted"], "mono", 700, anchor="end"))
            o.append(TL(wrap(rm["line"], cw_ - 48, 14.5, .52, 3, "tested room"), x0 + 24, y + 62, 20, 14.5, t["ink"], "sans", 650))
            o.append("</g>")
    if P.get("note"):
        o.append(T(cx, H - 36, P["note"], 13, t["muted"], "mono", 600, anchor="middle", ls=.5))
    return page_close(o, W, H, t, rule=False)


def _pretty_repo(name):
    words = re.split(r"[-_]+", name)
    return " ".join(w if any(ch.isupper() for ch in w) else w.capitalize() for w in words if w)


def fetch_repos(p):
    """Public, non-fork, described repos of the owner -> project dicts. None if GitHub can't be reached."""
    import urllib.request
    st = p["settings"]
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER") or p["github_username"]
    if not owner or owner == PLACEHOLDER_USER:
        WARN.append("--sync needs github_username in profile.json.")
        return None
    req = urllib.request.Request("https://api.github.com/users/%s/repos?per_page=100&type=owner&sort=pushed" % quote(owner),
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "profile-readme-builder"})
    if os.environ.get("GITHUB_TOKEN"):
        req.add_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    except Exception as e:
        WARN.append("Could not reach GitHub (%s); kept the last synced repos." % e)
        return None
    topic = st.get("repo_topic", "featured")
    hide = {h.lower() for h in st.get("hide_repos", [])}

    repos = [r for r in data if not r.get("fork") and not r.get("archived") and not r.get("private")
             and r["name"].lower() not in (owner.lower(), "%s.github.io" % owner.lower()) and r["name"].lower() not in hide
             and (r.get("description") or "").strip()]
    repos = [r for r in repos if not banned_hits(p, " ".join([r["name"], r["description"]] + r.get("topics", [])))]
    featured = [r for r in repos if topic in r.get("topics", [])]
    repos = featured or repos
    repos.sort(key=lambda r: (r.get("stargazers_count", 0), r.get("pushed_at", "")), reverse=True)
    out = []
    for r in repos[:int(st.get("max_repos", 6))]:
        tags = ([r["language"]] if r.get("language") else []) + [tp for tp in r.get("topics", []) if tp != topic]
        stars = r.get("stargazers_count", 0)
        out.append({"name": _pretty_repo(r["name"]), "repo": r["html_url"], "description": r["description"].strip(),
                    "tags": tags[:4], "status": ("★ %d" % stars) if stars else ("LIVE" if r.get("homepage") else ""), "auto": True})
    return out


def all_projects(p):
    """Hand-written projects first, then repos synced from GitHub (cached in repos-cache.json)."""
    auto = None
    if SYNC and p["settings"].get("auto_repos", True):
        auto = fetch_repos(p)
        if auto is not None and not CHECK:
            with open(REPO_CACHE, "w", encoding="utf-8") as fh:
                json.dump(auto, fh, indent=2, ensure_ascii=False)
    if auto is None and os.path.exists(REPO_CACHE) and p["settings"].get("auto_repos", True):
        with open(REPO_CACHE, encoding="utf-8") as fh:
            auto = json.load(fh)
    manual = list(p.get("projects", []))
    seen = {m.get("repo", "").rstrip("/").lower() for m in manual}
    return manual + [a for a in (auto or []) if a["repo"].rstrip("/").lower() not in seen]


def sync_wf():
    return """# AUTO-GENERATED by build.py. Keeps the Builds & repos shelf in step with your public repos.
# Runs every day, on every push, and from the Actions tab (Run workflow). No server, no cost.
name: Sync repos
on:
  schedule:
    - cron: "17 3 * * *"
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: write
concurrency: sync-repos
jobs:
  sync:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4
      - name: Rebuild the profile with the latest repos
        run: python3 .builder/build.py --sync --out .
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
      - name: Save if anything changed
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add -A
          git diff --cached --quiet || (git commit -m "Sync repos" && git push)
"""


def write_builder(imgs):
    """Copy the builder into profile-repo/.builder so GitHub can rebuild the page by itself."""
    b = os.path.join(OUT, ".builder")
    if os.path.isdir(b):
        shutil.rmtree(b)
    os.makedirs(os.path.join(b, "assets-input"))
    for f in ("build.py", "profile.json"):
        shutil.copy(os.path.join(ROOT, f), b)
    shutil.copytree(os.path.join(ROOT, "logos"), os.path.join(b, "logos"))
    if os.path.exists(REPO_CACHE):
        shutil.copy(REPO_CACHE, b)
    for stem, uri in imgs.items():  # already resized, so the Linux runner needs no image tools
        mime, data = uri[5:].split(";base64,")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
        with open(os.path.join(b, "assets-input", stem + ext), "wb") as fh:
            fh.write(base64.b64decode(data))
    with open(os.path.join(b, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("# .builder\n\nThe page generator. GitHub runs it every day (see .github/workflows/sync-repos.yml) to pull in new repos.\n"
                 "Edit profile.json on your Mac and publish again; don't edit files here by hand.\n")


def repo_label(url):
    return re.sub(r"^https?://(www\.)?github\.com/", "", str(url)).strip("/")


def builds_svg(p, num):
    t, B = p["theme"], p["builds"]
    empty = not p.get("_projects")
    H = 400 if empty else 220
    o = page_open(W, H, B["title"], t)
    o += chapter_header(t, num, B.get("kicker", "Builds"), B["title"], B.get("subtitle", ""))
    if empty:
        y0 = 214
        o.append('<rect x="48" y="%d" width="%d" height="140" rx="22" fill="url(#glass)" stroke="url(#edge)" stroke-width="1.6" stroke-dasharray="7 7" class="flow"/>' % (y0, W - 96))
        o.append(logo("github", 104, y0 + 70, 40))
        o.append(T(148, y0 + 62, B.get("empty_title", "Repos landing here"), 22, t["ink"], "display", 800))
        o.append(T(148, y0 + 90, B.get("empty_line", ""), 15, t["muted"], "sans", 500))
        for k in range(3):
            gx = 700 + k * 148
            o.append('<g class="glow" style="animation-delay:%.1fs"><rect x="%d" y="%d" width="128" height="88" rx="14" fill="%s"/>'
                     '<rect x="%d" y="%d" width="72" height="10" rx="5" fill="%s"/><rect x="%d" y="%d" width="96" height="8" rx="4" fill="%s"/>'
                     '<rect x="%d" y="%d" width="50" height="8" rx="4" fill="%s"/></g>'
                     % (k * .4, gx, y0 + 26, t["paper2"], gx + 14, y0 + 44, t["hill2"], gx + 14, y0 + 64, t["hill1"], gx + 14, y0 + 80, t["hill1"]))
    return page_close(o, W, H, t)


def build_card_svg(pr, t, i):
    Wc, Hc = 580, 214
    color = col(t, pr.get("color", ["primary", "bloom", "secondary", "highlight", "lavender"][i % 5]))
    o = svg_open(Wc, Hc, pr["name"])
    o.append("<defs>%s</defs>" % paper_defs(t))
    o.append(style())
    o.append('<g clip-path="url(#pg)"><rect width="%d" height="%d" fill="#FFFFFF"/>' % (Wc, Hc))
    o.append(blobs([(Wc - 20, 10, 90, color, "d1"), (Wc - 120, -30, 60, t["primary"], "d2")], .3))
    o.append('<rect x="28" y="0" width="56" height="4" rx="2" fill="%s"/>' % color)
    o.append(logo("github", 40, 44, 20, t["ink"]))
    o.append(T(58, 49, repo_label(pr.get("repo", "")), 12.5, t["muted"], "mono", 700))
    if pr.get("status"):
        sw_ = len(pr["status"]) * 8 + 26
        o.append('<rect x="%g" y="30" width="%g" height="26" rx="13" fill="%s" fill-opacity=".1" stroke="%s"/>' % (Wc - 28 - sw_, sw_, color, color))
        o.append(T(Wc - 28 - sw_ / 2.0, 47, pr["status"].upper(), 11, color, "mono", 700, anchor="middle", ls=1))
    o.append(T(28, 96, pr["name"], 26, t["ink"], "display", 800, ls=-.5))
    o.append(TL(wrap(pr.get("description", ""), Wc - 56, 14.5, .5, 2, "project description"), 28, 124, 20, 14.5, t["muted"], "sans", 500))
    cs, _ = chips(pr.get("tags", [])[:4], 28, Hc - 44, Wc - 200, t, color, 12)
    o.append(cs)
    o.append(T(Wc - 28, Hc - 26, "View repo ↗", 13.5, color, "mono", 700, anchor="end"))
    o.append('</g><rect x=".75" y=".75" width="%g" height="%g" rx="24" fill="none" stroke="%s"/></svg>' % (Wc - 1.5, Hc - 1.5, t["rule"]))
    return "\n".join(o)


# ================================================================ link buttons
def button_svg(label, slug, solid, t):
    h = 56
    w = int(len(label) * 8.7 + 104)
    o = svg_open(w, h, label)
    o.append('<defs>%s<clipPath id="bc"><rect width="%d" height="%d" rx="28"/></clipPath></defs>' % (paper_defs(t), w, h))
    o.append(style())
    o.append('<style>.shine{animation:shine 3.6s ease-in-out infinite}@keyframes shine{0%%{transform:translateX(-90px)}55%%,100%%{transform:translateX(%dpx)}}'
             '.nudge{animation:nudge 1.8s ease-in-out infinite}@keyframes nudge{50%%{transform:translate(3px,-3px)}}</style>' % (w + 90))
    if solid:
        o.append('<rect x="1" y="1" width="%d" height="%d" rx="27" fill="url(#ngA)"/>' % (w - 2, h - 2))
        fg, lc = "#FFFFFF", "#FFFFFF"
        o.append('<circle cx="29" cy="28" r="18" fill="#FFFFFF" fill-opacity=".22"/>')
    else:
        o.append('<rect x="1.5" y="1.5" width="%d" height="%d" rx="26.5" fill="#FFFFFF" stroke="url(#edge)" stroke-width="2"/>' % (w - 3, h - 3))
        fg, lc = t["ink"], None
        o.append('<circle cx="29" cy="28" r="18" fill="%s"/>' % t["paper2"])
    o.append(logo(slug, 29, 28, 18, lc))
    o.append(T(56, 33.5, label, 15.5, fg, "sans", 700))
    o.append('<g class="nudge">%s</g>' % T(w - 24, 34, "↗", 17, fg, "sans", 700, anchor="middle"))
    o.append('<g clip-path="url(#bc)"><g class="shine"><rect x="0" y="-10" width="44" height="80" fill="#FFFFFF" opacity="%s" transform="skewX(-20)"/></g></g>' % (".28" if solid else ".7"))
    o.append("</svg>")
    return "\n".join(o)


def buttons(p):
    """(file, svg, url, alt) for the link buttons."""
    t, L, B = p["theme"], p["links"], p.get("buttons", {})
    out = []
    if L.get("linkedin"):
        out.append(("btn-linkedin.svg", button_svg(B.get("linkedin", "Connect on LinkedIn"), "linkedin", True, t), L["linkedin"], "LinkedIn"))
    if L.get("proof_of_work"):
        out.append(("btn-proof.svg", button_svg(B.get("proof_of_work", "See proof of work"), "googledrive", False, t), L["proof_of_work"], "Proof of work"))
    if L.get("email") and p["settings"].get("show_email", True):
        out.append(("btn-email.svg", button_svg(B.get("email", "Email me"), "gmail", False, t), "mailto:" + L["email"], "Email"))
    if L.get("github") and p["github_username"] != PLACEHOLDER_USER:
        out.append(("btn-github.svg", button_svg(B.get("github", "GitHub"), "github", False, t), L["github"], "GitHub"))
    return out


# ================================================================ 03 wins · 05 ventures

def wins_svg(p, imgs, num):
    t, wv = p["theme"], p["wins"]
    feats = wv["featured"][:6]
    sw, sh, gap, mx, top = 250, 250, 24, 48, 176
    rows = (len(feats) + 2) // 3
    H = max(top + rows * sh + (rows - 1) * gap + 84, 740)
    o = page_open(W, H, wv["title"], t, '<clipPath id="pol"><rect x="18" y="18" width="226" height="226"/></clipPath>'
                  '<linearGradient id="polg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/></linearGradient>' % (t["paper2"], t["hill1"]))
    o += chapter_header(t, num, "Wins", wv["title"], wv.get("subtitle", ""))
    tilts = [0, 0, 0, 0, 0, 0]
    for i, f in enumerate(feats):
        r_i, c_i = divmod(i, 3)
        sx = mx + c_i * (sw + gap)
        sy = top + r_i * (sh + gap)
        color = col(t, f.get("color", "primary"))
        o.append('<g transform="rotate(%g %g %g)">' % (tilts[i % 6], sx + sw / 2, sy + sh / 2))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (0.1 + 0.12 * i))
        o.append('<rect x="%g" y="%g" width="%g" height="%g" rx="16" fill="%s" stroke="%s" stroke-opacity=".55" filter="url(#shadow)"/>' % (sx, sy, sw, sh, t["card"], color))
        o.append('<rect x="%g" y="%g" width="%g" height="%g" rx="16" fill="%s" opacity=".05"/>' % (sx, sy, sw, sh, color))
        o.append('<rect x="%g" y="%g" width="56" height="3" rx="1.5" fill="%s" filter="url(#glow)"/>' % (sx + 30, sy - 1.5, color))
        prize = f["prize"]
        psize = 36 if len(prize) <= 8 else (29 if len(prize) <= 9 else 22)
        o.append(T(sx + 30, sy + 66, prize, psize, color, "display", 800, ls=-.5, extra='filter="url(#glow)"'))
        o.append(T(sx + 30, sy + 94, f["result"].upper(), min(11.5, (sw - 60) / (len(f["result"]) * 0.82 + .01)), t["ink"], "sans", 800, ls=1.2))
        o.append('<path d="M%g %gH%g" stroke="%s" stroke-opacity=".5"/>' % (sx + 30, sy + 110, sx + 70, color))
        ev = wrap(f["event"], sw - 60, 17, 0.5, 2, "win event")
        o.append(TL(ev, sx + 30, sy + 138, 22, 17, t["ink"], "serif", italic=True))
        dy = sy + 138 + len(ev) * 22 + 10
        o.append(TL(wrap(f["detail"], sw - 60, 13.5, 0.52, 2, "win detail"), sx + 30, dy, 19, 13.5, t["muted"], "sans"))
        o.append("</g></g>")
    px, py = 900, top - 4
    o.append('<g transform="translate(%d %d)"><g class="bob">' % (px, py))
    o.append('<rect width="262" height="318" rx="6" fill="%s" stroke="url(#edge)" stroke-opacity=".7" filter="url(#shadow)"/>' % t["card"])
    fb_ = wv.get("polaroid_fallback", {"big": "", "small": ""})
    fb = (aurora_panel(18, 18, 226, 226, t, "pol")
          + '<g clip-path="url(#pol)">' + orbit(131, 122, 70, "#fff") + '</g>'
          + T(131, 134, fb_["big"], 32, "#FFFFFF", "display", 800, anchor="middle", ls=-1)
          + T(131, 222, fb_["small"], 9.5, "#FFFFFF", "mono", 700, anchor="middle", ls=2.5))
    o.append(image_or_slot("photo-stage", imgs, 18, 18, 226, 226, t, "pol", fb))
    o.append(T(131, 286, wv.get("polaroid_caption", ""), 17, t["ink"], "serif", italic=True, anchor="middle"))
    o.append("</g></g>")
    note = wv.get("note", [])
    if note:
        nx, ny = 900, top + 376
        o.append('<g transform="translate(%d %d)"><g class="rise" style="animation-delay:.9s">' % (nx, ny))
        o.append('<rect width="262" height="132" rx="14" fill="%s" stroke="%s" stroke-opacity=".5" filter="url(#shadow)"/>' % (t["note"], t["primary"]))
        o.append(T(22, 34, note[0].upper(), 11.5, t["ink"], "sans", 800, ls=2))
        for k, ln in enumerate(note[1:]):
            o.append(T(22, 74 + k * 34, ln, 27 if k == 0 else 22, t["primary"] if k == 0 else t["ink"], "display", 800))
        o.append("</g></g>")
    return page_close(o, W, H, t)


def ventures_svg(p, num):
    t, vv = p["theme"], p["ventures"]
    items = vv["items"]
    n = max(1, len(items))
    gap, mx, top = 24, 48, 176
    cw = (W - 2 * mx - gap * (n - 1)) / float(n)
    stories = [wrap(it["story"], cw - 60, 16, 0.5, 4, "venture story") for it in items]
    ch = 132 + max(len(s) for s in stories) * 24 + 80
    H = top + ch + 110
    o = page_open(W, H, vv["title"], t)
    o += chapter_header(t, num, "Ventures", vv["title"], vv.get("subtitle", ""))
    for i, it in enumerate(items):
        cx = mx + i * (cw + gap)
        cy = top + 10
        color = col(t, it.get("color", "primary"))
        o.append('<g class="rise" style="animation-delay:%.2fs">' % (0.1 + 0.15 * i))
        o.append('<rect x="%g" y="%g" width="%g" height="%g" rx="18" fill="%s" stroke="%s" filter="url(#shadow)"/>' % (cx, cy, cw, ch, t["card"], t["rule"]))
        o.append('<rect x="%g" y="%g" width="%g" height="5" rx="2.5" fill="%s"/>' % (cx + 30, cy, 56, color))
        o.append('<circle cx="%g" cy="%g" r="38" fill="none" stroke="%s" stroke-opacity=".35" stroke-dasharray="2 5"/>' % (cx + cw - 62, cy + 60, color))
        o.append(glyph(it.get("plant", "growth"), cx + cw - 62, cy + 90, .72, color, i))
        o.append(T(cx + 30, cy + 58, it["name"], 28, t["ink"], "display", 800, ls=-.5))
        o.append(T(cx + 30, cy + 86, it["role"].upper(), 12, color, "sans", 800, ls=2))
        o.append(TL(stories[i], cx + 30, cy + 132, 24, 16, t["ink"], "sans"))
        st = it.get("status", "")
        if st:
            bw = len(st) * 10.5 + 36
            o.append('<g transform="translate(%g %g)"><rect x="%g" y="-19" width="%g" height="38" rx="19" fill="%s" opacity=".08"/><rect x="%g" y="-19" width="%g" height="38" rx="19" fill="none" stroke="%s" stroke-width="2"/>%s</g>'
                     % (cx + cw - 30, cy + ch - 40, -bw, bw, color, -bw, bw, color,
                        T(-bw / 2.0, 5, st, 13.5, color, "sans", 800, anchor="middle", ls=2)))
        o.append("</g>")
    if vv.get("pitched_to"):
        o.append(T(W / 2.0, H - 62, plain(vv["pitched_to"]), 17, t["muted"], "serif", italic=True, anchor="middle"))
    return page_close(o, W, H, t)


def footer_svg(p, imgs):
    """Full-colour aurora finale."""
    t, f = p["theme"], p["footer"]
    rnd = random.Random(71)
    H = 400
    o = svg_open(W, H, f["line"])
    o.append("<defs>%s</defs>" % paper_defs(t))
    o.append(style())
    o.append('<g clip-path="url(#pg)">')
    o.append('<rect width="%d" height="%d" fill="%s"/>' % (W, H, t["primary"]))
    o.append(blobs([(80, 40, 260, t["secondary"], "d1"), (560, 420, 260, t["bloom"], "d2"), (1100, 60, 240, t["highlight"], "d3"),
                    (900, 380, 220, t["lavender"], "d1"), (340, 160, 160, t["bloom"], "d3")]))
    o.append('<rect width="%d" height="%d" fill="url(#grid)" opacity=".18"/>' % (W, H))
    o.append(particles(30, 1170, 20, 380, 28, ["#FFFFFF"], rnd))
    o.append(T(56, 72, f.get("kicker", "").upper(), 13, "#FFFFFF", "mono", 700, ls=3))
    lines = wrap(f["line"], 700, 52, 0.5, 2, "footer line")
    o.append('<g class="rise">%s</g>' % TL(lines, 52, 138, 60, 52, "#FFFFFF", "display", 800))
    sy = 138 + (len(lines) - 1) * 60 + 22
    fb = T(56, sy + 58, p["name"], 38, "#FFFFFF", "display", 800, ls=-1, extra='opacity=".92"')
    o.append(image_or_slot("signature", imgs, 50, sy, 330, 100, t, None, fb, "xMinYMid meet"))
    o.append(orbit(930, 190, 136, "#fff"))
    o.append(badge(930, 190, 96, f["badge_text"], t, "#FFFFFF", t["ink"], p["monogram"], 34, "fb"))
    o.append("</g>")
    o.append('<rect x=".75" y=".75" width="%g" height="%g" rx="24" fill="none" stroke="#FFFFFF" stroke-opacity=".4"/>' % (W - 1.5, H - 1.5))
    o.append("</svg>")
    return "\n".join(o)


# ================================================================ README
def link_buttons(p):
    return "\n".join('<a href="%s"><img src="./assets/%s" height="52" alt="%s"/></a>' % (x(u), f, a) for f, _, u, a in buttons(p))


def page(anchor, src, alt, link=None):
    img = '<img src="./assets/%s" width="100%%" alt="%s"/>' % (src, x(alt))
    if link:
        img = '<a href="%s">%s</a>' % (x(link), img)
    return ['<a id="%s"></a>' % anchor, "", '<p align="center">%s</p>' % img, ""]


def readme(p):
    t = p["theme"]
    user = p["github_username"]
    s = p["settings"]
    L = ["<!--",
         "  AUTO-GENERATED by build.py from profile.json. DO NOT EDIT THIS FILE BY HAND.",
         "  To change anything: edit profile.json, then run `python3 build.py`. See AGENTS.md.",
         "-->", "",
         '<p align="center"><img src="./assets/cover.svg" width="100%%" alt="%s · %s"/></p>' % (x(p["name"]), x(p["cover"]["kicker"])),
         "", '<p align="center">', link_buttons(p), "</p>", ""]
    nav = [("value", "What I bring"), ("method", "How I work"), ("wins", "Wins"), ("growing", "What I'm growing"),
           ("ventures", "Ventures"), ("builds", "Builds")]
    if p.get("tested"):
        nav.append(("tested", "Pressure-tested"))
    if s.get("show_proof_log"):
        nav.append(("proof", "Latest proof"))
    L.append('<p align="center"><b>%s</b></p>' % " &nbsp;✦&nbsp; ".join('<a href="#%s">%s</a>' % (a, n) for a, n in nav))
    L.append("")
    L += page("value", "value.svg", p["value"]["title"])
    L += page("method", "method.svg", p["method"]["title"])
    L += page("wins", "wins.svg", p["wins"]["title"])
    w = p["wins"]
    for title, key in (("➕ %d more wins & podiums" % len(w.get("more", [])), "more"), ("🎟️ Also competed", "also_competed")):
        if w.get(key):
            L += ["<details>", "<summary><b>%s</b></summary>" % title, "<br/>", ""]
            L += ["- %s" % m for m in w[key]]
            L += ["", "</details>", ""]
    L += page("growing", "growing.svg", p["growing"]["title"])
    L += page("ventures", "ventures.svg", p["ventures"]["title"])

    # builds & repos: header page + one clickable card per project (2 per row)
    L += page("builds", "builds.svg", p["builds"]["title"])
    prs = p.get("_projects", [])
    for k in range(0, len(prs), 2):
        row = prs[k:k + 2]
        L.append('<p align="center">' + "\n".join(
            '<a href="%s"><img src="./assets/build-%s.svg" width="49%%" alt="%s"/></a>' % (x(pr.get("repo", "")), slugify(pr["name"]), x(pr["name"])) for pr in row) + "</p>")
        L.append("")

    if p.get("tested"):
        L += page("tested", "tested.svg", p["tested"]["title"])

    if s.get("show_proof_log") and p["proof_log"]:
        L += ['<a id="proof"></a>', "", "### 🧾 Latest proof of value", ""]
        L.append("| When | What I did | Outcome |")
        L.append("|:-:|---|---|")
        for r in p["proof_log"]:
            what = "[%s](%s)" % (md_cell(r["what"]), r["link"]) if r.get("link") else md_cell(r["what"])
            L.append("| %s | %s | **%s** |" % (md_cell(r.get("when", "")) or "·", what, md_cell(r["outcome"])))
        L.append("")

    L += ["<details>", "<summary><b>🌱 Leadership, community & learning</b></summary>", "<br/>", ""]
    L += ["- %s" % i for i in p["leadership"] + p["learning"]]
    L += ["", "</details>", ""]

    if s.get("show_snake") and user != PLACEHOLDER_USER:
        L += ['<p align="center"><img src="https://raw.githubusercontent.com/%s/%s/output/snake.svg" width="100%%" alt="Contribution snake"/></p>' % (user, user), ""]

    L += page("contact", "footer.svg", p["footer"]["line"], p["links"].get("linkedin"))
    L += ['<p align="center">', link_buttons(p), "</p>"]
    if s.get("show_profile_views") and user != PLACEHOLDER_USER:
        L += ['<p align="center"><img src="https://komarev.com/ghpvc/?username=%s&label=Profile%%20views&color=%s&style=flat-square" alt="Profile views"/></p>'
              % (quote(user), t["primary"].lstrip("#"))]
    L.append("")
    return "\n".join(L)


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-") or "project"


def snake_wf(t):
    dots = ",".join([t["paper2"], t["hill1"], t["hill2"], t["hill3"], t["primary"]])
    return """# AUTO-GENERATED by build.py. Draws the contribution snake into the `output` branch.
name: Contribution snake
on:
  schedule:
    - cron: "0 0 * * *"
  workflow_dispatch:
permissions:
  contents: write
jobs:
  generate:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: Platane/snk@v3
        with:
          github_user_name: ${{ github.repository_owner }}
          outputs: |
            dist/snake.svg?color_snake=%s&color_dots=%s
      - uses: crazy-max/ghaction-github-pages@v4
        with:
          target_branch: output
          build_dir: dist
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
""" % (t["primary"], dots)


def slots_index(files):
    rows = []
    for k, where, spec in IMAGE_SLOTS:
        rows.append("<tr><td><b>%s</b>.png / .jpg</td><td>%s</td><td>%s</td></tr>" % (k, where, spec))
    imgs = "".join('<img src="assets/%s" style="width:100%%;margin:0 0 18px"/>' % f.split("/")[-1]
                   for f in files if f.endswith(".svg"))
    return """<!doctype html><meta charset="utf-8"><title>Asset slot map</title>
<body style="margin:0;padding:24px;background:#d9d2c3;font-family:-apple-system,Segoe UI,sans-serif;width:1000px">
<h1 style="font-family:Georgia,serif">Asset slot map: dashed boxes = where your images go</h1>
<table border="1" cellpadding="8" style="border-collapse:collapse;background:#fffaf0;margin-bottom:20px">
<tr><th>Save as (in assets-input/)</th><th>Where it appears</th><th>What to supply</th></tr>%s</table>%s</body>""" % ("".join(rows), imgs)


# ================================================================ validate
def validate(p):
    errors = ["profile.json is missing the key '%s'" % k for k in REQUIRED if k not in p]
    if errors:
        return errors
    if p["github_username"] == PLACEHOLDER_USER:
        if not os.environ.get("GITHUB_REPOSITORY_OWNER"):
            WARN.append("github_username is still the placeholder (needed for --sync on your Mac, the snake and the view counter).")
    if len(p["cover"]["cover_lines"]) != 3:
        WARN.append("cover.cover_lines should have exactly 3 items.")
    if len(p["value"].get("capabilities", [])) not in (3, 4):
        WARN.append("value.capabilities works best with 3 or 4 cards.")
    if len(p["tools"]) > 9:
        WARN.append("tools: only the first 9 logos are shown.")
    for tl in p["tools"]:
        if tl.get("logo") and tl["logo"] not in LOGOS:
            WARN.append("tools: no logo file logos/%s.svg. Run: python3 fetch_logo.py %s" % (tl["logo"], tl["logo"]))
    if v_band(p) == "mandates" and not 2 <= len(p["value"].get("mandates", [])) <= 4:
        WARN.append("value.mandates: use 2–4 (only 4 show).")
    if not 3 <= len(p["method"]["stages"]) <= 6:
        WARN.append("method.stages works best with 3–6 stages.")
    for pr in p.get("projects", []):
        for k in ("name", "repo", "description"):
            if not pr.get(k):
                WARN.append("projects: '%s' is missing '%s'." % (pr.get("name", "?"), k))
    if len(p["wins"]["featured"]) > 6:
        WARN.append("wins.featured shows only the first 6. Move extra ones to wins.more.")
    if not 3 <= len(p["growing"]["branches"]) <= 5:
        WARN.append("growing.branches: use 3–5 impact areas (only the first 5 show).")
    if len(p["growing"].get("roots", [])) > 4:
        WARN.append("growing.roots: only the first 4 show.")
    if len(p["proof_log"]) > 8:
        WARN.append("proof_log has more than 8 rows: delete the oldest so it stays sharp.")
    if len(p["name"].split()[0]) > 11:
        WARN.append("First name is long for the cover; check the cover renders well.")
    return []


def v_band(p):
    return p["value"].get("band", "mandates")


def ban_hash(term):
    """Private words are stored only as one-way hashes, so the public repo never shows them."""
    return hashlib.sha256(" ".join(re.findall(r"[a-z0-9]+", term.lower())).encode()).hexdigest()[:20]


def banned_hits(p, text):
    """Words/phrases (1-4 tokens) in text whose hash is in banned_hashes."""
    bad = set(p.get("banned_hashes", []))
    toks = re.findall(r"[a-z0-9]+", text.lower())
    hits = set()
    for n in range(1, 5):
        for k in range(len(toks) - n + 1):
            g = " ".join(toks[k:k + n])
            if hashlib.sha256(g.encode()).hexdigest()[:20] in bad:
                hits.add(g)
            if n > 1 and hashlib.sha256("".join(toks[k:k + n]).encode()).hexdigest()[:20] in bad:
                hits.add(g)
    return sorted(hits)


def scan_banned(p, texts):
    hits = []
    for fname, body in texts.items():
        body = re.sub(r"data:image/[a-z]+;base64,[A-Za-z0-9+/=]+", "", body)
        body = re.sub(r"<[^>]+>", " ", body) if fname.endswith(".svg") else body
        for g in banned_hits(p, body):
            hits.append("Banned term %r found in %s" % (g, fname))
    return hits


# ================================================================ main
def main():
    if "--ban" in sys.argv[:-1]:
        term = sys.argv[sys.argv.index("--ban") + 1]
        with open(PROFILE, encoding="utf-8") as f:
            raw = json.load(f, object_pairs_hook=__import__("collections").OrderedDict)
        h = ban_hash(term)
        if h not in raw["banned_hashes"]:
            raw["banned_hashes"].append(h)
            with open(PROFILE, "w", encoding="utf-8") as f:
                json.dump(raw, f, indent=2, ensure_ascii=False)
        print("✅ Blocked (stored as hash %s). The word itself is not saved anywhere." % h)
        return
    with open(PROFILE, encoding="utf-8") as f:
        p = json.load(f)
    errors = validate(p)
    if errors:
        print("❌ profile.json has errors:")
        for e in errors:
            print("   -", e)
        sys.exit(1)
    imgs = load_images()
    p["_projects"] = all_projects(p)
    files = {
        "README.md": readme(p),
        "assets/cover.svg": cover_svg(p, imgs),
        "assets/value.svg": value_svg(p, imgs, 1),
        "assets/method.svg": method_svg_v5(p, 2),
        "assets/wins.svg": wins_svg(p, imgs, 3),
        "assets/growing.svg": grow_svg(p, imgs, 4),
        "assets/ventures.svg": ventures_svg(p, 5),
        "assets/builds.svg": builds_svg(p, 6),
        **({"assets/tested.svg": tested_svg(p, 7)} if p.get("tested") else {}),
        "assets/footer.svg": footer_svg(p, imgs),
    }
    for k, pr in enumerate(p["_projects"]):
        files["assets/build-%s.svg" % slugify(pr["name"])] = build_card_svg(pr, p["theme"], k)
    for fname, svg, _, _ in buttons(p):
        files["assets/" + fname] = svg
    if p["settings"].get("show_snake"):
        files[".github/workflows/snake.yml"] = snake_wf(p["theme"])
    if p["settings"].get("auto_repos", True) and not SLOTS:
        files[".github/workflows/sync-repos.yml"] = sync_wf()
    hits = scan_banned(p, files)
    if hits:
        print("❌ Build stopped: private / banned words found (blocklist = banned_hashes in profile.json):")
        for h in hits:
            print("   -", h)
        sys.exit(1)
    if CHECK:
        print("✅ profile.json is valid (check only, nothing written).")
    else:
        if os.path.isdir(OUT_ASSETS):
            shutil.rmtree(OUT_ASSETS)
        os.makedirs(OUT_ASSETS)
        os.makedirs(OUT_WF, exist_ok=True)
        for old in os.listdir(OUT_WF):
            os.remove(os.path.join(OUT_WF, old))
        if SLOTS:
            files.pop("README.md")
            files["index.html"] = slots_index(list(files))
        for rel, body in files.items():
            with open(os.path.join(OUT, rel), "w", encoding="utf-8") as fh:
                fh.write(body)
        kb = sum(len(b.encode("utf-8")) for b in files.values()) / 1024.0
        print("✅ Built %s/ (%d files, %.0f KB, %d images embedded: %s)"
              % (os.path.basename(OUT), len(files), kb, len(imgs), ", ".join(sorted(imgs)) or "none yet"))
        if not SLOTS and not OUT_ARG:
            write_builder(imgs)
        if not SLOTS and not OUT_ARG:
            try:
                import make_preview
                make_preview.main()
            except Exception as e:  # preview is optional; never block the build
                WARN.append("Preview not written: %s" % e)
        missing = [k for k, _, _ in IMAGE_SLOTS if k not in imgs]
        if missing:
            print("ℹ️  Empty image slots (a designed fallback is shown): " + ", ".join(missing))
    for w in WARN:
        print("⚠️ ", w)


if __name__ == "__main__":
    main()
