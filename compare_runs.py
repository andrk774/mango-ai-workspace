"""Two opt-in offline snapshots using exactly the production shell worker policy."""

import argparse, json, random, re, sys
from pathlib import Path
import bridge, worker


def plan(names, seed, zones=False):
    if (
        not names
        or len(names) > 100
        or not all(
            re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", n, re.ASCII) for n in names
        )
    ):
        raise ValueError("Ожидаются имена unittest через точку")
    if len(set(names)) != len(names):
        raise ValueError("Повторяется пример")
    order = list(names)
    if not zones:
        random.Random(seed).shuffle(order)
        if names == order:
            order = order[::-1]
        if names == order:
            raise ValueError("Нужны два разных теста")
    return [(names, "UTC0"), (order, "MSK-3" if zones else "UTC0")]


def pair(folder, names, seed, zones):
    pair_plan = plan(names, seed, zones)
    data = bridge.snapshot(folder)
    manifest = worker.preflight()
    rows = []
    for order, zone in pair_plan:
        cmd = "python -m unittest -v " + " ".join(order)
        if len(cmd) > 4000:
            raise ValueError("Слишком длинная команда")
        raw = worker.execute(
            dict(provider="shell", payload=dict(command=cmd, files=data, tz=zone)), {}
        )
        rows.append(dict(order=order, zone=zone, result=raw[4]))
    return dict(seed=seed, manifest=manifest, runs=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("names", nargs="+")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--zones", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(pair(**vars(args)), ensure_ascii=False, indent=2))
    except (RuntimeError, ValueError) as e:
        sys.exit(str(e))
