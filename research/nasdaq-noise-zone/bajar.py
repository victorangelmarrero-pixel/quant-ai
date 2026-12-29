"""Baja velas de 1 minuto de Alpaca (solo lectura de precios; no toca ninguna cuenta).
La clave real la pone la red del entorno: aquí solo va un texto de relleno.
Uso: python bajar.py SIMBOLO sip|iex carpeta_salida"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

HOST = "https://data.alpaca.markets"
START, END = "2016-01-01T00:00:00Z", "2026-11-28T00:00:00Z"  # el periodo reservado queda fuera
HEADERS = {"APCA-API-KEY-ID": "relleno", "APCA-API-SECRET-KEY": "relleno"}


def page(symbol, query):
    url = f"{HOST}/v2/stocks/{symbol}/bars?{urllib.parse.urlencode(query)}"
    for attempt in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                sys.exit(f"Alpaca respondió {e.code}: {e.read()[:300]!r}")
        except urllib.error.URLError as e:
            if attempt == 5:
                sys.exit(f"Sin conexión: {e}")
        time.sleep(2**attempt)
    sys.exit("Alpaca no respondió después de 6 intentos")


def main(symbol, feed, out):
    query = dict(timeframe="1Min", start=START, end=END, feed=feed, adjustment="split", limit=10_000)
    bars = []
    while True:
        answer = page(symbol, query)
        bars += answer.get("bars") or []
        token = answer.get("next_page_token")
        if not token:
            break
        query["page_token"] = token
        time.sleep(0.35)  # límite gratis: 200 consultas por minuto
    if not bars:
        sys.exit("Alpaca no devolvió velas")
    d = pd.DataFrame(bars)[list("tohlcv")]
    d["t"] = pd.to_datetime(d.t).dt.tz_convert("America/New_York")
    d = d.drop_duplicates("t").sort_values("t")
    d.to_pickle(f"{out}/{symbol}-{feed}-1min.pkl")
    print(symbol, feed, len(d), "velas,", d.t.iloc[0], "a", d.t.iloc[-1])


if __name__ == "__main__":
    main(*sys.argv[1:4])
