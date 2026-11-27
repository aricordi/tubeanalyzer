"""YouTube search (Data API v3) and transcript fetching."""
import re

import requests

from . import config

API = "https://www.googleapis.com/youtube/v3"


def _get(path: str, **params) -> dict:
    config.require("YOUTUBE_API_KEY", config.YOUTUBE_API_KEY)
    r = requests.get(f"{API}/{path}", params={**params, "key": config.YOUTUBE_API_KEY}, timeout=30)
    if r.status_code == 403 and "quota" in r.text.lower():
        raise SystemExit("YouTube Data API daily quota used up. It resets at midnight Pacific.")
    r.raise_for_status()
    return r.json()


def search(query: str, max_results: int = 15, order: str = "relevance") -> list[str]:
    """Return video IDs for a query (costs 100 quota units)."""
    data = _get("search", part="id", q=query, type="video", maxResults=min(max_results, 50), order=order)
    return [it["id"]["videoId"] for it in data.get("items", [])]


def _iso_duration_to_seconds(d: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return 0
    days, h, mi, s = (int(x or 0) for x in m.groups())
    return days * 86400 + h * 3600 + mi * 60 + s


def details(video_ids: list[str]) -> list[dict]:
    """Title, channel, date, views, duration for up to 50 IDs per call (1 quota unit)."""
    out = []
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        data = _get("videos", part="snippet,statistics,contentDetails", id=",".join(chunk))
        for it in data.get("items", []):
            sn, st = it["snippet"], it.get("statistics", {})
            out.append({
                "id": it["id"],
                "url": f"https://www.youtube.com/watch?v={it['id']}",
                "title": sn["title"],
                "channel": sn["channelTitle"],
                "channel_id": sn["channelId"],
                "published": sn["publishedAt"][:10],
                "description": (sn.get("description") or "")[:500],
                "views": int(st.get("viewCount", 0)),
                "seconds": _iso_duration_to_seconds(it["contentDetails"]["duration"]),
            })
    return out


def transcript(video_id: str) -> list[dict] | None:
    """Timestamped captions via youtube-transcript-api (free). None if unavailable.

    YouTube often blocks this from cloud servers; run it from your own computer.
    """
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=["en", "en-US", "en-GB"])
        return [{"start": round(s.start, 1), "text": s.text} for s in fetched]
    except Exception:
        return None


def ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def transcript_text(lines: list[dict]) -> str:
    """Compact '[m:ss] text' blocks, merged into ~15s chunks to save tokens."""
    out, buf, start = [], [], None
    for ln in lines:
        if start is None:
            start = ln["start"]
        buf.append(ln["text"].replace("\n", " "))
        if ln["start"] - start >= 15:
            out.append(f"[{ts(start)}] {' '.join(buf)}")
            buf, start = [], None
    if buf:
        out.append(f"[{ts(start)}] {' '.join(buf)}")
    return "\n".join(out)
