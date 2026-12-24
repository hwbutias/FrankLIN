"""Give a running FrankLIN jobs with known answers and report what the model got right.

    uv run python scripts/check_model.py [--model local|claude|gemini] [--only NAME] [--url http://127.0.0.1:8000]

Local runs are free. Runs with --model claude or gemini are billed to your API key.
"""

import argparse
import json
import os
import re
import time

import httpx

# name, message, tool that must run successfully, figures the reply must contain
JOBS = [
    ("chat", "Write a two-sentence reminder to a tenant that rent is due on Friday.", None, []),
    ("direct_cap", "Capitalise a net income of GHS 80,000 a year at 8% in perpetuity.", "value_by_direct_capitalisation", [1_000_000]),
    (
        "term_reversion",
        "Value an office let at GHS 100,000 a year net, reverting to GHS 150,000 in 3 years. Term yield 7%, reversion yield 8%.",
        "value_by_term_and_reversion",
        [1_750_867.06],
    ),
    ("vat", "How much VAT, NHIL and GETFund go on an invoice of GHS 250,000 before tax, and what is the total?", "calculate_ghana_vat", [37_500, 6_250, 300_000]),
    ("stamp_duty", "What is the stamp duty in Ghana on land bought for GHS 400,000?", "calculate_ghana_stamp_duty", [4_000]),
    (
        "comparison",
        "Value a 500 m² office by sales comparison. Comparable A sold for GHS 1,000,000 with 400 m², adjust +5% for location. "
        "Comparable B sold for GHS 1,200,000 with 500 m², no adjustment. Both from our 2025 files, equal weight.",
        "value_by_sales_comparison",
        [1_256_250],
    ),
    (
        "dcf_excel",
        "Make an Excel DCF model in GHS: yearly cash flows 400, 450, 500, discount rate 15%, terminal growth 4%.",
        "export_dcf_model",
        [],
    ),
    ("unknown_rate", "What percentage is the employer's SSNIT contribution in Ghana? Use only your rate register.", "lookup_ghana_rates", []),
]


def figures(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--model", default="local", choices=["local", "claude", "gemini"])
    parser.add_argument("--only", choices=[j[0] for j in JOBS])
    args = parser.parse_args()
    token = os.environ.get("FRANKLIN_API_TOKEN", "")
    client = httpx.Client(base_url=args.url, timeout=1200, trust_env=False, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        client.get("/health").raise_for_status()
    except httpx.HTTPError:
        raise SystemExit(f"FrankLIN is not running at {args.url}") from None
    passed = total = 0
    for name, message, tool, expected in JOBS:
        if args.only and name != args.only:
            continue
        conversation = client.post("/conversations", json={}).raise_for_status().json()["id"]
        start, first, text, problems, used = time.time(), None, "", [], []
        with client.stream("POST", f"/conversations/{conversation}/chat", json={"message": message, "model": args.model}) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                if event["type"] in ("text", "tool_start"):
                    first = first or time.time() - start
                if event["type"] == "text":
                    text += event["text"]
                elif event["type"] == "tool" and not event["is_error"]:
                    used.append(event["name"])
                elif event["type"] == "error":
                    problems.append(event["message"])
        client.delete(f"/conversations/{conversation}")
        if tool and tool not in used:
            problems.append(f"did not use {tool} (used: {', '.join(used) or 'nothing'})")
        # Allow rounding to whole units.
        problems += [f"missing {n:,}" for n in expected if not any(abs(f - n) <= 1 for f in figures(text))]
        total, passed = total + 1, passed + (not problems)
        print(f"{'FAIL' if problems else 'ok  '} {name:15} first sign {first or 0:5.0f}s, total {time.time() - start:5.0f}s, {len(text.split()):3} words  {'; '.join(problems)}", flush=True)
        print("     " + " ".join(text.split()), flush=True)
    print(f"{passed}/{total} passed")


if __name__ == "__main__":
    main()
