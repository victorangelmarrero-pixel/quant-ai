"""Actualiza la prueba hacia adelante de paper-reglas.md. Solo lee precios; no envía órdenes.
Uso: python seguir.py carpeta_salida"""
import json
import pathlib
import sys
import time

import pandas as pd

import bajar
import probar

FIRST, LAST = pd.Timestamp("2026-12-28"), pd.Timestamp("2027-06-25")
WARMUP = "2026-11-02T00:00:00Z"
NY = "America/New_York"


def fetch(symbol):
    end = min(pd.Timestamp.now("UTC") - pd.Timedelta("20min"), pd.Timestamp("2027-06-26", tz=NY).tz_convert("UTC"))
    query = dict(timeframe="1Min", start=WARMUP, end=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 feed="sip", adjustment="split", limit=10_000)
    bars = []
    while True:
        answer = bajar.page(symbol, query)
        bars += answer.get("bars") or []
        if not answer.get("next_page_token"):
            break
        query["page_token"] = answer["next_page_token"]
        time.sleep(0.35)
    d = pd.DataFrame(bars)[list("tohlcv")]
    d["t"] = pd.to_datetime(d.t).dt.tz_convert(NY)
    now = pd.Timestamp.now(NY)
    if now.hour < 17:  # la sesión de hoy todavía puede estar incompleta
        d = d[d.t < now.normalize()]
    return d.drop_duplicates("t").sort_values("t")


def save(out, d, sessions, discarded, book):
    """Escribe paper/resultado.json, siempre completo, para la pestaña del dashboard."""
    iso = lambda t: t.isoformat()
    bars = []
    for _, _, _, g in sessions:
        for start, b in g.groupby(g.t.dt.floor("30min")):
            bars.append([iso(start), float(b.o.iloc[0]), float(b.h.max()), float(b.l.min()),
                         float(b.c.iloc[-1]), float(b.v.sum())])
    trades = [] if book is None else [
        dict(entrada=iso(r.entrada), salida=iso(r.salida), lado=int(r.lado),
             precio_entrada=float(r.precio_entrada), precio_salida=float(r.precio_salida), motivo=r.motivo,
             bruto=float(r.bruto), costo=float(r.costo), neto=float(r.neto))
        for r in book.itertuples()
    ]
    result = dict(version=1, actualizado=iso(pd.Timestamp.now("UTC")), ultima_vela=iso(d.t.iloc[-1]),
                  sesiones=len(sessions), dias_descartados=discarded, operaciones=trades, velas_30m=bars)
    target = pathlib.Path(out) / "resultado.json"
    partial = target.with_suffix(".tmp")
    partial.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))
    partial.replace(target)


def main(out):
    probar.RESERVED = LAST.tz_localize(NY) + pd.Timedelta("1D")
    d = fetch("QQQ")
    trades, days = probar.run(d, 0.01)
    warmup = probar.run(d[d.t < FIRST.tz_localize(NY)], 0.01)[1]
    discarded = days["descartados"] - warmup["descartados"]
    sessions = [x for x in probar.sessions(d)[0] if FIRST <= x[0].tz_localize(None) <= LAST]
    trades = trades[(trades.dia >= FIRST) & (trades.dia <= LAST)]
    print("última vela:", d.t.iloc[-1], "| sesiones medidas:", len(sessions), "| días descartados:", discarded)
    if trades.empty:
        save(out, d, sessions, discarded, None)
        print("todavía no hay operaciones")
        return
    probar.verify(trades)
    book = probar.add_money(trades)
    save(out, d, sessions, discarded, book)
    s = probar.summary(book)
    print({k: round(float(v), 2) for k, v in s.items()})
    print("AVISO: la caída pasó de $330" if s["caida_max"] >= 330 else "caída dentro de lo visto en el historial")
    print(book.tail(8)[["entrada", "salida", "lado", "precio_entrada", "precio_salida", "motivo", "neto"]].to_string(index=False))
    book.to_csv(f"{out}/operaciones.csv", index=False)


if __name__ == "__main__":
    main(sys.argv[1])
