(() => {
  const root = document.currentScript?.parentElement;
  if (!root?.matches(".flashdict-mdx")) return;
  const article = root.querySelector("article");
  const forms = root.querySelectorAll("details.form");
  for (const el of forms) {
    el.addEventListener("toggle", () => {
      if (!el.open) return;
      for (const other of forms) if (other !== el) other.open = false;
      el.removeAttribute("data-align");
      const box = el.querySelector(".form-prons");
      if (box && box.getBoundingClientRect().right > article.getBoundingClientRect().right) el.dataset.align = "right";
    });
  }
  const side = root.querySelector("aside");
  const menu = side?.querySelector("details");
  const narrow = matchMedia("(max-width: 850px), (max-device-height: 540px)");
  function dismiss(event) {
    for (const el of forms) if (!el.contains(event.target)) el.open = false;
    if (menu && narrow.matches && !side.contains(event.target)) menu.open = false;
  }
  document.addEventListener("pointerdown", dismiss);
  document.addEventListener("focusin", dismiss);
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    for (const el of forms) el.open = false;
    if (menu && menu.open && narrow.matches) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
  if (!menu) return;
  const nav = menu.querySelector("nav");
  const anchors = Array.from(nav.querySelectorAll("a"), a => [root.querySelector("#" + a.dataset.target), a]);
  let current, selected;
  function mark(a) {
    if (current === a) return;
    current?.removeAttribute("aria-current");
    current = a;
    a.setAttribute("aria-current", "location");
    if (menu.open && !narrow.matches) {
      const y = a.getBoundingClientRect().top - nav.getBoundingClientRect().top;
      if (y < 0) nav.scrollTop += y;
      else if (y + a.offsetHeight > nav.clientHeight) nav.scrollTop += y + a.offsetHeight - nav.clientHeight;
    }
  }
  function placeMenu() { menu.open = !narrow.matches; }
  placeMenu();
  narrow.addEventListener("change", placeMenu);

  // FlashDict expands its iframe to the measured document height. For long
  // articles, scroll the text natively alongside a stationary sibling rail.
  // Measure the visible height during layout only, never chase scroll offsets.
  const embedded = window !== window.top;
  if (embedded) {
    root.dataset.frame = "";
    let width = 0, observer;
    function fit() {
      if (width === innerWidth || !innerWidth) return;
      width = innerWidth;
      observer?.disconnect();
      const limit = Math.max(240, Math.min(900, screen.availHeight - 132));
      root.style.setProperty("--fd-pane", limit + "px");
      if (!window.IntersectionObserver) return;
      observer = new IntersectionObserver(([entry]) => {
        const height = entry.intersectionRect.height;
        if (!entry.isIntersecting || entry.intersectionRect.top > entry.boundingClientRect.top + 1) return;
        if (height < 240 && height < entry.boundingClientRect.height - 1) return;
        observer.disconnect();
        // A fully visible short entry needs no extra scrollbar. For clipped
        // entries allow for the root padding and the dictionary card footer.
        if (height < entry.boundingClientRect.height - 1) {
          const inset = parseFloat(getComputedStyle(root).paddingTop) * 2 + 14;
          root.style.setProperty("--fd-pane", Math.floor(height - inset) + "px");
        }
      }, {threshold: [0, .25, .5, .75, 1]});
      observer.observe(root);
    }
    fit();
    addEventListener("resize", fit);
  }
  function track() {
    const top = embedded ? article.getBoundingClientRect().top : 0;
    let start = 0, end = anchors.length;
    while (start + 1 < end) {
      const mid = (start + end) >> 1;
      if (anchors[mid][0].getBoundingClientRect().top <= top + 52) start = mid;
      else end = mid;
    }
    mark(anchors[start][1]);
  }
  (embedded ? article : window).addEventListener("scroll", track, {passive: true});
  // Run before FlashDict's document capture listener measures the target.
  // Its normal entry:// bridge still handles focus and outer-page positioning.
  window.addEventListener("click", e => {
    const a = e.target.closest("a[data-target]");
    if (!a || !nav.contains(a)) return;
    const target = root.querySelector("#" + a.dataset.target);
    if (narrow.matches) menu.open = false;
    selected?.removeAttribute("data-selected");
    if (target.matches(".expression")) (selected = target).setAttribute("data-selected", "");
    if (embedded) {
      article.scrollTop += target.getBoundingClientRect().top - article.getBoundingClientRect().top;
    }
    mark(a);
    if (!window.webkit?.messageHandlers?.mdictFrame) {
      e.preventDefault();
      if (!embedded) target.scrollIntoView({block: "start"});
    }
  }, true);
  track();
})();
