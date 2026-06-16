"""
intraday_fetcher.py
Fetch dữ liệu trong ngày từ VNDirect API (miễn phí, ~15p delay):
  - Giá realtime (open/high/low/close/vol)
  - Khối lượng + giá trị giao dịch theo giờ
  - Giao dịch khối ngoại (mua/bán KL + giá trị)
  - Mua chủ động / Bán chủ động
  - Top độ sâu lệnh (3 bước giá tốt nhất)
"""

import requests
import pandas as pd
from datetime import datetime, date
import pytz

VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

def _get(url, params=None, timeout=12):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"    [fetch err] {url[:60]}... → {e}")
        return {}

# ─────────────────────────────────────────────────────────────
# 1. GIÁ & THÔNG SỐ CƠ BẢN TRONG NGÀY
# ─────────────────────────────────────────────────────────────
def fetch_quote(ticker: str) -> dict:
    """Giá, KL, tham chiếu, trần/sàn, NN từ VNDirect."""
    url = "https://api.vndirect.com.vn/v4/stocks"
    params = {"q": f"codeList:{ticker}", "fields": "code,floor,type,refPrice,ceilingPrice,floorPrice,matchedPrice,matchedVolume,priceChange,pctChange,totalVolume,totalValue,foreignBuyVolume,foreignSellVolume,foreignBuyValue,foreignSellValue,time"}
    data = _get(url, params)
    items = data.get("data", [])
    if not items:
        return {}
    return items[0]

# ─────────────────────────────────────────────────────────────
# 2. LỊCH SỬ GIÁ TRONG NGÀY (intraday OHLCV từng phiên 5 phút)
# ─────────────────────────────────────────────────────────────
def fetch_intraday_ohlcv(ticker: str) -> pd.DataFrame:
    """OHLCV 5 phút trong ngày từ VNDirect."""
    today = date.today().strftime("%Y-%m-%d")
    url = "https://api.vndirect.com.vn/v4/vnmarket-prices"
    params = {
        "q": f"code:{ticker}~date:{today}",
        "fields": "code,date,time,open,high,low,close,volume,value",
        "sort": "time",
        "size": 200,
    }
    data = _get(url, params)
    rows = data.get("data", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    for col in ["open","high","low","close","volume","value"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df

# ─────────────────────────────────────────────────────────────
# 3. GIAO DỊCH KHỐI NGOẠI TRONG NGÀY
# ─────────────────────────────────────────────────────────────
def fetch_foreign(ticker: str) -> dict:
    """Mua/bán khối ngoại KL + giá trị từ quote."""
    q = fetch_quote(ticker)
    if not q:
        return {}
    try:
        buy_vol  = float(q.get("foreignBuyVolume",  0) or 0)
        sell_vol = float(q.get("foreignSellVolume", 0) or 0)
        buy_val  = float(q.get("foreignBuyValue",   0) or 0)
        sell_val = float(q.get("foreignSellValue",  0) or 0)
        net_vol  = buy_vol - sell_vol
        net_val  = buy_val - sell_val
        return {
            "buy_vol":  buy_vol,  "sell_vol": sell_vol,
            "buy_val":  buy_val,  "sell_val": sell_val,
            "net_vol":  net_vol,  "net_val":  net_val,
        }
    except Exception:
        return {}

# ─────────────────────────────────────────────────────────────
# 4. MUA CHỦ ĐỘNG / BÁN CHỦ ĐỘNG (buy-side vs sell-side)
# ─────────────────────────────────────────────────────────────
def fetch_order_flow(ticker: str) -> dict:
    """Mua chủ động vs bán chủ động từ VNDirect trading statistics."""
    url = "https://api.vndirect.com.vn/v4/vnmarket-statistics"
    today = date.today().strftime("%Y-%m-%d")
    params = {
        "q": f"code:{ticker}~date:{today}",
        "fields": "code,date,buyQuantity,sellQuantity,buyValue,sellValue,unknownQuantity",
        "size": 1,
    }
    data = _get(url, params)
    rows = data.get("data", [])
    if not rows:
        return {}
    row = rows[0]
    try:
        buy_q  = float(row.get("buyQuantity",     0) or 0)
        sell_q = float(row.get("sellQuantity",    0) or 0)
        buy_v  = float(row.get("buyValue",        0) or 0)
        sell_v = float(row.get("sellValue",       0) or 0)
        unk_q  = float(row.get("unknownQuantity", 0) or 0)
        total  = buy_q + sell_q + unk_q or 1
        return {
            "buy_qty":  buy_q,  "sell_qty": sell_q,
            "buy_val":  buy_v,  "sell_val": sell_v,
            "unk_qty":  unk_q,
            "buy_pct":  buy_q / total * 100,
            "sell_pct": sell_q / total * 100,
        }
    except Exception:
        return {}

# ─────────────────────────────────────────────────────────────
# 5. ĐỘ SÂU LỆNH (top 3 bid/ask)
# ─────────────────────────────────────────────────────────────
def fetch_order_book(ticker: str) -> dict:
    """Top 3 giá mua / giá bán từ VNDirect depth."""
    url = "https://api.vndirect.com.vn/v4/vnmarket-depths"
    params = {"q": f"code:{ticker}", "size": 1}
    data = _get(url, params)
    rows = data.get("data", [])
    if not rows:
        return {}
    row = rows[0]
    bids, asks = [], []
    for i in range(1, 4):
        bp = row.get(f"bidPrice{i}"); bq = row.get(f"bidQuantity{i}")
        ap = row.get(f"askPrice{i}"); aq = row.get(f"askQuantity{i}")
        if bp: bids.append({"price": float(bp), "qty": int(bq or 0)})
        if ap: asks.append({"price": float(ap), "qty": int(aq or 0)})
    total_bid = sum(b["qty"] for b in bids)
    total_ask = sum(a["qty"] for a in asks)
    return {"bids": bids, "asks": asks,
            "total_bid": total_bid, "total_ask": total_ask}

# ─────────────────────────────────────────────────────────────
# 6. TỔNG HỢP TẤT CẢ → 1 dict
# ─────────────────────────────────────────────────────────────
def fetch_all_intraday(ticker: str) -> dict:
    ticker = ticker.strip().upper()
    print(f"    Fetch intraday {ticker}...", end=" ", flush=True)
    quote  = fetch_quote(ticker)
    foreign = fetch_foreign(ticker)   # dùng lại quote đã fetch
    flow   = fetch_order_flow(ticker)
    book   = fetch_order_book(ticker)
    ohlcv  = fetch_intraday_ohlcv(ticker)
    print("OK" if quote else "EMPTY")

    # Tính KL/giá trị tích lũy theo giờ từ ohlcv
    hourly_vol = {}
    hourly_val = {}
    if not ohlcv.empty and "time" in ohlcv.columns and "volume" in ohlcv.columns:
        ohlcv["hour"] = ohlcv["time"].astype(str).str[:2]
        for h, grp in ohlcv.groupby("hour"):
            hourly_vol[h] = int(grp["volume"].sum())
            hourly_val[h] = float(grp["value"].sum()) if "value" in grp else 0

    return {
        "ticker":    ticker,
        "quote":     quote,
        "foreign":   foreign,
        "flow":      flow,
        "book":      book,
        "ohlcv":     ohlcv,
        "hourly_vol": hourly_vol,
        "hourly_val": hourly_val,
    }

# ─────────────────────────────────────────────────────────────
# 7. FORMAT → block Telegram
# ─────────────────────────────────────────────────────────────
def fmt(v): return f"{v:,.0f}" if v else "—"
def fmt_b(v): return f"{v/1e9:.2f} tỷ" if v and v >= 1e9 else (f"{v/1e6:.1f} tr" if v and v >= 1e6 else fmt(v))
def fmt_vol(v): return f"{v/1e6:.2f}M" if v >= 1e6 else (f"{v/1e3:.0f}K" if v >= 1e3 else str(int(v)))
def bar_chart(val, max_val, width=8):
    if max_val == 0: return "░" * width
    filled = round(val / max_val * width)
    return "█" * filled + "░" * (width - filled)

def format_intraday_block(d: dict) -> str:
    ticker  = d["ticker"]
    q       = d["quote"]
    foreign = d["foreign"]
    flow    = d["flow"]
    book    = d["book"]
    hourly_vol = d["hourly_vol"]
    hourly_val = d["hourly_val"]

    lines = []
    now_str = datetime.now(VN_TZ).strftime("%H:%M %d/%m/%Y")

    # ── Header ───────────────────────────────────────────────
    if q:
        price    = float(q.get("matchedPrice", 0) or 0)
        ref      = float(q.get("refPrice",     0) or 0)
        ceil_p   = float(q.get("ceilingPrice", 0) or 0)
        floor_p  = float(q.get("floorPrice",   0) or 0)
        chg      = float(q.get("priceChange",  0) or 0)
        pct      = float(q.get("pctChange",    0) or 0)
        tot_vol  = float(q.get("totalVolume",  0) or 0)
        tot_val  = float(q.get("totalValue",   0) or 0)
        p_icon   = "🟢" if chg >= 0 else "🔴"
        chg_str  = f"{chg:+.2f} ({pct:+.2f}%)"

        lines += [
            f"━━━━━━━━━━━━━━━━━━━━━━━",
            f"📊 <b>{ticker}</b> — DỮ LIỆU TRONG NGÀY",
            f"━━━━━━━━━━━━━━━━━━━━━━━",
            f"",
            f"  {p_icon} Giá: <b>{price:,.2f}</b>  {chg_str}",
            f"  TC: {ref:,.2f}  |  Trần: {ceil_p:,.2f}  |  Sàn: {floor_p:,.2f}",
            f"  📦 Tổng KL: <b>{fmt_vol(tot_vol)}</b>   💵 Giá trị: <b>{fmt_b(tot_val)}</b>",
        ]
    else:
        lines += [f"━━━━━━━━━━━━━━━━━━━━━━━",
                  f"📊 <b>{ticker}</b> — Không lấy được dữ liệu",
                  f"━━━━━━━━━━━━━━━━━━━━━━━"]

    # ── Mua/Bán chủ động ─────────────────────────────────────
    if flow:
        bq  = flow.get("buy_qty",  0)
        sq  = flow.get("sell_qty", 0)
        uq  = flow.get("unk_qty",  0)
        bv  = flow.get("buy_val",  0)
        sv  = flow.get("sell_val", 0)
        bp  = flow.get("buy_pct",  0)
        sp  = flow.get("sell_pct", 0)
        dom = "🟢 Bên MUA đang áp đảo" if bq > sq * 1.2 else ("🔴 Bên BÁN đang áp đảo" if sq > bq * 1.2 else "⚖ Hai bên cân bằng")
        lines += [
            f"",
            f"  <b>⚡ Mua/Bán chủ động:</b>",
            f"  🟢 Mua chủ động: <b>{fmt_vol(bq)}</b>  ({bp:.0f}%)  ~{fmt_b(bv)}",
            f"  🔴 Bán chủ động: <b>{fmt_vol(sq)}</b>  ({sp:.0f}%)  ~{fmt_b(sv)}",
            f"  ⬜ Không xác định: {fmt_vol(uq)}",
            f"  → {dom}",
        ]

    # ── Khối ngoại ───────────────────────────────────────────
    if foreign:
        bvol = foreign.get("buy_vol",  0)
        svol = foreign.get("sell_vol", 0)
        bval = foreign.get("buy_val",  0)
        sval = foreign.get("sell_val", 0)
        nvol = foreign.get("net_vol",  0)
        nval = foreign.get("net_val",  0)
        nn_icon = "🟢" if nvol > 0 else "🔴"
        nn_label = "MUA RÒNG" if nvol > 0 else "BÁN RÒNG"
        lines += [
            f"",
            f"  <b>🌍 Giao dịch khối ngoại:</b>",
            f"  Mua:  <b>{fmt_vol(bvol)}</b> cp  ({fmt_b(bval)})",
            f"  Bán:  <b>{fmt_vol(svol)}</b> cp  ({fmt_b(sval)})",
            f"  {nn_icon} Ròng: <b>{fmt_vol(abs(nvol))}</b> cp  ({fmt_b(abs(nval))})  → <b>{nn_label}</b>",
        ]

    # ── Độ sâu lệnh ──────────────────────────────────────────
    if book and book.get("bids") and book.get("asks"):
        bids = book["bids"]
        asks = book["asks"]
        tb   = book["total_bid"]
        ta   = book["total_ask"]
        side = "🟢 Bên MUA nhiều hơn" if tb > ta else "🔴 Bên BÁN nhiều hơn"
        bid_lines = "  ".join([f"{b['price']:,.2f}×{fmt_vol(b['qty'])}" for b in bids])
        ask_lines = "  ".join([f"{a['price']:,.2f}×{fmt_vol(a['qty'])}" for a in asks])
        lines += [
            f"",
            f"  <b>📖 Độ sâu lệnh (top 3):</b>",
            f"  🟢 Mua: {bid_lines}",
            f"  🔴 Bán: {ask_lines}",
            f"  Tổng chờ mua: {fmt_vol(tb)}  |  Tổng chờ bán: {fmt_vol(ta)}",
            f"  → {side}",
        ]

    # ── KL theo giờ (mini bar chart) ─────────────────────────
    if hourly_vol:
        max_hv   = max(hourly_vol.values()) or 1
        vol_bars = []
        for h in sorted(hourly_vol.keys()):
            v = hourly_vol[h]
            b = bar_chart(v, max_hv, 6)
            vol_bars.append(f"  {h}h {b} {fmt_vol(v)}")
        lines += [
            f"",
            f"  <b>📈 KL theo giờ:</b>",
        ] + vol_bars

    # ── Giá trị theo giờ ─────────────────────────────────────
    if hourly_val and any(v > 0 for v in hourly_val.values()):
        max_hval = max(hourly_val.values()) or 1
        val_bars = []
        for h in sorted(hourly_val.keys()):
            v = hourly_val[h]
            b = bar_chart(v, max_hval, 6)
            val_bars.append(f"  {h}h {b} {fmt_b(v)}")
        lines += [
            f"",
            f"  <b>💵 Giá trị theo giờ:</b>",
        ] + val_bars

    lines += [f"", f"  🕐 Cập nhật: {now_str} (delay ~15p)"]
    return "\n".join(lines)


if __name__ == "__main__":
    # Test nhanh
    d = fetch_all_intraday("GVR")
    print(format_intraday_block(d))
