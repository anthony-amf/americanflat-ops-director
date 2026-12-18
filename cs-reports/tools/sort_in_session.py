#!/usr/bin/env python3
"""Sort the week's tickets without an Anthropic API key.

cs_weekly_report.py normally sends each ticket to Claude through the API, which
needs CS_REPORT_ANTHROPIC_KEY. This wrapper runs the same script, unchanged,
but hands the labeling to the Claude session running it (Anthony's
subscription), in three steps:

  1. export  pulls Zendesk + Shopify exactly as the script does and writes every
             ticket that needs a label into batch files, plus LABELING.md (the
             script's own instructions and allowed values).
  2. (the session labels each batch file and writes labels/<batch>.json)
  3. import  checks every label against the script's allowed values, then runs
             the script again. It finds the labels where it would have found its
             own saved Claude answers, so tickets.csv, summary.json and
             report.md come out exactly as before.

Usage (run from anywhere; --sorter is the cs-weekly-report folder):
  sort_in_session.py export --sorter DIR --work DIR --week-start YYYY-MM-DD [--include-weekends]
  sort_in_session.py import --sorter DIR --work DIR --week-start YYYY-MM-DD [--include-weekends]

Labels are only ever added; nothing already saved is overwritten.
"""
import argparse, hashlib, importlib.util, json, sys
from pathlib import Path

BATCH = 15

# Tested on Nov 23-27 (Dec 18): without this note the session called 17 customers
# upset where the API had called 27, mostly polite complaints marked "neutral".
MOOD_NOTE = """## Reading mood (match how earlier weeks were labeled)

Read mood from the customer's own words and tone, not from the kind of problem.
- "neutral": calm questions, and calm, matter-of-fact reports of a problem with a request to fix
  it ("my frame arrived with a scratch, can I get a replacement?", "I'm missing 2 frames").
- "frustrated": the customer shows displeasure. Signs: complaining about a wait or delay
  ("it's been 9 days", "what's the delay?"), chasing an earlier message or a reply they never
  got, words like disappointed / upset / unacceptable, stressing how bad it is ("completely
  broken", "busted"), a problem that happened again (replacement also damaged), or worry about
  a deadline or a gift arriving late.
- "satisfied" only when their last message clearly thanks or praises AND the issue is settled.
- "angry" for hostility, outrage (all caps, !!!, ???), threats of a dispute or bad review, or
  several contacts that went unanswered."""


def load_sorter(folder: Path):
    spec = importlib.util.spec_from_file_location("cs_weekly_report", folder / "cs_weekly_report.py")
    cs = importlib.util.module_from_spec(spec)
    sys.modules["cs_weekly_report"] = cs
    spec.loader.exec_module(cs)
    return cs


def request_text(text, items):
    """The exact user message the script would send to Claude."""
    if not items:
        return text
    lines = "\n".join(f"- {i['title']} | {i['variant']} | SKU {i['sku'] or 'n/a'} | qty {i['qty']}" for i in items)
    return f"ORDER ITEMS (from Shopify):\n{lines}\n\nTICKET:\n{text}"


def cache_key(cs, user):
    return hashlib.sha256(
        f"{cs.MODEL}|{cs.PROMPT_VERSION}|{json.dumps(cs.SCHEMA)}|{cs.SYSTEM_PROMPT}|{user}".encode()).hexdigest()[:24]


class Pending(Exception):
    pass


def check(cs, label):
    """Return a list of problems with one label (empty = good)."""
    sch, bad = cs.SCHEMA, []
    if not isinstance(label, dict):
        return ["not an object"]
    for k in sch["required"]:
        if k not in label:
            bad.append(f"missing {k}")
    for k, v in label.items():
        spec = sch["properties"].get(k)
        if spec is None:
            bad.append(f"unexpected field {k}")
            continue
        if spec["type"] == "boolean" and not isinstance(v, bool):
            bad.append(f"{k} must be true/false")
        if spec["type"] == "string" and not isinstance(v, str):
            bad.append(f"{k} must be text")
        if "enum" in spec and v not in spec["enum"]:
            bad.append(f"{k}={v!r} is not an allowed value")
    return bad


def run_script(cs, args):
    argv = ["cs_weekly_report.py", "--week-start", args.week_start]
    if args.include_weekends:
        argv.append("--include-weekends")
    sys.argv = argv
    cs.main()


def export(cs, args):
    work = Path(args.work)
    (work / "batches").mkdir(parents=True, exist_ok=True)
    (work / "labels").mkdir(parents=True, exist_ok=True)
    pending = {}

    class QueueClassifier:
        def classify(self, text, items):
            user = request_text(text, items)
            key = cache_key(cs, user)
            f = cs.CACHE / "llm" / f"{key}.json"
            if f.exists():
                return json.loads(f.read_text())
            pending[key] = user
            raise Pending("waiting for a label")

    cs.Classifier = QueueClassifier
    cs.OUT = work / "export-run"  # keep the half-sorted first pass away from out/
    cs.log = (lambda m, _l=cs.log: None if "waiting for a label" in m else _l(m))
    run_script(cs, args)

    done = {p.stem for p in (work / "labels").glob("*.json")}
    keys = sorted(pending)
    n = 0
    for i in range(0, len(keys), BATCH):
        name = f"batch-{i // BATCH + 1:03d}"
        bf = work / "batches" / f"{name}.json"
        if bf.exists():
            continue  # an earlier export already wrote it; never overwrite
        bf.write_text(json.dumps([{"key": k, "ticket": pending[k]} for k in keys[i:i + BATCH]], indent=1))
        n += 1
    guide = work / "LABELING.md"
    if not guide.exists():
        guide.write_text(
            "# How to label a batch\n\n"
            "Each batch file is a list of tickets: `key` and `ticket` (the text Claude would have been sent).\n"
            "For every ticket, decide the fields below exactly as these instructions say, then write ONE file\n"
            f"`labels/<batch name>.json`: an object mapping each `key` to its label. Only the fields in the schema;\n"
            "use only the allowed values. Do not skip tickets. Quotes must be copied word for word from a\n"
            "[Customer] line.\n\n" + MOOD_NOTE + "\n\n## Instructions (the script's own)\n\n" + cs.SYSTEM_PROMPT +
            "\n\n## Schema\n\n```json\n" + json.dumps(cs.SCHEMA, indent=1) + "\n```\n")
    print(json.dumps({"tickets_needing_labels": len(keys), "new_batch_files": n,
                      "batch_dir": str(work / "batches"), "labels_dir": str(work / "labels"),
                      "already_labeled_files": len(done)}, indent=1))


def import_(cs, args):
    work = Path(args.work)
    llm = cs.CACHE / "llm"
    llm.mkdir(parents=True, exist_ok=True)
    wanted = {t["key"] for b in (work / "batches").glob("*.json") for t in json.loads(b.read_text())}
    got, problems = {}, []
    for lf in sorted((work / "labels").glob("*.json")):
        for key, label in json.loads(lf.read_text()).items():
            bad = check(cs, label)
            if bad:
                problems.append(f"{lf.name} {key}: {'; '.join(bad)}")
            else:
                got[key] = label
    missing = sorted(wanted - set(got))
    if problems or missing:
        print("NOT IMPORTED. Fix these and run import again:")
        for p in problems[:50]:
            print(" ", p)
        if missing:
            print(f"  {len(missing)} tickets have no label, e.g. {missing[:5]}")
        sys.exit(1)
    added = 0
    for key, label in got.items():
        f = llm / f"{key}.json"
        if not f.exists():  # add only; a saved answer is never replaced
            f.write_text(json.dumps(label))
            added += 1

    class CacheOnly:
        def classify(self, text, items):
            f = llm / f"{cache_key(cs, request_text(text, items))}.json"
            if not f.exists():
                raise RuntimeError("no label for this ticket (re-run export)")
            return json.loads(f.read_text())

    cs.Classifier = CacheOnly
    print(f"Labels checked: {len(got)}; newly saved: {added}. Running the report...")
    run_script(cs, args)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["export", "import"])
    ap.add_argument("--sorter", required=True, help="the cs-weekly-report folder")
    ap.add_argument("--work", required=True, help="a folder for batches and labels (scratch)")
    ap.add_argument("--week-start", required=True)
    ap.add_argument("--include-weekends", action="store_true")
    args = ap.parse_args()
    cs = load_sorter(Path(args.sorter).resolve())
    (export if args.step == "export" else import_)(cs, args)


if __name__ == "__main__":
    main()
