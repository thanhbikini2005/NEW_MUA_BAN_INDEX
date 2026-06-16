"""
intraday_vndirect.py — wrapper gửi báo cáo intraday VNDirect cho WATCHLIST.
File này được thêm để workflow stock_bot.yml chạy đúng vì workflow đang gọi intraday_vndirect.py.
"""
import os
import time
from datetime import datetime
import requests
import pytz

from intraday_fetcher import fetch_all_intraday, format_intraday_block

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
WATCHLIST = [s.strip().upper() for s in os.getenv("WATCHLIST", "VNM,HPG,VIC,VHM,FPT,MWG,TCB,VCB,BID,CTG").split(",") if s.strip()]
VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")


def send_telegram(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(text)
        return
    max_len = 4000
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > max_len:
            chunks.append(cur)
            cur = line + "\n"
        else:
            cur += line + "\n"
    if cur:
        chunks.append(cur)

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for chunk in chunks:
        r = requests.post(url, data={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        if r.status_code != 200:
            print(f"TG lỗi: {r.status_code} {r.text[:120]}")
        time.sleep(0.3)


def run_intraday():
    now = datetime.now(VN_TZ).strftime("%d/%m/%Y %H:%M")
    blocks = [
        f"<b>📡 BÁO CÁO INTRADAY VNDirect</b>",
        f"<b>{now}</b>",
        "",
    ]
    for sym in WATCHLIST:
        print(f"Intraday {sym}...")
        try:
            data = fetch_all_intraday(sym)
            blocks.append(format_intraday_block(data))
        except Exception as e:
            blocks.append(f"━━━━━━━━━━━━━━━━━━━━━━━\n❌ <b>{sym}</b> — lỗi intraday: {e}")
        blocks.append("\n")
        time.sleep(0.5)
    send_telegram("\n".join(blocks))


if __name__ == "__main__":
    run_intraday()
