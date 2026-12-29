"""Zona de ruido: motor y evaluación según preregistro.md.
Uso: python probar.py velas.pkl sip|iex carpeta_salida [SIMBOLO]"""
import sys

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

STAKE = 1500
LOOKBACK = 14
DECISIONS = [f"{h:02d}:{m:02d}" for h in range(10, 16) for m in (0, 30)]
PUBLISHED = pd.Timestamp("2024-05-10")
RESERVED = pd.Timestamp("2026-11-28", tz="America/New_York")


def sessions(d):
    """Lista de (fecha, cierre, velas de la sesión regular)."""
    d = d[d.t < RESERVED]
    cal = mcal.get_calendar("NYSE").schedule(d.t.min().date(), d.t.max().date(), tz="America/New_York")
    by_day = dict(tuple(d.groupby(d.t.dt.date)))
    out, missing = [], 0
    for day, row in cal.iterrows():
        g = by_day.get(day.date())
        if g is not None:
            g = g[(g.t >= row.market_open) & (g.t < row.market_close)].reset_index(drop=True)
        if g is None or g.empty:
            missing += 1
            continue
        out.append((day, row.market_open, row.market_close, g))
    return out, missing


def run(d, hard_stop=None, max_gap="5min"):
    """Devuelve (operaciones, cuenta de días). Una posición a la vez; todo cierra el mismo día."""
    days, missing = sessions(d)
    max_gap = pd.Timedelta(max_gap)
    history, prev_close, trades, skipped = [], None, [], 0
    for day, opens, closes, g in days:
        t, o, h, l, c = g.t, g.o.values, g.h.values, g.l.values, g.c.values
        vwap = ((g.h + g.l + g.c) / 3 * g.v).cumsum().values / np.maximum(g.v.cumsum().values, 1e-9)
        spots, valid = {}, t.iloc[0] - opens <= max_gap
        for hm in DECISIONS:
            when = day.tz_localize(None).tz_localize("America/New_York") + pd.Timedelta(hm + ":00")
            if when >= closes:
                break
            i = int(t.searchsorted(when))  # primera vela que empieza en la hora de decisión o después
            if i == 0 or i >= len(g) or t.iloc[i] - when > max_gap or when - t.iloc[i - 1] > max(max_gap, bar_size(t)):
                valid = False
                break
            spots[hm] = i
        moves = {hm: abs(c[i - 1] / o[0] - 1) for hm, i in spots.items()}
        ready = valid and prev_close is not None and len(history) >= LOOKBACK
        if ready:
            pos = 0
            order = list(spots.items())
            for k, (hm, i) in enumerate(order):
                past = [m[hm] for m in history[-LOOKBACK:] if hm in m]
                noise = np.mean(past)
                hi, lo = max(o[0], prev_close) * (1 + noise), min(o[0], prev_close) * (1 - noise)
                price, vw = c[i - 1], vwap[i - 1]
                want = 1 if price > max(hi, vw) else -1 if price < min(lo, vw) else 0
                keep = pos == 1 and price >= max(hi, vw) or pos == -1 and price <= min(lo, vw)
                if pos and not keep:
                    trades.append((day, t_in, t.iloc[i], pos, p_in, o[i], "señal"))
                    pos = 0
                if pos == 0 and want:
                    pos, t_in, p_in = want, t.iloc[i], o[i]
                if pos and hard_stop:
                    stop = p_in * (1 - pos * hard_stop)
                    until = order[k + 1][1] if k + 1 < len(order) else len(g)
                    for j in range(i, until):
                        if pos * ((l[j] if pos > 0 else h[j]) - stop) <= 0:
                            fill = o[j] if j > i and pos * (o[j] - stop) <= 0 else stop
                            trades.append((day, t_in, t.iloc[j], pos, p_in, fill, "stop"))
                            pos = 0
                            break
            if pos:
                trades.append((day, t_in, closes, pos, p_in, c[-1], "cierre"))
        elif not valid:
            skipped += 1
        if valid:
            history.append(moves)
        prev_close = c[-1]
    cols = ["dia", "entrada", "salida", "lado", "precio_entrada", "precio_salida", "motivo"]
    return pd.DataFrame(trades, columns=cols), dict(dias=len(days), sin_datos=missing, descartados=skipped)


def bar_size(t):
    return t.diff().median()


def add_money(x, extra=None):
    x = x.copy()
    x["bruto"] = STAKE * x.lado * (x.precio_salida / x.precio_entrada - 1)
    rate = np.maximum(2e-4, 0.02 / x.precio_entrada) if extra is None else extra
    x["costo"] = STAKE * rate
    x["neto"] = x.bruto - x.costo
    return x


def summary(x):
    win, lose = x.neto[x.neto > 0], x.neto[x.neto <= 0]
    equity = np.r_[0, x.neto.cumsum()]
    return dict(
        operaciones=len(x), bruto=x.bruto.sum(), costo=x.costo.sum(), neto=x.neto.sum(),
        profit_factor=win.sum() / -lose.sum() if lose.sum() else np.inf,
        ganancia_prom=win.mean(), perdida_prom=-lose.mean(), aciertos=len(win) / max(len(x), 1),
        bruto_sobre_costo=x.bruto.sum() / x.costo.sum(), caida_max=(np.maximum.accumulate(equity) - equity).max(),
    )


def window_ok(s):
    return bool(s["operaciones"] >= 100 and s["neto"] > 0 and s["profit_factor"] >= 1.15
                and s["ganancia_prom"] > s["perdida_prom"] and s["bruto_sobre_costo"] >= 2 and s["caida_max"] <= 375)


def verify(x):
    assert (x.salida >= x.entrada).all() and (x.entrada.iloc[1:].values >= x.salida.iloc[:-1].values).all(), "superpuestas"
    assert (x.entrada.dt.date == x.dia.dt.date).all() and (x.salida.dt.date == x.dia.dt.date).all(), "pasó la noche"


def evaluate(d, feed):
    all_days = [s[0] for s in sessions(d)[0]]
    split = pd.Timestamp("2021-01-01") if feed == "sip" else all_days[len(all_days) // 2]
    rows, books = [], []
    for name, stop in (("V1", None), ("V2", 0.01)):
        raw, count = run(d, stop)
        verify(raw)
        x, hard = add_money(raw), add_money(raw, 5e-4)
        first, second = summary(x[x.dia < split]), summary(x[x.dia >= split])
        daily = x.groupby("dia").neto.sum().reindex(all_days[LOOKBACK:], fill_value=0)
        yearly = daily.groupby(daily.index.year).sum()
        total = summary(x)
        t = daily.mean() / daily.std() * len(daily) ** 0.5
        since = x[x.dia >= PUBLISHED].neto.sum()
        passed = (window_ok(first) and window_ok(second) and (yearly > 0).mean() >= 0.6 and t >= 2.24
                  and hard.neto.sum() > 0 and since > 0)
        for label, s in (("ventana 1", first), ("ventana 2", second), ("todo", total)):
            rows.append(dict(version=name, periodo=label, **s))
        print(name, count, "corte", split.date(), "| t", round(t, 2), "| años", yearly.round(0).to_dict(),
              "| neto a 0.05%", round(hard.neto.sum(), 2), "| desde publicación", round(since, 2),
              "| 14 mejores días", round(daily.nlargest(14).sum(), 2), "| PASA" if passed else "| NO PASA")
        books.append(x.assign(version=name))
    first_day, last_day = sessions(d)[0][LOOKBACK], sessions(d)[0][-1]
    print("comprar y mantener", round(STAKE * (last_day[3].c.iloc[-1] / first_day[3].o.iloc[0] - 1), 2))
    return pd.DataFrame(rows), pd.concat(books)


if __name__ == "__main__":
    path, feed, out = sys.argv[1:4]
    symbol = sys.argv[4] if len(sys.argv) > 4 else "QQQ"
    table, book = evaluate(pd.read_pickle(path), feed)
    print(table.round(2).to_string(index=False))
    table.to_csv(f"{out}/{symbol}-resultados.csv", index=False)
    book.to_csv(f"{out}/{symbol}-operaciones.csv", index=False)
