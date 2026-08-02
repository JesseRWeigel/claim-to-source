#!/usr/bin/env python3
"""Paste a real verify run into the README's Status section.

    bash scripts/verify.sh 2>&1 | tee /tmp/run.txt
    python3 scripts/splice_status.py /tmp/run.txt

Nothing here edits the text it is given. The point of the Status section is that it holds
output that was actually produced, so this script only frames it.
"""
import pathlib
import sys

README = pathlib.Path(__file__).resolve().parent.parent / "README.md"
START, END = "<!-- status:start -->", "<!-- status:end -->"

body = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").rstrip("\n")
text = README.read_text(encoding="utf-8")
head, rest = text.split(START, 1)
_, tail = rest.split(END, 1)
README.write_text(f"{head}{START}\n\n```\n$ bash scripts/verify.sh\n{body}\n```\n\n{END}{tail}",
                  encoding="utf-8")
print(f"spliced {len(body.splitlines())} lines of real output into the README Status section")
