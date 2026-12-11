"""Public Spotify page scraper (no API credentials). Vendored from playlist_manager/spotify_handler.py."""
import base64
import json
import os
import re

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


def _scrape_playlist_tracks_in_browser(playlist_url, total_tracks):
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        print(f"Playwright is unavailable; using only embedded playlist entries: {exc}")
        return []

    try:
        with sync_playwright() as playwright:
            launch_options = {"headless": True}
            if os.name == "nt":
                launch_options["channel"] = "msedge"
            try:
                browser = playwright.chromium.launch(**launch_options)
            except PlaywrightError as exc:
                print(f"Could not launch a browser for the public playlist: {exc}")
                return []

            try:
                page = browser.new_page()
                page.goto(
                    playlist_url,
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                page.wait_for_selector(
                    '[data-testid="playlist-tracklist"]',
                    timeout=30000,
                )

                collected = {}
                scroll_position = 0
                max_scroll_steps = min(max(total_tracks + 20, 100), 2000)
                for _ in range(max_scroll_steps):
                    scroll_info = page.evaluate(
                        """position => {
                            const scroller = [...document.querySelectorAll('*')]
                                .find(element =>
                                    getComputedStyle(element).overflowY === 'scroll' &&
                                    element.scrollHeight > element.clientHeight + 150
                                );
                            if (!scroller) return null;
                            scroller.scrollTop = position;
                            return {
                                top: scroller.scrollTop,
                                height: scroller.clientHeight,
                                scrollHeight: scroller.scrollHeight
                            };
                        }""",
                        scroll_position,
                    )
                    if not scroll_info:
                        break

                    page.wait_for_timeout(350)
                    rows = page.locator(
                        '[data-testid="playlist-tracklist"] '
                        '[data-testid="tracklist-row"]'
                    )
                    visible_tracks = rows.evaluate_all(
                        """rows => rows.map(row => {
                            const links = [...row.querySelectorAll('a')];
                            const titleLink = links.find(link =>
                                /\\/(track|episode)\\//.test(link.href)
                            );
                            if (!titleLink) return null;
                            const index = row.innerText.trim().match(/^\\s*(\\d+)/);
                            const artists = links
                                .filter(link => /\\/(artist|show)\\//.test(link.href))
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
                    for track in visible_tracks:
                        position = track["position"]
                        if position is None:
                            position = max(collected, default=0) + 1
                        collected[position] = {
                            "title": track["title"],
                            "artist": track["artist"],
                            "url": track["url"],
                        }

                    if len(collected) >= total_tracks:
                        break

                    if (
                        scroll_info["top"] + scroll_info["height"]
                        >= scroll_info["scrollHeight"] - 5
                    ):
                        before_count = len(collected)
                        page.wait_for_timeout(900)
                        latest_info = page.evaluate(
                            """() => {
                                const scroller = [...document.querySelectorAll('*')]
                                    .find(element =>
                                        getComputedStyle(element).overflowY === 'scroll' &&
                                        element.scrollHeight > element.clientHeight + 150
                                    );
                                return scroller ? {
                                    top: scroller.scrollTop,
                                    height: scroller.clientHeight,
                                    scrollHeight: scroller.scrollHeight
                                } : null;
                            }"""
                        )
                        if (
                            latest_info
                            and latest_info["top"] + latest_info["height"]
                            >= latest_info["scrollHeight"] - 5
                            and len(collected) == before_count
                        ):
                            break
                        if latest_info:
                            scroll_position = latest_info["top"] + 550
                            continue

                    scroll_position += 550

                return [
                    collected[position]
                    for position in sorted(collected)
                ]
            finally:
                browser.close()
    except PlaywrightError as exc:
        print(f"Could not read the full public Spotify playlist in a browser: {exc}")
        return []


def _item_track(item_type, item_id, title, artist, seconds=None):
    track = {"title": title, "artist": artist, "url": f"https://open.spotify.com/{item_type}/{item_id}"}
    # Length is optional: it only helps pick the right YouTube match and veto false duplicates.
    if isinstance(seconds, (int, float)) and seconds > 0:
        track["duration"] = float(seconds)
    return track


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
    return _item_track(item_type, item_id, title, artist, ms / 1000.0 if isinstance(ms, (int, float)) else None)


def scrape_playlist_tracks(playlist_url):
    """Return public track and episode metadata embedded in a Spotify playlist page."""
    playlist_url = re.sub(r"[?#].*$", "", playlist_url.strip()).rstrip("/")
    match = re.fullmatch(
        r"https?://open\.spotify\.com/playlist/([^/]+)",
        playlist_url,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("Invalid Spotify playlist URL")

    playlist_id = match.group(1)
    state = _extract_spotify_initial_state(_fetch_spotify_page(playlist_url))
    entities = state.get("entities", {}).get("items", {})
    playlist = entities.get(f"spotify:playlist:{playlist_id}", {})
    content = playlist.get("content", {})
    owner = (
        playlist.get("ownerV2", {})
        .get("data", {})
        .get("name", "")
    )
    content = playlist.get("content", {})
    content_items = content.get("items", [])
    tracks = []

    for item in content_items:
        track = _parse_item(item)
        if track:
            tracks.append(track)

    total_tracks = content.get("totalCount", len(content_items))
    if isinstance(total_tracks, int) and len(tracks) < total_tracks:
        browser_tracks = _scrape_playlist_tracks_in_browser(
            playlist_url,
            total_tracks,
        )
        if len(browser_tracks) > len(tracks):
            tracks = browser_tracks

    return {
        "name": playlist.get("name", "Unknown Playlist"),
        "url": playlist_url,
        "owner": owner,
        "tracks": tracks,
        "total_tracks": total_tracks,
    }


