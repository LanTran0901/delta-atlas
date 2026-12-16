"""Ask a question against the existing Gemini File Search store."""

import argparse
import sys

from google.genai.errors import APIError

from optibot.assistant import ask
from optibot.library import Library
from optibot.store import connect, open_store


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default="How do I add a YouTube video?")
    parser.add_argument(
        "--verbose", action="store_true", help="Inspect excerpts from Gemini's cited passages"
    )
    parser.add_argument(
        "--local", action="store_true", help="Search exported Markdown without Gemini"
    )
    args = parser.parse_args()
    try:
        if args.local:
            print("Local guide search")
            reply = Library.load().search(args.question)
        else:
            with connect() as client:
                reply = ask(client, open_store(client), args.question)
        print(reply.render())
        if args.verbose:
            for source in reply.sources:
                if source.excerpt:
                    print(f"\n{source.title}\n{source.excerpt}")
        return 0 if reply.sources else 2
    except APIError as exc:
        print(f"Gemini returned HTTP {exc.code} ({exc.status})", file=sys.stderr)
    except (ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
