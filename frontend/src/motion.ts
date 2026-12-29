import { useCallback, useLayoutEffect, useRef, type RefObject } from "react";
import { flushSync } from "react-dom";
import "./motion.css";

/** Everything here moves only pixels. Nothing waits for an animation, and "reduce motion" turns it all off. */
export const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ---------- tokens: every duration, curve and spring comes from here ---------- */
export const TIME = { micro: 160, base: 280, slow: 450 };
export const EASE = "cubic-bezier(0.32, 0.72, 0, 1)";
const LEAD = { stiffness: 450, damping: 34 }, TRAIL = { stiffness: 360, damping: 32 }, SQUASH = { stiffness: 450, damping: 26 };
type Force = { stiffness: number; damping: number };

/** A real spring written as a CSS curve, for browsers that can read one. */
function curve({ stiffness: k, damping: c }: Force, ms: number) {
  const z = c / (2 * Math.sqrt(k)), w = Math.sqrt(k), d = w * Math.sqrt(1 - z * z);
  const at = (t: number) => 1 - Math.exp(-z * w * t) * (Math.cos(d * t) + ((z * w) / d) * Math.sin(d * t));
  const text = `linear(${Array.from({ length: 25 }, (_, i) => (i === 24 ? 1 : at(((i / 24) * ms) / 1000).toFixed(4))).join(", ")})`;
  return CSS.supports("transition-timing-function", text) ? text : EASE;
}
export const SPRING = curve({ stiffness: 380, damping: 30 }, TIME.slow);

for (const [name, value] of Object.entries({ "--t-micro": `${TIME.micro}ms`, "--t-base": `${TIME.base}ms`, "--t-slow": `${TIME.slow}ms`, "--m-ease": EASE, "--m-spring": SPRING })) {
  document.documentElement.style.setProperty(name, value);
}

/* ---------- squash and stretch ---------- */
type Point = { x: number; v: number; to: number };
const point = (): Point => ({ x: 0, v: 0, to: 0 });
function push(p: Point, { stiffness, damping }: Force, dt: number) {
  p.v += (-stiffness * (p.x - p.to) - damping * p.v) * dt;
  p.x += p.v * dt;
}
const still = (p: Point) => Math.abs(p.x - p.to) < 0.2 && Math.abs(p.v) < 6;

/** A thumb with a spring on each side. The front one is quicker, so it stretches on the way and squeezes a little when it lands.
 *  A new target keeps the speed it already had, and no frame runs once it is still. */
export function elastic(el: HTMLElement) {
  const left = point(), right = point(), top = point(), squeeze = point();
  let height = 0, frame = 0, last = 0, forward = true, landed = true;
  const draw = () => {
    const q = squeeze.x;
    el.style.width = `${Math.max(4, right.x - left.x - q)}px`;
    el.style.height = `${height}px`;
    el.style.transform = `translate(${left.x + q / 2}px, ${top.x}px) scaleY(${1 + q * 0.012})`;
  };
  const tick = (now: number) => {
    const dt = Math.min(0.032, (now - last) / 1000) / 4;
    last = now;
    for (let i = 0; i < 4; i++) {
      push(left, forward ? TRAIL : LEAD, dt);
      push(right, forward ? LEAD : TRAIL, dt);
      push(top, LEAD, dt);
      push(squeeze, SQUASH, dt);
    }
    const back = forward ? left : right;
    if (!landed && Math.abs(back.x - back.to) < 2) { landed = true; squeeze.v += Math.min(130, Math.abs(back.v) * 3); }
    if ([left, right, top, squeeze].every(still)) {
      for (const p of [left, right, top, squeeze]) { p.x = p.to; p.v = 0; }
      frame = 0;
    } else frame = requestAnimationFrame(tick);
    draw();
  };
  return {
    to(x: number, y: number, w: number, h: number, jump = false) {
      if (left.to === x && right.to === x + w && top.to === y && height === h) return;
      if (left.to !== x) { forward = x > left.to; landed = false; }
      left.to = x; right.to = x + w; top.to = y; height = h;
      if (jump || calm()) {
        for (const p of [left, right, top, squeeze]) { p.x = p.to; p.v = 0; }
        landed = true;
        draw();
      } else if (!frame) { last = performance.now(); frame = requestAnimationFrame(tick); }
    },
    get moving() { return frame !== 0; },
    stop() { cancelAnimationFrame(frame); frame = 0; },
  };
}

type Transition = { finished: Promise<void> };
type Morphing = Document & { startViewTransition?: (update: () => void) => Transition };

/** One element grows into another: a month tile into its days, and back. */
export function morph(update: () => void, from: () => HTMLElement | null, to: () => HTMLElement | null) {
  const doc = document as Morphing;
  if (!doc.startViewTransition || calm()) return update();
  const start = from();
  if (start) start.style.viewTransitionName = "morph";
  let end: HTMLElement | null = null;
  const run = doc.startViewTransition(() => {
    if (start) start.style.viewTransitionName = "";
    flushSync(update);
    end = to();
    if (end) end.style.viewTransitionName = "morph";
  });
  const clean = () => { if (end) end.style.viewTransitionName = ""; };
  run.finished.then(clean, clean);
}

/** A highlight that slides to the pressed button of a group. */
export function useThumb<T extends HTMLElement>(): RefObject<T> {
  const ref = useRef<T>(null);
  const last = useRef<Element | null>(null);
  const body = useRef<{ el: HTMLElement; move: ReturnType<typeof elastic> } | null>(null);
  const place = useCallback(() => {
    const box = ref.current, thumb = box?.querySelector<HTMLElement>(":scope > .thumb");
    if (!box || !thumb) return;
    if (body.current?.el !== thumb) { body.current?.move.stop(); body.current = { el: thumb, move: elastic(thumb) }; last.current = null; }
    const move = body.current.move;
    const on = box.querySelector<HTMLElement>(':scope > [aria-pressed="true"]');
    thumb.style.opacity = on ? "1" : "0";
    if (!on) { last.current = null; return; }
    // The first placement and a resize must not slide across the screen.
    const slide = last.current !== null && (last.current !== on || move.moving);
    move.to(on.offsetLeft, on.offsetTop, on.offsetWidth, on.offsetHeight, !slide);
    if (last.current !== on && box.scrollWidth > box.clientWidth) {
      box.scrollTo({ left: on.offsetLeft - (box.clientWidth - on.offsetWidth) / 2, behavior: last.current && !calm() ? "smooth" : "auto" });
    }
    last.current = on;
  }, []);
  useLayoutEffect(place);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(place);
    if (ref.current) for (const el of [ref.current, ...ref.current.children]) if (!el.classList.contains("thumb")) observer.observe(el);
    return () => { observer.disconnect(); body.current?.move.stop(); };
  }, [place]);
  return ref;
}

/** Rows glide to their new place when the order changes. Each row needs data-row. */
export function useGlide<T extends HTMLElement>(order: string): RefObject<T> {
  const ref = useRef<T>(null);
  const tops = useRef(new Map<string, number>());
  const before = useRef(order);
  useLayoutEffect(() => {
    const next = new Map<string, number>();
    const moved = before.current !== order;
    before.current = order;
    ref.current?.querySelectorAll<HTMLElement>("[data-row]").forEach((row) => {
      const id = row.dataset.row!, top = row.offsetTop, was = tops.current.get(id);
      next.set(id, top);
      if (moved && was !== undefined && was !== top && !calm()) {
        row.animate([{ transform: `translateY(${was - top}px)` }, { transform: "none" }], { duration: TIME.slow, easing: SPRING });
      }
    });
    tops.current = next;
  });
  return ref;
}

/** Scrolls to a panel and lights its edge once, so a click elsewhere shows where it landed. Returns how far the page will move. */
export function reveal(id: string) {
  const panel = document.getElementById(id);
  if (!panel) return 0;
  const page = panel.closest<HTMLElement>(".live-root");
  const margin = parseFloat(getComputedStyle(panel).scrollMarginTop) || 0;
  const goal = page ? Math.max(0, Math.min(page.scrollHeight - page.clientHeight, page.scrollTop + panel.getBoundingClientRect().top - page.getBoundingClientRect().top - margin)) : 0;
  const distance = page ? goal - page.scrollTop : 0;
  panel.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "start" });
  if (!calm()) panel.animate([{ outline: "2px solid var(--mark)", outlineOffset: "0px" }, { outline: "2px solid transparent", outlineOffset: "8px" }], { duration: 1300, delay: 250, easing: "ease-out" });
  return distance;
}

/** A small copy of what was touched travels on a curve to its new place. `scroll` is how far the page is about to move. */
export function arc(from: Element | null | undefined, to: Element | null | undefined, text: string, scroll = 0) {
  const page = from?.closest(".live-root");
  if (!from || !to || !page || calm()) return;
  const a = from.getBoundingClientRect(), b = to.getBoundingClientRect(), frame = (to.parentElement ?? to).getBoundingClientRect();
  const x0 = a.left + Math.min(a.width / 2, 90), y0 = a.top + Math.min(a.height / 2, 30);
  const x1 = Math.max(frame.left, Math.min(frame.right, b.left + b.width / 2)), y1 = b.top - scroll + b.height / 2;
  // A curve to somewhere off the screen would explain nothing.
  if (y0 < 0 || y0 > innerHeight || y1 < 0 || y1 > innerHeight) return;
  page.querySelectorAll(":scope > .arc-token").forEach((old) => old.remove());
  const token = document.createElement("span");
  token.className = "arc-token";
  token.setAttribute("aria-hidden", "true");
  token.textContent = text;
  page.append(token);
  // The curve leans to the side with more room and grows with the distance.
  const far = Math.hypot(x1 - x0, y1 - y0), side = (x0 + x1) / 2 < innerWidth / 2 ? 1 : -1, bend = Math.min(180, far * 0.35);
  const cx = Math.abs(y1 - y0) > Math.abs(x1 - x0) ? (x0 + x1) / 2 + side * bend : (x0 + x1) / 2;
  const cy = Math.abs(y1 - y0) > Math.abs(x1 - x0) ? (y0 + y1) / 2 : (y0 + y1) / 2 - bend;
  const steps = 20;
  const frames = Array.from({ length: steps + 1 }, (_, i) => {
    const s = i / steps, t = s < 0.5 ? 4 * s ** 3 : 1 - (-2 * s + 2) ** 3 / 2, u = 1 - t;
    const x = u * u * x0 + 2 * u * t * cx + t * t * x1, y = u * u * y0 + 2 * u * t * cy + t * t * y1;
    return { transform: `translate(${x}px, ${y}px) translate(-50%, -50%) scale(${1 - 0.15 * t})`, opacity: s < 0.1 ? s * 10 : s > 0.9 ? (1 - s) * 10 : 1 };
  });
  const run = token.animate(frames, { duration: 500, fill: "both" });
  run.onfinish = () => {
    token.remove();
    to.animate([{ transform: "none" }, { transform: "scale(1.05)" }, { transform: "none" }], { duration: 200, easing: "ease-out" });
  };
}

/* ---------- genie ---------- */
const STRIPS = 26, FRAMES = 18;
const clamp = (n: number) => Math.max(0, Math.min(1, n));
const smooth = (n: number) => n * n * (3 - 2 * n);

/** Pours a panel into the element it came from, or back out of it. The panel is cut in strips and each one follows the funnel. */
export function genie(panel: HTMLElement, origin: HTMLElement, opening: boolean, done: (open: boolean) => void) {
  const a = panel.getBoundingClientRect(), b = origin.getBoundingClientRect();
  const layer = document.createElement("div");
  layer.className = "genie";
  layer.setAttribute("aria-hidden", "true");
  Object.assign(layer.style, { left: `${panel.offsetLeft}px`, top: `${panel.offsetTop}px`, width: `${a.width}px`, height: `${a.height}px` });
  const above = b.top + b.height / 2 < a.top + a.height / 2;
  // Where a row of the panel is when a share p of the way has passed. The rows nearest to the target leave first.
  const place = (row: number, p: number) => {
    const near = above ? row : 1 - row, own = clamp(p * 1.55 - near * 0.55);
    const y = smooth(own), x = smooth(clamp(own * 1.5));
    return {
      top: a.height * row * (1 - y) + (b.top - a.top + b.height * row) * y,
      left: (b.left - a.left) * x, width: 1 + (b.width / a.width - 1) * x,
    };
  };
  const size = a.height / STRIPS, timing: KeyframeAnimationOptions = { duration: TIME.slow, fill: "both", direction: opening ? "reverse" : "normal" };
  const runs: Animation[] = [];
  for (let i = 0; i < STRIPS; i++) {
    const strip = document.createElement("div"), copy = panel.cloneNode(true) as HTMLElement;
    copy.removeAttribute("id");
    copy.querySelectorAll("[id]").forEach((el) => el.removeAttribute("id"));
    Object.assign(strip.style, { top: `${i * size}px`, height: `${size + 0.6}px` });
    Object.assign(copy.style, { position: "absolute", visibility: "visible", left: "0", top: `${-i * size}px`, width: `${a.width}px`, height: `${a.height}px`, margin: "0" });
    strip.append(copy);
    layer.append(strip);
    runs.push(strip.animate(Array.from({ length: FRAMES + 1 }, (_, f) => {
      const p = f / FRAMES, now = place(i / STRIPS, p), next = place((i + 1) / STRIPS, p);
      return { transform: `translate(${now.left}px, ${now.top - i * size}px) scale(${now.width}, ${Math.max(0.01, (next.top - now.top) / size)})` };
    }), timing));
  }
  runs.push(layer.animate([{ opacity: 1 }, { opacity: 1, offset: 0.78 }, { opacity: 0 }], timing));
  // The space under the panel opens and closes with it.
  const box = panel.parentElement!, gap = parseFloat(getComputedStyle(box.parentElement!).rowGap) || 0;
  runs.push(box.animate([{ height: `${a.height}px`, marginTop: "0px" }, { height: "0px", marginTop: `${-gap}px` }], { ...timing, easing: "ease-in-out" }));
  box.parentElement!.append(layer);
  panel.style.visibility = "hidden";
  let open = opening;
  const clean = () => { runs.forEach((r) => { r.onfinish = null; r.cancel(); }); layer.remove(); panel.style.visibility = ""; };
  runs[0].onfinish = () => { if (open) clean(); done(open); };
  return { clean, reverse() { open = !open; runs.forEach((r) => r.reverse()); } };
}

/** The light under the pointer on each panel. */
export function follow(e: React.PointerEvent) {
  const panel = (e.target as Element).closest<HTMLElement>(".glass");
  if (!panel) return;
  const box = panel.getBoundingClientRect();
  panel.style.setProperty("--mx", `${e.clientX - box.left}px`);
  panel.style.setProperty("--my", `${e.clientY - box.top}px`);
}
