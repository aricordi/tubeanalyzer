"""Settings loaded from engine/.env (or the real environment)."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT / "workspace" / "projects"

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")
GEMINI_API_KEYS = [k.strip() for k in os.getenv("GEMINI_API_KEYS", "").split(",") if k.strip()]

# Gemini does the high-volume reading; Claude only writes the final script.
GEMINI_FAST_MODEL = os.getenv("GEMINI_FAST_MODEL", "gemini-2.5-flash")
GEMINI_SMART_MODEL = os.getenv("GEMINI_SMART_MODEL", "gemini-2.5-pro")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")

# Research limits (raise for bigger stories, lower to save credits)
MAX_SEARCH_RESULTS_PER_QUERY = int(os.getenv("MAX_SEARCH_RESULTS_PER_QUERY", "15"))
MAX_PRIMARY_VIDEOS = int(os.getenv("MAX_PRIMARY_VIDEOS", "25"))
MAX_COMMENTARY_VIDEOS = int(os.getenv("MAX_COMMENTARY_VIDEOS", "6"))


def require(name: str, value) -> None:
    if not value:
        raise SystemExit(f"Missing {name}. Add it to engine/.env (see engine/.env.example).")
