/* ATELIER — сценарии страницы.
   Навигация, обложка, сборка материалов при прокрутке, демо консультанта, «проект оживает».
   Без библиотек. Всё, что двигается, учитывает настройку «уменьшить движение». */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const narrow = matchMedia("(max-width: 900px)");
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const span = (p, a, b) => clamp((p - a) / (b - a));
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);
  const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const progress = (el) => {
    const r = el.getBoundingClientRect();
    return clamp(-r.top / Math.max(1, r.height - innerHeight));
  };

  // один кадр на прокрутку для всех сцен
  const onScrollFns = [];
  const onResizeFns = [];
  let queued = false;
  const frame = () => {
    queued = false;
    onScrollFns.forEach((fn) => fn());
  };
  const requestFrame = () => {
    if (!queued) {
      queued = true;
      requestAnimationFrame(frame);
    }
  };
  addEventListener("scroll", requestFrame, { passive: true });
  addEventListener("resize", () => {
    onResizeFns.forEach((fn) => fn());
    requestFrame();
  });

  /* ---------- навигация: тон по разделу под ней, прячется при прокрутке вниз ---------- */
  const nav = $(".nav");
  const toned = $$("main [data-tone], footer[data-tone]");
  let lastY = scrollY;
  onScrollFns.push(() => {
    const probe = nav.offsetHeight / 2;
    let tone = "clear";
    for (const sec of toned) {
      const r = sec.getBoundingClientRect();
      if (r.top <= probe && r.bottom > probe) {
        tone = sec.dataset.tone;
        break;
      }
    }
    if (nav.dataset.tone !== tone) nav.dataset.tone = tone;
    const y = scrollY;
    if (Math.abs(y - lastY) > 4) {
      nav.classList.toggle("is-hidden", y > lastY && y > innerHeight * 0.7 && !nav.matches(":focus-within"));
      lastY = y;
    }
  });

  /* ---------- обложка: выноска от подсказки к окну дома, печатание сообщения ---------- */
  const hero = $(".hero");
  const heroImg = $(".hero__img");
  const heroCard = $(".hero-card");
  const leader = $(".hero__leader");
  const HOUSE_POINT = { x: 0.66, y: 0.36 }; // окно гостиной на hero.webp (доли ширины и высоты)

  function placeLeader() {
    if (!leader || narrow.matches) return;
    const hr = hero.getBoundingClientRect();
    const iw = heroImg.naturalWidth || 1536;
    const ih = heroImg.naturalHeight || 1024;
    const s = Math.max(hr.width / iw, hr.height / ih);
    const [px, py] = getComputedStyle(heroImg).objectPosition.split(" ").map((v) => parseFloat(v) / 100);
    const tx = (hr.width - iw * s) * px + HOUSE_POINT.x * iw * s;
    const ty = (hr.height - ih * s) * py + HOUSE_POINT.y * ih * s;
    const cr = heroCard.getBoundingClientRect();
    const sx = cr.left - hr.left + cr.width * 0.18;
    const sy = cr.top - hr.top;
    const far = Math.hypot(tx - sx, ty - sy) > 70 && ty < sy - 30;
    const line = $("line", leader);
    line.setAttribute("x1", sx);
    line.setAttribute("y1", sy);
    line.setAttribute("x2", tx);
    line.setAttribute("y2", ty);
    $$("circle", leader).forEach((c) => {
      c.setAttribute("cx", tx);
      c.setAttribute("cy", ty);
    });
    leader.classList.toggle("is-on", far);
  }

  if (heroCard) {
    const text = $(".hero-card__text", heroCard);
    const full = text.textContent;
    const start = () => {
      placeLeader();
      if (reduce) return;
      text.textContent = "";
      text.classList.add("typing");
      let i = 0;
      const tick = () => {
        text.textContent = full.slice(0, ++i);
        if (i < full.length) setTimeout(tick, 32);
        else setTimeout(() => text.classList.remove("typing"), 900);
      };
      setTimeout(tick, 250);
    };
    // печатать, когда карточка уже появилась (задержка + длительность card-in в CSS)
    setTimeout(start, reduce ? 0 : 2750);
    if (!reduce) text.textContent = "\u00a0";
    onResizeFns.push(placeLeader);
    heroImg.addEventListener("load", placeLeader);
  }

  /* ---------- «Как это работает»: материалы собираются в пространство проекта ---------- */
  const story = $(".story");
  const track = $(".story__track");
  const board = $(".board");
  // макет 1200 × 640: где карточки лежат «на столе» и где оказываются в пространстве проекта
  const W = 1200;
  const H = 640;
  const BAR = 48;
  const DIVIDER = 788;
  const LAYOUT = {
    plan: { x: 24, y: 72, w: 366, h: 244, from: { cx: 250, cy: 236, r: -5, s: 1.12 } },
    site: { x: 406, y: 72, w: 366, h: 244, from: { cx: 935, cy: 168, r: 4, s: 1.04 } },
    ref: { x: 24, y: 332, w: 189, h: 284, from: { cx: 640, cy: 410, r: -3, s: 1.02 } },
    materials: { x: 229, y: 332, w: 200, h: 200, from: { cx: 1030, cy: 472, r: 7, s: 1.12 } },
    note: { x: 445, y: 332, w: 327, h: 200, from: { cx: 330, cy: 528, r: 3, s: 1.08 } },
    consult: { x: 812, y: 72, w: 364, h: 0 },
    idea: { x: 829, y: 404, w: 330, h: 220 },
  };
  const cards = Object.fromEntries($$("[data-mat]", board).map((el) => [el.dataset.mat, el]));
  const frameEl = $(".board__frame", board);
  const linksSvg = $(".board__links", board);
  const steps = $$(".steps__item", story);
  const storyCloud = $(".rev-cloud--story", story);
  let geo = null;

  if (reduce) story.classList.add("story--static");

  function measureBoard() {
    if (narrow.matches) {
      Object.values(cards).forEach((el) => el.removeAttribute("style"));
      frameEl.removeAttribute("style");
      board.style.removeProperty("--k");
      geo = null;
      return;
    }
    const bw = board.clientWidth;
    const bh = board.clientHeight;
    const pad = parseFloat(getComputedStyle(steps[0].parentElement).paddingLeft) || 32;
    const k = Math.min((bw - pad * 2) / W, bh / H);
    geo = { k, ox: (bw - W * k) / 2, oy: Math.max(0, (bh - H * k) / 2) };
    board.style.setProperty("--k", k.toFixed(3));
    for (const [name, el] of Object.entries(cards)) {
      const L = LAYOUT[name];
      el.style.width = `${L.w * k}px`;
      if (L.h) el.style.height = `${L.h * k}px`;
    }
    Object.assign(frameEl.style, {
      width: `${W * k}px`,
      height: `${H * k}px`,
      transform: `translate(${geo.ox}px, ${geo.oy}px)`,
    });
    frameEl.style.setProperty("--bar-h", `${BAR * k}px`);
    frameEl.style.setProperty("--divider", `${DIVIDER * k}px`);
    linksSvg.setAttribute("viewBox", `0 0 ${bw} ${bh}`);
    drawLinks();
  }

  // ортогональные выноски от консультанта к материалам, на которые он опирается
  function drawLinks() {
    const { k, ox, oy } = geo;
    const P = (x, y) => `${(ox + x * k).toFixed(1)} ${(oy + y * k).toFixed(1)}`;
    const startY = LAYOUT.consult.y + 40;
    const gx = DIVIDER + 8;
    const routes = [
      [P(812, startY), P(gx, startY), P(gx, 64), P(207, 64), P(207, 72)],
      [P(812, startY + 14), P(gx - 4, startY + 14), P(gx - 4, 324), P(118, 324), P(118, 332)],
      [P(812, startY + 28), P(gx - 8, startY + 28), P(gx - 8, 432), P(772, 432)],
    ];
    const ends = [P(207, 72), P(118, 332), P(772, 432)];
    linksSvg.innerHTML =
      routes.map((pts) => `<path d="M${pts.join("L")}"/>`).join("") +
      ends.map((e) => `<circle r="2.5" cx="${e.split(" ")[0]}" cy="${e.split(" ")[1]}"/>`).join("");
  }

  function layoutStory(p) {
    if (!geo) return;
    const { k, ox, oy } = geo;
    const t = easeInOut(span(p, 0.06, 0.44));
    const frameT = easeOut(span(p, 0.3, 0.46));
    const consultT = easeOut(span(p, 0.5, 0.6));
    const linksT = span(p, 0.58, 0.66);
    const ideaT = easeOut(span(p, 0.72, 0.84));

    for (const name of ["plan", "site", "ref", "materials", "note"]) {
      const L = LAYOUT[name];
      const ax = L.x + L.w / 2;
      const ay = L.y + L.h / 2;
      const cx = lerp(L.from.cx, ax, t);
      const cy = lerp(L.from.cy, ay, t);
      const rot = lerp(L.from.r, 0, t);
      const sc = lerp(L.from.s, 1, t);
      cards[name].style.transform =
        `translate3d(${ox + (cx - L.w / 2) * k}px, ${oy + (cy - L.h / 2) * k}px, 0) rotate(${rot}deg) scale(${sc})`;
      cards[name].style.zIndex = name === "plan" || name === "note" ? 2 : 1;
    }
    frameEl.style.opacity = frameT;
    const C = LAYOUT.consult;
    cards.consult.style.opacity = consultT;
    cards.consult.style.transform = `translate3d(${ox + C.x * k}px, ${oy + C.y * k + (1 - consultT) * 24}px, 0)`;
    linksSvg.style.opacity = linksT;
    const I = LAYOUT.idea;
    cards.idea.style.opacity = ideaT;
    cards.idea.style.transform = `translate3d(${ox + I.x * k}px, ${oy + I.y * k + (1 - ideaT) * 30}px, 0) scale(${lerp(0.96, 1, ideaT)})`;
    if (storyCloud) storyCloud.style.opacity = ideaT;

    const active = p < 0.5 ? 0 : p < 0.72 ? 1 : 2;
    const fills = [span(p, 0, 0.46), span(p, 0.5, 0.66), span(p, 0.72, 0.86)];
    steps.forEach((li, i) => {
      li.classList.toggle("is-active", i === active);
      li.style.setProperty("--fill", fills[i].toFixed(3));
    });
  }

  if (story && board) {
    onResizeFns.push(measureBoard);
    onScrollFns.push(() => layoutStory(reduce ? 1 : progress(track)));
    narrow.addEventListener("change", () => {
      measureBoard();
      requestFrame();
    });
    measureBoard();
  }

  /* ---------- демо ---------- */
  const app = $("#app");
  const log = $("#chat-log");
  const statusEl = $("#chat-status");
  const suggest = $("#chat-suggest");
  const busyEl = $("#canvas-busy");
  const planSvg = $("#demo-plan");
  const tabs = $$(".app__tabs [role=tab]");
  const views = { plan: $("#view-plan"), sketch: $("#view-sketch"), viz: $("#view-viz") };
  const compare = $("#compare");
  const range = $("#compare-range");
  const autoBtn = $("#demo-autoplay");
  const resetBtn = $("#demo-reset");

  const SRC = {
    plan: "План первого этажа.pdf",
    site: "Участок у воды.jpg",
    ref: "Референс интерьера.jpg",
    materials: "Материалы и настроение",
    note: "Пожелания к гостиной",
  };
  const VIEWBOX = { full: [-330, -340, 2570, 2000], living: [1180, 340, 1180, 1100] };
  const nb = (s) => s.replace(/(?<=^|[\s«(\u00a0])([а-яёА-ЯЁ]{1,2}) /g, "$1\u00a0").replace(/ —/g, "\u00a0—").replace(/(\d) (м|мм|см|K|К)(?=[\s.,;:)]|$)/g, "$1\u00a0$2");

  // сценарий: вопрос → что читает консультант → что показывает на холсте → ответ
  const STEPS = {
    where: {
      q: "Где устроить место для чтения?",
      read: [["plan", "стр. 1"], ["note"]],
      plan: "nook",
      ai: [
        "Предлагаю угол, где сходятся два панорамных окна. Здесь больше всего дневного света и вид на воду, а остальную мебель двигать не нужно.",
        "Это совпадает с пожеланием заказчика: «читать и видеть воду».",
      ],
      cites: [["plan", "стр. 1"], ["note"]],
      next: ["why", "sketch"],
    },
    why: {
      q: "Почему именно здесь?",
      read: [["plan", "стр. 1"], ["site"]],
      plan: "why",
      ai: [
        "Свет: остекление с двух сторон, 5,4 и 4,4 м. Вид: из угла видно воду и дальний берег — тот же вид, что на фото участка.",
        "Проход: между скамьёй и диваном остаётся 1,2 м, комната не становится теснее.",
      ],
      cites: [["plan", "стр. 1"], ["site"]],
      next: ["sketch"],
    },
    sketch: {
      q: "Покажи набросок",
      read: [["ref"], ["materials"]],
      draw: "Рисую набросок",
      view: "sketch",
      ai: [
        "Набросал вариант: встроенная скамья из дуба вдоль всего окна, книжные ниши под сиденьем и бра с тёплым светом.",
        "Дерево и лён взял из вашего референса и подборки материалов.",
      ],
      cites: [["ref"], ["materials"]],
      next: ["viz"],
    },
    viz: {
      q: "Сделай визуализацию",
      read: [["plan", "стр. 1"], ["materials"]],
      draw: "Рисую визуализацию",
      view: "viz",
      ai: ["Готово. Сравните с текущей гостиной — потяните ползунок. Меняется только угол у окна:"],
      changes: [
        "Скамья из дуба вдоль окна, 4,2 × 0,6 м, с льняной подушкой",
        "Книжные ниши по всей длине скамьи",
        "Бра с медным абажуром, тёплый свет 2700 K",
      ],
      keep: "Окна, стены, камин и диван остаются как есть.",
      cites: [["plan", "стр. 1"], ["materials"]],
      next: ["save", "cost"],
    },
    save: {
      q: "Записать в решения",
      ai: [
        "Записал в журнал решений: «Место для чтения — встроенная скамья в углу у панорамных окон гостиной». Дата — сегодня, основание — ваше подтверждение в этом разговоре.",
      ],
      effect: ["decisions", "Место для чтения у окна", "сегодня · подтвердил владелец"],
      next: ["cost"],
    },
    cost: {
      q: "Сколько это будет стоить?",
      read: [["plan"], ["note"]],
      ai: [
        "В материалах проекта нет сметы и цен, поэтому сумму называть не буду, чтобы не придумывать.",
        "Добавил в открытые вопросы: «Бюджет на встроенную мебель в гостиной».",
      ],
      effect: ["questions", "Бюджет на встроенную мебель", "нет в материалах"],
      next: ["save"],
    },
  };
  const AUTOPLAY = ["where", "why", "sketch", "viz", "save", "cost"];

  const initial = {
    log: log.innerHTML,
    suggest: suggest.innerHTML,
    decisions: $("#log-decisions").innerHTML,
    questions: $("#log-questions").innerHTML,
    counts: { decisions: $("#count-decisions").textContent, questions: $("#count-questions").textContent },
  };
  let done = new Set();
  let running = false;
  let gen = 0; // меняется при сбросе — незаконченный шаг понимает, что его отменили
  let autoplay = false;
  let vbAnim = 0;

  const alive = (my) => my === gen;
  const scrollLog = () => log.scrollTo({ top: log.scrollHeight, behavior: reduce ? "auto" : "smooth" });
  const srcItem = (name) => $(`.src[data-src="${name}"]`, app);
  const citeHTML = ([src, page]) =>
    `<span class="cite" data-src="${src}">${SRC[src]}${page ? ` · ${page.replace(" ", "\u00a0")}` : ""}</span>`;

  function setStatus(text) {
    statusEl.textContent = text;
    statusEl.classList.toggle("is-on", Boolean(text));
  }

  function animateViewBox(to) {
    const from = planSvg.getAttribute("viewBox").split(/\s+/).map(Number);
    cancelAnimationFrame(vbAnim);
    if (reduce) {
      planSvg.setAttribute("viewBox", to.join(" "));
      return;
    }
    const t0 = performance.now();
    const dur = 1500;
    const stepFn = (now) => {
      const t = easeInOut(clamp((now - t0) / dur));
      planSvg.setAttribute("viewBox", from.map((v, i) => lerp(v, to[i], t).toFixed(1)).join(" "));
      if (t < 1) vbAnim = requestAnimationFrame(stepFn);
    };
    vbAnim = requestAnimationFrame(stepFn);
  }

  function setPlan(mode) {
    app.dataset.plan = mode;
    animateViewBox(mode === "full" ? VIEWBOX.full : VIEWBOX.living);
  }

  function showView(name) {
    tabs.forEach((tab) => {
      const on = tab.dataset.view === name;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
    });
    Object.entries(views).forEach(([key, el]) => el.classList.toggle("is-active", key === name));
  }

  function unlock(name) {
    const tab = tabs.find((t) => t.dataset.view === name);
    if (tab.disabled) {
      tab.disabled = false;
      tab.classList.add("is-new");
      setTimeout(() => tab.classList.remove("is-new"), 1300);
    }
  }

  function setCompare(v) {
    compare.style.setProperty("--pos", `${v}%`);
    compare.style.setProperty("--posn", v);
    range.value = v;
  }

  function sweepCompare() {
    if (reduce) {
      setCompare(62);
      return;
    }
    setCompare(0);
    const t0 = performance.now();
    const dur = 1800;
    const stepFn = (now) => {
      const t = easeInOut(clamp((now - t0 - 300) / dur));
      setCompare(Math.round(lerp(0, 62, t) * 10) / 10);
      if (t < 1) requestAnimationFrame(stepFn);
    };
    requestAnimationFrame(stepFn);
  }

  async function typeParagraph(p, text, my) {
    if (reduce) {
      p.textContent = text;
      return;
    }
    const words = text.split(" ");
    p.classList.add("typing");
    for (let i = 0; i < words.length; i++) {
      if (!alive(my)) return;
      p.textContent = words.slice(0, i + 1).join(" ");
      const last = words[i].slice(-1);
      await sleep(/[.:]/.test(last) ? 220 : /[,—]/.test(last) ? 110 : 42);
      if (i % 6 === 0) scrollLog();
    }
    p.classList.remove("typing");
  }

  async function addAI(step, my) {
    const msg = document.createElement("div");
    msg.className = "msg msg--ai";
    msg.innerHTML =
      `<p class="msg__who"><span class="avatar" aria-hidden="true"><svg><use href="#i-mark"/></svg></span>ATELIER</p>`;
    log.append(msg);
    for (const text of step.ai) {
      const p = document.createElement("p");
      msg.append(p);
      await typeParagraph(p, nb(text), my);
      if (!alive(my)) return;
    }
    if (step.changes) {
      const ol = document.createElement("ol");
      ol.className = "msg__changes";
      ol.setAttribute("aria-label", "Что меняется");
      ol.innerHTML = step.changes.map((c, i) => `<li><span class="n">${i + 1}</span><span>${nb(c)}</span></li>`).join("");
      msg.append(ol);
      const keep = document.createElement("p");
      keep.className = "msg__keep";
      keep.textContent = nb(step.keep);
      msg.append(keep);
    }
    if (step.cites) {
      const cites = document.createElement("p");
      cites.className = "msg__cites";
      cites.innerHTML = step.cites.map(citeHTML).join("");
      msg.append(cites);
    }
    scrollLog();
  }

  function addUser(text) {
    const msg = document.createElement("div");
    msg.className = "msg msg--user";
    msg.textContent = nb(text);
    log.append(msg);
    scrollLog();
  }

  function addLog([which, title, note]) {
    const li = document.createElement("li");
    li.className = "is-new";
    li.innerHTML = `${nb(title)}<small>${note}</small>`;
    $(`#log-${which}`).append(li);
    const count = $(`#count-${which}`);
    count.textContent = String(Number(count.textContent) + 1);
    count.classList.remove("is-bumped");
    void count.offsetWidth;
    count.classList.add("is-bumped");
  }

  function showSuggestions(keys) {
    const left = keys.filter((k) => !done.has(k));
    suggest.innerHTML = left.length
      ? left.map((k) => `<button class="chip" type="button" data-step="${k}">${nb(STEPS[k].q)}</button>`).join("")
      : `<button class="chip" type="button" data-step="restart">Начать заново</button>`;
  }

  async function run(key) {
    if (key === "restart") {
      reset();
      return;
    }
    if (running || !STEPS[key]) return;
    running = true;
    const my = gen;
    const step = STEPS[key];
    suggest.innerHTML = "";
    $$(".src.is-used", app).forEach((el) => el.classList.remove("is-used"));
    addUser(step.q);
    await sleep(reduce ? 0 : 500);
    for (const [src, page] of step.read || []) {
      if (!alive(my)) return;
      setStatus(`Читаю: ${SRC[src]}${page ? ` · ${page}` : ""}`);
      const item = srcItem(src);
      item.classList.add("is-reading");
      await sleep(reduce ? 0 : 950);
      item.classList.remove("is-reading");
      item.classList.add("is-used");
    }
    if (!alive(my)) return;
    if (step.draw) {
      setStatus(`${step.draw}…`);
      busyEl.classList.add("is-on");
      await sleep(reduce ? 0 : 1700);
      busyEl.classList.remove("is-on");
      if (!alive(my)) return;
    }
    setStatus("");
    if (step.plan) {
      showView("plan");
      setPlan(step.plan);
    }
    if (step.view) {
      unlock(step.view);
      showView(step.view);
      if (step.view === "sketch") requestAnimationFrame(() => views.sketch.classList.add("is-drawn"));
      if (step.view === "viz") {
        views.viz.classList.add("is-drawn");
        sweepCompare();
      }
    }
    await addAI(step, my);
    if (!alive(my)) return;
    if (step.effect) addLog(step.effect);
    done.add(key);
    showSuggestions(step.next);
    running = false;
  }

  function reset() {
    gen++;
    running = false;
    done = new Set();
    log.innerHTML = initial.log;
    suggest.innerHTML = initial.suggest;
    $("#log-decisions").innerHTML = initial.decisions;
    $("#log-questions").innerHTML = initial.questions;
    $("#count-decisions").textContent = initial.counts.decisions;
    $("#count-questions").textContent = initial.counts.questions;
    setStatus("");
    busyEl.classList.remove("is-on");
    $$(".src", app).forEach((el) => el.classList.remove("is-reading", "is-used"));
    tabs.forEach((tab) => {
      if (tab.dataset.view !== "plan") tab.disabled = true;
    });
    views.sketch.classList.remove("is-drawn");
    views.viz.classList.remove("is-drawn");
    showView("plan");
    setPlan("full");
    setCompare(50);
  }

  function stopAutoplay() {
    autoplay = false;
    autoBtn.setAttribute("aria-pressed", "false");
    $("use", autoBtn).setAttribute("href", "#i-play");
    $("span", autoBtn).textContent = "Автопоказ";
  }

  async function startAutoplay() {
    autoplay = true;
    autoBtn.setAttribute("aria-pressed", "true");
    $("use", autoBtn).setAttribute("href", "#i-pause");
    $("span", autoBtn).textContent = "Пауза";
    if (AUTOPLAY.every((k) => done.has(k))) reset();
    const r = app.getBoundingClientRect();
    if (r.top < 0 || r.bottom > innerHeight) app.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "center" });
    for (const key of AUTOPLAY) {
      if (done.has(key)) continue;
      while (running && autoplay) await sleep(200);
      await sleep(reduce ? 300 : 1500);
      if (!autoplay) return;
      const chip = $(`.chip[data-step="${key}"]`, suggest);
      if (chip) {
        chip.classList.add("is-pressed");
        await sleep(400);
      }
      if (!autoplay) return;
      await run(key);
    }
    stopAutoplay();
  }

  if (app) {
    suggest.addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      if (autoplay) stopAutoplay();
      run(chip.dataset.step);
    });
    autoBtn.addEventListener("click", () => (autoplay ? stopAutoplay() : startAutoplay()));
    resetBtn.addEventListener("click", () => {
      stopAutoplay();
      reset();
    });
    tabs.forEach((tab) => tab.addEventListener("click", () => !tab.disabled && showView(tab.dataset.view)));
    $(".app__tabs", app).addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const open = tabs.filter((t) => !t.disabled);
      const i = open.indexOf(document.activeElement);
      const next = open[(i + (e.key === "ArrowRight" ? 1 : -1) + open.length) % open.length];
      next.focus();
      showView(next.dataset.view);
    });
    // подсветка источника при наведении на ссылку в ответе
    log.addEventListener("mouseover", (e) => {
      const cite = e.target.closest(".cite[data-src]");
      $$(".src.is-hover", app).forEach((el) => el.classList.remove("is-hover"));
      if (cite) srcItem(cite.dataset.src)?.classList.add("is-hover");
    });
    log.addEventListener("mouseleave", () => $$(".src.is-hover", app).forEach((el) => el.classList.remove("is-hover")));
    range.addEventListener("input", () => setCompare(Number(range.value)));
    setCompare(50);
  }

  /* ---------- «Пример проекта»: набросок → визуализация → вечер ---------- */
  const caseTrack = $(".case__track");
  const film = $("#film");
  const filmSteps = $$(".film__steps li");
  if (caseTrack && film) {
    if (reduce) caseTrack.style.height = "auto";
    onScrollFns.push(() => {
      const p = reduce ? 0.5 : progress(caseTrack);
      const wipe = easeInOut(span(p, 0.08, 0.44)) * 100;
      const dusk = easeInOut(span(p, 0.56, 0.84));
      film.style.setProperty("--wipe", `${wipe.toFixed(2)}%`);
      film.style.setProperty("--wipe-op", wipe > 0.5 && wipe < 99.5 ? 1 : 0);
      film.style.setProperty("--dusk", dusk.toFixed(3));
      const active = wipe < 50 ? 0 : dusk < 0.5 ? 1 : 2;
      const fills = [span(p, 0, 0.26), span(p, 0.26, 0.7), span(p, 0.7, 0.9)];
      filmSteps.forEach((li, i) => {
        li.classList.toggle("is-active", i === active);
        li.style.setProperty("--fill", fills[i].toFixed(3));
      });
    });
  }

  requestFrame();
})();
