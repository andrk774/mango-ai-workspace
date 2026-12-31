"""Opt-in synthetic Ollama diagnostics. No user input or project files are transmitted."""

import argparse, json, os, re, time
from pathlib import Path
from html import escape
from urllib import request
import files
import accelerator
import assist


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


def series(model, length, context, temperature):
    prompt = " ".join(["apple"] * length) + "\nReply with the single word Mango."
    estimate = (len(prompt.encode()) + 2) // 3
    options = dict(num_predict=16, num_ctx=context, temperature=temperature)
    if context < estimate + options["num_predict"]:
        raise ValueError("Недостаточно места для синтетического запроса")
    loaded = model_entry(model)
    args = dict(
        model=model, stream=True, prompt=prompt, options=options, keep_alive="1m"
    )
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
    return dict(
        model=model,
        words=length,
        cold=not bool(loaded),
        loaded_bytes=after.get("size"),
        vram_bytes=after.get("size_vram"),
        observed_context=after.get("context_length"),
        first_ms=stamps[0],
        total_ms=elapsed,
        load_ns=done.get("load_duration"),
        arrival_ms=stamps,
        gaps_ms=[round(y - x, 2) for x, y in zip(stamps, stamps[1:])],
        estimated=estimate,
        actual=actual,
        difference=actual - estimate if type(actual) is int else None,
        options=options,
        baseline=dict(num_predict=16, num_ctx=2048, temperature=0),
    )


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
    if not read("generate", dict(model=model, keep_alive=0, stream=False)).get("done"):
        raise ValueError("Выгрузка не подтверждена")
    return "выгружена" if not model_entry(model) else "ещё загружена"


def run(args):
    model = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:0.5b")
    profile(model, args.adapter_base)
    if args.unload_below:
        return unload(model, args.unload_below, args.dedicated, args.idle)
    if args.hours and not window(args.hours, time.localtime().tm_hour):
        return {"state": "deferred", "window": args.hours}
    if not model_entry(model, "tags"):
        raise ValueError("Модель не установлена")
    if (
        not 0 <= args.temperature <= 2
        or not 128 <= args.context <= 131072
        or not all(1 <= x <= 10000 for x in args.words)
    ):
        raise ValueError("Проверьте параметры")
    return [
        accelerator.measured(
            lambda: series(model, n, args.context, args.temperature), args.pid, args.gpu
        )
        for n in args.words
    ]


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
        page.append(
            f'<article class="{"cold" if cold else "warm"}"><strong>{index} · {state}</strong>'
            f" · Слов {row['words']} · Токенов на входе {tokens if type(tokens) is int else 'н/д'}"
            f'<div class="axis" aria-hidden="true"><div class="bar" style="width:{100 * total / maximum:.3f}%">'
            f'<div class="first" style="width:{100 * first / max(total, 0.01):.3f}%"></div></div></div>'
            f"Первый фрагмент за {first:.1f} мс · Всего {total:.1f} мс<br>"
            f"<small>Пик RSS {rss} · Замеров {row.get('samples', 0)}</small></article>"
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


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--html", type=Path, help="новый файл с графиком после серии")
    p.add_argument("--adapter-base")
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
    args = p.parse_args()
    try:
        if args.html and args.unload_below:
            raise ValueError("Для выгрузки модели график недоступен")
        if args.gpu:
            if args.unload_below or args.free_mib < 1:
                raise ValueError("Проверьте режим выделенного ускорителя")
            with accelerator.dedicated(args.gpu, args.free_mib) as pid:
                args.pid = pid
                output(run(args), args.html)
        else:
            output(run(args), args.html)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(
            str(exc) if isinstance(exc, ValueError) else "Ошибка API Ollama"
        ) from None
