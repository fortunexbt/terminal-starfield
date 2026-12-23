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
    for label, key in data["show"].items():
        group = data["groups"][key]
        out.append("| {} | {:,} | {:.0f}% (±{:.1f}) |".format(label, group["runs"], 100 * group["win_rate"], 100 * group["margin"]))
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
