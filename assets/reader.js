(() => {
  const $ = s => document.querySelector(s);
  const root = document.documentElement;
  const darkQuery = matchMedia("(prefers-color-scheme: dark)");
  function remember(key, value) {
    try {
      if (value == null) return localStorage.getItem("fd-" + key);
      localStorage.setItem("fd-" + key, value);
    } catch { /* file:// may disable persistent preferences */ }
  }
  const sizeLabels = {normal: "默认", large: "较大", small: "较小"};
  const sizeBtn = $("#size"), themeBtn = $("#theme");
  function isDark() {
    if (root.dataset.theme === "dark") return true;
    if (root.dataset.theme === "light") return false;
    return darkQuery.matches;
  }
  function syncButtons() {
    const dark = isDark();
    root.dataset.effectiveTheme = dark ? "dark" : "light";
    const tLabel = dark ? "切换到浅色模式" : "切换到深色模式";
    themeBtn.title = tLabel;
    themeBtn.setAttribute("aria-label", tLabel);
    const sz = root.dataset.size || "normal";
    sizeBtn.dataset.size = sz;
    const sLabel = `字号：${sizeLabels[sz] || "默认"}（点击切换）`;
    sizeBtn.title = sLabel;
    sizeBtn.setAttribute("aria-label", sLabel);
  }
  $(".actions").hidden = false;
  root.dataset.theme = remember("theme") || "system";
  root.dataset.size = remember("size") || "normal";
  syncButtons();
  darkQuery.addEventListener("change", syncButtons);
  themeBtn.onclick = () => {
    remember("theme", root.dataset.theme = isDark() ? "light" : "dark");
    syncButtons();
  };
  sizeBtn.onclick = () => {
    const sizes = ["normal", "large", "small"];
    remember("size", root.dataset.size = sizes[(sizes.indexOf(root.dataset.size) + 1) % sizes.length]);
    syncButtons();
  };

  // Keep inflection pronunciation popovers mutually exclusive and easy to dismiss.
  const formPopovers = document.querySelectorAll("details.form");
  for (const el of formPopovers) {
    el.addEventListener("toggle", () => {
      if (!el.open) return;
      for (const other of formPopovers) if (other !== el) other.open = false;
      el.removeAttribute("data-align");
      const box = el.querySelector(".form-prons");
      if (box && box.getBoundingClientRect().right > innerWidth - 12) el.dataset.align = "right";
    });
  }
  document.addEventListener("pointerdown", e => {
    for (const el of formPopovers) if (el.open && !el.contains(e.target)) el.open = false;
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      for (const el of formPopovers) el.open = false;
    }
  });

  const toc = $("aside nav"), menu = $("aside details");
  const narrow = matchMedia("(max-width: 850px), (orientation: landscape) and (max-height: 540px)");
  const anchors = [];
  const posLabels = {
    noun: "名词", verb: "动词", adjective: "形容词", adverb: "副词",
    preposition: "介词", conjunction: "连词", pronoun: "代词", determiner: "限定词",
    "phrasal verb": "短语动词", interjection: "感叹词", exclamation: "感叹词",
    modal: "情态动词", "modal verb": "情态动词", auxiliary: "助动词",
    "linking verb": "系动词", abbreviation: "缩写", numeral: "数词",
    "ordinal number": "序数词", "combining form": "构词成分",
    prefix: "前缀", suffix: "后缀", symbol: "符号",
    "definite article": "定冠词", "indefinite article": "不定冠词",
    "infinitive marker": "不定式标记", "short form": "缩略形式", particle: "小品词"
  };
  const posName = raw => raw.split(/,\s*/).map(p => posLabels[p] || p).join(" / ");
  function compactGroupLabel(heading) {
    const parts = heading.split("　").map(s => s.trim()).filter(Boolean);
    if (parts.length > 1) {
      const last = parts[parts.length - 1];
      if (/[\u4e00-\u9fff]/.test(last)) return last;
    }
    return heading.trim();
  }
  function jump(target, label, kind, number) {
    const a = document.createElement("a");
    if (!target.id) target.id = "section-" + (anchors.length + 1);
    a.href = "#" + target.id;
    a.className = kind;
    if (number) {
      const n = document.createElement("span");
      n.textContent = number;
      a.append(n, " ");
    }
    a.append(label);
    a.title = label;
    a.onclick = () => { if (narrow.matches) menu.open = false; };
    toc.append(a);
    anchors.push([target, a]);
  }

  const lexemes = [...document.querySelectorAll(".lexeme")];
  const posTotals = new Map(), posSeen = new Map();
  for (const lex of lexemes) {
    const p = lex.querySelector(".pos").textContent;
    posTotals.set(p, (posTotals.get(p) || 0) + 1);
  }
  for (const lex of lexemes) {
    const pos = lex.querySelector(".pos").textContent;
    let label = posName(pos);
    if (posTotals.get(pos) > 1) {
      const idx = (posSeen.get(pos) || 0) + 1;
      posSeen.set(pos, idx);
      const ipa = lex.querySelector(".lexeme-title .ipa")?.textContent;
      label += ipa ? ` ${ipa}` : ` ${idx}`;
    }
    jump(lex, label, "part");
    const mainSenses = lex.querySelectorAll(":scope > .sense, :scope > .sense-group > .sense");
    if (mainSenses.length > 1) {
      for (const child of lex.children) {
        if (child.classList.contains("sense")) {
          const n = child.querySelector(".sense-number").textContent;
          jump(child, child.querySelector(".def-zh").textContent, "meaning", n);
        } else if (child.classList.contains("sense-group")) {
          const groupSenses = child.querySelectorAll(":scope > .sense");
          const headingEl = child.querySelector(":scope > .group-title > .group-heading, :scope > .group-heading");
          const showGroup = headingEl && groupSenses.length >= 2;
          if (showGroup) {
            const gLabel = compactGroupLabel(headingEl.textContent);
            const h = document.createElement("h4");
            h.className = "toc-group";
            h.textContent = gLabel;
            h.title = headingEl.textContent;
            toc.append(h);
          }
          for (const sense of groupSenses) {
            const n = sense.querySelector(".sense-number").textContent;
            jump(sense, sense.querySelector(".def-zh").textContent, showGroup ? "meaning grouped" : "meaning", n);
          }
        }
      }
    }
    const phrases = lex.querySelectorAll(".expression");
    if (phrases.length) {
      const h = document.createElement("h3");
      h.textContent = "短语与习语";
      toc.append(h);
      for (const phrase of phrases) jump(phrase, phrase.querySelector(".expression-text").textContent, "phrase");
    }
  }
  const sidebar = $("aside");
  sidebar.hidden = anchors.length < 2;
  function placeMenu() {
    if (narrow.matches) $(".actions").append(sidebar);
    else $(".paper").prepend(sidebar);
    menu.open = !narrow.matches && !sidebar.hidden;
  }
  placeMenu();
  narrow.addEventListener("change", placeMenu);
  function dismiss(e) {
    if (narrow.matches && !sidebar.contains(e.target)) menu.open = false;
  }
  document.addEventListener("pointerdown", dismiss);
  document.addEventListener("focusin", dismiss);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && narrow.matches && menu.open) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
  let active, pending = false;
  function mark() {
    pending = false;
    let focus = anchors[0];
    for (const row of anchors) {
      if (row[0].getBoundingClientRect().top > $(".bar").offsetHeight + 52) break;
      focus = row;
    }
    if (!focus || active === focus[1]) return;
    active?.removeAttribute("aria-current");
    active = focus[1];
    active.setAttribute("aria-current", "location");
    if (!narrow.matches && menu.open) {
      const y = active.getBoundingClientRect().top - toc.getBoundingClientRect().top;
      if (y < 0 || y + active.offsetHeight > toc.clientHeight) toc.scrollTop += y - toc.clientHeight / 3;
    }
  }
  addEventListener("scroll", () => {
    if (!pending) requestAnimationFrame(mark);
    pending = true;
  }, {passive: true});
  if (/^#(?:section-\d+|[lseg]\d+)$/.test(location.hash)) $(location.hash)?.scrollIntoView();
  mark();

  const words = window.flashDictWords;
  if (!words) return;
  const rawPhrases = window.flashDictPhrases || [];
  const search = $(".search"), box = $(".search input"), results = $("#results");
  search.hidden = false;
  const normal = s => s.toLowerCase().replaceAll("’", "'").trim();
  const wordIndex = words.map(row => {
    const word = row[0];
    const file = row[1] || (word + ".html");
    const rawForms = row[2] || [];
    return {word, file, key: normal(word), rawForms, forms: rawForms.map(normal)};
  });
  const phraseIndex = rawPhrases.map(row => {
    const text = row[0], wordIdx = row[1], exprNum = row[2], rawVars = row[3] || [];
    return {text, wordIdx, exprNum, key: normal(text), vars: rawVars.map(normal)};
  });

  function close() {
    results.hidden = true;
    box.setAttribute("aria-expanded", "false");
    box.removeAttribute("aria-activedescendant");
  }
  let selected = 0;
  function select(i) {
    const rows = results.querySelectorAll("a");
    if (!rows.length) return;
    selected = (i + rows.length) % rows.length;
    rows.forEach((row, n) => row.setAttribute("aria-selected", String(n === selected)));
    box.setAttribute("aria-activedescendant", rows[selected].id);
    rows[selected].scrollIntoView({block: "nearest"});
  }
  function update() {
    const raw = box.value.trim();
    const q = normal(raw);
    if (!q) return close();
    const maxHits = 12;
    const buckets = Array.from({length: 8}, () => []);
    for (const row of wordIndex) {
      if (row.word === raw) {
        if (buckets[0].length < maxHits) buckets[0].push({label: row.word, href: row.file, meta: ""});
      } else if (row.key === q) {
        if (buckets[1].length < maxHits) buckets[1].push({label: row.word, href: row.file, meta: ""});
      } else {
        const fi = row.forms.indexOf(q);
        if (fi >= 0) {
          if (buckets[2].length < maxHits) buckets[2].push({label: row.word, href: row.file, meta: row.rawForms[fi]});
        } else if (row.key.startsWith(q)) {
          if (buckets[4].length < maxHits) buckets[4].push({label: row.word, href: row.file, meta: ""});
        } else if (q.length >= 2) {
          const pfi = row.forms.findIndex(f => f.startsWith(q));
          if (pfi >= 0 && buckets[5].length < maxHits) {
            buckets[5].push({label: row.word, href: row.file, meta: row.rawForms[pfi]});
          }
        }
      }
    }
    const wordBound = " " + q;
    for (const p of phraseIndex) {
      const parent = wordIndex[p.wordIdx];
      if (!parent) continue;
      let rank = -1;
      if (p.key === q || p.vars.includes(q)) rank = 3;
      else if (p.key.startsWith(q) || p.vars.some(v => v.startsWith(q))) rank = 6;
      else if (q.length >= 3 && (p.key.includes(wordBound) || p.vars.some(v => v.includes(wordBound)))) rank = 7;
      if (rank >= 0 && buckets[rank].length < maxHits) {
        buckets[rank].push({
          label: p.text,
          href: `${parent.file}#e${p.exprNum}`,
          meta: `短语 · ${parent.word}`
        });
      }
    }
    results.replaceChildren();
    const seen = new Set();
    const hits = [];
    for (const list of buckets) {
      for (const hit of list) {
        const sig = hit.href + "\0" + hit.label;
        if (seen.has(sig)) continue;
        seen.add(sig);
        hits.push(hit);
        if (hits.length >= maxHits) break;
      }
      if (hits.length >= maxHits) break;
    }
    const prefix = document.body.dataset.prefix;
    hits.forEach((hit, i) => {
      const a = document.createElement("a");
      a.id = "hit-" + i;
      a.href = prefix + hit.href;
      a.setAttribute("role", "option");
      const main = document.createElement("span");
      main.className = "hit-main";
      main.textContent = hit.label;
      a.append(main);
      if (hit.meta) {
        const meta = document.createElement("span");
        meta.className = "hit-meta";
        meta.textContent = hit.meta;
        a.append(meta);
      }
      results.append(a);
    });
    if (!results.childElementCount) {
      box.removeAttribute("aria-activedescendant");
      const empty = document.createElement("div");
      empty.className = "results-empty";
      empty.textContent = "未找到匹配词条";
      results.append(empty);
    }
    results.hidden = false;
    box.setAttribute("aria-expanded", "true");
    results.scrollTop = 0;
    select(0);
  }
  box.oninput = box.onfocus = update;
  document.addEventListener("pointerdown", e => { if (!search.contains(e.target)) close(); });
  search.onfocusout = e => { if (!search.contains(e.relatedTarget)) close(); };
  document.addEventListener("keydown", e => {
    if (e.key === "/" && document.activeElement !== box && !e.metaKey && !e.ctrlKey) {
      e.preventDefault(); box.focus(); box.select();
    }
  });
  box.onkeydown = e => {
    if (e.key === "Escape") { close(); box.blur(); return; }
    if (results.hidden) return;
    if (e.key === "Enter") results.querySelector('[aria-selected="true"]')?.click();
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault(); select(selected + (e.key === "ArrowDown" ? 1 : -1));
    }
  };
})();
