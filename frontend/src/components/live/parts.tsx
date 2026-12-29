import { type ReactNode } from "react";
import { useKept } from "../../live";
import { useThumb } from "../../motion";
import { Edge } from "../motion";

export { Figure } from "../motion";

/** Where a panel's figures come from. It shows when the cursor rests on the title. */
const SOURCE = {
  saved: ["Guardado por el bot", "Sale tal como está en los archivos de la prueba."],
  rebuilt: ["Reconstruido", "La prueba no lo guardó. Se recalcula con sus mismas reglas y precios."],
  simulated: ["Simulado", "Cálculo con precios del pasado. No pasó en vivo."],
  weekly: ["Simulado con precios nuevos", "Se calcula cada sábado con los precios de la semana. No envía órdenes."],
} as const;
export type Origin = keyof typeof SOURCE;

/** A panel that stays open through refreshes, failed reads and reloads. */
export function Disclosure({ id, label, children }: { id: string; label: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useKept(`qa.live.open.${id}`, false);
  return <details open={open} onToggle={(e) => { if (e.currentTarget.open !== open) setOpen(e.currentTarget.open); }}><summary>{label}</summary>{children}</details>;
}

/** A glass panel with its heading. */
export function Glass({ title, source, aside, children, className = "", id }: { id?: string; title: string; source?: Origin; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section id={id} className={`glass ${className}`} aria-label={title}>
      <Edge />
      <header><h2 title={source && `${SOURCE[source][0]}. ${SOURCE[source][1]}`}>{title}</h2>{aside && <div className="aside">{aside}</div>}</header>
      {children}
    </section>
  );
}

export function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: Record<T, string>; onChange: (v: T) => void }) {
  const box = useThumb<HTMLDivElement>();
  return (
    <div className="choice" role="group" aria-label={label} ref={box}>
      <span className="thumb" aria-hidden />
      {(Object.keys(options) as T[]).map((o) => (
        <button key={o} aria-pressed={o === value} onClick={() => onChange(o)}>{options[o]}</button>
      ))}
    </div>
  );
}

export function Select({ label, value, onChange, children }: { label: string; value: string; onChange: (v: string) => void; children: ReactNode }) {
  return (
    <label className="select">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>{children}</select>
    </label>
  );
}
