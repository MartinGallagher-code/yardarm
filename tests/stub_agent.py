# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A stand-in for codex or claude: answers from a script, never thinks.

Run as ``stub_agent.py STAGE LAST_MESSAGE_FILE MODE...`` with the prompt on
standard input and ``STUB_SCRIPT`` naming the script file (see
``support.StubScript``).  It records each call, prints some output, writes
the final message to LAST_MESSAGE_FILE as ``codex exec -o`` would, prints it
too, and exits with the answer's exit code.
"""

import json
import os
import sys
import time


def default_answer(stage: str, design: dict) -> dict:
    if stage == "design":
        return {"final": "Here is the design.\n" + json.dumps(design)}
    if stage == "implement":
        return {"final": "Implemented the change and ran the checks.\n"
                         "DROPBUILD-RESULT: DONE",
                "write": {"built.txt": "built\n"}}
    if stage == "test":
        return {"final": "All acceptance criteria verified.\n"
                         "DROPBUILD-RESULT: PASS"}
    if stage == "plan":
        return {"final": json.dumps({"tickets": [
            {"title": "Set up the project skeleton",
             "description": "Create the layout.", "priority": "high"},
            {"title": "Write the first feature",
             "description": "The main thing.", "priority": "normal"},
        ]})}
    if stage == "launch":
        return {"final": "It is a Python program.\n"
                         "DROPBUILD-RUN: python3 main.py"}
    return {"final": "?"}


def main() -> int:
    stage, last_message = sys.argv[1], sys.argv[2]
    prompt = sys.stdin.read()
    path = os.environ["STUB_SCRIPT"]
    with open(path, encoding="utf-8") as handle:
        script = json.load(handle)
    counts_path = path + ".counts"
    counts = {}
    if os.path.exists(counts_path):
        with open(counts_path, encoding="utf-8") as handle:
            counts = json.load(handle)
    index = counts.get(stage, 0)
    counts[stage] = index + 1
    with open(counts_path, "w", encoding="utf-8") as handle:
        json.dump(counts, handle)
    with open(path + ".calls", "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"stage": stage, "argv": sys.argv[3:],
                                 "cwd": os.getcwd(),
                                 "prompt": prompt}) + "\n")

    queue = script.get("queues", {}).get(stage, [])
    answer = queue[index] if index < len(queue) \
        else default_answer(stage, script["design"])
    if isinstance(answer, str):
        answer = {"final": answer}
    for line in answer.get("lines", ["thinking...", "working..."]):
        print(line, flush=True)
    if answer.get("sleep"):
        time.sleep(float(answer["sleep"]))
    for name, content in answer.get("write", {}).items():
        with open(os.path.join(os.getcwd(), name), "w",
                  encoding="utf-8") as handle:
            handle.write(content)
    final = answer.get("final", "")
    if final and not answer.get("no_file"):
        with open(last_message, "w", encoding="utf-8") as handle:
            handle.write(final)
    print(final, flush=True)
    return int(answer.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
