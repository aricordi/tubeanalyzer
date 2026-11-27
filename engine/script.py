"""Write the narration script from a research brief, using Claude."""
import json
import re
from pathlib import Path

from . import config
from .llm import claude_write
from .research import Project

STYLE = (Path(__file__).parent / "style" / "drama_doc.md").read_text(encoding="utf-8")


def _brief_for_prompt(research: dict, max_moments: int = 220) -> str:
    """Trim the research to what the writer needs (keeps input tokens down)."""
    s = research["synthesis"]
    moments = sorted(research["moments"], key=lambda m: -m["strength"])[:max_moments]
    moments.sort(key=lambda m: (m["source_date"], m["ref"]))
    lines = [f"SUBJECT: {research['subject']}", f"THESIS: {s['thesis']}", "", "TIMELINE:"]
    lines += [f"- {t.get('date', '?')} [{t['confidence']}] {t['event']}" for t in s["timeline"]]
    lines += ["", "STORY ARC:"]
    for a in s["arc"]:
        lines.append(f"* {a['act']}: " + " / ".join(a["beats"]) + f"  clips: {', '.join(a.get('moment_refs', []))}")
    lines += ["", "COLD OPEN CANDIDATES:", *[f"- {c['moment_ref']}: {c['why']}" for c in s["cold_open_candidates"]]]
    lines += ["", "SETUP → PAYOFF:", *[f"- {x['setup_ref']} → {x['payoff_ref']}: {x['angle']}" for x in s["irony_pairs"]]]
    lines += ["", "LEGAL FLAGS:", *[f"- {x}" for x in s["legal_flags"]]]
    lines += ["", "GAPS:", *[f"- {x}" for x in s["gaps"]]]
    lines += ["", "MOMENTS (ref | range | source | speaker | quote):"]
    lines += [f"{m['ref']} | {m['start']}-{m['end']} | {m['source_channel']} {m['source_date']} | {m['speaker']} | "
              f"\"{m['quote']}\"" for m in moments]
    return "\n".join(lines)


def parse_script(text: str) -> list[dict]:
    blocks = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"\[CLIP\s+(M:[^\s|]+)\s*\|\s*([^|]+)\|\s*(.+)\]$", line)
        if m:
            blocks.append({"type": "clip", "ref": m.group(1), "range": m.group(2).strip(), "label": m.group(3).strip()})
        elif line.startswith("NARRATOR:"):
            blocks.append({"type": "vo", "text": line[len("NARRATOR:"):].strip()})
        elif line and blocks and blocks[-1]["type"] == "vo" and not line.startswith(("[", "#", "```")):
            blocks[-1]["text"] += " " + line
    return blocks


def run(subject: str, notes: str = "") -> Path:
    p = Project(subject)
    rpath = p.path("research.json")
    if not rpath.exists():
        raise SystemExit(f"No research yet for '{subject}'. Run: python -m engine research \"{subject}\"")
    research = json.loads(rpath.read_text(encoding="utf-8"))
    user = _brief_for_prompt(research)
    if notes:
        user += f"\n\nPRODUCER NOTES: {notes}"
    user += "\n\nWrite the full script now, in the output format from the style guide."

    print(f"▶ Writing script for {subject} with {config.CLAUDE_MODEL}…")
    text, usage = claude_write(STYLE, user)
    p.path("script.md").write_text(text, encoding="utf-8")

    blocks = parse_script(text)
    known = {m["ref"]: m for m in research["moments"]}
    bad = [b["ref"] for b in blocks if b["type"] == "clip" and b["ref"] not in known]
    vo = [b for b in blocks if b["type"] == "vo"]
    words = sum(len(b["text"].split()) for b in vo)

    # Voiceover lines, numbered so the editor can drop them on the timeline in order
    p.path("narration.json").write_text(json.dumps(
        [{"n": i + 1, "text": b["text"]} for i, b in enumerate(vo)], indent=2, ensure_ascii=False), encoding="utf-8")

    # Editor handoff: every block in order, with clickable source links
    edl = ["# Edit list", f"Subject: {subject}", ""]
    n = 0
    for b in blocks:
        if b["type"] == "vo":
            n += 1
            edl.append(f"**VO {n:03d}** — {b['text']}")
        else:
            m = known.get(b["ref"])
            link = m["link"] if m else "(unknown ref — check)"
            edl.append(f"> CLIP {b['range']} · {b['label']} · {link}")
        edl.append("")
    p.path("edit_list.md").write_text("\n".join(edl), encoding="utf-8")

    print(f"✓ script.md · narration.json ({len(vo)} lines, {words} words ≈ {words / 150:.0f} min of VO) · edit_list.md")
    print(f"  tokens: {usage.input_tokens:,} in (+{getattr(usage, 'cache_read_input_tokens', 0) or 0:,} cached) / "
          f"{usage.output_tokens:,} out")
    if bad:
        print(f"  ⚠ {len(bad)} clip refs not found in research (Claude made them up — fix before editing): {bad[:8]}")
    return p.dir
