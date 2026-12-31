"""Preview-only helpers. Never persist an original excerpt in a filter log."""

from datetime import date
import re, os
import privacy
import store as s

DATE = re.compile(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)")


def conceal(body, index, rules):
    lines = body.split("\n")
    for ref in rules:
        if ref[0] != index:
            continue
        _, start, end = ref
        if not (1 <= start <= end <= len(lines)):
            s.error("Укажите строки внутри выбранного фрагмента")
        # Preserve numbering even for intersecting rules.
        for k in range(start - 1, end):
            lines[k] = "[пропущено]"
    return "\n".join(lines)


def report(body, restore, matcher=None):
    counts = {}
    dates = []

    def phone(m):
        if DATE.fullmatch(m[0]):
            try:
                day = date.fromisoformat(m[0])
            except ValueError:
                pass
            else:
                dates.append(m[0])
                if len(dates) in restore:
                    # Slashes distinguish the one disclosed date from a phone
                    # without weakening the worker's final contact check.
                    return day.strftime("%Y/%m/%d")
        counts["телефон"] += 1
        return "[телефон]"

    for name, rx in [("email", privacy._MAIL), ("контакт", privacy._HANDLE)]:
        body, counts[name] = rx.subn("[" + name + "]", body)
    counts["телефон"] = 0
    body = privacy._PHONE.sub(phone, body)
    counts["имя"] = len(matcher.findall(body)) if matcher else 0
    if not set(restore) <= set(range(1, len(dates) + 1)):
        s.error("Дата не найдена в выбранном файле")
    return body, counts, dates


def limit(provider, payload, output):
    size = int(os.getenv(provider.upper() + "_CONTEXT_TOKENS", "0"))
    if size > 0 and (len(payload.encode()) + 2) // 3 + output > size:
        s.error(
            "Оценка превышает окно модели. Снимите часть вложений или сократите ответ",
            413,
        )
    return size or None
