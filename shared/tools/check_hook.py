"""Claude Code hook: after Claude edits a file of a talk, say what the edit did to the talk's numbers.

Configured in talks/.claude/settings.json for Edit, Write and MultiEdit:

    PreToolUse    python3 shared/tools/check_hook.py pre     runs check_numbers.py on the talk, keeps the result
    PostToolUse   python3 shared/tools/check_hook.py post    runs it again and reports what got worse

Reported (to Claude, as context; nothing is blocked): numbers typed into slides or notes that were not there before the
edit, bound numbers that no longer resolve, data files and images whose record failed (a stale script or source, a
file edited by hand, no record). Silent when nothing got worse, and for files outside a talk folder. The result kept
between the two steps is in talks/.scratch/check-hook/ (gitignored). Standard library only; about 0.1 to 0.7 s a step.
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
STORE = ROOT / ".scratch" / "check-hook"
SKIP = {"notes", "parked", "review", ".git", "__pycache__", "media"}
LIMIT = 12


def talk_of(path: Path):
    """The talk folder a file belongs to (a top-level folder of talks/ with index.html or slides.md), or None."""
    try:
        parts = path.resolve().relative_to(ROOT).parts
    except ValueError:
        return None
    if len(parts) < 2 or parts[0] == "shared" or parts[0].startswith(".") or parts[0].endswith(("-standalone", "-slides")):
        return None
    if SKIP & set(parts[1:-1]):
        return None
    talk = ROOT / parts[0]
    return talk if (talk / "index.html").exists() or (talk / "slides.md").exists() else None


def state(report):
    """What can get worse, as countable keys."""
    typed = Counter(("notes" if t["notes"] else "slide", t["token"], t["context"]) for t in report["typed"])
    where = {("notes" if t["notes"] else "slide", t["token"], t["context"]): (t["slide"] + 1, t["title"]) for t in report["typed"]}
    problems = Counter()
    for b in report["bound"]:
        if b["problem"]:
            problems[(f"bound number {b['num']} (slide {b['slide'] + 1})", b["problem"])] += 1
    for rel, f in report["files"].items():
        for p in f["problems"]:
            problems[(rel, p)] += 1
    for rel, i in report["images"].items():
        for p in i["problems"]:
            problems[(rel, p)] += 1
    return typed, where, problems


def main():
    step = sys.argv[1] if len(sys.argv) > 1 else "post"
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return
    tool_input = event.get("tool_input") or {}
    file = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not file:
        return
    talk = talk_of(Path(file))
    if not talk:
        return
    import check_numbers
    try:
        report = check_numbers.check(talk)
    except Exception as error:                      # the hook must never get in the way of an edit
        if step == "post":
            say(f"check_numbers.py could not check {talk.name}: {error!r}")
        return
    STORE.mkdir(parents=True, exist_ok=True)
    keep = STORE / f"{talk.name}.json"
    if step == "pre":
        keep.write_text(json.dumps(report, ensure_ascii=False))
        return
    before = json.loads(keep.read_text()) if keep.exists() else None
    keep.write_text(json.dumps(report, ensure_ascii=False))
    if before is None:
        return
    typed0, _, problems0 = state(before)
    typed1, where, problems1 = state(report)
    new_typed = typed1 - typed0
    new_problems = problems1 - problems0
    if not new_typed and not new_problems:
        return
    lines = [f"check_numbers.py on {talk.name} after this edit:"]
    for (kind, token, context), n in list(new_typed.items())[:LIMIT]:
        slide, title = where[(kind, token, context)]
        lines.append(f"- typed number {token} on slide {slide} ({title[:50]}), {'in the notes' if kind == 'notes' else 'on the slide'}: "
                     f"{context}" + (f" (x{n})" if n > 1 else ""))
    if new_typed:
        lines.append("  no numbers typed by hand (CLAUDE.md): bind each to data/ (<span data-num=\"file:path\" data-fmt=\"...\"> or {{file:path|fmt}} in slides.md), "
                     "or mark a real literal (data-literal=\"why\", or a line in literals.txt)")
    for (what, problem), _ in list(new_problems.items())[:LIMIT]:
        lines.append(f"- {what}: {problem}")
    more = sum(new_typed.values()) + sum(new_problems.values()) - 2 * LIMIT
    if more > 0:
        lines.append(f"- ... and more: python3 shared/tools/check_numbers.py {talk.name}")
    say("\n".join(lines))


def say(text):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


if __name__ == "__main__":
    main()
