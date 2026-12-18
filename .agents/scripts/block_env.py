import json
import re
import sys

# Matches .env or .env.<suffix> except safe templates (.env.example, .env.sample, .env.template)
ENV_PATTERN = re.compile(
    r"(?:^|[/\s\"'=,(])\.env(?:\.(?!example\b|sample\b|template\b)[a-zA-Z0-9_-]+)?(?=$|[/\s\"'`),;|&])"
)


def extract_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from extract_strings(v)
    elif isinstance(value, list):
        for item in value:
            yield from extract_strings(item)


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        print("{}")
        return

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}

    for text in extract_strings(args):
        if ENV_PATTERN.search(text):
            print(
                json.dumps(
                    {
                        "decision": "deny",
                        "reason": "Blocked by protect-env hook: reading or modifying .env files is restricted. Use .env.example or ask the user.",
                    }
                )
            )
            return

    print("{}")


if __name__ == "__main__":
    main()
