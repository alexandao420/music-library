"""Library dashboard: numbers (compute) and a self-contained HTML page with charts (render_html)."""
import html
import time
from datetime import datetime
from pathlib import Path


def compute(lib, top=12):
    q = lib.conn.execute
    one = lambda sql: q(sql).fetchone()[0]
    totals = {
        "tracks": one("SELECT COUNT(*) FROM tracks"),
        "playlists": one("SELECT COUNT(*) FROM playlists"),
        "local": one("SELECT COUNT(*) FROM tracks WHERE local_path IS NOT NULL"),
        "missing": one("SELECT COUNT(*) FROM tracks WHERE local_path IS NULL"),
        "plays": one("SELECT COALESCE(SUM(play_count),0) FROM tracks"),
        "never_played": one("SELECT COUNT(*) FROM tracks WHERE play_count=0 AND local_path IS NOT NULL"),
        "local_hours": one("SELECT COALESCE(SUM(duration),0) FROM tracks WHERE local_path IS NOT NULL") / 3600.0,
        "orphans": one("SELECT COUNT(*) FROM tracks t WHERE NOT EXISTS "
                       "(SELECT 1 FROM playlist_tracks pt WHERE pt.track_id=t.id)"),
    }
    artists = [(r["a"], r["n"]) for r in q(
        "SELECT MIN(artist) a, COUNT(*) n FROM tracks WHERE artist<>'' GROUP BY lower(artist) "
        "ORDER BY n DESC, a LIMIT ?", (top,))]
    owners = [(r["o"], r["pl"], r["tr"]) for r in q(
        "SELECT CASE WHEN p.source=? THEN '(yours)' ELSE COALESCE(NULLIF(p.owner,''),'(unknown)') END o, "
        "COUNT(DISTINCT p.id) pl, COUNT(DISTINCT pt.track_id) tr "
        "FROM playlists p LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY o ORDER BY tr DESC, pl DESC LIMIT ?",
        (lib.MANUAL, top))]
    playlists = [(r["name"], r["loc"] or 0, (r["n"] or 0) - (r["loc"] or 0)) for r in q(
        "SELECT p.name, COUNT(t.id) n, SUM(CASE WHEN t.local_path IS NOT NULL THEN 1 ELSE 0 END) loc "
        "FROM playlists p JOIN playlist_tracks pt ON pt.playlist_id=p.id JOIN tracks t ON t.id=pt.track_id "
        "GROUP BY p.id ORDER BY n DESC LIMIT ?", (top,))]
    most_played = [(f"{r['artist']} - {r['title']}" if r["artist"] else r["title"], r["play_count"]) for r in q(
        "SELECT artist,title,play_count FROM tracks WHERE play_count>0 ORDER BY play_count DESC, last_played DESC LIMIT ?",
        (top,))]
    by_month = {}
    unknown = 0
    for r in q("SELECT added_at FROM tracks"):
        if r["added_at"]:
            m = datetime.fromtimestamp(r["added_at"]).strftime("%Y-%m")
            by_month[m] = by_month.get(m, 0) + 1
        else:
            unknown += 1
    growth, running = [], unknown
    for m in sorted(by_month):
        running += by_month[m]
        growth.append((m, running, by_month[m]))
    return {"totals": totals, "artists": artists, "owners": owners, "playlists": playlists,
            "most_played": most_played, "growth": growth, "growth_unknown": unknown}


def text_report(data):
    t = data["totals"]
    lines = [f"{k}: {v:.1f}" if isinstance(v, float) else f"{k}: {v}" for k, v in t.items()]
    if data["artists"]:
        lines += ["", "Top artists:"] + [f"  {n:>4}  {a}" for a, n in data["artists"]]
    if data["most_played"]:
        lines += ["", "Most played:"] + [f"  {n:>4}  {a}" for a, n in data["most_played"]]
    return "\n".join(lines)


# --- HTML ---------------------------------------------------------------------------------
_CSS = """
:root{color-scheme:light;--bg:#f6f6f6;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e6e6e6;
--s1:#257de0;--s2:#f47230;--accent:#257de0}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme=light])){color-scheme:dark;--bg:#0f0f0f;--surface:#191919;
--ink:#efefef;--ink2:#9c9c9c;--grid:#2c2c2c;--s1:#338ced;--s2:#e76624;--accent:#338ced}}
:root[data-theme=dark]{color-scheme:dark;--bg:#0f0f0f;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#2c2c2c;
--s1:#338ced;--s2:#e76624;--accent:#338ced}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,Segoe UI,sans-serif}
main{max-width:1100px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:22px;margin:0 0 4px}.sub{color:var(--ink2);margin:0 0 22px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}
.tile{background:var(--surface);border-radius:12px;padding:14px 16px}
.tile b{display:block;font-size:28px;font-weight:650;letter-spacing:-.02em}.tile span{color:var(--ink2);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(480px,100%),1fr));gap:14px}
.card{background:var(--surface);border-radius:12px;padding:16px 18px}
.card h2{font-size:14px;margin:0 0 2px}.card p{margin:0 0 10px;color:var(--ink2);font-size:12px}
.legend{display:flex;gap:14px;font-size:12px;color:var(--ink2);margin-bottom:6px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
svg{width:100%;height:auto;display:block}svg text{fill:var(--ink2);font-size:11px;font-family:inherit}
svg .val{fill:var(--ink)}.grid line,svg line.g{stroke:var(--grid)}
[data-tip]{cursor:default}#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--surface);padding:5px 9px;
border-radius:7px;font-size:12px;opacity:0;transition:opacity .08s;z-index:9;max-width:320px}
details{margin-top:8px;font-size:12px;color:var(--ink2)}table{border-collapse:collapse;width:100%}
td,th{text-align:left;padding:2px 8px 2px 0;border-bottom:1px solid var(--grid)}td:last-child,th:last-child{text-align:right}
.empty{color:var(--ink2);padding:18px 0;font-size:13px}
"""

_JS = """
const tip=document.getElementById('tip');
document.addEventListener('mousemove',e=>{const t=e.target.closest('[data-tip]');
if(!t){tip.style.opacity=0;return}tip.textContent=t.dataset.tip;tip.style.opacity=1;
tip.style.left=Math.min(e.clientX+14,innerWidth-340)+'px';tip.style.top=(e.clientY+14)+'px'});
"""


def _esc(s):
    return html.escape(str(s), quote=True)


def _clip(s, n=30):
    s = str(s)
    return s if len(s) <= n else s[:n - 1] + "…"


def _bar_svg(rows, color="var(--s1)", unit=""):
    """rows: [(label, value)] -> horizontal single-series bars."""
    if not rows:
        return '<div class="empty">Nothing to show yet.</div>'
    W, label_w, rh = 560, 190, 26
    top = max(v for _, v in rows) or 1
    bw = W - label_w - 60
    out = [f'<svg viewBox="0 0 {W} {rh * len(rows) + 4}" role="img">']
    for i, (label, v) in enumerate(rows):
        y = i * rh + 2
        w = max(2.0, bw * v / top)
        out.append(f'<text x="0" y="{y + 15}" data-tip="{_esc(label)}">{_esc(_clip(label))}</text>')
        out.append(f'<path d="M{label_w} {y + 4}h{w - 4:.1f}a4 4 0 0 1 4 4v6a4 4 0 0 1 -4 4h-{w - 4:.1f}z" '
                   f'fill="{color}" data-tip="{_esc(label)}: {v:,}{unit}"/>')
        out.append(f'<text class="val" x="{label_w + w + 6:.1f}" y="{y + 15}">{v:,}</text>')
    out.append("</svg>")
    return "".join(out)


def _stack_svg(rows):
    """rows: [(label, local, missing)] -> horizontal stacked bars, 2px gap between segments."""
    if not rows:
        return '<div class="empty">Nothing to show yet.</div>'
    W, label_w, rh = 560, 190, 26
    top = max(a + b for _, a, b in rows) or 1
    bw = W - label_w - 60
    out = [f'<svg viewBox="0 0 {W} {rh * len(rows) + 4}" role="img">']
    for i, (label, a, b) in enumerate(rows):
        y = i * rh + 2
        wa, wb = bw * a / top, bw * b / top
        out.append(f'<text x="0" y="{y + 15}" data-tip="{_esc(label)}">{_esc(_clip(label))}</text>')
        if a:
            r = 4 if not b else 0
            out.append(f'<rect x="{label_w}" y="{y + 4}" width="{max(wa - (2 if b else 0), 2):.1f}" height="14" '
                       f'rx="{r}" fill="var(--s1)" data-tip="{_esc(label)}: {a:,} on disk"/>')
        if b:
            out.append(f'<rect x="{label_w + wa:.1f}" y="{y + 4}" width="{max(wb, 2):.1f}" height="14" rx="4" '
                       f'fill="var(--s2)" data-tip="{_esc(label)}: {b:,} missing"/>')
        out.append(f'<text class="val" x="{label_w + wa + wb + 6:.1f}" y="{y + 15}">{a + b:,}</text>')
    out.append("</svg>")
    return "".join(out)


def _line_svg(points):
    """points: [(month, cumulative, added)] -> cumulative line."""
    if len(points) < 2:
        return ('<div class="empty">The timeline fills in as tracks are added over several months '
                '(tracks from before this feature have no date).</div>')
    W, H, l, r, t, b = 560, 220, 44, 14, 10, 28
    ymax = max(p[1] for p in points) or 1
    xs = [l + (W - l - r) * i / (len(points) - 1) for i in range(len(points))]
    ys = [t + (H - t - b) * (1 - p[1] / ymax) for p in points]
    out = [f'<svg viewBox="0 0 {W} {H}" role="img">']
    for frac in (0, .5, 1):
        y = t + (H - t - b) * (1 - frac)
        out.append(f'<line class="g" x1="{l}" x2="{W - r}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text x="{l - 6}" y="{y + 4:.1f}" text-anchor="end">{int(ymax * frac):,}</text>')
    out.append('<polyline fill="none" stroke="var(--s1)" stroke-width="2" stroke-linejoin="round" points="'
               + " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys)) + '"/>')
    for x, y, (m, cum, added) in zip(xs, ys, points):
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="transparent" '
                   f'data-tip="{_esc(m)}: {cum:,} tracks (+{added:,})"/>')
    out.append(f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="4" fill="var(--s1)" stroke="var(--surface)" stroke-width="2"/>')
    out.append(f'<text x="{l}" y="{H - 8}">{_esc(points[0][0])}</text>'
               f'<text x="{W - r}" y="{H - 8}" text-anchor="end">{_esc(points[-1][0])}</text>')
    out.append("</svg>")
    return "".join(out)


def _table(rows, headers):
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<details><summary>Table view</summary><table><tr>{head}</tr>{body}</table></details>"


def render_html(data, title="Music library"):
    t = data["totals"]
    tiles = [
        (f"{t['tracks']:,}", "tracks"), (f"{t['playlists']:,}", "playlists"),
        (f"{t['local']:,}", "on disk"), (f"{t['missing']:,}", "still missing"),
        (f"{t['local_hours']:,.0f} h", "of local music"), (f"{t['plays']:,}", "plays counted"),
        (f"{t['never_played']:,}", "local, never played"), (f"{t['orphans']:,}", "in no playlist"),
    ]
    tiles_html = "".join(f'<div class="tile"><b>{_esc(v)}</b><span>{_esc(k)}</span></div>' for v, k in tiles)
    cards = [
        ("Top artists", "Tracks per artist", _bar_svg(data["artists"], unit=" tracks"),
         _table(data["artists"], ("Artist", "Tracks"))),
        ("Biggest playlists", "On disk vs still missing",
         '<div class="legend"><span><i style="background:var(--s1)"></i>on disk</span>'
         '<span><i style="background:var(--s2)"></i>missing</span></div>' + _stack_svg(data["playlists"]),
         _table([(n, a, b) for n, a, b in data["playlists"]], ("Playlist", "On disk", "Missing"))),
        ("Playlist owners", "Distinct tracks across their playlists",
         _bar_svg([(o, tr) for o, _, tr in data["owners"]], unit=" tracks"),
         _table(data["owners"], ("Owner", "Playlists", "Tracks"))),
        ("Library growth", "Cumulative tracks by month added", _line_svg(data["growth"]),
         _table([(m, c) for m, c, _ in data["growth"]], ("Month", "Tracks"))),
        ("Most played", "From the built-in player",
         _bar_svg(data["most_played"], unit=" plays") if data["most_played"] else
         '<div class="empty">No plays yet. Play something in the app and it shows up here.</div>',
         _table(data["most_played"], ("Track", "Plays")) if data["most_played"] else ""),
    ]
    cards_html = "".join(f'<section class="card"><h2>{_esc(h)}</h2><p>{_esc(s)}</p>{svg}{tbl}</section>'
                         for h, s, svg, tbl in cards)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{_esc(title)} - dashboard</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{_CSS}</style></head><body>'
            f'<main><h1>{_esc(title)}</h1><p class="sub">Generated {stamp}</p><div class="tiles">{tiles_html}</div>'
            f'<div class="grid">{cards_html}</div></main><div id="tip"></div><script>{_JS}</script></body></html>')


def write_html(lib, out, title="Music library"):
    out = Path(out)
    out.write_text(render_html(compute(lib), title), encoding="utf-8")
    return out
