import { Children, Component, createRef, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { EASE, SPRING, TIME, calm, elastic, genie } from "../motion";

/** The light on a panel's edge. It turns on by itself while something inside the panel carries data-busy. */
export const Edge = () => <span className="edge-glow" aria-hidden />;

/* ---------- odometer ---------- */
function Reel({ digit }: { digit: number }) {
  const ref = useRef<HTMLElement>(null);
  const before = useRef(digit);
  useLayoutEffect(() => {
    if (before.current === digit) return;
    before.current = digit;
    // Two faint copies above and below while it turns: blur only in the direction of travel.
    if (!calm()) ref.current?.animate([
      { textShadow: "0 0 0 transparent, 0 0 0 transparent" },
      { textShadow: "0 0.16em 1px var(--smear), 0 -0.16em 1px var(--smear)", offset: 0.3 },
      { textShadow: "0 0 0 transparent, 0 0 0 transparent" },
    ], { duration: TIME.slow });
  }, [digit]);
  return <span className="reel"><i ref={ref} style={{ transform: `translateY(${-1.2 * digit}em)` }} /></span>;
}

/** A figure whose digits roll to the new value. Only the digits that change move, and a newer value takes over at once.
 *  Screen readers and copy get the plain text. */
export function Figure({ children, className = "" }: { children: string; className?: string }) {
  return (
    <span className={`fig ${className}`}>
      <span className="plain">{children}</span>
      <span className="roll" aria-hidden>
        {[...children].map((c, i) => (/\d/.test(c)
          ? <Reel key={`d${children.length - i}`} digit={Number(c)} />
          : <span key={`c${children.length - i}`}>{c}</span>))}
      </span>
    </span>
  );
}

/* ---------- text morph ---------- */
/** For each letter of the new text, the old letter that becomes it. The order is kept, so letters never cross. */
function shared(a: string[], b: string[]) {
  const best = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) best[i][j] = a[i] === b[j] ? best[i + 1][j + 1] + 1 : Math.max(best[i + 1][j], best[i][j + 1]);
  const from = new Map<number, number>();
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) from.set(j++, i++);
    else if (best[i + 1][j] >= best[i][j + 1]) i++;
    else j++;
  }
  return from;
}

type Letter = { x: number; opacity: string; copy: HTMLElement };
type Snapshot = { width: number; letters: Letter[] } | null;

/** A label that turns into the next one: shared letters slide, the rest fade, and the width follows. */
export class Morph extends Component<{ children: string }> {
  box = createRef<HTMLSpanElement>();
  letters = () => [...this.box.current!.querySelectorAll<HTMLElement>(":scope > [data-letter]")];

  getSnapshotBeforeUpdate(before: { children: string }): Snapshot {
    if (before.children === this.props.children || !this.box.current || calm()) return null;
    // Measured on screen, so a change halfway through another starts from what is seen.
    const at = this.box.current.getBoundingClientRect();
    return {
      width: at.width,
      letters: this.letters().map((el) => ({ x: el.getBoundingClientRect().left - at.left, opacity: getComputedStyle(el).opacity, copy: el.cloneNode(true) as HTMLElement })),
    };
  }

  componentDidUpdate(before: { children: string }, _: unknown, old: Snapshot) {
    const box = this.box.current;
    if (!old || !box) return;
    box.querySelectorAll(":scope > [data-gone]").forEach((el) => el.remove());
    box.getAnimations().forEach((a) => a.cancel());
    const now = this.letters();
    now.forEach((el) => el.getAnimations().forEach((a) => a.cancel()));
    const from = shared([...before.children], [...this.props.children]);
    const at = box.getBoundingClientRect(), spots = now.map((el) => el.getBoundingClientRect().left - at.left);
    const kept = new Set(from.values());
    now.forEach((el, j) => {
      const was = from.has(j) ? old.letters[from.get(j)!] : undefined;
      if (was) el.animate([{ transform: `translateX(${was.x - spots[j]}px)`, opacity: was.opacity }, { transform: "none", opacity: 1 }], { duration: TIME.slow, easing: SPRING });
      else el.animate([{ opacity: 0, filter: "blur(3px)", transform: "translateY(0.25em)" }, { opacity: 1, filter: "blur(0)", transform: "none" }], { duration: TIME.base, delay: 60, easing: EASE, fill: "backwards" });
    });
    old.letters.forEach((letter, i) => {
      if (kept.has(i)) return;
      const { copy } = letter;
      delete copy.dataset.letter;
      copy.dataset.gone = "";
      copy.style.left = `${letter.x}px`;
      box.append(copy);
      copy.animate([{ opacity: letter.opacity, filter: "blur(0)" }, { opacity: 0, filter: "blur(3px)", transform: "translateY(-0.25em)" }], { duration: TIME.micro, easing: "ease-out", fill: "forwards" }).onfinish = () => copy.remove();
    });
    box.animate([{ width: `${old.width}px` }, { width: `${at.width}px` }], { duration: TIME.slow, easing: SPRING });
  }

  render() {
    const text = this.props.children;
    return (
      <span className="morphing">
        <span className="plain">{text}</span>
        <span className="letters" ref={this.box} aria-hidden>{[...text].map((c, i) => <span key={i} data-letter="">{c}</span>)}</span>
      </span>
    );
  }
}

/* ---------- icons ---------- */
const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" } as const;
const ICONS = {
  play: <path d="M4.5 2.5v11l9-5.5z" fill="currentColor" />,
  pause: <path d="M4 2.5h3v11H4zM9 2.5h3v11H9z" fill="currentColor" />,
  menu: <path d="M2.5 5h11M2.5 11h11" {...stroke} />,
  close: <path d="M3.5 3.5l9 9M12.5 3.5l-9 9" {...stroke} />,
  yes: <path d="M3 8.5l3.4 3.5L13 4.5" {...stroke} />,
  no: <path d="M4 4l8 8M12 4l-8 8" {...stroke} />,
  search: <path d="M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.4 10.4l3.1 3.1" {...stroke} />,
};
export type IconName = keyof typeof ICONS;

/** Several icons in one place. The one that leaves blurs away while the next one comes into focus. */
export function IconSwap({ icons, show }: { icons: readonly IconName[]; show: IconName }) {
  return <span className="icon-swap" aria-hidden>{icons.map((name) => <svg key={name} viewBox="0 0 16 16" data-on={name === show}>{ICONS[name]}</svg>)}</span>;
}

/** Turns while something is really running. "done" closes the circle and draws the check, so pass it only after a confirmed success. */
export function Ring({ state }: { state: "idle" | "busy" | "done" }) {
  return (
    <span className="load-ring" data-state={state} aria-hidden>
      <svg viewBox="0 0 20 20"><circle className="load-ring-fill" cx="10" cy="10" r="8" /><circle className="load-ring-line" cx="10" cy="10" r="8" pathLength={1} /><path className="load-ring-check" d="M6.4 10.3l2.5 2.5 4.8-5.2" pathLength={1} /></svg>
    </span>
  );
}

/* ---------- switch ---------- */
export function Switch({ checked, onChange, children }: { checked: boolean; onChange: (on: boolean) => void; children: ReactNode }) {
  const thumb = useRef<HTMLElement>(null);
  const body = useRef<ReturnType<typeof elastic> | null>(null);
  useLayoutEffect(() => {
    const first = !body.current;
    body.current ??= elastic(thumb.current!);
    body.current.to(checked ? 19 : 3, 3, 18, 18, first);
  }, [checked]);
  useEffect(() => () => { body.current?.stop(); body.current = null; }, []);
  return (
    <label className="toggle">
      <input type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="track" aria-hidden><i ref={thumb} /></span>
      {children}
    </label>
  );
}

/* ---------- menus ---------- */
/** Items appear one after another and leave in the opposite order. A closed list cannot be reached with the keyboard. */
export function Pop({ open, className = "", children, ...rest }: { open: boolean; className?: string; children: ReactNode; id?: string; onMouseLeave?: () => void }) {
  const items = Children.toArray(children);
  // Long lists share the last step, so nobody waits for the end of the row.
  const last = Math.min(items.length - 1, 7);
  return (
    <div {...rest} className={`pop ${className}`} data-open={open}>
      {items.map((item, i) => <div key={i} className="pop-item" style={{ "--in": Math.min(i, last), "--out": last - Math.min(i, last) } as React.CSSProperties}>{item}</div>)}
    </div>
  );
}

/* ---------- genie ---------- */
/** Shows its panel while `id` is not empty. It comes out of `origin(id)` and pours back into it; a click halfway turns it around. */
export function Genie({ id, origin, children }: { id: string; origin: (id: string) => HTMLElement | null; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const kept = useRef<ReactNode>(null);
  const before = useRef(id);
  const run = useRef<(ReturnType<typeof genie> & { key: string }) | null>(null);
  const [alive, setAlive] = useState(!!id);
  if (id) kept.current = children;
  useLayoutEffect(() => {
    const was = before.current;
    before.current = id;
    if (was === id) return;
    if (id) setAlive(true);
    if (run.current) {
      if (run.current.key === (id || was) && (!id || !was)) return run.current.reverse();
      run.current.clean();
      run.current = null;
    }
    if (id && was) return;
    const key = id || was, from = origin(key), panel = box.current?.firstElementChild as HTMLElement | null;
    if (!from || !panel || calm()) { if (!id) setAlive(false); return; }
    run.current = { key, ...genie(panel, from, !!id, (open) => {
      const over = run.current;
      run.current = null;
      if (!open) { flushSync(() => setAlive(false)); over?.clean(); }
    }) };
  }, [id]);
  useEffect(() => () => { run.current?.clean(); run.current = null; }, []);
  return id || alive ? <div ref={box} className="genie-box">{kept.current}</div> : null;
}

/* ---------- search ---------- */
/** A magnifying glass that opens into a field. The glass stays where it was; Escape clears it and closes. */
export function SearchField({ value, onChange, label, width = 180 }: { value: string; onChange: (text: string) => void; label: string; width?: number }) {
  const [asked, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null), button = useRef<HTMLButtonElement>(null);
  const open = asked || value !== "";
  return (
    <span className="seek" role="search" data-open={open} style={{ "--full": `${width}px` } as React.CSSProperties}>
      <input ref={input} type="text" aria-label={label} placeholder={label} value={value} tabIndex={open ? 0 : -1} onChange={(e) => onChange(e.target.value)}
        onBlur={() => setOpen(false)} onKeyDown={(e) => { if (e.key !== "Escape") return; onChange(""); setOpen(false); button.current?.focus(); }} />
      <button ref={button} type="button" aria-label={label} aria-expanded={open} tabIndex={open ? -1 : 0} onPointerDown={(e) => open && e.preventDefault()}
        onClick={() => { flushSync(() => setOpen(true)); input.current?.focus(); }}><svg viewBox="0 0 16 16" aria-hidden>{ICONS.search}</svg></button>
    </span>
  );
}
