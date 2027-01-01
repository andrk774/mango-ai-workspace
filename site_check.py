"""Offline diagnostics from exported configuration and operator observations."""
import argparse
from collections import defaultdict
import contextlib
import getpass
import hmac
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

import identity
import manage
import operations
import nas_check
import store


def mapping(pairs):
    candidates=defaultdict(set)
    for source,destination in pairs:
        if not source or not destination:
            raise ValueError("Укажите обе привязки")
        candidates[destination].add(source)
    return {"ready":[[next(iter(names)),target] for target,names in candidates.items() if len(names)==1],
            "conflicts":sorted(target for target,names in candidates.items() if len(names)>1)}


def site(origin, config, client, local, remote):
    host=urlsplit(origin)
    if host.scheme!="https" or not host.hostname or host.path or host.query or host.username or host.fragment:
        raise ValueError("Укажите внешний HTTPS-адрес без пути")
    names=set()
    limits=[]
    def visit(obj):
        if isinstance(obj,list):
            for child in obj:visit(child)
        if isinstance(obj,dict):
            if isinstance(obj.get("host"),list):
                names.update(obj["host"])
            if obj.get("handler")=="request_body":
                limits.append(int(obj["max_size"]))
            for child in obj.values():visit(child)
    visit(config["apps"]["http"]["servers"])
    problem=("проверьте локальное приложение" if local!="ok" else
             "проверьте доверие к центру сертификации клиента" if remote=="trust" else
             "проверьте прокси и внешний маршрут" if remote!="ok" else "доступно")
    return dict(old=sorted(names-{host.hostname}),missing=host.hostname not in names,
                callback=origin+identity.CALLBACK in client["redirectUris"],
                limits=limits,connection=problem,
                **{"import":bool(limits) and min(limits)>=4194304})


def recovery_login(path, name, password):
    """Verify a local service identity on an immutable backup, without a session."""
    path=Path(path).resolve(strict=True)
    with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        manage.inspect_snapshot(db)
        row=db.execute("SELECT salt,secret FROM users WHERE name=?",(name,)).fetchone()
        return bool(row and row[1] and not store.absent_until(db, name)
                    and hmac.compare_digest(store.password(password,row[0]),row[1]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=["local","site","mapping","storage","shutdown","exercise"])
    parser.add_argument("file",type=Path)
    parser.add_argument("--user")
    args=parser.parse_args()
    if args.operation=="local":
        if not args.user:parser.error("--user")
        result={"verified":recovery_login(args.file,args.user,getpass.getpass("Пароль локального входа "))}
    else:
        run={"site":site,"mapping":mapping,"storage":nas_check.storage,
             "shutdown":nas_check.shutdown,"exercise":operations.exercise}[args.operation]
        result=run(**json.loads(args.file.read_text()))
    print(json.dumps(result,ensure_ascii=False,indent=2))
