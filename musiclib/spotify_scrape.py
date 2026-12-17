"""Public Spotify page scraper (no API credentials). Vendored from playlist_manager/spotify_handler.py."""
import base64
import json
import os
import re
import sys

import requests
from requests.adapters import HTTPAdapter, Retry



_SPOTIFY_PUBLIC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _fetch_spotify_page(url):
    with requests.Session() as session:
        session.mount(
            "https://",
            HTTPAdapter(max_retries=Retry(
                total=3,
                backoff_factor=1,
                status_forcelist=[429, 502, 503, 504],
            )),
        )
        response = session.get(url, headers=_SPOTIFY_PUBLIC_HEADERS, timeout=20)
        response.raise_for_status()
        return response.text


def _extract_spotify_initial_state(html):
    match = re.search(
        r'<script id="initialState"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match:
        encoded_state = match.group(1).strip()
        padding = "=" * (-len(encoded_state) % 4)
        return json.loads(base64.b64decode(encoded_state + padding))

    match = re.search(
        r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if match:
        return json.loads(match.group(1))

    raise ValueError("Could not find public Spotify page data")


def scrape_profile_playlists(profile_url):
    """Return public playlists listed on a Spotify user profile page."""
    return scrape_profile(profile_url)["playlists"]


def scrape_profile(profile_url):
    """{"owner", "total", "playlists"} of a Spotify user profile page.

    `total` is how many public playlists Spotify says the profile has; a logged-out page only embeds
    about ten of them, so `len(playlists)` can be smaller.
    """
    profile_url = re.sub(r"[?#].*$", "", profile_url.strip()).rstrip("/")
    if not re.fullmatch(
        r"https?://open\.spotify\.com/user/[^/]+",
        profile_url,
        re.IGNORECASE,
    ):
        raise ValueError("Invalid Spotify user profile URL")

    state = _extract_spotify_initial_state(_fetch_spotify_page(profile_url))
    entities = state.get("entities", {}).get("items", {})
    playlists, owner, total = [], "", 0

    for entity_key, entity in entities.items():
        if not entity_key.startswith("spotify:user:"):
            continue

        owner = entity.get("name", "") or owner
        public = entity.get("publicPlaylistsV2", {})
        total = max(total, public.get("totalCount") or 0)
        playlist_items = public.get("items", [])
        for item in playlist_items:
            data = item.get("data", {})
            playlist_name = data.get("name", "")
            playlist_uri = data.get("uri") or item.get("_uri", "")
            playlist_id = playlist_uri.split(":")[-1] if playlist_uri else ""
            if playlist_name and playlist_id:
                playlists.append({
                    "name": playlist_name,
                    "url": f"https://open.spotify.com/playlist/{playlist_id}",
                    "owner": owner,
                })

    return {"owner": owner, "total": max(total, len(playlists)), "playlists": playlists}


_FIND_SCROLLER_JS = """() => {
    const isScrollable = el => {
        if (!el) return false;
        const oy = getComputedStyle(el).overflowY;
        return (oy === 'scroll' || oy === 'auto' || oy === 'overlay') &&
            el.scrollHeight > el.clientHeight + 50;
    };
    const tracklist = document.querySelector('[data-testid="playlist-tracklist"]');
    let cur = tracklist ? tracklist.parentElement : null;
    while (cur) {
        if (isScrollable(cur)) return cur;
        cur = cur.parentElement;
    }
    const any = [...document.querySelectorAll('*')].find(el =>
        isScrollable(el) && el.scrollHeight > el.clientHeight + 150
    );
    if (any) return any;
    const root = document.scrollingElement || document.documentElement;
    if (root && root.scrollHeight > root.clientHeight + 50) return root;
    return null;
}"""


def _launch_browser(playwright):
    candidates = (
        [{"headless": True, "channel": "msedge"},
         {"headless": True, "channel": "chrome"},
         {"headless": True}]
        if os.name == "nt"
        else [{"headless": True},
              {"headless": True, "channel": "msedge"},
              {"headless": True, "channel": "chrome"}]
    )
    last_exc = None
    for opts in candidates:
        try:
            return playwright.chromium.launch(**opts), None
        except Exception as exc:  # noqa: BLE001 - PlaywrightError / launch failures vary by OS
            last_exc = exc
    return None, last_exc


def _scrape_playlist_tracks_in_browser(playlist_url, total_tracks, errors=None):
    def _record(msg):
        print(msg)
        if errors is not None:
            errors.append(msg)

    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        _record(f"Playwright is not installed in {sys.executable}: {exc}")
        return []

    try:
        with sync_playwright() as playwright:
            browser, launch_exc = _launch_browser(playwright)
            if browser is None:
                first_line = str(launch_exc).splitlines()[0] if launch_exc else "unknown error"
                _record(f"Could not launch Edge/Chrome/Chromium via Playwright: {first_line}")
                return []

            try:
                page = browser.new_page(
                    viewport={"width": 1280, "height": 900},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                )
                page.goto(
                    playlist_url,
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                # Dismiss cookie consent banner if it appears.
                try:
                    consent = page.locator("#onetrust-accept-btn-handler")
                    if consent.count() > 0 and consent.first.is_visible():
                        consent.first.click(timeout=3000)
                except PlaywrightError:
                    pass

                page.wait_for_selector(
                    '[data-testid="playlist-tracklist"], [data-testid="tracklist-row"]',
                    timeout=30000,
                )

                seen_by_url = {}
                scroll_position = 0
                max_scroll_steps = min(max(total_tracks + 20, 100), 2000)
                no_progress_steps = 0

                for _ in range(max_scroll_steps):
                    scroll_info = page.evaluate(
                        """({position, findScrollerSrc}) => {
                            const findScroller = eval('(' + findScrollerSrc + ')');
                            const scroller = findScroller();
                            if (!scroller) return null;
                            const before = scroller.scrollTop;
                            scroller.scrollTop = position;
                            return {
                                before,
                                top: scroller.scrollTop,
                                height: scroller.clientHeight,
                                scrollHeight: scroller.scrollHeight
                            };
                        }""",
                        {"position": scroll_position, "findScrollerSrc": _FIND_SCROLLER_JS},
                    )
                    if not scroll_info:
                        if scroll_position == 0:
                            _record("Spotify page loaded, but no scrollable tracklist container was found.")
                        break

                    if scroll_position > 0 and scroll_info["top"] == scroll_info["before"]:
                        try:
                            page.mouse.move(640, 450)
                            page.mouse.wheel(0, 600)
                        except PlaywrightError:
                            pass

                    page.wait_for_timeout(350)
                    rows = page.locator(
                        '[data-testid="playlist-tracklist"] [data-testid="tracklist-row"], '
                        '[data-testid="playlist-tracklist"] [role="row"], '
                        '[data-testid="tracklist-row"]'
                    )
                    visible_tracks = rows.evaluate_all(
                        r"""rows => rows.map(row => {
                            const links = [...row.querySelectorAll('a')];
                            const titleLink = links.find(link =>
                                /\/(track|episode)\//.test(link.href)
                            );
                            if (!titleLink) return null;
                            const index = row.innerText.trim().match(/^\s*(\d+)/);
                            const artists = links
                                .filter(link => /\/(artist|show)\//.test(link.href))
                                .map(link => link.innerText.trim())
                                .filter(Boolean);
                            return {
                                position: index ? Number(index[1]) : null,
                                title: titleLink.innerText.trim(),
                                artist: [...new Set(artists)].join(', '),
                                url: titleLink.href
                            };
                        }).filter(Boolean)"""
                    )
                    prev_count = len(seen_by_url)
                    for track in visible_tracks:
                        url = track["url"]
                        if not url:
                            continue
                        pos = track["position"]
                        sort_key = (0, pos) if pos is not None else (1, len(seen_by_url))
                        if url not in seen_by_url or (
                            pos is not None and seen_by_url[url][0][0] == 1
                        ):
                            seen_by_url[url] = (
                                sort_key,
                                {
                                    "title": track["title"],
                                    "artist": track["artist"],
                                    "url": url,
                                },
                            )

                    if len(seen_by_url) >= total_tracks:
                        break

                    if len(seen_by_url) == prev_count:
                        no_progress_steps += 1
                    else:
                        no_progress_steps = 0

                    if (
                        scroll_info["top"] + scroll_info["height"]
                        >= scroll_info["scrollHeight"] - 5
                    ):
                        before_count = len(seen_by_url)
                        page.wait_for_timeout(900)
                        latest_info = page.evaluate(
                            """findScrollerSrc => {
                                const findScroller = eval('(' + findScrollerSrc + ')');
                                const scroller = findScroller();
                                return scroller ? {
                                    top: scroller.scrollTop,
                                    height: scroller.clientHeight,
                                    scrollHeight: scroller.scrollHeight
                                } : null;
                            }""",
                            _FIND_SCROLLER_JS,
                        )
                        if (
                            latest_info
                            and latest_info["top"] + latest_info["height"]
                            >= latest_info["scrollHeight"] - 5
                            and len(seen_by_url) == before_count
                        ):
                            break
                        if latest_info:
                            scroll_position = latest_info["top"] + 550
                            continue
                    elif no_progress_steps >= 15:
                        break

                    scroll_position += 550

                return [
                    entry[1]
                    for entry in sorted(seen_by_url.values(), key=lambda item: item[0])
                ]
            finally:
                browser.close()
    except PlaywrightError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        _record(f"Could not read the full public Spotify playlist in a browser: {first_line}")
        return []

def _item_track(item_type, item_id, title, artist, seconds=None, album=None, year=None, track_number=None):
    track = {"title": title, "artist": artist, "url": f"https://open.spotify.com/{item_type}/{item_id}"}
    # Length is optional: it only helps pick the right YouTube match and veto false duplicates.
    if isinstance(seconds, (int, float)) and seconds > 0:
        track["duration"] = float(seconds)
    if album:
        track["album"] = str(album).strip()
    if year:
        track["year"] = str(year).strip()
    if track_number not in (None, ""):
        track["track_number"] = str(track_number).strip()
    return track


def _album_year(album):
    """Extract a 4-digit release year from Spotify's album metadata if available."""
    date = album.get("date")
    if isinstance(date, dict):
        yr = date.get("year")
        if yr:
            return str(yr)[:4]
        iso = date.get("isoString") or ""
        if len(iso) >= 4 and iso[:4].isdigit():
            return iso[:4]
    elif isinstance(date, (str, int)):
        s = str(date).strip()
        if len(s) >= 4 and s[:4].isdigit():
            return s[:4]
    rel = str(album.get("release_date") or "").strip()
    return rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else ""


def _parse_item(item):
    """One playlist entry from the page state -> {title, artist, url[, duration]} or None.

    Spotify has shipped two layouts: the current `itemV3` (Entity traits) and the older `itemV2`."""
    v3 = (item.get("itemV3") or {}).get("data") if isinstance(item.get("itemV3"), dict) else None
    if v3:
        uri = v3.get("uri", "")
        item_type = uri.split(":")[1] if ":" in uri else ""
        ident = v3.get("identityTrait") or {}
        title = ident.get("name", "")
        item_id = uri.split(":")[-1]
        if item_type not in {"track", "episode"} or not title or not item_id:
            return None
        artist = ", ".join(
            c.get("name", "") for c in (ident.get("contributors") or {}).get("items", []) if isinstance(c, dict)
        )
        if item_type == "episode":
            parent = ident.get("contentHierarchyParent") or {}
            artist = (parent.get("identityTrait") or {}).get("name", "") or artist
        seconds = ((v3.get("consumptionExperienceTrait") or {}).get("duration") or {}).get("seconds")
        return _item_track(item_type, item_id, title, artist, seconds)

    data = item.get("itemV2", {}).get("data", {})
    uri = data.get("uri", "")
    item_type = uri.split(":")[1] if ":" in uri else ""
    if item_type not in {"track", "episode"}:
        return None
    title = data.get("name", "")
    item_id = uri.split(":")[-1]
    artists = data.get("artists", {})
    artist_items = artists.get("items", []) if isinstance(artists, dict) else []
    artist = ", ".join(
        a.get("profile", {}).get("name", "") for a in artist_items if isinstance(a, dict)
    )
    if item_type == "episode":
        artist = data.get("podcastV2", {}).get("data", {}).get("name", "") or artist
    if not title or not item_id:
        return None
    td = data.get("trackDuration")
    ms = td.get("totalMilliseconds") if isinstance(td, dict) else None
    alb = (data.get("albumOfTrack") or {}).get("name") if isinstance(data.get("albumOfTrack"), dict) else None
    tnum = data.get("trackNumber") or data.get("track_number")
    return _item_track(
        item_type, item_id, title, artist,
        ms / 1000.0 if isinstance(ms, (int, float)) else None,
        album=alb or None,
        track_number=tnum,
    )


def _parse_album_item(item, fallback_artist="", album_name="", album_year="", track_number=None):
    """Parse one track entry from a Spotify album's tracksV2 / tracks list."""
    parsed = _parse_item(item)
    if parsed:
        if not parsed.get("artist") and fallback_artist:
            parsed["artist"] = fallback_artist
        if album_name and not parsed.get("album"):
            parsed["album"] = album_name
        if album_year and not parsed.get("year"):
            parsed["year"] = album_year
        if track_number not in (None, "") and not parsed.get("track_number"):
            parsed["track_number"] = str(track_number)
        return parsed

    t = item.get("track") if isinstance(item.get("track"), dict) else item
    if not isinstance(t, dict):
        return None
    uri = t.get("uri", "")
    item_type = uri.split(":")[1] if ":" in uri else "track"
    item_id = uri.split(":")[-1] if uri else ""
    title = (t.get("name") or "").strip()
    if item_type not in {"track", "episode"} or not title or not item_id:
        return None
    artist_items = (t.get("artists") or {}).get("items", []) if isinstance(t.get("artists"), dict) else []
    artist = ", ".join(
        (a.get("profile") or {}).get("name", "") for a in artist_items if isinstance(a, dict)
    ).strip() or fallback_artist
    dur = t.get("duration") or t.get("trackDuration") or {}
    ms = dur.get("totalMilliseconds") if isinstance(dur, dict) else None
    tnum = t.get("trackNumber") or t.get("track_number") or item.get("trackNumber") or track_number
    return _item_track(
        item_type, item_id, title, artist,
        ms / 1000.0 if isinstance(ms, (int, float)) else None,
        album=album_name or None,
        year=album_year or None,
        track_number=tnum,
    )


def scrape_playlist_tracks(playlist_url):
    """Return public track and episode metadata embedded in a Spotify playlist or album page."""
    raw_url = re.sub(r"[?#].*$", "", playlist_url.strip()).rstrip("/")
    match = re.fullmatch(
        r"https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(playlist|album)/([^/]+)",
        raw_url,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("Invalid Spotify playlist or album URL")

    kind = match.group(1).lower()
    entity_id = match.group(2)
    clean_url = f"https://open.spotify.com/{kind}/{entity_id}"
    state = _extract_spotify_initial_state(_fetch_spotify_page(clean_url))
    entities = state.get("entities", {}).get("items", {})

    if kind == "album":
        album = entities.get(f"spotify:album:{entity_id}") or next(
            (v for k, v in entities.items() if k.startswith("spotify:album:")),
            {},
        )
        artist_items = (album.get("artists") or {}).get("items", []) if isinstance(album.get("artists"), dict) else []
        owner = ", ".join(
            (a.get("profile") or {}).get("name", "") for a in artist_items if isinstance(a, dict)
        ).strip()
        content = album.get("tracksV2") or album.get("tracks") or {}
        content_items = content.get("items", [])
        name = album.get("name", "Unknown Album")
        year = _album_year(album)
        tracks = [
            t for idx, item in enumerate(content_items, 1)
            if (t := _parse_album_item(item, fallback_artist=owner, album_name=name, album_year=year, track_number=idx))
        ]
    else:
        playlist = entities.get(f"spotify:playlist:{entity_id}", {})
        content = playlist.get("content", {})
        owner = (
            playlist.get("ownerV2", {})
            .get("data", {})
            .get("name", "")
        )
        content_items = content.get("items", [])
        tracks = [t for item in content_items if (t := _parse_item(item))]
        name = playlist.get("name", "Unknown Playlist")
        year = ""

    total_tracks = content.get("totalCount", len(content_items))
    browser_errors = []
    if isinstance(total_tracks, int) and len(tracks) < total_tracks:
        browser_tracks = _scrape_playlist_tracks_in_browser(
            clean_url,
            total_tracks,
            errors=browser_errors,
        )
        if len(browser_tracks) > len(tracks):
            if kind == "album":
                for idx, bt in enumerate(browser_tracks, 1):
                    if name and not bt.get("album"):
                        bt["album"] = name
                    if year and not bt.get("year"):
                        bt["year"] = year
                    if not bt.get("track_number"):
                        bt["track_number"] = str(idx)
            tracks = browser_tracks

    result = {
        "name": name,
        "url": clean_url,
        "owner": owner,
        "tracks": tracks,
        "total_tracks": total_tracks,
    }
    if browser_errors:
        result["browser_error"] = browser_errors[0]
    return result


