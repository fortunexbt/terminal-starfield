#!/usr/bin/env python3
"""Rewrite the measured table in README.md from the JSON the page draws."""

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, "web", "src", "data", name)) as source:
        return json.load(source)


def balance():
    data = read("balance.json")
    out = ["| Autopilot | Runs | Finishes the campaign |", "|:--|--:|--:|"]
    pilots = {"regular/routes": "Good reactions, moves power", "regular/fixed": "Good reactions, never moves it", "novice/fixed": "Slow reactions, never moves it"}
    for key in data["show"].values():
        label = pilots[key.rsplit("/", 1)[0]]
        group = data["groups"][key]
        out.append("| {} | {:,} | {}% (±{:.1f}) |".format(label, group["runs"], int(100 * group["win_rate"] + 0.5), 100 * group["margin"]))
    return out


def main():
    path = os.path.join(ROOT, "README.md")
    with open(path) as source:
        text = source.read()
    for name, rows in (("balance-table", balance()),):
        text = re.sub("(<!-- {0}:start -->\n).*?(<!-- {0}:end -->)".format(name), lambda found: found.group(1) + "\n".join(rows) + "\n" + found.group(2), text, flags=re.S)
    with open(path, "w") as out:
        out.write(text)


if __name__ == "__main__":
    main()
