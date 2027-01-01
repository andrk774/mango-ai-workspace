"""Run Chromium on a disposable instance, no external endpoints."""

import sys
import re
import json
import io
import zipfile
import subprocess
import os
import tempfile
import socket
import time
import secrets
from pathlib import Path
import urllib.request
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
shots = Path(os.getenv("SHOTS", root / "var/shots"))
shots.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    env = dict(WORKSPACE_HOME=tmp, PATH=os.environ["PATH"], PYTHONUNBUFFERED="1",
               WORKSPACE_LABEL="Учебный класс", CLOUD_USERS="maria", PYTHONDONTWRITEBYTECODE="1")

    def worker_once():
        subprocess.run(
            [sys.executable, "worker.py", "--once"],
            env={**os.environ, **env, "WORKSPACE_CLOUD": "0"},
            cwd=root,
            check=True,
            timeout=45,
        )

    sandbox = os.getenv("RUN_SANDBOX") == "1"
    pw = secrets.token_urlsafe(22)
    for name in ["maria", "nikita"]:
        subprocess.run(
            [sys.executable, "manage.py", "user", name, "--stdin"],
            input=pw,
            text=True,
            env=env,
            cwd=root,
            check=True,
        )
    if sandbox:
        worker_once()

    def announce(model):
        sys.path.insert(0, str(root))
        import privacy
        subprocess.run(
            [sys.executable, "manage.py", "take"],
            input=json.dumps(privacy.announce({"claude": model})),
            text=True, env=env, cwd=root, check=True, capture_output=True,
        )

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=root,
        env=env,
    )
    try:
        for _ in range(80):
            try:
                if urllib.request.urlopen(url + "/health").status == 200:
                    break
            except OSError:
                time.sleep(0.15)
        with sync_playwright() as d:
            browser = d.chromium.launch(executable_path=os.getenv("WORKSPACE_CHROMIUM", "/usr/bin/chromium") or None)
            page = browser.new_context(
                locale="ru-RU", viewport=dict(width=1440, height=940)
            ).new_page()
            external = []
            def disallow(route):
                external.append(route.request.url.split("/", 3)[2])
                route.abort()
            page.context.route(re.compile(r"^https?://(?!127\.0\.0\.1:" + str(port) + r"/)"), disallow)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(6000)

            def act(name, id=None):
                page.locator(
                    f'[data-a="{name}"]'
                    + (f'[data-id="{id}"]' if id else "")
                    + ":visible"
                ).last.click()

            def submit():
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector("dialog", state="hidden")

            def snap(name):
                page.evaluate("document.fonts.ready")
                page.wait_for_timeout(250)
                page.screenshot(path=shots / (name + ".png"))

            try:
                page.goto(url)
                page.wait_for_selector("#login")
                snap("login")
                page.fill("#login [name=name]", "maria")
                page.fill("#login [name=password]", pw)
                page.click("#login button")
                page.wait_for_selector(".empty")
                act("new")
                page.fill("[name=title]", "Умный дом")
                submit()
                page.wait_for_selector("#code")
                snap("editor")
                from release_browser import verify_ui
                verify_ui(page,act)
                act("navigate")
                act("guardPanel")
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector('#sampleOut:has-text("Пропуски")')
                act("close")
                act("navigate")
                act("lineTools")
                before=page.input_value("#code")
                page.fill("#rowTarget","2")
                page.click("#moveRows")
                page.click("#undoRows")
                assert page.input_value("#code")==before
                act("navigate")
                act("skillQueue")
                page.wait_for_selector("#queue")
                act("close")
                act("navigate")
                act("tutorPanel")
                page.click("#tCheck")
                page.fill("#tDraft", page.input_value("#tDraft").replace(">= 0", "> 0"))
                page.click("#tCheck")
                page.fill("#tStop", "Конец списка значений")
                page.fill("#tEdge", "Пустой список или только нули")
                page.check("#tShare")
                page.click("#tSend")
                page.wait_for_selector('#tStatus:has-text("Принято")')
                act("close")
                act("navigate")
                act("studioPanel")
                page.set_input_files("#flowCopy",dict(name="Flow-Review.json",mimeType="application/json",buffer=b'{"format":"mango-flow-review-1","revision":"a","profiles":[{"board":"x","label":"test","allowed":{}}],"board":"x","nodes":[{"id":1,"type":"dht","unit":"mA","pins":[1]}],"edges":[],"lines":{"7":1}}'))
                page.wait_for_selector('#flowReport:has-text("недоступен GPIO")')
                page.fill("#buildRev","a")
                page.fill("#inoError","test.ino:7:1: error")
                page.click("#findPart")
                page.wait_for_selector('#partInfo:has-text("#1 dht")')
                page.click("summary:has-text('Дневник измерений')")
                page.fill("#meterRows","ms,A\n0,15")
                page.fill("#labNotes","Наблюдение в лаборатории")
                page.click("#labPreview")
                page.wait_for_selector('dialog pre:has-text("Наблюдение в лаборатории")')
                act("close")
                act("navigate")
                act("reviewRoom")
                page.wait_for_selector("#roomVersion")
                page.locator("[data-show-file]").first.click()
                page.click("#projectLine")
                page.wait_for_selector('#modal [role=alert]:has-text("Выбранная строка")')
                page.click("#backReview")
                page.click("#followRoom")
                page.wait_for_selector('#followLines:has-text("▶")')
                page.click("#endFollow")
                act("navigate")
                act("readPanel")
                page.check("#readerOn")
                page.fill("#seekLine","1")
                submit()
                page.wait_for_selector("#cursorView")
                assert page.evaluate("""() => {
                    const c=document.querySelector('#code');
                    c.select();
                    const data=new DataTransfer();
                    data.setData('text/plain','new');
                    return !c.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));
                }""")
                page.evaluate("document.querySelector('#code').setSelectionRange(0,0)")
                act("navigate")
                act("junit")
                def report(key, cases):
                    page.set_input_files(f'input[name="{key}"]', dict(
                        name="report.xml",mimeType="application/xml",
                        buffer=("<testsuite>"+cases+"</testsuite>").encode()))
                report("baseline",'<testcase name="gone"/><testcase name="later"/>')
                report("current",'<testcase name="later"><skipped review-by="2022-01-01"/></testcase>'
                    '<testcase name="one" time="3"><failure message="&lt;img&gt;"/></testcase>'
                    '<testcase name="two" time="2"><failure message="&lt;img&gt;"/></testcase>')
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector("#resultsJUnit li")
                result=page.locator("#resultsJUnit").inner_text()
                assert all(x in result for x in ("Исчезли из отчёта · 1","gone","Пропущены · 1","later",
                   "Просрочен пересмотр · 1","100 %","<img> · 2")),result
                assert page.locator("#resultsJUnit img").count()==0
                report("current","")
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector('#resultsJUnit:has-text("Тесты не найдены")')
                act("close")
                act("navigate")
                act("inspectData")
                page.select_option("#dialogForm [name=mode]", "lang")
                page.fill("#dialogForm [name=original]", '{"header":"<img>{name}"}')
                page.fill("#dialogForm [name=second]", '{"header":"{n}"}')
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector('#inspectorRows:has-text("Подстановки")')
                assert not page.locator("#inspectorRows img").count()
                act("close")
                # Check GitHub input locally and keep the browser off external services.
                github_requests = []

                def reject_github(route):
                    github_requests.append(route.request.post_data_json)
                    route.fulfill(status=400, json={"detail": "Тестовый ответ"})

                page.route("**/api/github", reject_github)
                act("github")
                page.fill("[name=title]", "Проверка GitHub")
                for name, invalid in (
                    ("repo", ["owner", "_owner/repo", "org/a/b", "x" * 40 + "/repo", "org/" + "a" * 101]),
                    ("branch", ["a..b", "repo/", "/name", "a/.b", "ui./new", "feat.lock/new", "x" * 66]),
                ):
                    field = page.locator(f"#dialogForm [name={name}]")
                    for value in invalid:
                        field.fill(value)
                        assert not field.evaluate("f => f.checkValidity()"), value
                        assert field.get_attribute("aria-invalid") == "true"
                        assert page.inner_text("#" + field.get_attribute("aria-describedby"))
                    page.click("#dialogForm [type=submit]")
                    assert not github_requests
                    field.fill("org-1/a.b_c" if name == "repo" else "feature/ui")
                    assert field.evaluate("f => f.checkValidity()")
                for ref in ["feature/ui", "Ab09" * 10]:
                    page.fill("#dialogForm [name=branch]", ref)
                    with page.expect_response("**/api/github"):
                        page.click("#dialogForm [type=submit]")
                    assert github_requests[-1]["branch"] == ref
                act("close")
                current_project = page.evaluate("project.id")
                act("import")
                page.fill("[name=title]", "Архив")
                zip_field = page.locator("#dialogForm [name=file]")
                button = page.locator("#dialogForm [type=submit]")

                def choose_zip(data):
                    zip_field.set_input_files(
                        dict(name="archive.zip", mimeType="application/zip", buffer=data)
                    )

                def choose_sized_zip(size):
                    # Keep the boundary fixtures in Chromium. The actual uploads
                    # below still select files through Playwright.
                    zip_field.evaluate("""(input, size) => {
                        const files = new DataTransfer();
                        files.items.add(new File([new ArrayBuffer(size)], "archive.zip",
                                                 {type: "application/zip"}));
                        input.files = files.files;
                        for (const name of ["input", "change"])
                            input.dispatchEvent(new Event(name, {bubbles: true}));
                    }""", size)

                choose_sized_zip(4 * 1024**2 + 1)
                assert not zip_field.evaluate("f => f.checkValidity()")
                assert "4 МиБ" in zip_field.evaluate("f => f.validationMessage")
                assert button.is_disabled()
                choose_sized_zip(4 * 1024**2)
                assert zip_field.evaluate("f => f.checkValidity()")
                assert button.is_enabled()
                choose_zip(b"invalid archive")
                button.click()
                page.wait_for_selector('#dialogForm [role=alert]:has-text("Нужен ZIP")')
                assert button.inner_text() == "Создать копию" and button.is_enabled()
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as archive:
                    archive.writestr("example.txt", "Проверка импорта")
                choose_zip(data.getvalue())
                assert "archive.zip" in page.inner_text("#dialogForm")
                assert str(len(data.getvalue())) + " Б" in page.inner_text("#dialogForm")
                page.evaluate("""() => {
                    const original = window.fetch;
                    window.fetch = async (...args) => {
                        if (String(args[0]).startsWith('/api/import?')) {
                            window.fetch = original;
                            await new Promise(resolve => window.finishUpload = resolve);
                        }
                        return original(...args);
                    };
                }""")
                button.click()
                assert button.is_disabled() and button.inner_text() == "Импортируем…"
                page.evaluate("finishUpload()")
                page.wait_for_selector('h1:has-text("Архив")')
                assert page.input_value("#code") == "Проверка импорта"
                act("open", current_project)
                page.wait_for_selector('h1:has-text("Умный дом")')
                page.focus("#code")
                page.keyboard.press("Control+p")
                page.fill("#searchFiles", "missing-file-name.py")
                page.keyboard.press("Enter")
                assert page.locator("#searchFiles").is_visible()
                assert page.locator("#searchFiles").get_attribute("aria-expanded") == "false"
                page.fill("#searchFiles", "main.py")
                assert page.locator("#matches [role=group]").count() == 2
                page.keyboard.press("ArrowDown")
                assert page.evaluate("""() => {
                    const item = document.querySelector('#matches [aria-selected=true]');
                    return item.textContent.includes("README.md") &&
                        item.id === document.activeElement.getAttribute('aria-activedescendant');
                }""")
                snap("workspace")
                page.keyboard.press("ArrowUp")
                page.keyboard.press("ArrowDown")
                page.keyboard.press("Enter")
                assert page.locator(".tabs .selected").get_attribute("data-id") == "README.md"
                assert page.evaluate("() => {const c = document.querySelector('#code'); return c.value.slice(c.selectionStart,c.selectionEnd)}") == "main.py"
                page.fill("#code", "Мои правки\nmain.py")
                page.keyboard.press("Control+p")
                page.fill("#searchFiles", "main.py")
                page.once("dialog", lambda d: d.dismiss())
                page.keyboard.press("Enter")
                assert page.locator("#searchFiles").is_visible()
                page.fill("#dialogForm [name=line]", "2")
                page.keyboard.press("Enter")
                assert page.evaluate("document.querySelector('#code').selectionStart") == len("Мои правки\n")
                page.once("dialog", lambda d: d.accept())
                act("file", "main.py")
                act("tool", "review")
                page.wait_for_selector('dialog pre:has-text("greet")')
                act("close")
                page.fill("#ask textarea", "Какие функции есть в файле?")
                page.click("#ask button")
                page.wait_for_selector('#chat .bubble:has-text("greet")')
                if sandbox:
                    page.once("dialog", lambda confirm: confirm.accept())
                    page.fill("#run input", "python main.py")
                    page.click("#run button")
                    page.wait_for_selector('#console:has-text("python main.py")')
                    worker_once()
                    page.wait_for_selector(
                        '#console:has-text("Привет, Mango!")', timeout=18000
                    )
                    snap("terminal")
                act("usage")
                page.wait_for_selector('dialog:has-text("Облачные запросы")')
                act("aiActivity")
                page.wait_for_selector('dialog .entry:has-text("Завершено")')
                assert "Какие функции" not in page.locator("dialog").inner_text()
                act("close")
                text = page.input_value("#code").replace("Привет", "Здравствуй")
                page.fill("#code", text)
                act("save")
                page.wait_for_selector('.minor:has-text("Версия 2")')
                act("versions")
                act("timeline")
                page.click("dialog details summary")
                page.click('[data-delta="2"]')
                page.wait_for_selector("#deltas .entry")
                page.check("#hideIndent")
                page.click("#invertFile")
                page.wait_for_selector("pre.diff")
                act("close")
                act("versions")
                act("compare", "1")
                page.wait_for_selector("pre.diff")
                assert "изменится · 1" in page.inner_text("#diffTotals")
                snap("history")
                submit()
                page.wait_for_selector('.minor:has-text("Версия 3")')
                assert "Здравствуй" not in page.input_value("#code")
                act("members")
                page.fill("#dialogForm [name=name]", "nikita")
                page.click("#dialogForm button[type=submit]")
                page.wait_for_selector('.entry:has-text("nikita")')
                snap("members")
                # A different browser context must lose open dialogs, history and
                # source text on the first access check after removal.
                other = browser.new_page(viewport=dict(width=1440, height=940))
                other.set_default_timeout(8000)
                other.on("pageerror", lambda e: errors.append(str(e)))
                other.goto(url)
                other.fill("#login [name=name]", "nikita")
                other.fill("#login [name=password]", pw)
                other.click("#login button")
                other.wait_for_selector('#chat .bubble:has-text("greet")')
                other.click('[data-a="versions"]')
                other.click('[data-a="compare"][data-id="2"]')
                other.wait_for_selector('dialog pre:has-text("Здравствуй")')
                act("remove", "nikita")
                page.wait_for_selector('[data-a="remove"][data-id="nikita"]', state="detached")
                other.wait_for_selector(".empty", timeout=15000)
                assert not other.locator("#modal").text_content()
                assert not other.locator("#code, .bubble").count()
                assert other.evaluate("!project && !path && !historyRows.length && !modalAction")
                assert "Здравствуй" not in other.content()
                other.close()
                act("close")
                act("file", "settings.json")
                original = page.input_value("#code")
                page.fill("#code", "{}")
                page.keyboard.press("Alt+Shift+f")
                page.wait_for_selector('#notice:has-text("Сначала сохраните")')
                assert page.input_value("#code") == "{}"
                page.fill("#code", original)
                act("plugins")
                act("toggle", "json")
                page.wait_for_selector('dialog [data-id=json]:has-text("Включить")')
                act("close")
                page.focus("#code")
                page.keyboard.press("Alt+Shift+f")
                page.wait_for_selector('#notice:has-text("Включите")')
                act("plugins")
                act("toggle", "json")
                page.wait_for_selector('dialog [data-id=json]:has-text("Выключить")')
                act("close")
                act("tool", "json")
                page.wait_for_selector("pre.diff")
                act("close")
                assert page.input_value("#code") == original
                page.focus("#code")
                page.keyboard.press("Alt+Shift+f")
                page.wait_for_selector("pre.diff")
                assert page.input_value("#code") == original
                submit()
                page.wait_for_selector('.minor:has-text("Версия 4")')
                assert page.input_value("#code") != original
                act("file", "main.py")
                with page.expect_download() as dl:
                    act("export")
                assert dl.value.suggested_filename.endswith("v4.zip")
                act("new")
                page.fill("[name=title]", "Мой проект")
                submit()
                page.wait_for_selector('h1:has-text("Мой проект")')
                assert not page.locator(".bubble").count()
                # Synthetic editor, privacy, access and preview regressions.
                page.fill("#ask textarea", "draft A")
                act("file","README.md")
                page.fill("#ask textarea", "draft B")
                act("file","main.py")
                assert page.input_value("#ask textarea")=="draft A"
                page.fill("#ask textarea", "ghp_"+"x"*36)
                page.wait_for_selector("#secret:visible")
                assert page.locator("#ask button[type=submit]").is_disabled()
                page.fill("#ask textarea", "draft A")
                page.focus("#code")
                page.keyboard.press("Escape")
                page.keyboard.press("Tab")
                assert page.evaluate('document.activeElement.id!=="code"')
                page.focus(".tabs .selected")
                page.keyboard.press("ArrowRight")
                assert page.locator(".tabs .selected").get_attribute("aria-selected")=="true"
                act("file","main.py")
                page.fill("#code","def calc():")
                page.keyboard.press("End")
                page.keyboard.press("Enter")
                assert page.input_value("#code").endswith("\n    ")
                page.keyboard.type("return 1")
                block=page.input_value("#code")
                page.keyboard.press("Control+a")
                page.keyboard.press("Control+/")
                assert "# " in page.input_value("#code")
                page.keyboard.press("Control+/")
                assert page.input_value("#code")==block
                assert page.evaluate('endings("a\\nb","a\\r\\nc")==="a\\r\\nb"')
                assert page.evaluate('codeBlocks("```py\\na\\n```\\n```py\\nb\\n```")[1]==="b"')
                assert page.evaluate('!offer({answer:"```py\\na\\n```",rev:project.rev,status:"done",details:{truncated:true}})')
                act("save")
                page.wait_for_selector('.minor:has-text("Версия 2")')
                act("navigate")
                page.fill("#searchFiles","return")
                page.click("#matches [data-a=jump]")
                assert page.evaluate('document.querySelector("#code").selectionStart===16')
                act("navigate")
                act("checks")
                page.wait_for_selector('dialog:has-text("Замечаний нет")')
                act("schemas")
                page.click("#dialogForm [type=submit]")
                page.wait_for_selector('#dbResult:has-text("Прирост базы")')
                act("close")
                act("navigate")
                act("checks")
                act("explainPy")
                page.wait_for_selector('dialog:has-text("Эвристические подсказки")')
                act("close")
                act("settings")
                act("editSettings")
                page.fill('#dialogForm [name=title]',"Мой проект 2")
                submit()
                page.wait_for_selector('h1:has-text("Мой проект 2")')
                act("members")
                page.fill("#dialogForm [name=name]", "nikita")
                page.select_option("#dialogForm [name=role]", "edit")
                page.locator("#dialogForm details summary").click()
                page.uncheck("#dialogForm [name=shell]")
                page.click("#dialogForm button[type=submit]")
                page.wait_for_selector('.entry:has-text("nikita")')
                act("close")
                page.fill("#projectQuery", "умный")
                assert page.locator("aside [data-a=open]:visible").count()==1
                page.fill("#projectQuery","")
                act("settings")
                assert "доступно" in page.inner_text("#dialogForm")
                act("close")
                act("navigate")
                act("zoom","2")
                assert page.evaluate('getComputedStyle(document.querySelector(".nums")).lineHeight===getComputedStyle(document.querySelector("#code")).lineHeight')
                act("reading")
                assert not page.locator("aside").is_visible()
                act("navigate")
                act("reading")
                act("navigate")
                act("split")
                assert page.locator(".split pre").count()==2
                act("close")
                act("navigate")
                act("wrap")
                assert page.locator(".wrapped li").count()==2
                act("close")
                act("file","README.md")
                page.fill("#code","| A | B |\n|---|---|\n|1|2|\n<img src='https://invalid.invalid'>\n\t ")
                act("navigate")
                act("markdown")
                assert page.locator(".markdown td").count()==2
                assert not page.locator(".markdown img").count()
                act("close")
                act("navigate")
                act("invisible")
                assert "→" in page.inner_text("#dialogForm") and "·" in page.inner_text("#dialogForm")
                act("close")
                page.once("dialog", lambda d:d.accept())
                act("file","main.py")
                act("navigate")
                act("back")
                assert page.locator(".tabs .selected").get_attribute("data-id")=="README.md"
                act("navigate")
                act("forward")
                assert page.locator(".tabs .selected").get_attribute("data-id")=="main.py"
                assert page.evaluate('byteSize("я")===2')
                assert page.evaluate('quotaClock().includes("ч")')
                page.fill("#ask textarea","find-this")
                page.click("#ask button")
                page.wait_for_selector('#chat .bubble:has-text("find-this")')
                act("file","README.md")
                act("history")
                page.fill("#historySearch","find-this")
                assert "main.py" in page.inner_text("#historyList")
                act("close")
                act("file","main.py")
                page.evaluate("""() => {
                     const form=document.querySelector("#ask");
                     const previous=window.fetch;
                     window.fetch=async (...args)=> {
                         if(String(args[0]).endsWith("/ask")) await new Promise(resolve=>setTimeout(resolve,450));
                         return previous(...args);
                     };
                     form.elements.question.value="first";
                     form.requestSubmit();
                     form.elements.question.value="second";
                     form.elements.question.dispatchEvent(new Event("input"));
                     window.fetch=previous;
                 }""")
                page.wait_for_selector('#chat .bubble:has-text("first")')
                assert page.input_value("#ask textarea")=="second"
                page.evaluate('historyRows[0].status="running"')
                page.once("dialog",lambda d:d.dismiss())
                assert not page.evaluate('allowSave()')
                page.evaluate('historyRows[0].status="done"')
                page.evaluate('historyRows[0].answer="TODO contact@example.org source-missing.py";renderJobs()')
                act("advice",page.evaluate('historyRows[0].id'))
                page.wait_for_selector("#adviceText")
                assert page.input_value("#missingPath")=="source-missing.py"
                page.fill("#repro","call foo(123)")
                page.fill("#actual","ValueError demo@example.org")
                page.click("#reportIssue")
                page.wait_for_selector('dialog pre:has-text("ValueError [email]")')
                assert "demo@example.org" not in page.inner_text("dialog")
                act("close")
                act("advice",page.evaluate('historyRows[0].id'))
                page.click("#publishAnswer")
                page.wait_for_selector('dialog pre:has-text("[email]")')
                assert "contact@example.org" not in page.inner_text("dialog")
                act("close")
                page.evaluate('''() => {const j=historyRows[0];j.answer="```py\\nx=1\\n```\\n```py\\nx=2\\n```";modelProposal(j)}''')
                page.select_option("#which","2")
                assert page.input_value('#dialogForm textarea')=="x=2"
                page.fill('#dialogForm textarea',"x=3")
                page.click('#dialogForm [type=submit]')
                page.wait_for_selector('pre.diff:has-text("x=3")')
                act("close")
                print("PASS project search, Markdown, history search, tabs, reading, zoom, drafts, proposal editing")
                if not sandbox:
                    announce("browser-preview")
                    act("reload")
                    page.wait_for_selector('#ask option:has-text("browser-preview")',state="attached")
                    page.select_option("#ask select","claude")
                    page.fill("#ask textarea", "draft A contact@example.org")
                    act("context")
                    assert page.is_checked('#dialogForm [name=mask]')
                    page.uncheck('#dialogForm input[value="main.py"]')
                    page.check('#dialogForm input[value="README.md"]')
                    page.check('#dialogForm input[name=alias]')
                    with page.expect_response("**/preview") as result:
                        page.click("#dialogForm [type=submit]")
                    options = result.value.request.post_data_json
                    assert options["recipient"] == "Anthropic" and options["mask"]
                    assert options["model"] == "browser-preview"
                    page.wait_for_selector('#preview:has-text("sample.md")')
                    assert [f["path"] for f in json.loads(page.inner_text("#preview").split("\n", 1)[1])["attachments"]] == ["sample.md"]
                    assert "return 1" not in page.inner_text("#preview")
                    assert "contact@example.org" not in page.inner_text("#preview")
                    assert "Anthropic" in page.inner_text("#dialogForm")
                    # Revoking the recipient after preview must block delivery.
                    outgoing = []

                    def intercept(route):
                        outgoing.append(route.request.post_data_json)
                        route.fulfill(status=409, json={"detail": "Тестовая остановка"})

                    page.route("**/ask", intercept)
                    page.evaluate("me.recipients.claude = 'Changed'")
                    page.click("#dialogForm [type=submit]")
                    page.wait_for_selector('#dialogForm [role=alert]:has-text("Выбор изменился")')
                    assert not outgoing
                    page.evaluate("me.recipients.claude = 'Anthropic'")
                    act("close")
                    act("context")
                    page.uncheck('#dialogForm [name=mask]')
                    with page.expect_response("**/preview") as result:
                        page.click("#dialogForm [type=submit]")
                    page.wait_for_selector('#preview:has-text("contact@example.org")')
                    submit()
                    page.wait_for_selector('#notice:has-text("Тестовая остановка")')
                    page.unroute("**/ask", intercept)
                    sent, = outgoing
                    assert not sent["mask"] and sent["previewHash"] == result.value.json()["hash"]
                    assert sent["recipient"] == "Anthropic" and sent["model"] == "browser-preview"
                    assert len(sent["requestId"]) == 32
                print("PASS editor, private drafts, keys, proposal guard, navigation, checks, settings, consent preview")
                for w in (320, 360, 390, 430, 710, 768, 820, 1024, 1280, 1440):
                    page.set_viewport_size(dict(width=w, height=844))
                    assert page.evaluate(
                        'document.documentElement.scrollWidth<=innerWidth && document.querySelector(".center").scrollWidth<=innerWidth'
                    ), w
                page.set_viewport_size(dict(width=390, height=844))
                snap("mobile")
                # Return controlled job transitions through the normal polling path.
                jobs = page.evaluate("historyRows")
                sample = jobs[0]
                shell = page.locator('.mobiletabs [data-id=shell] .job-status')
                chat = page.locator('.mobiletabs [data-id=chat] .job-status')
                page.route("**/jobs?known=*", lambda route: route.fulfill(json=jobs))
                jobs.insert(0, dict(sample, id="cmd", kind="shell", path="README.md",
                                    prompt="python main.py", status="queued", answer="", ahead=0))
                page.focus("#code")
                page.keyboard.press("Control+a")
                page.evaluate("refreshJobs()")
                assert shell.text_content() == "В очереди"
                assert not chat.text_content()
                jobs[0]["status"] = "running"
                page.evaluate("refreshJobs()")
                assert shell.text_content() == "Выполняется"
                jobs[0]["status"] = "done"
                jobs.insert(0, dict(sample, id="other", path="README.md", status="running"))
                page.evaluate("refreshJobs()")
                assert shell.text_content() == "Завершено"
                assert not chat.text_content()
                jobs[0]["status"] = "done"
                jobs.insert(0, dict(sample, id="here", path="main.py", status="running"))
                page.evaluate("refreshJobs()")
                assert chat.text_content() == "Выполняется"
                jobs[0]["status"] = "failed"
                page.evaluate("refreshJobs()")
                assert chat.text_content() == "Ошибка"
                assert page.evaluate("""() => {
                    const c = document.activeElement;
                    return c.id === 'code' && c.selectionEnd === c.value.length;
                }""")
                snap("mobile-jobs")
                for w in (320, 390, 760):
                    page.set_viewport_size(dict(width=w, height=844))
                    page.evaluate("notice('Сообщение'.repeat(100))")
                    box = page.locator("#notice").bounding_box()
                    panel = page.locator(".mobiletabs").bounding_box()
                    assert box["y"] + box["height"] < panel["y"]
                    assert page.evaluate("document.querySelector('#notice').scrollWidth <= innerWidth")
                page.set_viewport_size(dict(width=390, height=844))
                act("navigate")
                act("reading")
                page.evaluate("notice('Рабочая копия сохранена')")
                box = page.locator("#notice").bounding_box()
                assert not page.locator(".mobiletabs").is_visible()
                assert box["y"] + box["height"] > 810
                act("navigate")
                act("reading")
                act("tab", "shell")
                assert not shell.text_content() and chat.text_content() == "Ошибка"
                act("tab", "chat")
                assert not chat.text_content()
                page.unroute("**/jobs?known=*")
                page.evaluate("refreshJobs()")
                page.wait_for_selector("#ask:visible")
                snap("mobile-chat")
                # The editor scenarios changed main.py. Start with a fresh template
                # to check the entire unmodified file and its exact version.
                announce("demo-model")
                act("menu")
                act("new")
                page.fill("#dialogForm [name=title]", "Проверка отправки")
                submit()
                page.wait_for_selector('h1:has-text("Проверка отправки")')
                act("tab", "chat")
                page.wait_for_selector('#ask option:has-text("demo-model")', state="attached")
                requests = []

                def stale(route):
                    requests.append(route.request.post_data_json)
                    route.fulfill(status=409, json={"detail": "Модель изменилась"})

                page.route("**/ask", stale)
                page.select_option("#ask select", "claude")
                question = "Проверь <выбор>\nanna@example.org"
                page.fill("#ask textarea", question)
                page.click("#ask button")
                page.click("dialog summary")
                preview = page.locator("#modal").inner_text()
                for value in ("Anthropic", "demo-model", "main.py", "версия 1", "greet", "[email]"):
                    assert value in preview, value
                assert "anna@example.org" not in preview
                page.uncheck("#maskContacts")
                assert question in page.locator("#sendQuestion").text_content()
                act("close")
                assert not requests
                page.click("#ask button")
                submit()
                page.wait_for_selector('#notice:has-text("Модель изменилась")')
                assert len(requests) == 1 and len(requests[0].pop("preview_digest")) == 64
                assert len(requests[0].pop("requestId")) == 32
                assert requests == [dict(provider="claude", question=question, path="main.py",
                                         rev=1, confirm=True, model="demo-model", recipient="Anthropic",
                                         mask_contacts=True)]
                assert page.input_value("#ask textarea") == question
                act("tab", "source")
                act("add")
                page.fill("#dialogForm [name=name]", "Конфиденциально/отчёт.txt")
                submit()
                act("tab", "chat")
                page.wait_for_selector('#ask:has-text("только локальный анализ")')
                assert page.locator("#ask option").all_text_contents() == ["Локальный анализ"]
                assert len(requests) == 1
                page.unroute("**/ask", stale)
                act("tab", "source")
                act("file", "main.py")
                act("tab", "chat")
                print("PASS ZIP import, GitHub validation, JSON shortcut, Ctrl+P, mobile job status and notices")
                if not sandbox:
                    announce("browser-a")
                    for shown, status in (("browser-a", 409), ("browser-b", 200)):
                        act("reload")
                        page.wait_for_selector(
                            f'#ask option:has-text("{shown}")', state="attached"
                        )
                        page.select_option("#ask select", "claude")
                        page.fill("#ask textarea", "Вопрос")
                        act("context")
                        assert not page.locator('#dialogForm input[value="Конфиденциально/отчёт.txt"]').count()
                        act("close")
                        page.click("#ask button")
                        page.wait_for_selector("#maskContacts")
                        assert page.is_checked("#maskContacts")
                        assert shown in page.inner_text("#dialogForm")
                        if status == 409:
                            # The worker changes its model after the preview.
                            announce("browser-b")
                        with page.expect_response("**/ask") as sent:
                            submit()
                        posted = sent.value.request.post_data_json
                        assert posted["model"] == shown and posted["recipient"] == "Anthropic"
                        assert posted["mask_contacts"] and len(posted["preview_digest"]) == 64
                        assert len(posted["requestId"]) == 32
                        assert sent.value.status == status
                        if status == 409:
                            page.wait_for_selector("#notice:visible")
                            assert page.input_value("#ask textarea") == "Вопрос"
                    page.wait_for_selector('#chat .bubble:has-text("browser-b")')
                    print("PASS stale model rejected, fresh consent queued")
                act("menu")
                act("logout")
                page.wait_for_selector("#login")
                assert not external, external
                assert not errors, errors
                print(
                    "PASS sign in, two projects, editor, permissions, assistant, tools, version restore, ZIP, logout, 10 widths"
                )
            except Exception:
                print(errors)
                snap("error")
                print(page.locator("body").inner_text()[-500:])
                raise
    finally:
        proc.terminate()
        proc.wait(timeout=10)
