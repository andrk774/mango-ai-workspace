"""Offline UI checks invoked by browser.py on its disposable project."""


def verify_ui(page, act):
    page.evaluate(r"""()=>{
      const need=(ok,msg)=>{if(!ok)throw Error(msg)};
      const grid=csvRows('id;name;price\n1;"abc\ndef";1,25\n2;;1,30\n2;NA;1,45\n4;z\n',";");
      need(grid.length===5&&grid[1][1]==="abc\ndef","quoted CSV");
      const report=auditTable(grid,",",{price:[1,1.33]},"id");
      need(report.empty===1&&report.missing===1&&report.objects===null,"counts");
      need(report.warnings.length===4&&!JSON.stringify(report.sample).includes("abc")&&report.sample[4].length===2,"shape");
      need(!auditTable([["id","id"],["1","2"]],".",{},"").objects,"duplicate fields");
      need(detectSeparator("a;b\n1;2").key===";","delimiter");
      let rejected=false;
      try{detectSeparator("a;b,c\n1;2,3")}catch{rejected=true}
      need(rejected,"ambiguous delimiter");
      const md=markdown("a\\|b|c\n---|---\n1|2\n~~~~\n~~~\n \n~~~~\n5. x\n\x60**note**\x60\n[^lost]\n[^extra]: a");
      need(md.includes("<th>a|b</th>")&&md.includes("<code>~~~\n </code>")&&md.includes('start="5"')&&md.includes("<code>**note**</code>")&&md.includes("Нет пояснения")&&md.includes("не используется"),"markdown");
      need(describeCode("loadUserID == x",true,false).includes("load User ID")&&describeCode("x=2",true,false).includes("присваивание"),"reader");
      need(scopes(["def f():","  if x:","    for i in y:","      pass"],3).length===3,"scopes");
      need(findEnclosing("ба́!",0,1)[1]===3,"grapheme");
      const trace='File "/job/a/parser.py", line 2, in run\n';
      const result=traceFrames(trace.repeat(5)+'File "/job/b/parser.py", line 2, in debug\nKeyError: "x"',
        {"a/parser.py":"def run():\n  return 1","b/parser.py":"def debug():\n  return 2"},
        {"a/parser.py":"# intro\ndef run():\n  return 3"});
      need(result.frames[0].count===5&&result.frames[0].now==="  return 3"&&result.frames[1].source==="  return 2"&&result.hint&&result.truncated,"trace");
      const junit='<testsuite revision="a" tests="3"><testcase name="a" time="-1"><error/></testcase><testcase name="a" time="Infinity"><flakyFailure/></testcase></testsuite>';
      const xml=compareJUnit(junit,junit);
      need(xml.includes("найдено 2")&&xml.includes("Неоднозначное сопоставление · 1")&&xml.includes("Без замера 2")&&xml.includes("дополнительных попыток 1")&&xml.includes("подготовки · 1"),"JUnit");
      rejected=false;
      try{compareJUnit(junit,junit.replace('revision="a"','revision="b"'))}catch{rejected=true}
      need(rejected,"revision confirmation");
      const cases={language:"Python",version:"3.12",goal:"test",rules:"a",glossary:'[{"term":"hide","meaning":"no"},{"term":"show","meaning":"yes","include":true}]',examples:'[{"input":1,"output":2}]'};
      const prompt=compileBrief(cases);
      need(prompt.includes("3.12")&&prompt.includes("show")&&!prompt.includes("hide"),"glossary");
      for(const examples of [[{input:1}],[{input:1,output:2},{input:1,output:3}]]){
        rejected=false;
        try{compileBrief({...cases,examples:JSON.stringify(examples)})}catch{rejected=true}
        need(rejected,"examples must be consistent");
      }
      const sample={...TutorKit.sample,source:"x\n---\ny",allowed:"1",steps:"1 | A | first\n2 | B | line",answers:'json:'+JSON.stringify(["a\n---\ny","b\n---\ny"])};
      need(TutorKit.lesson(JSON.parse(JSON.stringify(sample))).answers.length===2,"lesson roundtrip");
    }""")
    page.evaluate(r"""async()=>{
      await resumeWorkspace();
      if(!interfaceReady)throw Error("resume");
      const code=document.querySelector("#code"),source=code.value;
      code.value+="patch";
      offerUpgrade({waiting:{postMessage(){throw Error("dirty update")}}});
      document.querySelector("#updateApp").click();
      if(!dirty())throw Error("draft lost");
      document.querySelector("#updateApp").remove();
      code.value=source;
      const badge=document.querySelector("#notice");
      badge.hidden=true;
    }""")
    page.evaluate(r"""async()=>{
      const need=(value,text)=>{if(!value)throw Error(text)};
      const parts=[1,2,4].map(i=>'<testsuite worker="'+i+'" build="a" revision="b" environment="os'+i+'"><testcase name="test'+i+'" time="'+i+'"/></testsuite>');
      const report=junitMatrix(parts,4);
      need(report.missing.join()==="3"&&report.slowest===4&&report.wait.at(-1).seconds===3&&report.grid[1][2]==="—","joint JUnit");
      need(compareJUnit(parts[0],'<testsuite><error message="private"/><testcase name="x"><skipped/></testcase></testsuite>').includes("Сбои подготовки набора · 1"),"setup");
      need(protectedChanges("def f():\n  return 1","def f():\n  return 2","f").join()==="f","frozen functions");
      const scene={up:false,reserveActive:false,stable:10,hold:20,paid:42};
      const trial=RouterLog.difference({a:{selected:true,policy:"always",limit:42},b:{selected:true,policy:"cap",limit:42},samples:[{...scene,up:true},scene]});
      need(trial.length===1&&trial[0].row===2&&trial[0].b==="deny","failover");
      const ready=RouterLog.parse('{"time":10,"freeKiB":2,"path":"main","ifIndex":2,"rx":2,"tx":2}');
      need(ready.missing.length===0,"avoid duplicate requests");
      const code=$("#code"),old=code.value;
      let copied;
      const perms=Object.getOwnPropertyDescriptor(navigator,"clipboard");
      Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async text=>{copied=text}}});
      try{
        code.value="same\nsame\n- [ ] check\n~~~\n  x\n\n  y\n~~~";
        renderMarkdown(code);
        document.querySelector("[data-copy-block]").click();
        need(copied==="  x\n\n  y","preserve code");
        document.querySelector("[data-step]").click();
        renderMarkdown(code);
        need(document.querySelector("[data-step]").checked,"progress");
        document.querySelector("[data-line='2']").click();
        need(code.selectionStart===5,"paragraph source");
        code.value=old;
        focusReader();const text=$("#focusedRows").textContent;
        $("#readerStart").value=2;$("#readerStart").oninput();
        need($("#focusedRows").textContent===text&&$("#focusedRows .mutedLine")&&$("#facePreview").textContent.includes("0 O"),"focus");
        modal.close();
        singleSwitch();
        need($("#switchList").children.length>=3&&document.activeElement===$("#switchList button"),"scan");
        modal.close();
        tutorPanel();
        $("#tPredict").value="wrong";$("#tConfident").checked=true;$("#tForecast").click();
        need($("#tReviewForecast").textContent.includes("эталон")&&$("#tReviewForecast").textContent.includes("1"),"forecast");
        $("#tUseless").value=2;$("#tRemoveOne").click();
        need($("#tRemoved").textContent.includes("Верно"),"useless");
        $("#tDone0").checked=true;$("#tDone1").checked=true;$("#tGradeWork").click();
        need($("#tScore").textContent.includes("2 из 3"),"score");
        $("#tSwap").click();const first=$("#tPartner").textContent;$("#tSwap").click();
        need($("#tPartner").textContent!==first,"roles");
        $("#tCounter").value="0, 1";$("#tCheckCounter").click();
        need($("#tCounterView").textContent.includes("Ноль"),"counter");
        const submitted=JSON.stringify(TutorKit.shareCopy(TutorKit.lesson(),{variant:0}));
        for(let i=0;i<2;i++){$("#tImport").value=submitted;$("#tCompare").click()}
        need($("#modal [role=alert]").textContent.includes("уже загружен"),"duplication");
        const savePrint=window.print;
        let printed;
        window.print=()=>{printed=$("#tPrintSheet").textContent};
        $("#tPrint").click();need(printed.includes("Заметки"),"print worksheet");
        $("#tPrintKey").click();need(!printed.includes("Заметки")&&printed.includes(TutorKit.lesson().answers[0]),"print key");
        window.print=savePrint;
        modal.close();
        traceDialog();
        const form=$("#dialogForm");
        form.elements.stack.value='Traceback (most recent call last):\n +-+----- 1 -----\n File "/job/main.py", line 1, in first\n    def greet\n    ~~~^^^^\n +----- 2 -----\n File "/job/main.py", line 3, in second';
        form.elements.other.value='File "/job/main.py", line 1, in first\n File "/job/main.py", line 2, in third';
        await modalAction(Object.fromEntries(new FormData(form)));
        need($("#traceResult").textContent.includes("Ветвь 2")&&$("#traceResult mark")&&$("#traceResult").textContent.includes("second / third"),"trace groups");
        $("#traceResult button").click();
        need(copied==="first\nsecond","trace export");
        modal.close();
      } finally{
        if(perms)Object.defineProperty(navigator,"clipboard",perms);
        else delete navigator.clipboard;
        code.value=old;code.setSelectionRange(0,0);sync();
      }
    }""")
    page.evaluate("schemaDialog()")
    page.fill("[name=example]", '{"before":[{"id":"secret text"}],"after":[{"id":1}]}')
    page.click("#dialogForm [type=submit]")
    with page.expect_download() as download:
        page.click("#dbSample")
    assert download.value.path().read_text() == '[{"row":1,"field":"id"}]'
    act("close")

    act("navigate")
    act("routerHistory")
    page.fill(
        "[name=journal]",
        "\n".join(
            [
                '{"time":16000,"path":"main","rx":0,"tx":0,"freeKiB":32,"device":"<button>10.0.0.1</button>"}',
                '{"time":16120,"path":"none","rx":5,"tx":9,"freeKiB":32,"uptime":300,"ifIndex":5}',
                '{"time":16180,"path":"mystery","rx":8,"tx":11,"freeKiB":30}',
                '{"Complete":false,"MissingSeconds":60,"PartialTail":false}',
            ]
        ),
    )
    page.fill(
        "[name=second]",
        '{"time":16000,"path":"reserve","rx":0,"tx":0,"freeKiB":32,"bench":"example"}',
    )
    page.click("#dialogForm [type=submit]")
    page.wait_for_selector("#watchView td")
    result = page.locator("#watchView").inner_text()
    assert (
        "Исчезли поля" in result
        and "ifIndex" in result
        and "пробелы" in result
        and "код неизвестен" in result
        and "Индекс неизвестен" in result
    )
    assert "10.0.0.1" in result
    assert page.locator("#watchView td button").count() == 3
    page.click("#watchView tr:nth-child(2) button")
    assert "16120" in page.evaluate(
        "()=>{const f=document.querySelector('[name=journal]');return f.value.slice(f.selectionStart,f.selectionEnd)}"
    )
    page.fill("#watchView input", "120")
    page.click("#watchView button:has-text('Проверить ответ')")
    assert page.locator("#watchView output").inner_text() == "Верно"
    with page.expect_download() as event:
        page.click("#watchView button:has-text('Скачать')")
    text = event.value.path().read_text()
    assert "10.0.0.1" not in text and "16000" not in text and '"from": 60' in text
    act("close")
    act("navigate")
    act("taskBrief")
    page.fill("[name=goal]", "Проверить функцию")
    page.fill("[name=examples]", '[{"input":"hidden-example","output":1}]')
    page.fill("[name=rules]", "runtime\n32 MiB")
    page.click("#briefSave")
    act("close")
    act("navigate")
    act("taskBrief")
    assert page.input_value("[name=goal]") == "Проверить функцию"
    assert page.input_value("[name=examples]") == "[]"
    page.fill("[name=rules]", "runtime\n128 MiB")
    assert page.locator("#briefChanges mark").all_text_contents() == [
        "Строка 2 · 32 MiB → 128 MiB"
    ]
    act("close")
    exercise_reader(page, act)
    exercise_resume(page, act)
    print(
        "PASS Workspace 2 · Router privacy, trace, CSV, JUnit, Markdown, reading, prompts, tutor"
    )


def exercise_reader(page, act):
    page.evaluate(r"""()=>{
      tutorPanel();
      $("#tDraft").value="первая правка";
      $("#tShare").checked=true;
      $("#tPause").click();
      modal.close();
      tutorPanel();
      $("#ttitle").value="Новое условие";
      $("#tCreate").click();
    }""")
    confirmations = []

    def answer(dialog):
        confirmations.append(dialog.message)
        if len(confirmations) == 1:
            dialog.dismiss()
        else:
            dialog.accept()

    page.on("dialog", answer)
    page.evaluate('$("#tResume").click()')
    assert page.locator("#tTitle").text_content() == "Новое условие"
    page.evaluate('$("#tResume").click()')
    assert len(confirmations) == 2 and "отдельно" in confirmations[1]
    assert page.input_value("#tDraft") == "первая правка" and not page.is_checked(
        "#tShare"
    )
    page.evaluate('$("#tForget").click()')
    assert page.is_disabled("#tResume")
    page.remove_listener("dialog", answer)
    act("close")

    page.evaluate("reportsDialog()")
    xml = '<testsuite name="Компонент"><error message="SECRET"/><testcase classname="mod" name="skip"><skipped/></testcase><testcase classname="core" name="test"><failure>SECRET</failure></testcase></testsuite>'
    for name in ("baseline", "current"):
        page.set_input_files(
            "[name=" + name + "]",
            {"name": "unit.xml", "mimeType": "application/xml", "buffer": xml.encode()},
        )
    page.click("#dialogForm [type=submit]")
    page.wait_for_selector("#resultsJUnit button")
    page.evaluate(r"""async()=>{
      let text;
      Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async t=>{text=t}}});
      try{
        await $("#resultsJUnit button").onclick();
        for(const key of ["Компонент","mod · skip","core · test"])
          if(!text.includes(key)||text.includes("SECRET"))throw Error("JUnit summary");
      }finally{delete navigator.clipboard}
    }""")
    act("close")

    page.evaluate("localTable()")
    page.fill("[name=source]", "id,val\n" + "\n".join(f"{n},a" for n in range(100)))
    page.click("#dialogForm [type=submit]")
    assert page.evaluate("""()=>{
      const div=$("#tableResult .readTable");
      div.scrollTop=div.scrollHeight;
      return div.scrollTop>0 && Math.abs($(".controlRecord td").getBoundingClientRect().top-div.getBoundingClientRect().top)<3;
    }""")
    act("close")
    page.emulate_media(forced_colors="active")
    act("navigate")
    word = page.evaluate("$('#code').value.trim().split(/\\s+/)[0]")
    page.fill("#searchFiles", word)
    assert page.evaluate("""()=>{
      const pick=getComputedStyle($('#matches [aria-selected="true"]')),hit=getComputedStyle($("#matches mark"));
      return pick.outlineStyle==="double"&&hit.outlineStyle==="solid";
    }""")
    act("close")
    page.emulate_media(forced_colors="none")
    size = page.viewport_size
    page.set_viewport_size({"width": 320, "height": 700})
    page.evaluate(r"""()=>{
      const code=$("#code"),original=code.value;
      try{
        code.value="x".repeat(260)+"\ny";
        focusReader();
        const rows=document.querySelectorAll("#focusedRows li");
        if(rows.length!==2||rows[0].clientHeight<=rows[1].clientHeight)throw Error("wrap");
        modal.close();
        code.value="# Заголовок\nПервый абзац\n5. Проверить\nkey|value\n---|---\nid|"+"a".repeat(150)+"\nВторой абзац";
        renderMarkdown(code);
      }finally{code.value=original}
    }""")
    assert page.evaluate("""()=>{
      const t=$(".markdown .readTable");
      return t.scrollWidth>t.clientWidth && $(".markdown ol").start===5 &&
        Array.from(document.querySelectorAll(".markdown p")).every(p=>p.getBoundingClientRect().right<=innerWidth&&p.getBoundingClientRect().left>=0);
    }""")
    page.emulate_media(media="print")
    assert page.evaluate("""()=>{
      const h=$(".markdown h1");
      return getComputedStyle(h).breakAfter==="avoid" && h.nextElementSibling.matches("p") && getComputedStyle($("#printArticle")).display==="none";
    }""")
    page.emulate_media(media="screen")
    page.set_viewport_size(size)
    act("close")


def exercise_resume(page, act):
    assert "Учебный класс" in page.locator(".me").inner_text()
    assert page.evaluate("document.fonts.status") == "loaded"
    page.evaluate('act("sessions")')
    assert "закладку" in page.locator("#installStatus").inner_text()
    act("close")
    page.evaluate(r"""async()=>{
      const need=(x,key)=>{if(!x)throw Error(key)};
      const native=window.fetch;
      try{
        window.fetch=async()=>new Response("{}",{status:503,headers:{"Retry-After":"41"}});
        let error="";
        try{await api("/api/me")}catch(e){error=e.message}
        need(error.includes("через 41 с"),"retry");
        window.fetch=native;
        await proposal($("#code").value+"\n# sample");
        const btn=$("#dialogForm button[type=submit]");
        window.fetch=async(u,c)=>u==="/health"?new Response("{}",{headers:{"X-Mango-UI":"3"}}):native(u,c);
        const pending=resumeWorkspace();
        need(btn.disabled,"applying before resume");
        await pending;
        need(btn.disabled&&!interfaceReady,"outdated app");
        window.fetch=native;
        await resumeWorkspace();
        need(!btn.disabled&&interfaceReady,"resume unlocked");
        modal.close();
        $("#notice").hidden=true;
      }finally{window.fetch=native}
      const manifest=await (await fetch("/static/app.webmanifest")).json();
      const icon=manifest.icons.find(i=>i.purpose==="maskable");
      const img=new Image();
      img.src=icon.src;
      await img.decode();
      const canvas=document.createElement("canvas");
      canvas.width=canvas.height=240;
      const ctx=canvas.getContext("2d");ctx.drawImage(img,0,0,240,240);
      const pixels=ctx.getImageData(0,0,240,240).data;
      let symbol=0;
      for(let i=0;i<pixels.length;i+=4){
        if(pixels[i]===pixels[0]&&pixels[i+1]===pixels[1]&&pixels[i+2]===pixels[2])continue;
        symbol++;
        need(Math.hypot((i/4)%240-120,Math.floor(i/960)-120)<96,"safe zone");
      }
      need(symbol>1000,"maskable");
      await navigator.serviceWorker.ready;
    }""")

    def eventually(ready):
        for _ in range(60):
            if page.evaluate(ready):
                return
            page.wait_for_timeout(100)
        raise AssertionError(ready)

    eventually("!!navigator.serviceWorker.controller")
    page.evaluate('act("tab","chat")')
    callback = page.context.new_page()
    try:
        page.context.set_offline(True)
        eventually('returnPoint?.section==="chat"')
        page.evaluate('act("tab","source")')
        callback.goto(page.url)
        assert "Нет связи с сервером" in callback.title() + " " + callback.inner_text(
            "body"
        )
        assert "Умный дом" not in callback.content()
    finally:
        page.context.set_offline(False)
        callback.close()
    eventually('tab==="chat" && interfaceReady')
    page.evaluate('act("tab","source")')
