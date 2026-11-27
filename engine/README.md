# Research engine

Give it a name and it gives you a sourced research brief and a clip sheet. Then it writes the narration script.

```
python -m engine research "Island Boys"     # ~$0.10–0.60 of Gemini credits
python -m engine script   "Island Boys"     # ~$0.30–0.80 of Anthropic credits
```

Output goes to `workspace/projects/<subject>/`:

| File | What it is |
|---|---|
| `research.md` | Thesis, title options, cold-open picks, setup→payoff pairs, story arc, dated timeline, gaps, legal flags, source list |
| `clip_sheet.csv` | Every usable moment, ranked, with a link that jumps to the timestamp. Import into Google Sheets |
| `script.md` | Narration with `[CLIP …]` slots |
| `narration.json` | Numbered voiceover lines, ready for ElevenLabs |
| `edit_list.md` | The editor's handoff: VO lines and clips in order, each clip a clickable timestamped link |

## How it finds clips
1. Runs ~9 YouTube searches (interviews, podcasts, streams, news, court, "what happened to…").
2. Gemini sorts results into **primary footage** and **other channels' commentary**.
3. It mines the top commentary videos *only* for the original clips they play and the order of events.
   It never copies their script.
4. It searches YouTube for those originals, which is how buried podcast clips get found.
5. Gemini reads every primary transcript and pulls verbatim quotes with timestamps, tagged as boast,
   warning ignored, receipt, meltdown, and so on.
6. Gemini Pro assembles the story and marks each fact as documented, reported or unverified.

Everything is cached per video, so re-running costs nothing and you can add searches later with
`--q "island boys logan paul podcast"`.

## Where the money goes
- **Gemini** (your Flow credits) does all the reading, which is 95% of the tokens.
  Put all your keys in `GEMINI_API_KEYS`; it moves to the next key when one hits a quota limit.
- **Claude** writes only the final script, where quality matters most. The style guide is prompt-cached.
- **YouTube Data API** is free (10,000 units/day; one research run uses about 1,500–3,500).
- `--watch` lets Gemini watch videos that have no captions. It costs more, so use it only when needed.

## Setup
```
pip install -r engine/requirements.txt
cp engine/.env.example engine/.env    # then fill in the keys
python -m engine models               # check which Gemini models your key can use
```
Run it on your own computer. YouTube often blocks caption downloads from cloud servers.

## Voiceover (uses your Higgsfield plan, no separate ElevenLabs bill)
Higgsfield includes **ElevenLabs v4**. In a Claude session with the Higgsfield connector on, ask:
*"Voice workspace/projects/island-boys/narration.json with Eleven v4 using voice X."* Claude batches the lines
(Higgsfield allows up to 10,000 characters per job) and names the files `VO_001…` to match `edit_list.md`.
Pick one voice and keep it for the life of the channel; consistency is part of the brand.

## Style
`engine/style/drama_doc.md` defines structure, narration voice, legal rules and output format.
Edit it to change how scripts come out. Copy it to add a new niche.
