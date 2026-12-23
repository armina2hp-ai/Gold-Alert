import os
import json
import requests
import pandas as pd
from datetime import datetime, timezone

# ---------------- SETTINGS ----------------

OANDA_TOKEN = os.environ["OANDA_ACCESS_TOKEN"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

OANDA_URL = "https://api-fxtrade.oanda.com"
INSTRUMENT = "XAU_USD"
GRANULARITY = "M1"
CANDLE_COUNT = 500

STATE_FILE = "last_alert.json"

PERIOD = 18
MULTIPLIER = 4.414


# ---------------- OANDA DATA ----------------

def get_candles():
    url = f"{OANDA_URL}/v3/instruments/{INSTRUMENT}/candles"

    headers = {
        "Authorization": f"Bearer {OANDA_TOKEN}"
    }

    params = {
        "granularity": GRANULARITY,
        "count": CANDLE_COUNT,
        "price": "M"
    }

    response = requests.get(
        url,
        headers=headers,
        params=params,
        timeout=20
    )
    response.raise_for_status()

    candles = response.json()["candles"]

    rows = []

    for candle in candles:
        if not candle["complete"]:
            continue

        mid = candle["mid"]

        rows.append({
            "time": candle["time"],
            "open": float(mid["o"]),
            "high": float(mid["h"]),
            "low": float(mid["l"]),
            "close": float(mid["c"])
        })

    if not rows:
        raise RuntimeError("OANDA returned no completed candles.")

    return pd.DataFrame(rows)


# ---------------- INDICATOR ----------------

def calculate_signals(df):
    src = df["close"]

    wper = PERIOD * 2 - 1

    avrng = src.diff().abs().ewm(
        span=PERIOD,
        adjust=False,
        min_periods=1
    ).mean()

    range_size = avrng.ewm(
        span=wper,
        adjust=False,
        min_periods=1
    ).mean() * MULTIPLIER

    filt_values = []

    filt = float(src.iloc[0])

    for i in range(len(df)):
        x = float(src.iloc[i])
        r = float(range_size.iloc[i])

        previous_filter = filt

        if x - r > previous_filter:
            filt = x - r

        if x + r < previous_filter:
            filt = x + r

        filt_values.append(filt)

    df["filter"] = filt_values
    df["upper"] = df["filter"] + range_size
    df["lower"] = df["filter"] - range_size

    direction = 0
    cond_ini = 0

    waiting_buy = False
    waiting_sell = False

    buy_signal_bar = None
    sell_signal_bar = None

    buy_entries = []
    sell_entries = []

    for i in range(len(df)):
        current_filter = df["filter"].iloc[i]
        previous_filter = (
            df["filter"].iloc[i - 1] if i > 0 else current_filter
        )

        if current_filter > previous_filter:
            direction = 1
        elif current_filter < previous_filter:
            direction = -1

        price = float(src.iloc[i])

        upward = direction == 1
        downward = direction == -1

        long_cond = price > current_filter and upward
        short_cond = price < current_filter and downward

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
            and float(df["low"].iloc[i]) <= float(df["lower"].iloc[i])
        )

        sell_entry = (
            waiting_sell
            and sell_signal_bar is not None
            and i > sell_signal_bar
            and float(df["high"].iloc[i]) >= float(df["upper"].iloc[i])
        )

        buy_entries.append(buy_entry)
        sell_entries.append(sell_entry)

        if buy_entry:
            waiting_buy = False

        if sell_entry:
            waiting_sell = False

    df["buy_entry"] = buy_entries
    df["sell_entry"] = sell_entries

    return df


# ---------------- TELEGRAM ----------------

def send_telegram(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    response = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message
        },
        timeout=20
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")


# ---------------- STATE ----------------

def read_last_processed():
    if not os.path.exists(STATE_FILE):
        return None

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)

    return data.get("last_processed")


def save_last_processed(timestamp):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(
            {"last_processed": timestamp},
            file,
            indent=2
        )


# ---------------- MAIN ----------------

def main():
    df = get_candles()
    df = calculate_signals(df)

    last_processed = read_last_processed()

    latest_time = df.iloc[-1]["time"]

    # First run: initialize state without sending old alerts.
    if last_processed is None:
        save_last_processed(latest_time)
        print(f"Initialized. Latest completed candle: {latest_time}")
        return

    new_candles = df[df["time"] > last_processed]

    if new_candles.empty:
        print("No new completed candles.")
        return

    for _, candle in new_candles.iterrows():
        time_text = candle["time"]

        dt = datetime.fromisoformat(
            time_text.replace("Z", "+00:00")
        ).astimezone(timezone.utc)

        formatted_time = dt.strftime("%Y-%m-%d %H:%M UTC")

        if candle["buy_entry"]:
            message = (
                "🟢 XAUUSD — BUY ENTRY\n"
                "RF B&S Retest Signal\n"
                f"Time: {formatted_time}\n"
                f"Price: {candle['close']:.3f}\n"
                "OANDA | M1"
            )

            send_telegram(message)
            print(f"BUY alert sent: {time_text}")

        elif candle["sell_entry"]:
            message = (
                "🔴 XAUUSD — SELL ENTRY\n"
                "RF B&S Retest Signal\n"
                f"Time: {formatted_time}\n"
                f"Price: {candle['close']:.3f}\n"
                "OANDA | M1"
            )

            send_telegram(message)
            print(f"SELL alert sent: {time_text}")

    save_last_processed(latest_time)
    print(f"Processed through: {latest_time}")


if __name__ == "__main__":
    main()
