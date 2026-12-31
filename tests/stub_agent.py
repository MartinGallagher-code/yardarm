# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A stand-in for codex or claude: answers from a script, never thinks.

Run as ``stub_agent.py STAGE LAST_MESSAGE_FILE MODE...`` with the prompt on
standard input and ``STUB_SCRIPT`` naming the script file (see
``support.StubScript``).  It records each call, prints some output, writes
the final message to LAST_MESSAGE_FILE as ``codex exec -o`` would, prints it
too, and exits with the answer's exit code.
"""

import fcntl
import json
import os
import sys
import time


#: The outline a whole manual's first step answers by default: the
#: chapters of test_manual.good_files().
OUTLINE = {"story": "Ann keeps her shopping in todo.", "parts": [
    {"title": "Getting Started", "file": "parts/1-getting-started.md",
     "chapters": [{"file": "chapters/01-first-steps.md",
                   "title": "First Steps", "id": "first-steps",
                   "covers": "Installing it and a first todo."}]},
    {"title": "Reference", "file": "parts/3-reference.md",
     "chapters": [{"file": "chapters/02-commands.md", "title": "Commands",
                   "id": "commands", "covers": "Every command."},
                  {"file": "chapters/03-glossary.md", "title": "Glossary",
                   "id": "glossary", "covers": "The terms."}]}]}


def default_answer(stage: str, design: dict, prompt: str = "") -> dict:
    if stage == "design":
        return {"final": "Here is the design.\n" + json.dumps(design)}
    if stage == "implement":
        return {"final": "Implemented the change and ran the checks.\n"
                         "YARDARM-RESULT: DONE",
                "write": {"built.txt": "built\n"}}
    if stage == "test":
        return {"final": "All acceptance criteria verified.\n"
                         "YARDARM-RESULT: PASS"}
    if stage == "review":
        return {"final": "Read the diff.\n" + json.dumps(
            {"summary": "The change does what the design says.",
             "findings": []})}
    if stage == "design_review":
        return {"final": "Read the design.\n" + json.dumps(
            {"summary": "The design covers the ticket.", "findings": []})}
    if stage == "plan":
        return {"final": json.dumps({"tickets": [
            {"title": "Set up the project skeleton",
             "description": "Create the layout.", "priority": "high"},
            {"title": "Write the first feature",
             "description": "The main thing.", "priority": "normal"},
        ]})}
    if stage == "questions":
        return {"final": "The requirements are clear.\n"
                         + json.dumps({"questions": []})}
    if stage == "outline":
        return {"final": "The plan.\n" + json.dumps(OUTLINE)}
    if stage == "chapter":
        # The chapter the prompt asks for, written whole.
        import re
        found = re.search(r"Write `manual/(\S+)`, whole: its first line is "
                          r"`# (.+?) \{#([\w-]+)\}`", prompt)
        if not found:
            return {"final": "No chapter named.\nYARDARM-RESULT: DONE"}
        name, title, ident = found.groups()
        return {"final": f"Wrote {name}.\nYARDARM-RESULT: DONE",
                "write": {f"manual/{name}":
                          f"# {title} {{#{ident}}}\n\n"
                          f"[]{{.ix t=\"{title.lower()}\"}}About {title}.\n"}}
    if stage == "edit":
        return {"final": "Made it one book.\nYARDARM-RESULT: DONE"}
    if stage == "judge":
        return {"final": json.dumps({"better": 1, "reasons": "Clearer."})}
    if stage == "launch":
        return {"final": "It is a Python program.\n"
                         "YARDARM-RUN: python3 main.py"}
    return {"final": "?"}


def main() -> int:
    stage, last_message = sys.argv[1], sys.argv[2]
    prompt = sys.stdin.read()
    path = os.environ["STUB_SCRIPT"]
    with open(path, encoding="utf-8") as handle:
        script = json.load(handle)
    counts_path = path + ".counts"
    # Runs side by side (a fanned-out stage) take their places in turn.
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        counts = {}
        if os.path.exists(counts_path):
            with open(counts_path, encoding="utf-8") as handle:
                counts = json.load(handle)
        index = counts.get(stage, 0)
        counts[stage] = index + 1
        with open(counts_path, "w", encoding="utf-8") as handle:
            json.dump(counts, handle)
        with open(path + ".calls", "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "stage": stage, "argv": sys.argv[3:], "cwd": os.getcwd(),
                "nice": os.nice(0),
                "mark": os.environ.get("YARDARM_AGENT", ""),
                "prompt": prompt, "time": time.time()}) + "\n")

    # An answer matched to the prompt goes first, and is never used up.
    matched = [entry["answer"]
               for entry in script.get("match", {}).get(stage, [])
               if entry["contains"] in prompt]
    queue = script.get("queues", {}).get(stage, [])
    if matched:
        answer = matched[0]
    else:
        answer = queue[index] if index < len(queue) \
            else default_answer(stage, script["design"], prompt)
    if isinstance(answer, str):
        answer = {"final": answer}
    for line in answer.get("lines", ["thinking...", "working..."]):
        print(line, flush=True)
    for command in answer.get("spawn", []):
        # Something the agent starts and leaves running: in a session of its
        # own, so stopping the agent's process group does not reach it.
        import subprocess
        subprocess.Popen(["sh", "-c", command], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    for command in answer.get("hold", []):
        # Something left running that keeps the agent's output open.
        import subprocess
        subprocess.Popen(["sh", "-c", command])
    if answer.get("sleep"):
        time.sleep(float(answer["sleep"]))
    for name, content in answer.get("write", {}).items():
        path = os.path.join(os.getcwd(), name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
    for name in answer.get("delete", []):
        os.remove(os.path.join(os.getcwd(), name))
    final = answer.get("final", "")
    if final and not answer.get("no_file"):
        with open(last_message, "w", encoding="utf-8") as handle:
            handle.write(final)
    print(final, flush=True)
    return int(answer.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
