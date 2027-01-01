"""Two opt-in offline snapshots using exactly the production shell worker policy."""

import argparse, json, random, re, sys, math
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


def compare_measurements(groups, budget=10):
    """Only successful, comparable, complete runs qualify for ranking."""
    from statistics import median

    baselines = set()
    answers = set()
    summaries = []
    for samples in groups:
        durations = []
        peaks = []
        timeouts = 0
        for run in samples:
            if run.get("timeout"):
                timeouts += 1
                continue
            stats = run["telemetry"]
            if (
                run["exit"]
                or run["truncated"]
                or not stats.get("series")
                or stats.get("partial")
                or not math.isfinite(stats["elapsed_ms"])
                or stats["elapsed_ms"] <= 0
            ):
                raise ValueError(
                    "Контрольный запуск завершился ошибкой или данные неполны"
                )
            answers.add((run["stdout"], run["stderr"]))
            baselines.add(
                (run["image"], tuple(sorted(stats["limits"].items())), stats["cpus"])
            )
            durations.append(stats["elapsed_ms"])
            peaks.append(max(row[1] for row in stats["series"]))
        summaries.append(
            dict(
                median_ms=median(durations) if durations else None,
                timeouts=timeouts,
                peak_bytes=[min(peaks), max(peaks)] if peaks else None,
            )
        )
    valid = (
        len(answers) == 1
        and len(baselines) == 1
        and all(row["median_ms"] for row in summaries)
    )
    ratio = summaries[1]["median_ms"] / summaries[0]["median_ms"] if valid else None
    return dict(
        results=summaries,
        ratio=ratio,
        answers_match=len(answers) == 1,
        same_resources=len(baselines) == 1,
        budget_pct=budget,
        over_budget=ratio > 1 + budget / 100 if valid else None,
    )


def bench(left, right, repeat, budget, stdin="", revisions=None):
    """Execute fixed main.py only after explicit CLI approval via --benchmark."""
    import subprocess
    import time

    trees = [bridge.snapshot(path) for path in (left, right)]
    if (
        not 1 <= repeat <= 20
        or not 0 <= budget <= 1000
        or not all("main.py" in tree for tree in trees)
    ):
        raise ValueError(
            "Нужны main.py в обеих копиях, от 1 до 20 повторов, порог от 0 до 1000%"
        )
    if revisions is not None and (
        len(revisions) != 2 or any(type(x) is not int or x < 1 for x in revisions)
    ):
        raise ValueError("Укажите два положительных номера редакций")
    worker.preflight()
    groups = [[], []]
    for i in range(repeat):
        for index in (0, 1) if i % 2 == 0 else (1, 0):
            started = time.monotonic()
            try:
                row = worker.execute(
                    dict(
                        provider="shell",
                        payload=dict(
                            command="python main.py", files=trees[index], stdin=stdin
                        ),
                    ),
                    {},
                )[4]
                stats = row["telemetry"]
                if row["exit"] == 73 and stats.get("missing"):
                    raise ValueError(
                        "Не хватает байт для снимка · " + str(stats["missing"])
                    )
                if "elapsed_ms" not in stats:
                    raise ValueError("Время обработки неизвестно")
                overhead = round(
                    1000 * (time.monotonic() - started) - stats["elapsed_ms"], 3
                )
                row["startup_and_io_ms"] = overhead if overhead >= 0 else None
            except subprocess.TimeoutExpired:
                row = {"timeout": True}
            groups[index].append(row)
    result = compare_measurements(groups, budget)
    import hashlib

    result["snapshots"] = [
        hashlib.sha256(json.dumps(tree, sort_keys=True).encode()).hexdigest()
        for tree in trees
    ]
    result["startup_and_io_ms"] = [
        [r.get("startup_and_io_ms") for r in runs] for runs in groups
    ]
    result["measurements"] = [
        dict(
            snapshot=index + 1,
            declared_revision=revisions[index] if revisions else None,
            hash=result["snapshots"][index],
            runs=[
                dict(
                    timeout=row.get("timeout", False),
                    prepare_ms=row.get("telemetry", {}).get("prepare_ms"),
                    program_ms=row.get("telemetry", {}).get("elapsed_ms"),
                    startup_and_io_ms=row.get("startup_and_io_ms"),
                )
                for row in samples
            ],
        )
        for index, samples in enumerate(groups)
    ]
    return result


def inputs(seed, size):
    if not 1 <= size <= 4096:
        raise ValueError("Размер от 1 до 4096")
    rng = random.Random(seed)
    return json.dumps([rng.randrange(0, 10000) for _ in range(size)]) + "\n"


def growth(left, right, repeat, budget, sizes, seed, revisions=None):
    if not sizes or len(sizes) > 5:
        raise ValueError("От одного до пяти размеров")
    rows = []
    for size in sizes:
        run = bench(left, right, repeat, budget, inputs(seed, size), revisions)
        run.update(size=size, seed=seed, scenario="integers-v1")
        if rows:
            if run["snapshots"] != rows[-1]["snapshots"]:
                raise ValueError("Снимок изменился между сериями")
            run["growth"] = [
                r["median_ms"] / old["median_ms"]
                if run["ratio"] and rows[-1]["ratio"]
                else None
                for r, old in zip(run["results"], rows[-1]["results"])
            ]
        rows.append(run)
    return rows


def profile_delta(left, right):
    """Accept pstats text only, never unpickle caller-supplied binary statistics."""

    def read(name):
        if not name.is_file() or name.stat().st_size > 2**20:
            raise ValueError("Нужен текстовый отчёт до одного МиБ")
        result = {}
        for line in name.read_text().splitlines():
            m = re.fullmatch(
                r"\s*(\d{1,12})(?:/\d{1,12})?\s+(\d{1,9}\.\d+)\s+(?:[\d.]+\s+){3}(.{1,500})",
                line,
            )
            if m:
                result[m[3]] = (int(m[1]), float(m[2]))
        if not result:
            raise ValueError("Не обнаружены строки pstats")
        return result

    old, new = read(left), read(right)
    return [
        dict(
            function=k,
            calls=new[k][0] - old[k][0],
            self_seconds=round(new[k][1] - old[k][1], 6),
        )
        for k in sorted(old.keys() & new.keys())
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("names", nargs="*")
    parser.add_argument(
        "--benchmark",
        type=Path,
        help="Разрешить запуск main.py двух копий в изолированных контейнерах",
    )
    parser.add_argument(
        "--revisions",
        type=int,
        nargs=2,
        metavar=("A", "B"),
        help="Заявленные номера двух снимков для отчёта",
    )
    parser.add_argument("--sizes", type=int, nargs="+")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--budget", type=float, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--zones", action="store_true")
    args = parser.parse_args()
    try:
        if args.revisions and not args.benchmark:
            parser.error("--revisions требует --benchmark")
        if args.profile and args.benchmark:
            parser.error("Выберите сравнение времени или профилей")
        if args.profile:
            value = profile_delta(args.folder, args.profile)
        elif args.benchmark and args.sizes:
            value = growth(
                args.folder,
                args.benchmark,
                args.repeat,
                args.budget,
                args.sizes,
                args.seed,
                args.revisions,
            )
        elif args.benchmark:
            value = bench(
                args.folder,
                args.benchmark,
                args.repeat,
                args.budget,
                revisions=args.revisions,
            )
        elif args.sizes:
            parser.error("Укажите вторую копию через --benchmark")
        else:
            value = pair(args.folder, args.names, args.seed, args.zones)
        print(json.dumps(value, ensure_ascii=False, indent=2))
    except (RuntimeError, ValueError) as e:
        sys.exit(str(e))
