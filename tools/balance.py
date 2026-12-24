#!/usr/bin/env python3
"""Fly many seeded runs without drawing and report where they end.

    python3 tools/balance.py --runs 200 --skill regular --out web/src/data/balance.json
"""

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from terminal_starfield.campaign import COLUMNS, RULESET, SECTORS, Header, Run  # noqa: E402
from terminal_starfield.content import BOSSES  # noqa: E402
from terminal_starfield.pilot import Pilot, fly  # noqa: E402


def one(job):
    seed, hull, skill, routes = job
    run = fly(Run(Header(seed, hull)), Pilot(skill, routes, seed))
    stop = run.sector.index * (COLUMNS + 1) + (run.node.column if run.node else 0)
    lost_to = None
    if run.phase == "lost":
        lost_to = BOSSES[run.node.faction] if run.node.kind == "boss" else "field" if run.node.kind == "field" else run.node.faction
    return dict(seed=seed, hull=hull, won=run.phase == "won", stop=stop, seconds=run.ticks / 60, score=run.score, lost_to=lost_to,
                kills=run.kills, reroutes=run.reroutes, accuracy=run.hits / max(1, run.fired), hull_left=run.ship.hull,
                modules=dict(run.ship.modules), damage=run.damage_taken, stuck=not run.over)


def summary(rows):
    stops = SECTORS * (COLUMNS + 1)
    reached = [sum(1 for r in rows if r["won"] or r["stop"] >= stop) / len(rows) for stop in range(stops)] + [sum(r["won"] for r in rows) / len(rows)]
    share = sum(r["won"] for r in rows) / len(rows)
    return dict(
        runs=len(rows), wins=sum(r["won"] for r in rows), win_rate=round(share, 4), margin=round(1.96 * (share * (1 - share) / len(rows)) ** 0.5, 4),
        reached=[round(v, 4) for v in reached], median_seconds=round(statistics.median(r["seconds"] for r in rows)),
        win_seconds=round(statistics.median([r["seconds"] for r in rows if r["won"]] or [0])),
        median_score=round(statistics.median(r["score"] for r in rows)), lost_to=dict(Counter(r["lost_to"] for r in rows if r["lost_to"])),
        reroutes=round(statistics.mean(r["reroutes"] for r in rows), 1), accuracy=round(statistics.mean(r["accuracy"] for r in rows), 3),
        stuck=sum(r["stuck"] for r in rows))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=100, help="seeds per group")
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--hulls", default="vanguard,wraith,aegis")
    parser.add_argument("--groups", default="regular:1,regular:0", help="skill:routes, comma separated")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--raw", help="add one line per run to this file, to build a long measurement out of short jobs")
    parser.add_argument("--from-raw", action="store_true", help="fly nothing, summarise --raw")
    parser.add_argument("--out")
    args = parser.parse_args()
    groups = {}
    if args.from_raw:
        found = defaultdict(dict)
        with open(args.raw) as raw:
            for line in raw:
                row = json.loads(line)
                found[row["group"]][row["seed"]] = row
        for key, rows in sorted(found.items()):
            groups[key] = summary(list(rows.values()))
            print("{:<28} {:>5} runs  win {:5.1f}% ±{:.1f}  median {}s  stuck {}".format(
                key, len(rows), 100 * groups[key]["win_rate"], 100 * groups[key]["margin"], groups[key]["median_seconds"], groups[key]["stuck"]))
        save(args, groups)
        return
    with ProcessPoolExecutor(args.workers) as pool:
        for group in args.groups.split(","):
            skill, routes = group.split(":")
            for hull in args.hulls.split(","):
                started = time.time()
                rows = list(pool.map(one, [(s, hull, skill, routes == "1") for s in range(args.first, args.first + args.runs)], chunksize=4))
                key = "{}/{}/{}".format(skill, "routes" if routes == "1" else "fixed", hull)
                groups[key] = summary(rows)
                if args.raw:
                    with open(args.raw, "a") as raw:
                        raw.writelines(json.dumps(dict(row, group=key)) + "\n" for row in rows)
                g = groups[key]
                print("{:<28} win {:5.1f}% ±{:.1f}  win time {:>4}s  median {:>4}s  score {:>6}  reroutes {:>5}  acc {:.2f}  lost to {}  stuck {}  ({:.0f}s)".format(
                    key, 100 * g["win_rate"], 100 * g["margin"], g["win_seconds"], g["median_seconds"], g["median_score"], g["reroutes"], g["accuracy"],
                    g["lost_to"], g["stuck"], time.time() - started), flush=True)
                print("   reached", " ".join("{:.0f}".format(100 * v) for v in g["reached"]), flush=True)
    save(args, groups)


def save(args, groups):
    if args.out:
        with open(args.out, "w") as out:
            json.dump(dict(ruleset=RULESET, first_seed=args.first, groups=groups), out, indent=1)
            out.write("\n")


if __name__ == "__main__":
    main()
