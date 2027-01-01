"""Opt-in synthetic Ollama diagnostics. No user input or project files are transmitted."""

import argparse
import json
import os
import re
import time
from html import escape
from itertools import pairwise
from pathlib import Path
from urllib import request

import accelerator
import assist
import files


def window(hours, hour):
    start, end = hours
    if not (0 <= start < 24 and 0 <= end < 24):
        raise ValueError("Укажите часы от 0 до 23")
    return start <= hour < end if start < end else hour >= start or hour < end


def api(path, data=None):
    origin = assist.recipient("ollama")
    if not origin:
        raise ValueError("Проверьте OLLAMA_URL")
    req = request.Request(
        origin + "/api/" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"},
    )
    return request.build_opener(request.ProxyHandler({}), files.NoRedirect()).open(
        req, timeout=90
    )


def read(path, data=None):
    with api(path, data) as response:
        raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("Слишком большой ответ")
        return json.loads(raw)


def model_entry(model, endpoint="ps"):
    return next(
        (
            x
            for x in read(endpoint)["models"]
            if x.get("name") == model or x.get("model") == model
        ),
        None,
    )


def profile(base, adapter):
    if adapter and base != adapter:
        raise ValueError("База адаптера не совпадает с выбранной моделью")
    if not re.fullmatch(r"[A-Za-z0-9_./:-]{1,140}", base):
        raise ValueError("Проверьте имя модели")


def series(model, length, context, temperature, sample="words", prefix=""):
    token={"words":"apple","python":"a+=1","ru":"яблоко","table":"1,2,3\n"}[sample]
    prompt = prefix+" ".join([token] * length) + "\nReply with the single word Mango."
    estimate = (len(prompt.encode()) + 2) // 3
    options = {"num_predict": 16, "num_ctx": context, "temperature": temperature}
    if context < estimate + options["num_predict"]:
        raise ValueError("Недостаточно места для синтетического запроса")
    loaded = model_entry(model)
    args = {
        "model": model,
        "stream": True,
        "prompt": prompt,
        "options": options,
        "keep_alive": "1m",
    }
    start = time.monotonic()
    stamps = []
    done = None
    with api("generate", args) as response:
        for _ in range(512):
            line = response.readline(65537)
            if len(line) > 65536 or time.monotonic() - start > 120:
                raise ValueError("Превышен лимит измерения")
            if not line:
                break
            part = json.loads(line)
            if "error" in part:
                raise ValueError("Ollama отклонила тест")
            if part.get("response"):
                stamps.append(round(1000 * (time.monotonic() - start), 2))
            if part.get("done"):
                done = part
                break
    elapsed = round(1000 * (time.monotonic() - start), 2)
    if not done or not stamps:
        raise ValueError("Нет завершённой генерации")
    after = model_entry(model) or {}
    actual = done.get("prompt_eval_count")
    durations,speed=phases(done,elapsed)
    size,vram=after.get("size"),after.get("size_vram")
    return {
        "model": model,
        "digest":after.get("digest"),
        "phase_ms":durations,
        "tokens_per_second":speed,
        "weights_vram_pct":round(100*vram/size,2) if type(size) is int and type(vram) is int and size>0 and 0<=vram<=size else None,
        "words": length,
        "cold": not bool(loaded),
        "loaded_bytes": after.get("size"),
        "vram_bytes": after.get("size_vram"),
        "observed_context": after.get("context_length"),
        "first_ms": stamps[0],
        "total_ms": elapsed,
        "load_ns": done.get("load_duration"),
        "arrival_ms": stamps,
        "gaps_ms": [round(y - x, 2) for x, y in pairwise(stamps)],
        "estimated": estimate,
        "actual": actual,
        "difference": actual - estimate if type(actual) is int else None,
        "options": options,
        "baseline": {"num_predict": 16, "num_ctx": 2048, "temperature": 0},
    }


def available_memory():
    return (
        int(
            next(
                line.split()[1]
                for line in Path("/proc/meminfo").read_text().splitlines()
                if line.startswith("MemAvailable:")
            )
        )
        // 1024
    )


def unload(model, minimum, dedicated, delay):
    if not dedicated or delay < 10 or minimum <= 0:
        raise ValueError("Нужен выделенный узел и порог доступной памяти")
    prior = model_entry(model)
    if not prior or available_memory() >= minimum:
        return "не требуется"
    time.sleep(delay)
    if (
        not prior.get("expires_at")
        or prior != model_entry(model)
        or available_memory() >= minimum
    ):
        return "отменено"
    if not read("generate", {"model": model, "keep_alive": 0, "stream": False}).get(
        "done"
    ):
        raise ValueError("Выгрузка не подтверждена")
    return "выгружена" if not model_entry(model) else "ещё загружена"


def phases(done,elapsed):
    durations={k:round(done[k]/1e6,3) if type(done.get(k)) is int and 0<=done[k]<10**18 else None
               for k in ("load_duration","prompt_eval_duration","eval_duration")}
    known=sum(v for v in durations.values() if v is not None)
    durations["other"]=round(max(0,elapsed-known),3)
    tokens=done.get('eval_count')
    speed=round(1000*tokens/durations['eval_duration'],2) if type(tokens) is int and 0<tokens<10**9 and durations['eval_duration'] else None
    return durations,speed


def schedule(models,words,repeat,prefix):
    for n in words:
        for rnd in range(repeat):
            for profile in (models if not rnd%2 else models[::-1]):
                for variant in (("same","new") if prefix else ("same",)):
                    yield profile,n,rnd,variant


def statistics_for(rows,threshold):
    from statistics import median
    groups={}
    for i,r in enumerate(rows):
        # Unknown identities cannot establish equivalence between runs.
        key=(r["model"],r.get("digest") or f"unknown-{i}",r["sample_type"],r["words"],r["prefix"])
        groups.setdefault(key,[]).append(r)
    maxima={}
    for key,series_rows in groups.items():
        times=[r["total_ms"] for r in series_rows]
        group=key[:3]+key[-1:]
        if threshold is not None and max(times)<=threshold:
            maxima[group]=max(maxima.get(group,0),key[3])
        for row in series_rows:
            row.update(median_ms=median(times),range_ms=[min(times),max(times)])
    for key,series_rows in groups.items():
        for row in series_rows:
            row["max_words_within_budget"]=maxima.get(key[:3]+key[-1:])
            if key[-1]=="new":
                same=groups.get(key[:-1]+("same",))
                if same:
                    row["prefix_delta_ms"]=round(row["median_ms"]-same[0]["median_ms"],2)


def run(args):
    from contextlib import nullcontext
    import platform
    model = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:0.5b")
    profile(model, args.adapter_base)
    if args.unload_below is not None:
        return unload(model, args.unload_below, args.dedicated, args.idle)
    models=[model]
    if args.compare:
        profile(args.compare,None)
        models.append(args.compare)
    if (not 0 <= args.temperature <= 2 or not 128 <= args.context <= 131072
        or not all(1 <= x <= 10000 for x in args.words) or not 1<=args.repeat<=100
        or len(args.words)*len(models)*args.repeat*(2 if args.prefix_test else 1)>250
        or args.budget_ms is not None and not 0<args.budget_ms<10**7):
        raise ValueError("Проверьте параметры")
    for name in models:
        if not model_entry(name,"tags"):
            raise ValueError("Модель не установлена")
    version=None
    if args.environment:
        version=read("version").get("version")
        if not isinstance(version,str) or not re.fullmatch(r"[0-9A-Za-z.+-]{1,50}",version):
            version=None
    rows=[]
    with (args.journal.open("x",encoding="utf-8") if args.journal else nullcontext(None)) as log:
        for name,n,rnd,variant in schedule(models,args.words,args.repeat,args.prefix_test):
            tag=(model_entry(name,"tags") or {}).get("digest")
            def request_one():
                return series(name,n,args.context,args.temperature,args.sample,
                              str(rnd+1) if variant=="new" else "")
            row=accelerator.measured(request_one,args.pid,args.gpu)
            if tag and row.get("digest") and tag!=row["digest"]:
                raise ValueError("Веса сменились во время замера")
            row.update(digest=row.get("digest") or tag,prefix=variant,repeat=rnd+1,
                       sample_type=args.sample,kernel=platform.release(),ollama_version=version)
            if log:
                log.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")
                log.flush()
                os.fsync(log.fileno())
            rows.append(row)
            if args.gpu is not None and not row["observed"]:
                break
    statistics_for(rows,args.budget_ms)
    return rows


def methodology(row):
    if "sample_type" not in row:
        return ""
    legend=" · ".join(escape(str(item)) for item in [
        row["model"],row.get("digest") or "веса не подтверждены",row["sample_type"],row["prefix"],
        "ядро "+row["kernel"],"Ollama "+str(row.get("ollama_version") or "н/д")])
    speed=row.get("tokens_per_second")
    stats=f"Медиана {row['median_ms']:.2f} мс · Диапазон {row['range_ms']} мс · Токенов/с {speed or 'н/д'}"
    durations=row.get("phase_ms",{})
    widths=sum(v or 0 for v in durations.values()) or 1
    bars="".join(f'<span style="display:inline-block;background:{color};width:{100*(value or 0)/widths:.3f}%;height:10px"></span>'
               for color,value in zip(["#ffca78","#abc1fc","#46d8bf","#ccdaec"],durations.values()))
    extra=" · ".join(f"{label} {value}" for label,value in zip(["Загрузка","Ввод","Вывод","Остаток"],durations.values()))
    return f"<br>{legend}<br>{stats}<br>{bars}<br>{extra} мс"



def chart(results):
    """A standalone report, without scripts, model output or remote resources."""
    if not isinstance(results, list) or not results:
        raise ValueError("Для графика требуется хотя бы один завершённый запрос")
    maximum = max(1, *(row["total_ms"] for row in results))
    page = [
        """<!doctype html><html lang="ru"><meta charset="UTF-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Локальная модель · Mango AI Workspace</title>
    <style>
    *{box-sizing:border-box}body{background:#101828;color:#fafcff;font:16px/1.55 system-ui;
    max-width:820px;margin:auto;padding:24px}h1{font-size:clamp(22px,5vw,36px);line-height:1.2}
    article{background:#1e2b40;padding:16px 20px;margin:14px 0;border-radius:16px}
    p,small{color:#ccdaec}strong{color:#66e4d3}.cold strong{color:#ffca78}
    .axis{background:#36435a;height:12px;margin:12px 0;border-radius:6px;overflow:hidden}
    .bar,.first{height:100%;background:#288a87}.first{background:#66e4d3}
    .cold .bar{background:#b07a3b}.cold .first{background:#ffca78}
    </style><main><small>MANGO AI WORKSPACE / OLLAMA</small>
    <h1>Задержка локальной модели</h1>"""
    ]
    page.append(
        f"<p>{escape(results[0]['model'])} · Светлая часть полосы показывает время до первого фрагмента. Вся полоса показывает полное время запроса. Максимум шкалы {maximum:.0f} мс.</p>"
    )
    for index, row in enumerate(results, 1):
        cold = row["cold"]
        state = "Холодный запуск" if cold else "Модель загружена"
        first, total = row["first_ms"], row["total_ms"]
        memory = row.get("peak_rss_kib")
        rss = f"{memory / 1024:.1f} МиБ" if memory else "нет замера"
        tokens = row.get("actual")
        placement = ""
        if row.get("requested"):
            if row.get("observed"):
                amount = row["peak_vram_mib"][row["requested"]]
                placement = f"<br>Размещение на выбранном GPU подтверждено · Пик VRAM {int(amount)} МиБ"
            else:
                placement = "<br>Размещение на выбранном GPU не подтверждено"
        page.append(
            f'<article class="{"cold" if cold else "warm"}"><strong>{index} · {state}</strong>'
            f" · Слов {row['words']} · Токенов на входе {tokens if type(tokens) is int else 'н/д'}"
            f'<div class="axis" aria-hidden="true"><div class="bar" style="width:{100 * total / maximum:.3f}%">'
            f'<div class="first" style="width:{100 * first / max(total, 0.01):.3f}%"></div></div></div>'
            f"Первый фрагмент за {first:.1f} мс · Всего {total:.1f} мс<br>"
            f"<small>Пик RSS {rss} · Замеров {row.get('samples', 0)}{placement}{methodology(row)}</small></article>"
        )
    page.append("""<p>Состояние модели определено по списку загруженных моделей перед запросом.
    RSS суммирует память доступных процессов сервера и его потомков. Общие страницы могут
    учитываться повторно. Кратковременные пики между замерами могут быть пропущены.
    Время зависит от загрузки машины и повторного использования контекста.</p></main></html>""")
    return "".join(page)


def output(result, destination):
    if destination and isinstance(result, list):
        report = chart(result)
        try:
            with destination.open("x", encoding="utf-8") as fh:
                fh.write(report)
        except OSError as exc:
            raise ValueError(
                "Не удалось создать новый HTML. Проверьте путь и имя файла"
            ) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--html", type=Path, help="новый файл с графиком после серии")
    p.add_argument("--adapter-base")
    p.add_argument("--devices",action="store_true",help="Показать свободную память и разделы NVIDIA")
    p.add_argument("--compare",help="Вторая локальная модель, чередование порядка при повторах")
    p.add_argument("--environment",action="store_true",help="Запросить версию Ollama")
    p.add_argument("--repeat",type=int,default=1)
    p.add_argument("--sample",choices=("words","python","ru","table"),default="words")
    p.add_argument("--budget-ms",type=float)
    p.add_argument("--prefix-test",action="store_true")
    p.add_argument("--journal",type=Path,help="Новый файл JSONL с завершёнными замерами")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--pid", type=int, help="локальный PID службы Ollama")
    group.add_argument("--gpu", help="UUID свободного NVIDIA для отдельного процесса")
    p.add_argument("--free-mib", type=int, default=4096)
    p.add_argument("--hours", nargs=2, type=int)
    p.add_argument("--words", nargs="+", type=int, default=[4])
    p.add_argument("--temperature", type=float, default=0)
    p.add_argument("--context", type=int, default=2048)
    p.add_argument("--unload-below", type=int, metavar="MIB")
    p.add_argument("--idle", type=int, default=60)
    p.add_argument("--dedicated", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.devices:
            import subprocess
            try:
                mig=accelerator.partitions()
            except (OSError,subprocess.SubprocessError):
                mig=None
            output(dict(devices=accelerator.inventory(),partitions=mig),None)
            return
        if args.html and args.unload_below is not None:
            raise ValueError("Для выгрузки модели график недоступен")
        if args.gpu is not None and (
            args.unload_below is not None or args.free_mib < 1
        ):
            raise ValueError("Проверьте режим выделенного ускорителя")
        if args.hours and not window(args.hours, time.localtime().tm_hour):
            output({"state": "deferred", "window": args.hours}, None)
            return
        if args.gpu is not None:
            try:
                free=accelerator.available().get(args.gpu)
            except ValueError:
                free=None
            with accelerator.dedicated(args.gpu, args.free_mib) as pid:
                args.pid = pid
                rows = run(args)
            try:
                final=accelerator.available().get(args.gpu)
            except ValueError:
                final=None
            if rows and free is not None and final is not None:
                rows[-1]["free_delta_mib"]=final-free
            output(rows, args.html)
            if not rows or not all(row["observed"] for row in rows):
                raise ValueError(
                    "Размещение модели на выбранном GPU не подтверждено. См. placement"
                )
        else:
            output(run(args), args.html)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(
            str(exc) if isinstance(exc, ValueError) else "Ошибка API Ollama"
        ) from None


if __name__ == "__main__":
    main()
