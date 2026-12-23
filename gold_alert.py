import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone

# ---------------- SETTINGS ----------------

DATA_URL = "https://biquote.io/api/XAUUSD/ohlc?interval=1m&limit=100"

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = "last_alert.json"

PERIOD = 18
MULTIPLIER = 4.414


# ---------------- DATA ----------------

def get_candles():
    request = urllib.request.Request(
        DATA_URL,
        headers={"User-Agent": "Mozilla/5.0"}
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    bars = data["bars"]

    rows = []

    for bar in bars:
        if bar.get("isOpen") is True:
            continue

        rows.append({
            "time": bar["openTime"],
            "open": float(bar["open"]),
            "high": float(bar["high"]),
            "low": float(bar["low"]),
            "close": float(bar["close"])
        })

    rows.sort(key=lambda x: x["time"])

    if len(rows) < PERIOD + 5:
        raise RuntimeError("Not enough completed candles.")

    return rows


# ---------------- EMA ----------------

def ema(values, span):
    alpha = 2.0 / (span + 1.0)
    result = []
    current = values[0]

    for value in values:
        current = alpha * value + (1 - alpha) * current
        result.append(current)

    return result


# ---------------- RANGE FILTER ----------------

def calculate_signals(rows):
    closes = [r["close"] for r in rows]

    changes = [0.0]
    for i in range(1, len(closes)):
        changes.append(abs(closes[i] - closes[i - 1]))

    avrng = ema(changes, PERIOD)
    range_size = ema(avrng, PERIOD * 2 - 1)

    range_size = [x * MULTIPLIER for x in range_size]

    filters = []
    filt = closes[0]

    for i, price in enumerate(closes):
        r = range_size[i]

        if price - r > filt:
            filt = price - r

        if price + r < filt:
            filt = price + r

        filters.append(filt)

    for i, row in enumerate(rows):
        row["filter"] = filters[i]
        row["upper"] = filters[i] + range_size[i]
        row["lower"] = filters[i] - range_size[i]

    direction = 0
    cond_ini = 0

    waiting_buy = False
    waiting_sell = False

    buy_signal_bar = None
    sell_signal_bar = None

    for i, row in enumerate(rows):
        current_filter = row["filter"]
        previous_filter = filters[i - 1] if i > 0 else current_filter

        if current_filter > previous_filter:
            direction = 1
        elif current_filter < previous_filter:
            direction = -1

        price = row["close"]

        long_cond = price > current_filter and direction == 1
        short_cond = price < current_filter and direction == -1

        previous_cond_ini = cond_ini

        if long_cond:
            cond_ini = 1
        elif short_cond:
            cond_ini = -1

        buy_signal = long_cond and previous_cond_ini == -1
        sell_signal = short_cond and previous_cond_ini == 1

        if buy_signal:
            waiting_buy = True
            waiting_sell = False
            buy_signal_bar = i
            sell_signal_bar = None

        if sell_signal:
            waiting_sell = True
            waiting_buy = False
            sell_signal_bar = i
            buy_signal_bar = None

        buy_entry = (
            waiting_buy
            and buy_signal_bar is not None
            and i > buy_signal_bar
            and row["low"] <= row["lower"]
        )

        sell_entry = (
            waiting_sell
            and sell_signal_bar is not None
            and i > sell_signal_bar
            and row["high"] >= row["upper"]
        )

        row["buy_entry"] = buy_entry
        row["sell_entry"] = sell_entry

        if buy_entry:
            waiting_buy = False

        if sell_entry:
            waiting_sell = False

    return rows


# ---------------- TELEGRAM ----------------

def send_telegram(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message
    }).encode("utf-8")

    request = urllib.request.Request(url, data=payload)

    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")


# ---------------- STATE ----------------

def read_last_processed():
    if not os.path.exists(STATE_FILE):
        return None

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        return json.load(file).get("last_processed")


def save_last_processed(timestamp):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump({"last_processed": timestamp}, file, indent=2)


# ---------------- MAIN ----------------

def main():
    rows = calculate_signals(get_candles())

    last_processed = read_last_processed()
    latest_time = rows[-1]["time"]

    if last_processed is None:
        save_last_processed(latest_time)
        print(f"Initialized: {latest_time}")
        return

    new_rows = [
        row for row in rows
        if row["time"] > last_processed
    ]

    if not new_rows:
        print("No new candles.")
        return

    for row in new_rows:
        dt = datetime.fromisoformat(
            row["time"].replace("Z", "+00:00")
        ).astimezone(timezone.utc)

        formatted_time = dt.strftime("%Y-%m-%d %H:%M UTC")

        if row["buy_entry"]:
            message = (
                "🟢 XAUUSD — BUY ENTRY\n"
                "RF B&S Retest Signal\n"
                f"Time: {formatted_time}\n"
                f"Price: {row['close']:.3f}\n"
                "BIQuote | M1"
            )
            send_telegram(message)
            print("BUY alert sent:", row["time"])

        elif row["sell_entry"]:
            message = (
                "🔴 XAUUSD — SELL ENTRY\n"
                "RF B&S Retest Signal\n"
                f"Time: {formatted_time}\n"
                f"Price: {row['close']:.3f}\n"
                "BIQuote | M1"
            )
            send_telegram(message)
            print("SELL alert sent:", row["time"])

    save_last_processed(latest_time)
    print("Processed through:", latest_time)


if __name__ == "__main__":
    main()
