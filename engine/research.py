"""Research engine: subject name in → clip sheet + timeline + sources out.

Pipeline
  1. discover   YouTube searches → candidate videos (interviews, streams, news, commentary)
  2. classify   Gemini sorts them: PRIMARY footage vs other channels' COMMENTARY
  3. mine       commentary videos → which original clips they use + the timeline they tell
  4. resolve    find those original clips on YouTube (one hop)
  5. extract    every primary video → timestamped quotable moments + factual claims
  6. synthesize timeline, story arc, cold-open picks, setup→payoff irony pairs
  7. write      research.md, clip_sheet.csv, research.json
Every step caches to disk, so re-running only does what's missing.
"""
import csv
import json
import re
from pathlib import Path

from . import config, yt
from .llm import Gemini

# ── Schemas (Gemini structured output) ───────────────────────────────────────
CLASSIFY_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "kind": {"type": "string", "enum": ["primary", "commentary", "irrelevant"]},
            "why": {"type": "string"},
        },
        "required": ["id", "kind"],
    },
}

COMMENTARY_SCHEMA = {
    "type": "object",
    "properties": {
        "events": {"type": "array", "items": {"type": "object", "properties": {
            "date": {"type": "string"}, "event": {"type": "string"}}, "required": ["event"]}},
        "referenced_clips": {"type": "array", "items": {"type": "object", "properties": {
            "who": {"type": "string"},
            "where": {"type": "string", "description": "show/stream/outlet the clip comes from"},
            "when": {"type": "string"},
            "what": {"type": "string", "description": "what is said/happens in the clip"},
            "search_query": {"type": "string", "description": "YouTube search likely to find the ORIGINAL upload"},
        }, "required": ["who", "what", "search_query"]}},
    },
    "required": ["events", "referenced_clips"],
}

MOMENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "video_summary": {"type": "string"},
        "recorded_date_hint": {"type": "string"},
        "moments": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "string", "description": "m:ss"},
            "end": {"type": "string", "description": "m:ss"},
            "speaker": {"type": "string"},
            "quote": {"type": "string", "description": "verbatim words from the transcript"},
            "why_it_matters": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string", "enum": [
                "hubris", "boast", "warning_ignored", "conflict", "meltdown", "receipt",
                "contradiction", "downfall", "funny", "callback_setup", "legal", "money"]}},
            "strength": {"type": "integer", "description": "1-10 how good this is as a clip"},
        }, "required": ["start", "end", "speaker", "quote", "tags", "strength"]}},
        "claims": {"type": "array", "items": {"type": "object", "properties": {
            "claim": {"type": "string"}, "date": {"type": "string"},
            "timestamp": {"type": "string"}, "who_says_it": {"type": "string"},
            "is_allegation": {"type": "boolean"},
        }, "required": ["claim", "timestamp", "is_allegation"]}},
    },
    "required": ["moments", "claims"],
}

SYNTH_SCHEMA = {
    "type": "object",
    "properties": {
        "thesis": {"type": "string"},
        "title_options": {"type": "array", "items": {"type": "string"}},
        "timeline": {"type": "array", "items": {"type": "object", "properties": {
            "date": {"type": "string"}, "event": {"type": "string"},
            "source_ids": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "string", "enum": ["documented", "reported", "unverified"]},
        }, "required": ["event", "confidence"]}},
        "cold_open_candidates": {"type": "array", "items": {"type": "object", "properties": {
            "moment_ref": {"type": "string"}, "why": {"type": "string"}}, "required": ["moment_ref", "why"]}},
        "irony_pairs": {"type": "array", "items": {"type": "object", "properties": {
            "setup_ref": {"type": "string"}, "payoff_ref": {"type": "string"}, "angle": {"type": "string"}},
            "required": ["setup_ref", "payoff_ref", "angle"]}},
        "arc": {"type": "array", "items": {"type": "object", "properties": {
            "act": {"type": "string"}, "beats": {"type": "array", "items": {"type": "string"}},
            "moment_refs": {"type": "array", "items": {"type": "string"}}}, "required": ["act", "beats"]}},
        "gaps": {"type": "array", "items": {"type": "string"},
                 "description": "parts of the story with no footage or no source yet"},
        "legal_flags": {"type": "array", "items": {"type": "string"},
                        "description": "claims that are allegations only, or risky to state as fact"},
    },
    "required": ["thesis", "timeline", "cold_open_candidates", "irony_pairs", "arc", "gaps", "legal_flags"],
}


# ── Helpers ──────────────────────────────────────────────────────────────────
def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


class Project:
    def __init__(self, subject: str):
        self.subject = subject
        self.dir = config.WORKSPACE / slugify(subject)
        (self.dir / "cache").mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.dir / name

    def load(self, name: str, default=None):
        p = self.dir / "cache" / name
        return json.loads(p.read_text()) if p.exists() else default

    def save(self, name: str, data) -> None:
        (self.dir / "cache" / name).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def to_seconds(t: str) -> int:
    try:
        parts = [int(float(p)) for p in str(t).strip().split(":")]
    except ValueError:
        return 0
    s = 0
    for p in parts:
        s = s * 60 + p
    return s


# ── Steps ────────────────────────────────────────────────────────────────────
def discover(p: Project, extra_queries: list[str]) -> list[dict]:
    cached = p.load("videos.json")
    if cached:
        return cached
    s = p.subject
    queries = [s, f"{s} interview", f"{s} podcast", f"{s} live stream", f"{s} news",
               f"{s} arrested OR lawsuit OR court", f"what happened to {s}", f"{s} exposed",
               f"{s} drama", *extra_queries]
    ids: list[str] = []
    for q in queries:
        print(f"   search: {q}")
        for vid in yt.search(q, config.MAX_SEARCH_RESULTS_PER_QUERY):
            if vid not in ids:
                ids.append(vid)
    vids = [v for v in yt.details(ids) if v["seconds"] >= 20]  # drop tiny Shorts noise
    p.save("videos.json", vids)
    print(f"   → {len(vids)} candidate videos")
    return vids


def classify(p: Project, g: Gemini, vids: list[dict]) -> dict[str, str]:
    cached = p.load("classes.json")
    if cached:
        return cached
    listing = "\n".join(
        f"{v['id']} | {v['channel']} | {v['published']} | {v['views']:,} views | {v['seconds'] // 60}m | {v['title']}"
        for v in vids)
    prompt = f"""Subject of a documentary-style YouTube video: "{p.subject}".
Classify each video below.
- primary: original footage involving the subject or directly about events in their story — their own uploads,
  streams, podcast/interview appearances, news reports, court/police footage, other creators' videos where the
  subject appears or the event happened.
- commentary: another channel narrating/recapping/reacting to the subject's drama (drama channels, "the downfall of", "exposed", reaction videos).
- irrelevant: not about this subject.
Videos (id | channel | date | views | length | title):
{listing}"""
    rows = g.json(prompt, schema=CLASSIFY_SCHEMA)
    classes = {r["id"]: r["kind"] for r in rows}
    p.save("classes.json", classes)
    return classes


def _get_transcript(p: Project, vid: str) -> list[dict] | None:
    key = f"tx_{vid}.json"
    cached = p.load(key)
    if cached is not None:
        return cached or None
    lines = yt.transcript(vid)
    p.save(key, lines or [])
    return lines


def mine_commentary(p: Project, g: Gemini, vids: list[dict], use_video: bool) -> list[dict]:
    out = []
    for v in vids:
        key = f"comm_{v['id']}.json"
        data = p.load(key)
        if data is None:
            print(f"   mining commentary: {v['title'][:70]}")
            lines = _get_transcript(p, v["id"])
            base = f"""This is another YouTube channel's commentary video about "{p.subject}".
We are NOT copying its script. We only want (1) the factual timeline of events it describes, and
(2) every ORIGINAL clip it plays (interviews, streams, podcasts, news, TikToks) so we can find and cite the originals."""
            if lines:
                data = g.json(base + "\n\nTranscript:\n" + yt.transcript_text(lines), schema=COMMENTARY_SCHEMA)
            elif use_video:
                data = g.json(base + "\nWatch the video.", youtube_url=v["url"], schema=COMMENTARY_SCHEMA)
            else:
                print("     (no transcript; rerun with --watch to let Gemini watch it)")
                data = {"events": [], "referenced_clips": []}
            p.save(key, data)
        out.append({"video": v, **data})
    return out


def resolve_leads(p: Project, mined: list[dict], known_ids: set[str], max_leads: int = 20) -> list[dict]:
    cached = p.load("leads.json")
    if cached is not None:
        return cached
    leads, seen_q = [], set()
    for m in mined:
        for c in m["referenced_clips"]:
            q = c["search_query"].strip()
            if q.lower() not in seen_q:
                seen_q.add(q.lower())
                leads.append(c)
    found_ids = []
    for c in leads[:max_leads]:
        print(f"   finding original: {c['search_query']}")
        for vid in yt.search(c["search_query"], 3):
            if vid not in known_ids and vid not in found_ids:
                found_ids.append(vid)
    new = yt.details(found_ids) if found_ids else []
    p.save("leads.json", new)
    return new


def extract_moments(p: Project, g: Gemini, vids: list[dict], use_video: bool) -> list[dict]:
    out = []
    for v in vids:
        key = f"mom_{v['id']}.json"
        data = p.load(key)
        if data is None:
            print(f"   extracting: {v['title'][:70]}")
            lines = _get_transcript(p, v["id"])
            prompt = f"""We are researching a documentary-style commentary video about "{p.subject}".
Source video: "{v['title']}" by {v['channel']}, published {v['published']}.
Pull out the moments worth showing on screen: boasts, arrogance, warnings they ignored, conflicts, meltdowns,
contradictions, receipts (numbers, documents), legal trouble, and lines that will age badly or set up a later payoff.
Quotes must be verbatim from the source. Timestamps must match the source. Also list every factual claim
made (mark allegations). Skip filler."""
            if lines:
                data = g.json(prompt + "\n\nTranscript:\n" + yt.transcript_text(lines), schema=MOMENTS_SCHEMA)
            elif use_video:
                data = g.json(prompt + "\nWatch the video.", youtube_url=v["url"], schema=MOMENTS_SCHEMA)
            else:
                print("     (no transcript; rerun with --watch to let Gemini watch it)")
                data = {"moments": [], "claims": []}
            p.save(key, data)
        out.append({"video": v, **data})
    return out


def synthesize(p: Project, g: Gemini, extracted: list[dict], mined: list[dict]) -> dict:
    cached = p.load("synthesis.json")
    if cached:
        return cached
    lines = []
    for e in extracted:
        v = e["video"]
        lines.append(f"\n## SOURCE {v['id']} | {v['channel']} | {v['published']} | {v['title']}")
        if e.get("recorded_date_hint"):
            lines.append(f"recorded: {e['recorded_date_hint']}")
        for i, m in enumerate(e["moments"]):
            lines.append(f"- M:{v['id']}:{i} [{m['start']}-{m['end']}] ({m['speaker']}; {','.join(m['tags'])}; "
                         f"strength {m['strength']}) \"{m['quote']}\"")
        for c in e["claims"]:
            lines.append(f"- CLAIM{' (allegation)' if c['is_allegation'] else ''} @{c['timestamp']}: {c['claim']}"
                         f"{' — ' + c['date'] if c.get('date') else ''}")
    timeline_hints = [f"- {ev.get('date', '?')}: {ev['event']} (per {m['video']['channel']})"
                      for m in mined for ev in m["events"]]
    prompt = f"""You are the head researcher for a documentary-style YouTube channel about internet culture.
Subject: "{p.subject}". Build the research brief for a ~30 minute video.

The style: chronological rise → arrogance → everyone warned them → collapse. The best videos open on a clip that
becomes ironic later, and pay off setups ("I don't need financial advice" → broke). Refer to moments by their
M:<video>:<n> ids. Put a date on everything you can. Separate documented facts (on camera, court records,
reputable news) from reported or unverified claims. Flag anything that is only an allegation.

SOURCE MOMENTS AND CLAIMS (primary footage):
{chr(10).join(lines)}

TIMELINE HINTS FROM OTHER CHANNELS (unverified, use only to order events and spot gaps):
{chr(10).join(timeline_hints) or '(none)'}"""
    data = g.json(prompt, model=config.GEMINI_SMART_MODEL, schema=SYNTH_SCHEMA)
    p.save("synthesis.json", data)
    return data


# ── Output ───────────────────────────────────────────────────────────────────
def write_outputs(p: Project, extracted: list[dict], synth: dict) -> None:
    by_ref = {}
    rows = []
    for e in extracted:
        v = e["video"]
        for i, m in enumerate(e["moments"]):
            ref = f"M:{v['id']}:{i}"
            link = f"{v['url']}&t={to_seconds(m['start'])}s"
            by_ref[ref] = (m, v, link)
            rows.append({
                "ref": ref, "strength": m["strength"], "tags": ", ".join(m["tags"]), "speaker": m["speaker"],
                "quote": m["quote"], "start": m["start"], "end": m["end"], "link": link,
                "source_title": v["title"], "source_channel": v["channel"], "source_date": v["published"],
                "why": m.get("why_it_matters", ""),
            })
    rows.sort(key=lambda r: -r["strength"])
    with open(p.path("clip_sheet.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["ref"])
        w.writeheader()
        w.writerows(rows)

    def ref_line(ref: str) -> str:
        if ref not in by_ref:
            return f"`{ref}`"
        m, v, link = by_ref[ref]
        return f"[{m['speaker']}: \"{m['quote'][:140]}\"]({link}) — {v['channel']}"

    md = [f"# Research brief: {p.subject}", "", f"**Thesis:** {synth['thesis']}", ""]
    if synth.get("title_options"):
        md += ["## Title options", *[f"- {t}" for t in synth["title_options"]], ""]
    md += ["## Cold open candidates", *[f"- {ref_line(c['moment_ref'])}\n  - {c['why']}"
                                         for c in synth["cold_open_candidates"]], ""]
    md += ["## Setup → payoff pairs", *[f"- **{x['angle']}**\n  - setup: {ref_line(x['setup_ref'])}\n"
                                         f"  - payoff: {ref_line(x['payoff_ref'])}" for x in synth["irony_pairs"]], ""]
    md += ["## Story arc"]
    for a in synth["arc"]:
        md += [f"### {a['act']}", *[f"- {b}" for b in a["beats"]],
               *[f"  - clip: {ref_line(r)}" for r in a.get("moment_refs", [])], ""]
    md += ["## Timeline", "| Date | Event | Confidence |", "|---|---|---|",
           *[f"| {t.get('date', '?')} | {t['event']} | {t['confidence']} |" for t in synth["timeline"]], ""]
    md += ["## Gaps (no footage/source yet)", *[f"- {x}" for x in synth["gaps"]], ""]
    md += ["## Legal flags — word these as allegations or opinion", *[f"- {x}" for x in synth["legal_flags"]], ""]
    md += ["## Sources (credit these in the description)",
           *sorted({f"- {v['title']} — {v['channel']} ({v['published']}) {v['url']}" for _, v, _ in by_ref.values()})]
    p.path("research.md").write_text("\n".join(md), encoding="utf-8")
    p.path("research.json").write_text(json.dumps(
        {"subject": p.subject, "synthesis": synth, "moments": rows}, indent=2, ensure_ascii=False), encoding="utf-8")


def run(subject: str, extra_queries: list[str] | None = None, watch: bool = False) -> Path:
    p = Project(subject)
    g = Gemini()
    print(f"\n▶ Researching: {subject}\n  folder: {p.dir}")

    print("\n[1/6] Discovering videos")
    vids = discover(p, extra_queries or [])

    print("\n[2/6] Classifying")
    classes = classify(p, g, vids)
    primary = [v for v in vids if classes.get(v["id"]) == "primary"]
    commentary = [v for v in vids if classes.get(v["id"]) == "commentary"]
    primary.sort(key=lambda v: -v["views"])
    commentary.sort(key=lambda v: -v["views"])
    print(f"   {len(primary)} primary · {len(commentary)} commentary")

    print("\n[3/6] Mining top commentary for original clips + timeline")
    mined = mine_commentary(p, g, commentary[:config.MAX_COMMENTARY_VIDEOS], watch)

    print("\n[4/6] Finding original sources")
    leads = resolve_leads(p, mined, {v["id"] for v in vids})
    primary_ids = {v["id"] for v in primary}
    queue = primary[:config.MAX_PRIMARY_VIDEOS] + [v for v in leads if v["id"] not in primary_ids]

    print(f"\n[5/6] Extracting moments from {len(queue)} source videos")
    extracted = extract_moments(p, g, queue, watch)

    print("\n[6/6] Building the brief")
    synth = synthesize(p, g, extracted, mined)
    write_outputs(p, extracted, synth)

    print(f"\n✓ Done. Gemini: {g.calls} calls, {g.input_tokens:,} in / {g.output_tokens:,} out tokens")
    print(f"  {p.path('research.md')}\n  {p.path('clip_sheet.csv')}  (import into Google Sheets)")
    return p.dir
