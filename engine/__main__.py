"""
Usage:
  python -m engine research "Island Boys" [--q "extra search"] [--watch]
  python -m engine script   "Island Boys" [--notes "lean harder on the money angle"]
  python -m engine models
"""
import argparse


def main():
    ap = argparse.ArgumentParser(prog="engine")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("research", help="build the research brief + clip sheet")
    r.add_argument("subject")
    r.add_argument("--q", action="append", default=[], help="extra YouTube search query (repeatable)")
    r.add_argument("--watch", action="store_true",
                   help="when a video has no captions, let Gemini watch it (costs more)")

    s = sub.add_parser("script", help="write the narration script from the brief")
    s.add_argument("subject")
    s.add_argument("--notes", default="")

    sub.add_parser("models", help="list Gemini models your key can use")

    a = ap.parse_args()
    if a.cmd == "research":
        from .research import run
        run(a.subject, a.q, a.watch)
    elif a.cmd == "script":
        from .script import run
        run(a.subject, a.notes)
    elif a.cmd == "models":
        from .llm import Gemini
        print("\n".join(Gemini().list_models()))


if __name__ == "__main__":
    main()
