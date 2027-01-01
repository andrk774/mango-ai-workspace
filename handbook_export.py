"""Локальная подготовка версий операторской справки Mango Super Bot."""
import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path


def export(data, folder, today):
    articles=data["articles"]
    if not 1<=len(articles)<=16:
        raise ValueError("Ожидается от одной до 16 версий")
    releases={}
    attention=[]
    missing=[]
    for a in articles:
        key=a["key"]
        number=a["revision"]
        if not re.fullmatch(r"[a-z0-9_-]{1,48}",key) or type(number)!=int or number<1:
            raise ValueError("Проверьте код и номер версии")
        start=date.fromisoformat(a["from"])
        until="withdrawn"
        public="Отозвано"
        if a["state"]=="approved":
            end=date.fromisoformat(a["until"])
            if end<start:
                raise ValueError("Неверный срок")
            until=end.isoformat()
            if end<today:
                attention.append([a["owner"],key,number])
            if (not isinstance(a["steps"],list) or not a["steps"] or
                not all(isinstance(v,str) and v.strip() and len(v)<=900 and "\n" not in v and "\r" not in v for v in a["steps"])):
                raise ValueError("Нужны утверждённые шаги до 900 символов")
            public="\n\n".join(a["steps"])
            for link in re.findall(r'https?://[^\s)]+',public):
                if link not in data["links"]:
                    missing.append([key,number,link])
        elif a["state"]!="withdrawn":
            raise ValueError("Допустимы только утверждённые и отозванные версии")
        filename=f"{key}-{number}.md"
        text=f"@mango {key} {number} {start.isoformat()} {until}\n{public}\n"
        if filename in releases or len(text.encode())>131072 or "\0" in text:
            raise ValueError("Повтор или неверный размер версии")
        releases[filename]=text
    # A new staging directory prevents accidentally including draft files.
    folder.mkdir(exist_ok=False)
    for filename,text in releases.items():
        (folder/filename).write_text(text,encoding="utf-8")
    return {"expired":attention,"review_links":missing,"count":len(releases)}


def compare_answers(old, new):
    return [{"case":k,"before":old.get(k),"after":new.get(k)}
            for k in sorted(old.keys()|new.keys()) if old.get(k)!=new.get(k)]


def lesson_report(metrics):
    if (set(metrics)!={"format","trial","groups"}
        or not re.fullmatch(r"[0-9a-f]{24}", str(metrics["trial"]))
        or not isinstance(metrics["trial"],str)
        or not isinstance(metrics["groups"],list) or len(metrics["groups"])>2):
        raise ValueError("Ожидается сводка одного занятия")
    result={}
    for row in metrics["groups"]:
        if not isinstance(row,dict) or set(row)!={"variant","participants","completed","questions"}:
            raise ValueError("Для сравнения нужны только групповые итоги")
        key=row["variant"]
        n,c,q=(row[k] for k in ("participants","completed","questions"))
        if (key not in ("a","b") or key in result or any(type(v)!=int for v in (n,c,q))
            or not 1<=n<=10**9 or not 0<=c<=n or not 0<=q<=n*100):
            raise ValueError("Неверное число участников, завершений или вопросов")
        result[key]={"participants":n,"completion":c/n,"questions":q,"questions_per_user":q/n}
    return {"trial":metrics["trial"],"groups":result,"both_present":len(result)==2}


def review(metrics):
    if not isinstance(metrics,dict):
        raise ValueError("Ожидается сводка занятия")
    if "format" in metrics:
        if metrics["format"]!="mango-lesson-1":
            raise ValueError("Неизвестная версия сводки")
        return lesson_report(metrics)
    if set(metrics)!={"trial"} or not isinstance(metrics["trial"],list):
        raise ValueError("Проверьте формат исследования")
    variants={}
    for row in metrics["trial"]:
        if not isinstance(row,dict) or type(row.get("consent"))!=bool:
            raise ValueError("Нужен признак согласия")
        if not row["consent"]:
            if set(row)!={"consent"}:
                raise ValueError("Без согласия данные не принимаются")
            continue
        if set(row)!={"consent","variant","complete","clarify"}:
            raise ValueError("Передавайте только результаты занятия")
        if row["variant"] not in ("a","b") or type(row["complete"])!=bool or type(row["clarify"])!=int or not 0<=row["clarify"]<=100:
            raise ValueError("Неверная оценка")
        group=variants.setdefault(row["variant"],Counter())
        group.update(dict(n=1,completed=int(row["complete"]),questions=row["clarify"]))
    return {k:dict(completion=v["completed"]/v["n"],questions=v["questions"]) for k,v in variants.items()}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("--stage",type=Path)
    parser.add_argument("--compare",type=Path)
    args=parser.parse_args()
    data=json.loads(args.source.read_text())
    if args.stage:
        result=export(data,args.stage,date.today())
    elif args.compare:
        result=compare_answers(data,json.loads(args.compare.read_text()))
    else:
        result=review(data)
    print(json.dumps(result,ensure_ascii=False))
