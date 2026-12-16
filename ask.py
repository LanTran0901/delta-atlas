"""Ask a question against the existing Gemini File Search store."""

import argparse
import sys

from google.genai.errors import APIError

from optibot.assistant import ask
from optibot.store import connect, open_store


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default="How do I add a YouTube video?")
    args = parser.parse_args()
    try:
        with connect() as client:
            reply = ask(client, open_store(client), args.question)
        print(reply.render())
        return 0 if reply.sources else 2
    except APIError as exc:
        print(f"Gemini returned HTTP {exc.code} ({exc.status})", file=sys.stderr)
    except (ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
