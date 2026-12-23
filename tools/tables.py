#!/usr/bin/env python3
"""Rewrite the measured tables in README.md from the JSON files the page draws."""

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = (("coded", "This encoder"), ("turn", "Half blocks, a slice at a time"), ("half", "Half blocks, whole frames"), ("braille", "Braille, whole frames"))


def read(name):
    with open(os.path.join(ROOT, "web", "src", "data", name)) as source:
        return json.load(source)


def codec():
    data = read("codec.json")
    rows = {(row["speed"], row["encoder"]): row for row in data["rows"]}
    speeds = sorted({row["speed"] for row in data["rows"]}, key=lambda speed: speed or 1e9)
    out = ["Distance from the true picture at {} cells, {} autopilot fights. PSNR in decibels, then SSIM. Higher is closer.".format(
        data["size"].replace("x", " by "), len(data["seeds"].split(","))), "",
        "| Line speed | " + " | ".join(name for _, name in NAMES) + " |", "|:--|" + "--:|" * len(NAMES)]
    for speed in speeds:
        out.append("| {} | {} |".format("{} KB/s".format(speed) if speed else "No limit", " | ".join(
            "{:.1f}, {:.2f}".format(rows[speed, key]["psnr"], rows[speed, key]["ssim"]) for key, _ in NAMES)))
    free = [rows[0, key] for key, _ in NAMES[::2]]
    out += ["", "With no limit the encoder sends {:.0f} KB a frame and plain half blocks send {:.0f} KB.".format(free[0]["bytes"] / 1000, free[1]["bytes"] / 1000)]
    return out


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
    for name, rows in (("codec-table", codec()), ("balance-table", balance())):
        text = re.sub("(<!-- {0}:start -->\n).*?(<!-- {0}:end -->)".format(name), lambda found: found.group(1) + "\n".join(rows) + "\n" + found.group(2), text, flags=re.S)
    with open(path, "w") as out:
        out.write(text)


if __name__ == "__main__":
    main()
