"""Страница панели Delphi — веб-интерфейс приложения.

Один HTML-документ без внешних ресурсов: стили и скрипт внутри.
Крупный шрифт переключается кнопкой (переменная ``--ui``), выбор
сохраняется в localStorage — как в игре «Выживание в Сибири».
"""

from __future__ import annotations

PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Delphi — панель движка</title>
<style>
:root{
  --ui:1;
  --bg:#101319; --panel:#181d26; --panel2:#1f2531; --line:#2c3442;
  --text:#e8edf4; --muted:#8f9cb0; --accent:#4da3ff; --accent2:#1f5f9e;
  --ok:#43c07f; --warn:#e6b455; --err:#ff6f6f;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
  font-family:"Segoe UI",Tahoma,Arial,sans-serif;font-size:calc(17px*var(--ui));line-height:1.5}
h1,h2,h3{margin:0 0 .4em}
button{font:inherit;cursor:pointer}
input,textarea,select{font:inherit;color:var(--text);background:var(--panel2);
  border:1px solid var(--line);border-radius:8px;padding:.5em .6em;width:100%}
textarea{resize:vertical;min-height:90px;font-family:Consolas,"Courier New",monospace;font-size:calc(14px*var(--ui))}
header{display:flex;align-items:center;gap:1em;padding:.7em 1.1em;background:var(--panel);
  border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5;flex-wrap:wrap}
header h1{font-size:1.35em;letter-spacing:.06em;margin:0}
header .sub{color:var(--muted);font-size:.85em}
.spacer{flex:1}
.btn{background:var(--panel2);color:var(--text);border:1px solid var(--line);
  border-radius:8px;padding:.45em .9em}
.btn:hover{border-color:var(--accent)}
.btn.primary{background:var(--accent2);border-color:var(--accent);font-weight:600}
.btn.primary:disabled{opacity:.45;cursor:not-allowed}
.layout{display:grid;grid-template-columns:minmax(330px,30%) 1fr;gap:1em;padding:1em;align-items:start}
@media (max-width:900px){.layout{grid-template-columns:1fr}}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:.9em;margin-bottom:1em}
.card h3{font-size:1em;color:var(--accent);text-transform:uppercase;letter-spacing:.05em}
.row{display:flex;gap:.6em;align-items:flex-end;flex-wrap:wrap;margin-bottom:.6em}
.row>div{flex:1 1 140px}
label{display:block;font-size:.82em;color:var(--muted);margin-bottom:.2em}
.chips{display:flex;gap:.4em;flex-wrap:wrap;margin:.2em 0 .8em}
.chip{border:1px solid var(--line);border-radius:999px;padding:.15em .7em;font-size:.8em;color:var(--muted)}
.chip.on{border-color:var(--ok);color:var(--ok)}
.tabs{display:flex;gap:.3em;flex-wrap:wrap;border-bottom:1px solid var(--line);margin-bottom:.8em}
.tab{background:none;border:none;color:var(--muted);padding:.5em .8em;border-bottom:2px solid transparent}
.tab.active{color:var(--text);border-bottom-color:var(--accent)}
pre.log{background:#0b0e13;border:1px solid var(--line);border-radius:8px;padding:.7em;
  min-height:320px;max-height:60vh;overflow:auto;white-space:pre-wrap;word-break:break-word;
  font-family:Consolas,"Courier New",monospace;font-size:calc(13px*var(--ui))}
table{border-collapse:collapse;width:100%;font-size:.9em}
th,td{border-bottom:1px solid var(--line);padding:.4em .5em;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600}
.badge{display:inline-block;border-radius:6px;padding:.05em .5em;font-size:.78em;border:1px solid var(--line)}
.pos{color:var(--ok)} .neg{color:var(--err)} .muted{color:var(--muted)}
.bridge{border:1px solid var(--warn);border-radius:10px;padding:.7em;margin-bottom:.8em}
.bridge h4{margin:0 0 .4em;color:var(--warn)}
.prompt{background:#0b0e13;border:1px solid var(--line);border-radius:8px;padding:.6em;
  max-height:260px;overflow:auto;white-space:pre-wrap;font-family:Consolas,monospace;
  font-size:calc(12px*var(--ui));margin-bottom:.5em}
.md h2{font-size:1.15em;color:var(--accent);margin-top:1em}
.md h3{font-size:1em;color:var(--text)}
.md blockquote{border-left:3px solid var(--accent2);margin:.5em 0;padding:.2em .8em;color:#cfd8e6}
.md ul{margin:.4em 0;padding-left:1.4em}
.md p{margin:.5em 0}
.status{font-size:.85em;color:var(--muted)}
.status b{color:var(--text)}
.err{color:var(--err)}
.ok{color:var(--ok)}
</style>
</head>
<body>
<header>
  <h1>DELPHI</h1>
  <div class="sub">движок синтетических популяций · панель управления</div>
  <div class="spacer"></div>
  <div class="status" id="hdr">…</div>
  <button class="btn" id="btnFont" title="Крупный шрифт">Крупный шрифт</button>
  <button class="btn" id="btnReload">Обновить</button>
  <button class="btn" id="btnStop" title="Остановить панель">Остановить</button>
</header>

<div class="layout">
  <div>
    <div class="card">
      <h3>Пайплайн</h3>
      <div class="chips" id="chips"></div>
      <div class="status" id="wsInfo"></div>
    </div>

    <div class="card">
      <h3>1 · Документ и граф</h3>
      <div class="row"><div>
        <label>Файл документа (в рабочей папке)</label>
        <input id="fDoc" value="document.txt">
      </div></div>
      <div class="row"><div>
        <label>Текст документа — вставь сюда и нажми «Сохранить текст»</label>
        <textarea id="tDoc" rows="4" placeholder="Новость, решение, протокол собрания…"></textarea>
      </div></div>
      <div class="row">
        <button class="btn" id="bSaveDoc">Сохранить текст</button>
        <button class="btn" id="bSaveQ">Сохранить вопросы</button>
      </div>
      <div class="row"><div>
        <label>Онлайн-разбор (LLM) или офлайн-эвристика</label>
        <select id="sOffline">
          <option value="0">Разбор через LLM (точнее)</option>
          <option value="1">Офлайн, без LLM (быстро)</option>
        </select>
      </div></div>
      <button class="btn primary" id="bBuild" style="width:100%">Построить граф знаний</button>
    </div>

    <div class="card">
      <h3>2 · Персоны</h3>
      <div class="row"><div>
        <label>Аудитория</label>
        <input id="fAudience" value="Жители малого города, 25–70 лет">
      </div></div>
      <div class="row"><div>
        <label>Сколько персон</label>
        <input id="fLimit" type="number" value="12" min="1" max="200">
      </div></div>
      <button class="btn primary" id="bPersonas" style="width:100%">Сгенерировать персон</button>
    </div>

    <div class="card">
      <h3>3 · Опрос панели</h3>
      <div class="row"><div>
        <label>Вопросы (JSON-массив)</label>
        <textarea id="tQuestions" rows="5"></textarea>
      </div></div>
      <div class="row"><div>
        <label>Сколько респондентов (пусто — все)</label>
        <input id="fN" type="number" placeholder="все" min="1">
      </div></div>
      <button class="btn primary" id="bSurvey" style="width:100%">Опросить панель</button>
    </div>

    <div class="card">
      <h3>4 · Соцсимуляция</h3>
      <div class="row"><div>
        <label>Тема обсуждения</label>
        <input id="fTopic" value="Повышение тарифа на воду на 14%">
      </div></div>
      <div class="row"><div>
        <label>Вопрос рынка</label>
        <input id="fMarket" placeholder="по умолчанию — тема">
      </div></div>
      <div class="row"><div>
        <label>Раундов</label>
        <input id="fRounds" type="number" value="3" min="1" max="20">
      </div></div>
      <button class="btn primary" id="bSim" style="width:100%">Прогнать симуляцию</button>
    </div>

    <div class="card">
      <h3>5 · Прогноз</h3>
      <div class="row"><div>
        <label>Вопрос «да / нет»</label>
        <input id="fPredict" value="Тариф на воду вырастет?">
      </div></div>
      <div class="row"><div>
        <label>Прямой шанс</label>
        <select id="fAsk">
          <option value="0" selected>Позиция персон, без вызова модели</option>
          <option value="1">Один вызов модели</option>
        </select>
      </div></div>
      <div class="row"><div>
        <label>Ветки «что если»</label>
        <select id="fForks">
          <option value="0" selected>Одна цена</option>
          <option value="1">Две ветки</option>
        </select>
      </div></div>
      <button class="btn primary" id="bForecast" style="width:100%">Собрать вероятность</button>
    </div>

    <div class="card">
      <h3>6 · Отчёт</h3>
      <div class="row"><div>
        <label>Цель отчёта</label>
        <input id="fGoal" value="Как реагируют жители и что это значит для устойчивости решения">
      </div></div>
      <div class="row"><div>
        <label>Заголовок</label>
        <input id="fTitle" value="Отчёт по симуляции">
      </div></div>
      <button class="btn primary" id="bReport" style="width:100%">Собрать отчёт</button>
    </div>

    <div class="card">
      <h3>7 · Интервью с агентом</h3>
      <div class="row"><div>
        <label>ID агента (пусто — первый из ленты)</label>
        <input id="fAgent" placeholder="p_...">
      </div></div>
      <div class="row"><div>
        <label>Вопрос</label>
        <input id="fQuestion" value="Что ты думаешь по основной теме?">
      </div></div>
      <button class="btn" id="bInterview" style="width:100%">Спросить агента</button>
    </div>
  </div>

  <div>
    <div class="card">
      <div class="tabs" id="tabs">
        <button class="tab active" data-tab="log">Лог</button>
        <button class="tab" data-tab="bridge">Мост оператора</button>
        <button class="tab" data-tab="graph">Граф</button>
        <button class="tab" data-tab="personas">Персоны</button>
        <button class="tab" data-tab="survey">Опрос</button>
        <button class="tab" data-tab="sim">Лента и рынок</button>
        <button class="tab" data-tab="forecast">Прогноз</button>
        <button class="tab" data-tab="report">Отчёт</button>
      </div>
      <div id="view"></div>
    </div>
  </div>
</div>

<script>
"use strict";
var tab = "log";
var seq = 0;
var busy = false;
var bridgeCache = [];

/* ── утилиты ─────────────────────────────────────────────────────────── */
function esc(s){
  return String(s == null ? "" : s)
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/"/g,"&quot;");
}
function api(path, opts){
  return fetch(path, opts).then(function(r){
    if(!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  });
}
function post(path, body){
  return api(path, {
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify(body || {})
  });
}
function inline(text){
  return esc(text)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}
function md(text){
  var lines = String(text || "").split("\n");
  var out = [], inQuote = false;
  for(var i=0;i<lines.length;i++){
    var l = lines[i];
    if(l.indexOf("> ") === 0){ inQuote = true; out.push("<blockquote>" + inline(l.slice(2)) + "</blockquote>"); continue; }
    if(inQuote && l.trim() === ""){ inQuote = false; continue; }
    if(inQuote){ out[out.length-1] = out[out.length-1].replace(/<\/blockquote>$/, " " + inline(l) + "</blockquote>"); continue; }
    if(/^###\s/.test(l)){ out.push("<h3>" + inline(l.replace(/^###\s+/,"")) + "</h3>"); continue; }
    if(/^##\s/.test(l)){ out.push("<h2>" + inline(l.replace(/^##\s+/,"")) + "</h2>"); continue; }
    if(/^#\s/.test(l)){ out.push("<h1>" + inline(l.replace(/^#\s+/,"")) + "</h1>"); continue; }
    if(/^[-*]\s/.test(l)){ out.push("<li>" + inline(l.replace(/^[-*]\s+/,"")) + "</li>"); continue; }
    out.push("<p>" + inline(l) + "</p>");
  }
  return '<div class="md">' + out.join("") + "</div>";
}
function toast(text, isErr){
  var el = document.getElementById("hdr");
  el.innerHTML = isErr ? '<span class="err">' + esc(text) + "</span>" : esc(text);
}

/* ── вкладки ─────────────────────────────────────────────────────────── */
function setTab(name){
  tab = name;
  var btns = document.querySelectorAll(".tab");
  for(var i=0;i<btns.length;i++){
    btns[i].className = (btns[i].getAttribute("data-tab") === name) ? "tab active" : "tab";
  }
  renderTab();
}
function renderTab(){
  var v = document.getElementById("view");
  if(tab === "log"){ v.innerHTML = '<pre class="log" id="logBox">загрузка…</pre>'; loadLog(true); return; }
  if(tab === "bridge"){ v.innerHTML = '<div class="status">загрузка очереди моста…</div>'; loadBridge(); return; }
  v.innerHTML = '<div class="status">загрузка…</div>';
  var kind = tab;
  api("/api/result?kind=" + kind).then(function(data){
    v.innerHTML = renderResult(kind, data);
  }).catch(function(e){ v.innerHTML = '<div class="err">' + esc(e.message) + "</div>"; });
}
function renderResult(kind, data){
  if(!data || !data.ok) return '<div class="err">Данных нет: ' + esc((data && data.error) || "неизвестно") + "</div>";
  var d = data.data;
  if(kind === "graph"){
    var st = d.stats || {};
    var rows = (d.entities || []).map(function(e){
      return "<tr><td>" + esc(e.name) + "</td><td class='muted'>" + esc(e.type) +
        "</td><td>" + esc(e.summary || "") + "</td><td class='muted'>" + esc(e.mentions) + "</td></tr>";
    }).join("");
    return "<div class='chips'><span class='chip on'>сущностей: " + esc(st.entities != null ? st.entities : (d.entities||[]).length) +
      "</span><span class='chip on'>связей: " + esc(st.edges != null ? st.edges : (d.edges||[]).length) + "</span></div>" +
      "<table><tr><th>Сущность</th><th>Тип</th><th>Описание</th><th>Упоминаний</th></tr>" + rows + "</table>";
  }
  if(kind === "personas"){
    var cards = (d.personas || []).map(function(p){
      var t = (p.traits || []).join(", ");
      return "<div class='card'><h3>" + esc(p.name) + "</h3>" +
        "<div class='muted'>" + esc(p.age || "") + " " + esc(p.gender || "") + " · " + esc(p.occupation || "") +
        " · " + esc(p.location || "") + "</div>" +
        "<div>" + esc(p.income_band || "") + (p.education ? " · " + esc(p.education) : "") + "</div>" +
        (t ? "<div class='muted'>Черты: " + esc(t) + "</div>" : "") +
        (p.communication_style ? "<div class='muted'>Стиль: " + esc(p.communication_style) + "</div>" : "") + "</div>";
    }).join("");
    return "<div class='chips'><span class='chip on'>персон: " + (d.personas||[]).length + "</span></div>" + cards;
  }
  if(kind === "survey"){
    var out = "";
    (d.results || []).forEach(function(r){
      var q = r.question || {};
      var sh = Object.keys(r.shares || {}).map(function(k){
        return "<tr><td>" + esc((q.option_texts || {})[k] || k) + "</td><td>" + (r.shares[k]*100).toFixed(1) + "%</td></tr>";
      }).join("");
      out += "<div class='card'><h3>" + esc(q.text || q.id) + "</h3>" +
        "<div class='muted'>n = " + esc(r.n_respondents) + " · режим " + esc(r.mode) + "</div>" +
        "<table>" + sh + "</table>";
      if(r.metrics) out += "<div class='muted' style='margin-top:.4em'>метрики: " + esc(JSON.stringify(r.metrics)) + "</div>";
      out += "</div>";
    });
    return out || "<div class='muted'>Опрос ещё не проводился.</div>";
  }
  if(kind === "sim"){
    var m = d.market || {};
    var bl = d.belief_summary || {};
    var posRows = Object.keys(bl).map(function(k){
      var b = bl[k];
      if(typeof b !== "object") return "";
      return "<tr><td>" + esc(k) + "</td><td>" + (b.mean != null ? b.mean.toFixed(3) : "") +
        "</td><td>" + (b.support != null ? (b.support*100).toFixed(0) + "%" : "") +
        "</td><td>" + (b.n != null ? b.n : "") + "</td></tr>";
    }).join("");
    var feed = (d.feed || []).map(function(it){
      var cls = it.stance > 0 ? "pos" : (it.stance < 0 ? "neg" : "muted");
      return "<tr><td class='muted'>" + esc(it.round) + "</td><td>" + esc(it.author) +
        "</td><td class='" + cls + "'>" + esc(it.stance) + "</td><td>" + esc(it.content) + "</td></tr>";
    }).join("");
    return "<div class='chips'>" +
      "<span class='chip on'>раундов: " + esc(d.rounds) + "</span>" +
      "<span class='chip on'>агентов: " + esc(d.agents) + "</span>" +
      "<span class='chip on'>постов: " + esc(d.items) + "</span>" +
      "<span class='chip on'>действий: " + esc(d.actions) + "</span>" +
      "<span class='chip'>цена YES: " + esc(m.price != null ? m.price.toFixed(3) : "—") + "</span></div>" +
      "<table><tr><th>Тема</th><th>Средняя позиция</th><th>Поддержка</th><th>n</th></tr>" + posRows + "</table>" +
      "<h3 style='margin-top:1em'>Лента</h3><table><tr><th>Р</th><th>Автор</th><th>Позиция</th><th>Пост</th></tr>" + feed + "</table>";
  }
  if(kind === "forecast"){
    var parts = d.parts || {};
    var weights = d.weights || {};
    var branches = ((d.swarm || {}).branches || []).map(function(b){
      return "<tr><td>" + esc(b.name) + "</td><td>" + esc(b.final_price) +
        "</td><td>" + esc(b.injection) + "</td></tr>";
    }).join("");
    return "<div class='chips'>" +
      "<span class='chip on'>вероятность: " + esc(d.probability) + "</span>" +
      "<span class='chip'>рынок " + esc(parts.market) + " × " + esc(weights.market != null ? weights.market : "—") + "</span>" +
      "<span class='chip'>панель " + esc(parts.panel != null ? parts.panel : "нет") + "</span>" +
      "<span class='chip'>прямой " + esc(parts.direct) + " · " + esc(d.direct_source) + "</span></div>" +
      "<div class='muted'>" + esc(d.question || "") + "</div>" +
      (d.direct_reason ? "<div class='muted'>" + esc(d.direct_reason) + "</div>" : "") +
      (branches ? "<table><tr><th>Ветка</th><th>Цена</th><th>Факт</th></tr>" + branches + "</table>" : "");
  }
  if(kind === "report"){
    return md(d.text || "");
  }
  return "<div class='muted'>—</div>";
}

/* ── лог ─────────────────────────────────────────────────────────────── */
function loadLog(reset){
  api("/api/log?since=" + seq).then(function(data){
    var box = document.getElementById("logBox");
    if(!box) return;
    if(reset){ box.textContent = ""; }
    if(data.lines && data.lines.length){
      box.textContent += data.lines.join("\n") + "\n";
      box.scrollTop = box.scrollHeight;
    }
    seq = data.seq;
  }).catch(function(){});
}

/* ── мост ────────────────────────────────────────────────────────────── */
function loadBridge(){
  api("/api/bridge").then(function(data){
    bridgeCache = data.requests || [];
    var v = document.getElementById("view");
    if(!bridgeCache.length){
      v.innerHTML = "<div class='status'>Очередь моста пуста — либо шаг не ждёт ответа оператора, " +
        "либо бэкенд работает не через мост.</div>";
      return;
    }
    var html = "";
    bridgeCache.forEach(function(r){
      html += "<div class='bridge'><h4>Запрос " + esc(r.id) + " · " + (r.items||[]).length + " промпт(ов)</h4>";
      (r.items||[]).forEach(function(it, i){
        html += "<div class='muted'>промпт " + (i+1) + (it.system ? " · system: " + esc(it.system) : "") + "</div>";
        html += "<div class='prompt'>" + esc(it.prompt) + "</div>";
      });
      html += "<div class='row'><div><label>Ответ оператора (по одному ответу на промпт, через ; или пустая строка)</label>" +
        "<textarea data-ans='" + esc(r.id) + "' rows='3' placeholder='{\"texts\": [\"...\"]}'></textarea></div></div>" +
        "<button class='btn primary' data-send='" + esc(r.id) + "'>Ответить движку</button></div>";
    });
    v.innerHTML = html;
  }).catch(function(e){
    document.getElementById("view").innerHTML = "<div class='err'>" + esc(e.message) + "</div>";
  });
}

/* ── шаги ────────────────────────────────────────────────────────────── */
function runStep(name, params){
  if(busy){ toast("Шаг уже выполняется — дождись конца", true); return; }
  busy = true;
  var btns = document.querySelectorAll(".btn.primary");
  for(var i=0;i<btns.length;i++) btns[i].disabled = true;
  setTab("log");
  post("/api/step", {step:name, params:params}).then(function(data){
    if(!data.ok){ toast(data.error || "не запустилось", true); busy = false; }
    else { toast("Шаг «" + name + "» запущен"); }
  }).catch(function(e){
    toast(e.message, true); busy = false;
  });
}
function val(id){ return (document.getElementById(id).value || "").trim(); }
function num(id){ var v = val(id); return v === "" ? null : Number(v); }

/* ── обновление состояния ────────────────────────────────────────────── */
function refresh(){
  api("/api/state").then(function(st){
    var chips = document.getElementById("chips");
    var names = {graph:"Граф", personas:"Персоны", survey:"Опрос", sim:"Симуляция", forecast:"Прогноз", report:"Отчёт"};
    var html = "";
    for(var k in names){
      html += "<span class='chip" + (st.ready[k] ? " on" : "") + "'>" + names[k] + (st.ready[k] ? " ✓" : "") + "</span>";
    }
    chips.innerHTML = html;
    document.getElementById("wsInfo").innerHTML =
      "Рабочая папка: <b>" + esc(st.workspace) + "</b><br>LLM-бэкенд: <b>" + esc(st.backend) + "</b><br>" +
      "Текущий шаг: <b>" + esc(st.job.name || "—") + "</b> " + esc(st.job.status || "");
    if(st.job.status === "ok" || st.job.status === "error"){ busy = false; }
    if(st.job.status && st.job.status !== "idle"){
      var btns = document.querySelectorAll(".btn.primary");
      for(var i=0;i<btns.length;i++) btns[i].disabled = (st.job.status === "running");
    }
  }).catch(function(){});
}

/* ── события ─────────────────────────────────────────────────────────── */
document.getElementById("tabs").addEventListener("click", function(e){
  var b = e.target.closest(".tab");
  if(b) setTab(b.getAttribute("data-tab"));
});
document.getElementById("btnFont").addEventListener("click", function(){
  var cur = parseFloat(localStorage.getItem("delphi_ui") || "1");
  var next = cur >= 1.5 ? 1 : (cur >= 1.25 ? 1.5 : 1.25);
  localStorage.setItem("delphi_ui", String(next));
  document.documentElement.style.setProperty("--ui", next);
});
document.getElementById("btnReload").addEventListener("click", function(){
  refresh(); loadLog(true); if(tab === "bridge") loadBridge(); else renderTab();
});
document.getElementById("btnStop").addEventListener("click", function(){
  post("/api/shutdown", {}).then(function(r){
    toast(r.ok ? "Панель останавливается — можно закрыть вкладку" : (r.error || "не остановилось"), !r.ok);
  }).catch(function(e){ toast(e.message, true); });
});
document.getElementById("bBuild").addEventListener("click", function(){
  runStep("build", {file: val("fDoc") || "document.txt", offline: val("sOffline") === "1"});
});
document.getElementById("bPersonas").addEventListener("click", function(){
  runStep("personas", {audience: val("fAudience"), limit: num("fLimit") || 12});
});
document.getElementById("bSurvey").addEventListener("click", function(){
  runStep("survey", {n: num("fN")});
});
document.getElementById("bSim").addEventListener("click", function(){
  runStep("simulate", {topic: val("fTopic"), market_question: val("fMarket"), rounds: num("fRounds") || 3});
});
document.getElementById("bForecast").addEventListener("click", function(){
  runStep("forecast", {
    topic: val("fTopic"),
    question: val("fPredict"),
    rounds: 6,
    forks: val("fForks") === "1",
    ask_model: val("fAsk") === "1"
  });
});
document.getElementById("bReport").addEventListener("click", function(){
  runStep("report", {goal: val("fGoal"), title: val("fTitle")});
});
document.getElementById("bInterview").addEventListener("click", function(){
  runStep("interview", {agent: val("fAgent"), question: val("fQuestion"), topic: val("fTopic")});
});
document.getElementById("bSaveDoc").addEventListener("click", function(){
  post("/api/text", {kind:"document", text: document.getElementById("tDoc").value}).then(function(r){
    toast(r.ok ? ("Документ сохранён: " + r.path) : (r.error || "не сохранилось"), !r.ok);
  });
});
document.getElementById("bSaveQ").addEventListener("click", function(){
  var raw = document.getElementById("tQuestions").value;
  var data;
  try { data = JSON.parse(raw); }
  catch(e){ toast("Вопросы — невалидный JSON: " + e.message, true); return; }
  post("/api/text", {kind:"questions", text: raw}).then(function(r){
    toast(r.ok ? ("Вопросы сохранены: " + r.path) : (r.error || "не сохранилось"), !r.ok);
  });
});
document.getElementById("view").addEventListener("click", function(e){
  var b = e.target.closest("[data-send]");
  if(!b) return;
  var id = b.getAttribute("data-send");
  var ta = document.querySelector("textarea[data-ans='" + id + "']");
  var raw = ta ? ta.value.trim() : "";
  if(!raw){ toast("Ответ пустой", true); return; }
  var payload = {id:id};
  try {
    var parsed = JSON.parse(raw);
    payload.texts = parsed.texts || [parsed.final || raw];
  } catch(err){
    payload.texts = raw.split(/\n{2,}/).map(function(s){ return s.trim(); }).filter(Boolean);
  }
  post("/api/bridge/answer", payload).then(function(r){
    if(r.ok){ toast("Ответ отправлен движку"); loadBridge(); }
    else toast(r.error || "не отправлено", true);
  });
});

/* ── старт ───────────────────────────────────────────────────────────── */
(function(){
  var ui = localStorage.getItem("delphi_ui") || "1";
  document.documentElement.style.setProperty("--ui", ui);
  refresh();
  setInterval(refresh, 1500);
  setInterval(function(){
    if(tab === "log") loadLog(false);
    if(tab === "bridge") loadBridge();
  }, 2000);
  loadLog(true);
})();
</script>
</body>
</html>
"""
