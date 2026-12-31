"""Exercise editor gestures and live regions without depending on OS dictation."""

import os
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
with sync_playwright() as browser:
    engine = browser.chromium.launch(executable_path=os.getenv("CHROMIUM"))
    page = engine.new_page(viewport={"width": 375, "height": 740}, has_touch=True)
    page.route(
        "http://workspace.test/**",
        lambda route: route.fulfill(
            content_type="text/html",
            body='<div class="code"><textarea id="code"></textarea></div><div class="foot"></div>',
        ),
    )
    page.goto("http://workspace.test/check")
    page.add_script_tag(path=root / "public/desk.js")
    page.add_style_tag(path=root / "public/style.css")
    page.evaluate(r"""
        window.me={user:'local'}; window.$=s=>document.querySelector(s);
        window.code=$("#code");
        code.value="func(\n    datum,\n    b\n)";
        localStorage.setItem("keys-localhand","1");
        localStorage.setItem("keys-localspeak","1");
        editorAid();
        code.focus();
        code.setSelectionRange(13,13);
        code.dispatchEvent(new PointerEvent("pointermove",{pointerType:"touch",buttons:1}));
    """)
    assert "dat│um" in page.inner_text(".codeHint")
    assert page.locator(".srOnly").inner_text() == "Отступ 4"
    assert page.locator(".srOnly").get_attribute("aria-live") == "polite"
    assert page.evaluate("getComputedStyle($('.foot')).flexDirection") == "row-reverse"
    page.evaluate("""code.setSelectionRange(code.value.length,code.value.length);
        code.dispatchEvent(new PointerEvent("pointerup",{pointerType:"touch"}))""")
    assert page.locator(".codeHint").inner_text() == "1 · func("
    assert page.locator(".srOnly").inner_text() == "Отступ 0"
    page.evaluate("""
        code.value='0123456789abcdefghijklmnopqrstuvwxyz';
        code.style.height='200px';code.style.width='330px';
        code.setSelectionRange(0,0);
    """)
    box = page.locator("#code").bounding_box()
    x, y = box["x"], box["y"]
    page.mouse.move(x + 20, y + 30)
    page.mouse.down()
    page.mouse.move(x + 128, y + 30, steps=5)
    page.wait_for_function("code.selectionEnd > 8")
    page.wait_for_function("""() => {
        const n=code.selectionEnd, tip=$('.codeHint');
        return tip.textContent.includes(code.value.slice(n-4,n)+'│'+code.value.slice(n,n+4));
    }""")
    first = page.locator(".codeHint").bounding_box()
    assert first["y"] > y + 30
    page.mouse.move(x + 218, y + 30)
    second = page.locator(".codeHint").bounding_box()
    assert second["x"] > first["x"] and second["x"] + second["width"] <= 375
    page.mouse.move(x + 20, y + 220)
    page.mouse.up()
    assert page.locator(".codeHint").is_hidden()
    session = page.context.new_cdp_session(page)

    def touch(kind, points):
        session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", [{"x": x + 84, "y": y + 34}])
    page.wait_for_selector(".codeHint.drag")
    touch("touchEnd", [])
    page.wait_for_selector(".codeHint.drag", state="detached")
    print("PASS touch event, loupe, bracket hint, left-hand controls and live region")
    engine.close()
