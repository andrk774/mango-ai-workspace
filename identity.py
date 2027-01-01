"""Mango ID (Keycloak), explicitly linked, non-privileged accounts."""

import base64
import hashlib
import json
import os
import urllib.request
from urllib.parse import urlencode, urlsplit, parse_qs
from starlette.concurrency import run_in_threadpool
import logging
import secrets
import jwt
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
import store as m

router = APIRouter()
CALLBACK = "/auth/callback"
COOKIE = "__Host-maw_flow_"
LOGOUT="http://schemas.openid.net/event/backchannel-logout"


def flow_cookie(state):
    return COOKIE+m.digest(state)[:20]


def binding(browser, cfg):
    return m.digest(json.dumps([browser,*cfg[:3]]))


def settings():
    issuer, origin, client, secret = (
        os.getenv("MANGO_" + s, "")
        for s in ("ISSUER", "ORIGIN", "CLIENT_ID", "CLIENT_SECRET")
    )
    if not (m.SECURE and client and secret and issuer and origin):
        return None
    try:
        for value in (issuer, origin):
            u = urlsplit(value)
            if (
                u.scheme != "https"
                or not u.hostname
                or u.username is not None
                or u.query
                or u.fragment
                or value.endswith("/")
                or (value == origin and u.path)
            ):
                return None
    except ValueError:
        return None
    return issuer, origin + CALLBACK, client, secret


@router.get("/api/identity")
def enabled():
    return {"enabled": bool(settings())}


@router.get("/auth/start")
def start(request: Request):
    cfg = settings()
    if not cfg:
        m.error("Mango ID не настроен.", 503)
    issuer, redirect, client, _ = cfg
    state, browser, nonce, verifier = [m.token() for _ in range(4)]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    with m.db(True) as c:
        c.execute("DELETE FROM oidc WHERE expires<=?", (m.now(),))
        if c.execute("SELECT count(*) FROM oidc").fetchone()[0] >= 256:
            m.error("Повторите позже.", 429)
        c.execute(
            "INSERT INTO oidc VALUES(?,?,?,?,?)",
            (m.digest(state), binding(browser,cfg), nonce, verifier, m.now() + 300),
        )
    url = (
        issuer
        + "/protocol/openid-connect/auth?"
        + urlencode(
            dict(
                client_id=client,
                redirect_uri=redirect,
                response_type="code",
                scope="openid",
                state=state,
                nonce=nonce,
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        )
    )
    r = RedirectResponse(url, 303)
    r.set_cookie(
        flow_cookie(state), browser, httponly=True, secure=True, samesite="lax", max_age=300
    )
    return r


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, data=None):
    with urllib.request.build_opener(NoRedirect()).open(
        url, data=urlencode(data).encode() if data else None, timeout=8
    ) as response:
        return json.loads(response.read(262144))


def verify(cfg, flow, code):
    issuer, redirect, client, secret = cfg
    url = issuer + "/protocol/openid-connect/"
    token = fetch(
        url + "token",
        dict(
            grant_type="authorization_code",
            code=code,
            client_id=client,
            client_secret=secret,
            redirect_uri=redirect,
            code_verifier=flow["verifier"],
        ),
    )["id_token"]
    kid = jwt.get_unverified_header(token)["kid"]
    keys = jwt.PyJWKSet.from_dict(fetch(url + "certs"))
    claims = jwt.decode(
        token,
        keys[kid].key,
        algorithms=["RS256"],
        audience=client,
        issuer=issuer,
        options={"require": ["sub", "iss", "iat", "exp", "aud", "nonce"]},
    )
    if (
        claims["nonce"] != flow["nonce"]
        or claims.get("azp", client) != client
        or (
            isinstance(claims["aud"], list)
            and len(claims["aud"]) > 1
            and "azp" not in claims
        )
    ):
        raise ValueError()
    return claims["sub"],claims.get("sid")


@router.get(CALLBACK)
def callback(request: Request, state: str = "", code: str = "", error: str = ""):
    cfg = settings()
    if not cfg or len(code) > 4096:
        m.error("Mango ID недоступен.", 503)
    with m.db(True) as c:
        flow = c.execute(
            "DELETE FROM oidc WHERE state=? AND browser=? AND expires>? RETURNING *",
            (m.digest(state), binding(request.cookies.get(flow_cookie(state), ""),cfg), m.now()),
        ).fetchone()
    if not flow:
        m.error("Запрос устарел. Повторите вход.", 403)
    try:
        if error=="access_denied":
            m.error("Вход через Mango ID отменён.",403)
        if error or not code:
            m.error("Mango ID недоступен.",503)
        flow=dict(flow)
        sub,sid = verify(cfg, flow, code)
        if sid is not None and (not isinstance(sid,str) or not sid):
            raise ValueError()
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        StopIteration,
        OSError,
        jwt.PyJWTError,
    ):
        incident=secrets.token_hex(6)
        logging.warning("Mango ID %s. При серии отказов проверьте часы сервера и конфигурацию.",incident)
        m.error("Не удалось подтвердить Mango ID. Код "+incident, 403)
    with m.db(True) as c:
        link = c.execute(
            "SELECT name FROM links WHERE issuer=? AND subject=?", (cfg[0], sub)
        ).fetchone()
        if not link:
            m.error("Обратитесь к администратору для привязки Mango ID.", 403)
        if flow["expires"]<=m.now() or settings()!=cfg:
            m.error("Запрос устарел. Повторите вход.",403)
        active=c.execute("SELECT name FROM sessions WHERE hash=? AND expires>?",
                         (m.digest(request.cookies.get(m.COOKIE,"")),m.now())).fetchone()
        if active and active[0]!=link[0]:
            m.error("В другой вкладке уже выполнен вход. Сначала завершите его.",409)
        raw = m.session(c, link[0])
        c.execute("INSERT INTO portal_sessions VALUES(?,?,?,?)",(m.digest(raw),cfg[0],sub,sid))
    r = RedirectResponse("/", 303)
    r.delete_cookie(flow_cookie(state), secure=True)
    m.cookie(r, raw)
    return r


def end_portal(token):
    cfg=settings()
    if not cfg:
        m.error("Mango ID недоступен",503)
    issuer,_,client,_=cfg
    try:
        kid=jwt.get_unverified_header(token)["kid"]
        keys=jwt.PyJWKSet.from_dict(fetch(issuer+"/protocol/openid-connect/certs"))
        claims=jwt.decode(token,keys[kid].key,algorithms=["RS256"],audience=client,
                          issuer=issuer,options={"require":["iss","iat","aud","jti","events"]})
        sid,sub=claims.get("sid"),claims.get("sub")
        if ("nonce" in claims or claims["iat"]<m.now()-300 or
            not isinstance(claims["events"].get(LOGOUT),dict) or
            not (sid or sub) or not claims["jti"] or
            any(x is not None and (not isinstance(x,str) or not x) for x in (sid,sub))):
            raise ValueError()
    except (OSError,IndexError,KeyError,TypeError,AttributeError,ValueError,StopIteration,jwt.PyJWTError):
        m.error("Неверное подтверждение выхода",400)
    with m.db(True) as c:
        c.execute("DELETE FROM logout_events WHERE ts<?",(m.now()-600,))
        if c.execute("INSERT OR IGNORE INTO logout_events VALUES(?,?)",(m.digest(issuer+":"+claims["jti"]),m.now())).rowcount:
            c.execute("""DELETE FROM sessions WHERE hash IN
             (SELECT hash FROM portal_sessions WHERE issuer=? AND (? IS NULL OR sid=?)
              AND (? IS NULL OR subject=?))""",(issuer,sid,sid,sub,sub))
    return {"ok":True}


@router.post("/auth/logout")
async def logout(request:Request):
    try:
        form=parse_qs((await request.body()).decode("ascii"),max_num_fields=1)
        token,=form["logout_token"]
    except (KeyError,ValueError):
        m.error("Неверная форма",400)
    return await run_in_threadpool(end_portal,token)
