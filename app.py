import os
import time
import requests
from flask import Flask, render_template, jsonify, request

app = Flask(__name__)

ENDPOINTS = [
    "https://data-api.binance.vision/api/v3",
    "https://api.binance.com/api/v3",
    "https://api1.binance.com/api/v3",
    "https://api2.binance.com/api/v3",
    "https://api3.binance.com/api/v3",
]

TRACKED_PAIRS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT",
    "XRPUSDT", "DOGEUSDT", "JASMYUSDT", "INITUSDT",
    "PEPEUSDT", "SUIUSDT", "ADAUSDT", "AVAXUSDT"
]

_active_endpoint = None


def binance_get(path, params=None):
    global _active_endpoint
    ordered = (
        [_active_endpoint] + [e for e in ENDPOINTS if e != _active_endpoint]
        if _active_endpoint
        else ENDPOINTS
    )
    last_err = None
    for base in ordered:
        try:
            r = requests.get(f"{base}{path}", params=params, timeout=6)
            if r.status_code == 200:
                _active_endpoint = base
                return r.json(), base
            last_err = f"HTTP {r.status_code} on {base}"
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(last_err or "All Binance endpoints unreachable")


def calc_ema(values, period):
    ema = [None] * len(values)
    if len(values) < period:
        return ema
    k = 2 / (period + 1)
    ema[period - 1] = sum(values[:period]) / period
    for i in range(period, len(values)):
        ema[i] = values[i] * k + ema[i - 1] * (1 - k)
    return ema


def calc_rsi(closes, period=14):
    rsi = [None] * len(closes)
    if len(closes) <= period:
        return rsi
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_g, avg_l = gains / period, losses / period
    rsi[period] = 100.0 if avg_l == 0 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = d if d > 0 else 0.0
        l = -d if d < 0 else 0.0
        avg_g = (avg_g * (period - 1) + g) / period
        avg_l = (avg_l * (period - 1) + l) / period
        rsi[i] = 100.0 if avg_l == 0 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    return rsi


def calc_atr(candles, period=14):
    atr = [None] * len(candles)
    if len(candles) <= period:
        return atr
    trs = []
    for i, c in enumerate(candles):
        if i == 0:
            trs.append(c["h"] - c["l"])
        else:
            pc = candles[i - 1]["c"]
            trs.append(max(c["h"] - c["l"], abs(c["h"] - pc), abs(c["l"] - pc)))
    atr[period] = sum(trs[1 : period + 1]) / period
    for i in range(period + 1, len(candles)):
        atr[i] = (atr[i - 1] * (period - 1) + trs[i]) / period
    return atr


def analyze_candles(candles):
    if len(candles) < 30:
        return None, [], [], []
    closes = [c["c"] for c in candles]
    ema9 = calc_ema(closes, 9)
    ema21 = calc_ema(closes, 21)
    rsi14 = calc_rsi(closes, 14)
    atr14 = calc_atr(candles, 14)

    signal = None
    for i in range(len(candles) - 1, max(21, len(candles) - 25), -1):
        if ema9[i - 1] is None or ema21[i - 1] is None or rsi14[i] is None:
            continue
        prev_bull = ema9[i - 1] <= ema21[i - 1]
        curr_bull = ema9[i] > ema21[i]
        prev_bear = ema9[i - 1] >= ema21[i - 1]
        curr_bear = ema9[i] < ema21[i]
        avg_vol = sum(c["v"] for c in candles[i - 10 : i]) / 10.0
        vol_ok = candles[i]["v"] >= avg_vol * 1.1

        if prev_bull and curr_bull and 45 <= rsi14[i] <= 75:
            entry = candles[i]["c"]
            risk = (atr14[i] or entry * 0.01) * 1.4
            signal = {
                "type": "LONG",
                "label": "APEX LONG" if vol_ok else "BOUNCE LONG",
                "index": i,
                "time": candles[i]["t"],
                "entry": entry,
                "sl": entry - risk,
                "tp135": entry + risk * 1.35,
                "tp2": entry + risk * 2.0,
                "rsi": round(rsi14[i], 1),
            }
            break
        if prev_bear and curr_bear and 25 <= rsi14[i] <= 55:
            entry = candles[i]["c"]
            risk = (atr14[i] or entry * 0.01) * 1.4
            signal = {
                "type": "SHORT",
                "label": "APEX SHORT" if vol_ok else "BOUNCE SHORT",
                "index": i,
                "time": candles[i]["t"],
                "entry": entry,
                "sl": entry + risk,
                "tp135": entry - risk * 1.35,
                "tp2": entry - risk * 2.0,
                "rsi": round(rsi14[i], 1),
            }
            break
    return signal, ema9, ema21, rsi14


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/markets")
def api_markets():
    try:
        import json
        data, endpoint = binance_get(
            "/ticker/24hr",
            params={"symbols": json.dumps(TRACKED_PAIRS)},
        )
        rows = []
        for d in data:
            rows.append({
                "symbol": d["symbol"],
                "price": float(d["lastPrice"]),
                "change": float(d["priceChangePercent"]),
                "volume": float(d["quoteVolume"]),
                "high": float(d["highPrice"]),
                "low": float(d["lowPrice"]),
            })
        rows.sort(key=lambda x: x["change"], reverse=True)
        return jsonify({"ok": True, "endpoint": endpoint, "data": rows})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 502


@app.route("/api/detail")
def api_detail():
    symbol = request.args.get("symbol", "BTCUSDT").upper()
    interval = request.args.get("interval", "15m")
    try:
        klines, endpoint = binance_get(
            "/klines",
            params={"symbol": symbol, "interval": interval, "limit": 120},
        )
        ticker, _ = binance_get("/ticker/24hr", params={"symbol": symbol})
        depth, _ = binance_get("/depth", params={"symbol": symbol, "limit": 15})

        candles = [
            {
                "t": k[0],
                "o": float(k[1]),
                "h": float(k[2]),
                "l": float(k[3]),
                "c": float(k[4]),
                "v": float(k[5]),
                "tbv": float(k[9]),
            }
            for k in klines
        ]
        signal, ema9, ema21, rsi14 = analyze_candles(candles)
        return jsonify({
            "ok": True,
            "endpoint": endpoint,
            "symbol": symbol,
            "interval": interval,
            "price": float(ticker["lastPrice"]),
            "change": float(ticker["priceChangePercent"]),
            "candles": candles,
            "ema9": ema9,
            "ema21": ema21,
            "rsi14": rsi14,
            "signal": signal,
            "depth": {
                "bids": depth.get("bids", [])[:12],
                "asks": depth.get("asks", [])[:12],
            },
            "ts": int(time.time() * 1000),
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 502


@app.route("/api/poa")
def api_poa():
    interval = request.args.get("interval", "15m")
    results = []
    for sym in TRACKED_PAIRS[:8]:
        try:
            klines, _ = binance_get(
                "/klines", params={"symbol": sym, "interval": interval, "limit": 60}
            )
            candles = [
                {
                    "t": k[0], "o": float(k[1]), "h": float(k[2]),
                    "l": float(k[3]), "c": float(k[4]), "v": float(k[5]),
                    "tbv": float(k[9]),
                }
                for k in klines
            ]
            sig, _, _, _ = analyze_candles(candles)
            if sig:
                sig["symbol"] = sym
                sig["current_price"] = candles[-1]["c"]
                results.append(sig)
        except Exception:
            continue
    return jsonify({"ok": True, "interval": interval, "signals": results})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
