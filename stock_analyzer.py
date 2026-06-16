"""
stock_analyzer.py — Phân tích kỹ thuật + Intraday dòng tiền (1 file duy nhất)
"""
import requests
try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from collections import defaultdict
import time
import os
import pytz
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID")
WATCHLIST = os.getenv("WATCHLIST", "VNM,HPG,VIC,VHM,FPT,MWG,TCB,VCB,BID,CTG").split(",")
VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
HDR   = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

# ═══════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════

def esc(t):
    return str(t).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def safe_float(val, default=0.0):
    try:
        f = float(val)
        return f if (f == f) else default  # NaN check
    except (TypeError, ValueError):
        return default


# Mốc Fibonacci dài hạn cho VNINDEX, lấy từ bot VNINDEX2026.
# Có thể override bằng biến môi trường nếu sau này muốn chỉnh mà không sửa code.
VNINDEX_FIB_LOW  = safe_float(os.getenv("VNINDEX_FIB_LOW",  "1200.0"), 1200.0)
VNINDEX_FIB_HIGH = safe_float(os.getenv("VNINDEX_FIB_HIGH", "1933.11"), 1933.11)

def fmt_vol(v):
    v = safe_float(v)
    if v >= 1_000_000: return f"{v/1_000_000:.2f}M"
    if v >= 1_000:     return f"{v/1_000:.0f}K"
    return str(int(v))

def fmt_vol_vn(v):
    v = safe_float(v)
    if v >= 1_000_000: return f"{v/1_000_000:.2f} triệu"
    if v >= 1_000:     return f"{v/1_000:.0f} nghìn"
    return str(int(v))

def fmt_val(v):
    v = abs(safe_float(v))
    if v >= 1_000_000_000_000: return f"{v/1_000_000_000_000:.2f} nghìn tỷ"
    if v >= 1_000_000_000:     return f"{v/1_000_000_000:.2f} tỷ"
    if v >= 1_000_000:         return f"{v/1_000_000:.1f} triệu"
    return str(int(v))

def signed_vol(v):
    v = safe_float(v)
    icon = "🟢" if v > 0 else ("🔴" if v < 0 else "⚪")
    sign = "+" if v > 0 else ""
    return f"{icon} {sign}{fmt_vol(v)}"

def signed_val(v):
    v = safe_float(v)
    icon = "🟢" if v > 0 else ("🔴" if v < 0 else "⚪")
    sign = "+" if v > 0 else "-"
    return f"{icon} {sign}{fmt_val(abs(v))}"

def tf_label(s):
    return "Mua" if s == "MUA" else ("Bán" if s == "BAN" else "Trung tính")

# ═══════════════════════════════════════════════════════
# CỔ TỨC & TIN TỨC
# ═══════════════════════════════════════════════════════

DIVIDEND_CALENDAR = {
    "VNM": [{"date":"2025-08-15","amount":1500,"type":"tiền mặt","note":"Tạm ứng cổ tức Q2/2025"}],
    "FPT": [{"date":"2025-07-10","amount":2000,"type":"tiền mặt","note":"Cổ tức năm 2024"}],
    "TCB": [{"date":"2025-09-01","amount":0,   "type":"cổ phiếu","note":"Phát hành cổ phiếu thưởng 15%"}],
    "VCB": [{"date":"2025-08-20","amount":1200,"type":"tiền mặt","note":"Cổ tức đợt 1/2025"}],
    "HPG": [{"date":"2025-10-01","amount":1000,"type":"tiền mặt","note":"Cổ tức năm 2025 (dự kiến)"}],
    "BID": [{"date":"2025-07-25","amount":800, "type":"tiền mặt","note":"Cổ tức Q1-Q2/2025"}],
}

def get_dividend_info(symbol):
    events = DIVIDEND_CALENDAR.get(symbol.upper(), [])
    today  = datetime.now().date()
    msgs   = []
    for ev in events:
        try:
            ex_date = datetime.strptime(ev["date"], "%Y-%m-%d").date()
            delta   = (ex_date - today).days
            if -5 <= delta <= 60:
                if delta == 0:   timing = "HÔM NAY"
                elif delta < 0:  timing = f"đã qua {abs(delta)} ngày"
                else:            timing = f"còn {delta} ngày"
                amt = f"{ev['amount']:,} đ/cp" if ev["amount"] > 0 else "cổ phiếu thưởng"
                msgs.append(f"💰 Cổ tức {ev['type']} — {amt} — {ex_date.strftime('%d/%m/%Y')} ({timing})\n   📝 {ev['note']}")
        except (ValueError, KeyError):
            continue
    return "\n".join(msgs) if msgs else None

def fetch_news(symbol):
    try:
        url = f"https://apipubaws.tcbs.com.vn/tcanalysis/v1/ticker/{symbol}/activity-news?page=0&size=5"
        r   = requests.get(url, headers=HDR, timeout=10)
        if r.status_code != 200:
            return []
        items = r.json().get("listActivityNews", [])
        result = []
        for x in items[:5]:
            title = x.get("title", "")
            date  = str(x.get("publishDate", ""))[:10]
            if title:
                result.append({"title": title, "date": date})
        return result
    except Exception:
        return []

def classify_news(title):
    t = title.lower()
    good_kw = ["tăng","lợi nhuận","doanh thu","ký kết","hợp đồng","mở rộng",
                "đột phá","kỷ lục","tích cực","nâng hạng","phục hồi",
                "tăng trưởng","vượt kế hoạch","cổ tức","thưởng"]
    bad_kw  = ["giảm","lỗ","nợ xấu","kiện","vi phạm","xử phạt","đình chỉ",
               "rủi ro","thoái vốn","dưới kế hoạch","truy tố","điều tra",
               "triệu hồi","phong tỏa"]
    if any(k in t for k in good_kw): return "good"
    if any(k in t for k in bad_kw):  return "bad"
    return "neutral"

def format_news_block(symbol):
    news    = fetch_news(symbol)
    div_msg = get_dividend_info(symbol)
    lines   = []
    if div_msg:
        lines.append("  <b>📅 Cổ tức:</b>")
        for ln in div_msg.split("\n"):
            lines.append(f"  {ln}")
    if news:
        good = [n for n in news if classify_news(n["title"]) == "good"]
        bad  = [n for n in news if classify_news(n["title"]) == "bad"]
        if good:
            lines.append("  <b>📰 Tin tốt:</b>")
            for n in good[:2]:
                lines.append(f"  ✅ {n['date']}  {esc(n['title'][:80])}")
        if bad:
            lines.append("  <b>📰 Tin xấu:</b>")
            for n in bad[:2]:
                lines.append(f"  🔴 {n['date']}  {esc(n['title'][:80])}")
    return "\n".join(lines) if lines else None

# ═══════════════════════════════════════════════════════
# FETCH DỮ LIỆU
# ═══════════════════════════════════════════════════════

def fetch_ohlcv(symbol, days=200):
    yf_sym   = "^VNINDEX" if symbol == "VNINDEX" else symbol + ".VN"
    end_ts   = int(datetime.now().timestamp())
    start_ts = int((datetime.now() - timedelta(days=days)).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_sym}"
           f"?interval=1d&period1={start_ts}&period2={end_ts}")
    try:
        r   = requests.get(url, headers=HDR, timeout=15)
        res = r.json().get("chart", {}).get("result", [])
        if not res:
            return pd.DataFrame()
        q  = res[0]["indicators"]["quote"][0]
        df = pd.DataFrame({
            "date":   pd.to_datetime(res[0]["timestamp"], unit="s"),
            "open":   q["open"], "high": q["high"],
            "low":    q["low"],  "close": q["close"], "volume": q["volume"],
        }).dropna().reset_index(drop=True)
        return df
    except Exception as e:
        print(f"fetch_ohlcv {symbol}: {e}")
        return pd.DataFrame()


# ═══════════════════════════════════════════════════════
# VNINDEX — GHÉP TỪ VNINDEX2026-main
# Ưu tiên dùng vnstock vì Yahoo Finance ^VNINDEX hay lỗi/không trả dữ liệu.
# Nếu vnstock lỗi, bot tự fallback về fetch_ohlcv("VNINDEX") hiện có.
# ═══════════════════════════════════════════════════════

def _normalize_ohlcv_df(df):
    """Chuẩn hóa dữ liệu OHLCV từ vnstock/Yahoo về cột date/open/high/low/close/volume."""
    if df is None or getattr(df, "empty", True):
        return pd.DataFrame()

    out = df.copy()
    # Một số nguồn trả MultiIndex columns.
    out.columns = [c[-1] if isinstance(c, tuple) else str(c) for c in out.columns]

    rename_map = {
        "time": "date", "tradingDate": "date", "trading_date": "date",
        "datetime": "date", "Date": "date", "DATE": "date",
        "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume",
        "OPEN": "open", "HIGH": "high", "LOW": "low", "CLOSE": "close", "VOLUME": "volume",
        "matchPrice": "close", "matchedPrice": "close", "totalVolume": "volume",
    }
    out = out.rename(columns={c: rename_map.get(c, c) for c in out.columns})

    if "date" not in out.columns:
        if isinstance(out.index, pd.DatetimeIndex):
            out = out.reset_index().rename(columns={out.index.name or "index": "date"})
        else:
            out["date"] = pd.NaT

    needed = ["open", "high", "low", "close"]
    if any(c not in out.columns for c in needed):
        return pd.DataFrame()

    if "volume" not in out.columns:
        out["volume"] = 0

    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    for col in ["open", "high", "low", "close", "volume"]:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    if "date" in out.columns and out["date"].notna().any():
        out = out.sort_values("date").reset_index(drop=True)
    return out[["date", "open", "high", "low", "close", "volume"]]


def fetch_vnindex_history(days=200, min_bars=20):
    """Lấy lịch sử VNINDEX bằng vnstock trước, fallback Yahoo sau."""
    end = datetime.now(VN_TZ).strftime("%Y-%m-%d")
    # Nhân rộng số ngày calendar để đủ số phiên giao dịch.
    start = (datetime.now(VN_TZ) - timedelta(days=max(days * 2, days + 30))).strftime("%Y-%m-%d")

    try:
        from vnstock import Vnstock
        for source in ("KBS", "TCBS", "VCI"):
            try:
                raw = (Vnstock()
                       .stock(symbol="VNINDEX", source=source)
                       .quote.history(start=start, end=end, interval="1D"))
                df = _normalize_ohlcv_df(raw)
                if len(df) >= min_bars:
                    print(f"[VNINDEX vnstock/{source}] OK — {len(df)} phiên")
                    return df.tail(days).reset_index(drop=True)
                print(f"[VNINDEX vnstock/{source}] thiếu dữ liệu: {len(df)} phiên")
            except Exception as e:
                print(f"[VNINDEX vnstock/{source}] lỗi: {e}")
    except Exception as e:
        print(f"[VNINDEX vnstock] chưa dùng được: {e}")

    # Fallback: giữ logic cũ của Mua_Ban-main qua Yahoo ^VNINDEX.
    df = _normalize_ohlcv_df(fetch_ohlcv("VNINDEX", days=max(days * 2, days + 30)))
    if len(df) >= 2:
        print(f"[VNINDEX Yahoo fallback] OK — {len(df)} phiên")
        return df.tail(days).reset_index(drop=True)
    print("[VNINDEX] Không lấy được dữ liệu từ vnstock hoặc Yahoo")
    return pd.DataFrame()


def parse_latest_vnindex(df):
    if df is None or df.empty or len(df) < 2:
        return None
    last = df.iloc[-1]
    prev = df.iloc[-2]
    price = safe_float(last.get("close"))
    prev_close = safe_float(prev.get("close"))
    change = price - prev_close
    pct = change / prev_close * 100 if prev_close else 0
    return {
        "price": price,
        "change": change,
        "pct": pct,
        "volume": safe_float(last.get("volume")),
        "high": safe_float(last.get("high"), price),
        "low": safe_float(last.get("low"), price),
    }


def vnindex_volume_analysis_text(df):
    """Phân tích KL 30 phiên kiểu VNINDEX2026-main, trả về text an toàn cho Telegram."""
    if df is None or len(df) < 10:
        return "Không đủ dữ liệu khối lượng"

    work = df.tail(35).copy()
    closes = [safe_float(v) for v in work["close"]]
    volumes = [safe_float(v) for v in work["volume"]]
    if not closes or not volumes or sum(volumes) <= 0:
        return "Không có dữ liệu khối lượng hợp lệ"

    mid = max(1, len(work) // 2)
    price_early = sum(closes[:mid]) / mid
    price_late = sum(closes[mid:]) / max(1, len(work) - mid)
    vol_early = sum(volumes[:mid]) / mid
    vol_late = sum(volumes[mid:]) / max(1, len(work) - mid)
    avg_vol = sum(volumes) / len(volumes)
    last_5_vol = sum(volumes[-5:]) / min(5, len(volumes))

    price_trend = (price_late - price_early) / price_early * 100 if price_early else 0
    vol_trend = (vol_late - vol_early) / vol_early * 100 if vol_early else 0
    vol_ratio = last_5_vol / avg_vol if avg_vol else 0

    lines = [f"TB 30 phiên: {avg_vol/1e6:.0f}M CP | 5 phiên gần: {last_5_vol/1e6:.0f}M CP"]
    if vol_ratio > 1.3:
        lines.append(f"📊 Khối lượng 5 phiên GẦN ĐÂY CAO HƠN TB 30 ngày {(vol_ratio-1)*100:.0f}%")
    elif vol_ratio < 0.7:
        lines.append(f"📊 Khối lượng 5 phiên GẦN ĐÂY THẤP HƠN TB 30 ngày {(1-vol_ratio)*100:.0f}%")
    else:
        lines.append("📊 Khối lượng 5 phiên gần ổn định so với TB 30 ngày")

    if price_trend > 1.5 and vol_trend > 10:
        signal = "🟢 GOM HÀNG / TÍCH LŨY — Giá tăng kèm volume tăng → dòng tiền vào thật"
    elif price_trend > 1.5 and vol_trend < -10:
        signal = "⚠️ PHÂN KỲ ÂM — Giá tăng nhưng volume giảm → lực mua yếu dần, cẩn thận"
    elif price_trend < -1.5 and vol_trend > 10:
        signal = "🔴 PHÂN PHỐI — Giá giảm kèm volume cao → bên bán đang chiếm ưu thế"
    elif price_trend < -1.5 and vol_trend < -10:
        signal = "🟡 PHÂN KỲ DƯƠNG — Giá giảm nhưng volume cũng giảm → lực bán cạn dần"
    elif abs(price_trend) <= 1.5 and vol_trend > 15:
        signal = "🔍 TÍCH LŨY NGANG — Giá đi ngang nhưng volume tăng → đang có bên gom âm thầm"
    elif abs(price_trend) <= 1.5 and vol_trend < -15:
        signal = "😴 THỊ TRƯỜNG NGỦ ĐÔNG — Giá đi ngang, volume co lại → chờ breakout"
    else:
        signal = "⚪ BÌNH THƯỜNG — Chưa có tín hiệu volume đặc biệt"
    lines.append(signal)
    lines.append(f"<i>(Giá 30 ngày: {closes[0]:,.0f}→{closes[-1]:,.0f} | Vol trend: {vol_trend:+.0f}%)</i>")
    return "\n".join(lines)


def vnindex_fib_nearest(price):
    diff = VNINDEX_FIB_HIGH - VNINDEX_FIB_LOW
    levels = [
        ("0.0% (Đỉnh)", VNINDEX_FIB_HIGH),
        ("23.6%", round(VNINDEX_FIB_HIGH - 0.236 * diff, 2)),
        ("38.2%", round(VNINDEX_FIB_HIGH - 0.382 * diff, 2)),
        ("50.0%", round(VNINDEX_FIB_HIGH - 0.500 * diff, 2)),
        ("61.8% 🔑", round(VNINDEX_FIB_HIGH - 0.618 * diff, 2)),
        ("78.6%", round(VNINDEX_FIB_HIGH - 0.786 * diff, 2)),
        ("100% (Đáy)", VNINDEX_FIB_LOW),
    ]
    above = [(n, v) for n, v in levels if v > price]
    below = [(n, v) for n, v in levels if v < price]
    support = max(below, key=lambda x: x[1]) if below else None
    resistance = min(above, key=lambda x: x[1]) if above else None
    return support, resistance


def vnindex_trend_bias(price, pct):
    if price >= 1870:
        return "📈 TĂNG MẠNH — Trên kháng cự cũ", "bullish"
    if price >= 1820:
        return "📈 TĂNG NHẸ — Hồi phục, cần xác nhận", "neutral_bullish"
    if price >= 1800:
        return "⚖️ GIẰNG CO — Kiểm định ngưỡng 1.800", "neutral"
    if price >= 1760:
        return "📉 ĐIỀU CHỈNH — Cần giữ vùng hỗ trợ 1.760", "neutral_bearish"
    return "📉 GIẢM MẠNH — Áp lực bán chiếm ưu thế", "bearish"


def vnindex_momentum_label(pct):
    if pct > 1.5: return "🟢 Momentum mạnh"
    if pct > 0.3: return "🟡 Momentum tăng nhẹ"
    if pct > -0.3: return "⚪ Trung lập"
    if pct > -1.5: return "🟠 Momentum yếu — thận trọng"
    return "🔴 Momentum giảm mạnh"


def vnindex_weekly_change(df):
    if df is None or len(df) < 5:
        return "—"
    w = df.tail(5)
    o, c = safe_float(w.iloc[0]["close"]), safe_float(w.iloc[-1]["close"])
    chg = c - o
    pct = chg / o * 100 if o else 0
    em = "🟢" if chg > 0 else ("🔴" if chg < 0 else "⚪")
    return f"{em} {o:,.0f} → {c:,.0f} ({'+' if chg>0 else ''}{pct:.2f}%)"


def vnindex_monthly_change(df):
    if df is None or df.empty:
        return "—"
    m = df.tail(22)
    o, c = safe_float(m.iloc[0]["close"]), safe_float(m.iloc[-1]["close"])
    chg = c - o
    pct = chg / o * 100 if o else 0
    em = "🟢" if chg > 0 else ("🔴" if chg < 0 else "⚪")
    return f"{em} {o:,.0f} → {c:,.0f} ({'+' if chg>0 else ''}{pct:.2f}%)"


def vnindex_support_resistance(price):
    zones = [
        (1700, 1740, "Hỗ trợ rất mạnh"),
        (1750, 1770, "Hỗ trợ mạnh — Fib 23.6% + MA200"),
        (1800, 1820, "Vùng tâm lý 1.800"),
        (1830, 1870, "Kháng cự gần — MA50+MA100"),
        (1900, 1935, "Kháng cự mạnh — vùng đỉnh"),
    ]
    sup, res = [], []
    for lo, hi, label in zones:
        if price > hi:
            sup.append(f"{lo:,.0f}–{hi:,.0f} ({label})")
        elif price < lo:
            res.append(f"{lo:,.0f}–{hi:,.0f} ({label})")
        else:
            sup.append(f"⚠️ Đang trong vùng {lo:,.0f}–{hi:,.0f} ({label})")
    return sup, res


def vnindex_forecast(bias):
    now = datetime.now(VN_TZ)
    dr = f"{now.strftime('%d/%m')}–{(now+timedelta(weeks=2)).strftime('%d/%m')}"
    scenarios = {
        "bullish": [("🟢 ~60%", "Tiếp tục tăng hướng 1.920–1.935"), ("🟡 ~30%", "Tích lũy 1.850–1.900"), ("🔴 ~10%", "Điều chỉnh về 1.810–1.830")],
        "neutral_bullish": [("🟢 ~45%", "Hồi phục về 1.850–1.870 nếu giữ 1.800"), ("🟡 ~35%", "Giằng co 1.780–1.830"), ("🔴 ~20%", "Mất 1.780 → kiểm định 1.750–1.760")],
        "neutral": [("🟢 ~40%", "Bứt phá trên 1.820, hướng 1.850"), ("🟡 ~35%", "Giằng co 1.790–1.820"), ("🔴 ~25%", "Mất 1.800 → kiểm định 1.760–1.780")],
        "neutral_bearish": [("🟢 ~30%", "Bật mạnh từ hỗ trợ, về 1.800–1.820"), ("🟡 ~35%", "Tích lũy 1.750–1.800"), ("🔴 ~35%", "Phá 1.750 → hướng 1.700–1.740")],
        "bearish": [("🟢 ~20%", "Bật kỹ thuật về 1.780–1.800"), ("🟡 ~30%", "Giằng co 1.700–1.760"), ("🔴 ~50%", "Tiếp tục giảm về 1.650–1.700")],
    }
    lines = [f"📅 {dr}"]
    for label, desc in scenarios.get(bias, scenarios["neutral"]):
        lines.append(f"  {label}: {desc}")
    return "\n".join(lines)


def vnindex_advice(bias):
    table = {
        "bullish": "✅ Có thể mua — ưu tiên mã khỏe hơn thị trường\n⚠️ Stoploss nếu VNINDEX mất vùng hỗ trợ gần",
        "neutral_bullish": "⏳ Quan sát — có thể giải ngân từng phần ở mã khỏe\n📌 Ưu tiên cổ phiếu giữ MA tốt, tránh mua đuổi",
        "neutral": "🔍 Theo dõi vùng giằng co\n📌 Chỉ thử vị thế nhỏ, chờ xác nhận breakout/breakdown",
        "neutral_bearish": "🛑 Thận trọng — giảm tỷ trọng nếu mã yếu\n📌 Chỉ mua thử tại hỗ trợ khi có nến đảo chiều + volume",
        "bearish": "🔴 Hạn chế mua mới — ưu tiên bảo toàn vốn\n📌 Chờ thị trường tạo đáy hoặc lấy lại MA quan trọng",
    }
    return "💡 LỜI KHUYÊN\n" + table.get(bias, table["neutral"])


def fetch_vnindex_news(limit=3):
    """Tin thị trường từ CafeF, copy ý tưởng từ VNINDEX2026-main nhưng để optional."""
    if BeautifulSoup is None:
        return []
    try:
        r = requests.get("https://cafef.vn/thi-truong-chung-khoan.chn", headers=HDR, timeout=10)
        soup = BeautifulSoup(r.text, "html.parser")
        news = []
        for a in soup.select("h3.title a, h2.title a")[:limit]:
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if href and not href.startswith("http"):
                href = "https://cafef.vn" + href
            if title:
                news.append({"title": title, "url": href})
        return news
    except Exception:
        return []

def fetch_intraday_ticks(symbol, size=1000):
    """
    TCBS intraday: field p=giá(nghìn đồng), vol=KL, a=orderType(B/S/U), t=time(HH:MM:SS)
    Chỉ trả dữ liệu trong giờ giao dịch (9:00-11:30, 13:00-15:00).
    Ngoài giờ → API trả [] hoặc data cũ → lọc theo ngày hôm nay.
    """
    url = (f"https://apipubaws.tcbs.com.vn/stock-insight/v1/stock/intraday"
           f"?ticker={symbol}&page=0&size={size}&headIndex=-1")
    try:
        r = requests.get(url, headers=HDR, timeout=12)
        if r.status_code != 200:
            return []
        items = r.json().get("data", [])
        if not items:
            return []
        today_str = datetime.now(VN_TZ).strftime("%Y-%m-%d")
        ticks = []
        for x in items:
            # Lấy price — field "p" đơn vị nghìn đồng
            p_raw = safe_float(x.get("p") or x.get("price"))
            if p_raw <= 0:
                continue
            # Nếu p < 10000 thì đơn vị nghìn → nhân 1000
            price = p_raw * 1000 if p_raw < 10000 else p_raw

            vol = safe_float(x.get("vol") or x.get("volume"))
            if vol <= 0:
                continue

            # orderType
            a_raw = str(x.get("a") or x.get("orderType") or "U").strip().upper()
            if a_raw in ("B", "BUY"):   ot = "BUY"
            elif a_raw in ("S", "SELL"): ot = "SELL"
            else:                         ot = "UNKNOWN"

            # time — field "t" dạng "HH:MM:SS"
            t_raw = str(x.get("t") or x.get("time") or x.get("tradingDate") or "")
            if "T" in t_raw:
                tm = t_raw.split("T")[-1][:5]
            elif len(t_raw) >= 5:
                tm = t_raw[:5]
            else:
                tm = "09:00"

            # Lọc chỉ lấy tick ngày hôm nay (nếu có ngày trong field)
            d_raw = str(x.get("d") or x.get("date") or x.get("tradingDate") or "")
            if d_raw and today_str and today_str not in d_raw and d_raw[:10] != today_str:
                # skip tick ngày khác
                continue

            ticks.append({"time": tm, "price": price, "volume": vol, "ot": ot})
        return ticks
    except Exception as e:
        print(f"fetch_ticks {symbol}: {e}")
        return []

def fetch_foreign_vndirect(symbol):
    """Khối ngoại từ VNDirect — chỉ lấy ngày mới nhất."""
    url = (f"https://finfo-api.vndirect.com.vn/v4/stock_prices"
           f"?sort=date&q=code:{symbol}~type:STOCK"
           f"&fields=date,foreignBuyVolume,foreignBuyValue,foreignSellVolume,foreignSellValue"
           f"&size=1&page=1")
    try:
        r = requests.get(url, headers=HDR, timeout=10)
        if r.status_code != 200:
            return {}
        data = r.json().get("data", [])
        if not data:
            return {}
        row = data[0]
        # Kiểm tra ngày — chỉ dùng nếu là hôm nay hoặc hôm qua
        today = datetime.now(VN_TZ).date()
        row_date_str = str(row.get("date", ""))[:10]
        try:
            row_date = datetime.strptime(row_date_str, "%Y-%m-%d").date()
            if (today - row_date).days > 1:
                return {}  # dữ liệu quá cũ, không dùng
        except ValueError:
            pass
        return row
    except Exception:
        return {}

# ═══════════════════════════════════════════════════════
# PHÂN TÍCH INTRADAY TICKS
# ═══════════════════════════════════════════════════════

def analyze_intraday(ticks):
    if not ticks:
        return None

    buy_vol = sell_vol = unk_vol = 0.0
    hourly_vol  = defaultdict(float)
    hourly_buy  = defaultdict(float)
    hourly_sell = defaultdict(float)
    price_vol   = defaultdict(float)
    price_buy   = defaultdict(float)
    price_sell  = defaultdict(float)
    sessions = {
        "09-10": {"label":"09:00-10:00 Mở cửa",    "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
        "10-11": {"label":"10:00-11:00 Sáng",        "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
        "11-12": {"label":"11:00-11:30 Cuối sáng",   "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
        "13-14": {"label":"13:00-14:00 Mở chiều",    "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
        "14-15": {"label":"14:00-14:30 Chiều",       "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
        "14atc": {"label":"14:30-15:00 ATC",         "buy":0.0,"sell":0.0,"vol":0.0,"prices":[]},
    }

    for tk in ticks:
        tm = tk["time"]
        try:
            hh = int(tm[:2])
            mm = int(tm[3:5]) if len(tm) >= 5 else 0
        except (ValueError, IndexError):
            hh, mm = 9, 0

        v  = tk["volume"]
        p  = round(tk["price"] / 100) * 100  # gom theo bước 100đ
        ot = tk["ot"]

        if ot == "BUY":    buy_vol  += v
        elif ot == "SELL": sell_vol += v
        else:              unk_vol  += v

        hk = f"{hh:02d}h"
        hourly_vol[hk]  += v
        if ot == "BUY":    hourly_buy[hk]  += v
        if ot == "SELL":   hourly_sell[hk] += v

        if p > 0:
            price_vol[p]  += v
            if ot == "BUY":    price_buy[p]  += v
            if ot == "SELL":   price_sell[p] += v

        if   hh == 9:                                sk = "09-10"
        elif hh == 10:                               sk = "10-11"
        elif hh == 11:                               sk = "11-12"
        elif hh == 13:                               sk = "13-14"
        elif hh == 14 and mm < 30:                   sk = "14-15"
        elif (hh == 14 and mm >= 30) or hh == 15:   sk = "14atc"
        else:                                        sk = "09-10"

        s = sessions[sk]
        s["vol"] += v
        if ot == "BUY":    s["buy"]  += v
        if ot == "SELL":   s["sell"] += v
        if p > 0:          s["prices"].append(p)

    if buy_vol + sell_vol + unk_vol == 0:
        return None

    top_prices = sorted(price_vol.items(), key=lambda x: -x[1])[:5]
    top_hour   = max(hourly_vol, key=hourly_vol.get) if hourly_vol else "?"

    hours_s = sorted(hourly_vol.keys())
    mid     = max(1, len(hours_s) // 2)
    v1 = sum(hourly_vol[h] for h in hours_s[:mid])
    v2 = sum(hourly_vol[h] for h in hours_s[mid:])
    b1 = sum(hourly_buy[h]  for h in hours_s[:mid])
    b2 = sum(hourly_buy[h]  for h in hours_s[mid:])
    s1 = sum(hourly_sell[h] for h in hours_s[:mid])
    s2 = sum(hourly_sell[h] for h in hours_s[mid:])

    return {
        "buy_vol": buy_vol, "sell_vol": sell_vol, "unk_vol": unk_vol,
        "hourly_vol": hourly_vol, "hourly_buy": hourly_buy, "hourly_sell": hourly_sell,
        "price_vol": price_vol, "price_buy": price_buy, "price_sell": price_sell,
        "top_prices": top_prices, "top_hour": top_hour,
        "sessions": sessions,
        "v1": v1, "v2": v2, "b1": b1, "b2": b2, "s1": s1, "s2": s2,
    }

def build_intraday_block(ta, foreign, price, vm20, total_vol):
    """Tạo block intraday gộp vào tin nhắn chính mỗi mã."""
    # Khối ngoại
    fn_buy_v   = safe_float(foreign.get("foreignBuyVolume"))
    fn_sell_v  = safe_float(foreign.get("foreignSellVolume"))
    fn_buy_val = safe_float(foreign.get("foreignBuyValue"))
    fn_sell_val= safe_float(foreign.get("foreignSellValue"))
    fn_net_v   = fn_buy_v - fn_sell_v
    fn_net_val = fn_buy_val - fn_sell_val
    has_foreign = (fn_buy_v + fn_sell_v) > 0

    lines = ["  <b>━━ 📡 INTRADAY — DÒNG TIỀN TRONG NGÀY</b>"]

    if not ta:
        # Ngoài giờ GD hoặc API chưa cập nhật
        now_h = datetime.now(VN_TZ).hour
        if now_h < 9 or now_h >= 15:
            note = "Ngoài giờ giao dịch (9:00-15:00)"
        elif 11 <= now_h < 13:
            note = "Giờ nghỉ trưa (11:30-13:00) — API chưa cập nhật"
        else:
            note = "API chưa có dữ liệu tick hôm nay"
        lines.append(f"  ⏳ {note}")
        if has_foreign:
            lines += [
                "",
                "  <b>🌍 Khối ngoại:</b>",
                f"  🟢 Mua {fmt_vol(fn_buy_v)} ({fmt_val(fn_buy_val)})"
                f"   🔴 Bán {fmt_vol(fn_sell_v)} ({fmt_val(fn_sell_val)})",
                f"  Ròng KL: {signed_vol(fn_net_v)}   GT: {signed_val(fn_net_val)}",
            ]
        return "\n".join(lines)

    # Có dữ liệu tick
    buy_vol   = ta["buy_vol"]
    sell_vol  = ta["sell_vol"]
    total_act = buy_vol + sell_vol or 1
    buy_pct   = buy_vol  / total_act * 100
    sell_pct  = sell_vol / total_act * 100
    net_v     = buy_vol - sell_vol

    b_bars    = int(buy_pct / 10)
    ratio_bar = "🟢" * b_bars + "🔴" * (10 - b_bars)

    lines += [
        f"  {ratio_bar}",
        f"  🟢 Mua CĐ: <b>{fmt_vol(buy_vol)}</b> ({buy_pct:.0f}%)"
        f"   🔴 Bán CĐ: <b>{fmt_vol(sell_vol)}</b> ({sell_pct:.0f}%)",
        f"  Chênh: {signed_vol(net_v)}",
    ]

    # Khối ngoại
    lines.append("")
    lines.append("  <b>🌍 Khối ngoại:</b>")
    if has_foreign:
        lines += [
            f"  🟢 Mua {fmt_vol(fn_buy_v)} ({fmt_val(fn_buy_val)})"
            f"   🔴 Bán {fmt_vol(fn_sell_v)} ({fmt_val(fn_sell_val)})",
            f"  Ròng KL: {signed_vol(fn_net_v)}   GT: {signed_val(fn_net_val)}",
        ]
    else:
        lines.append("  Chưa có dữ liệu khối ngoại hôm nay")

    # Bar chart giờ
    if ta["hourly_vol"]:
        lines.append("")
        lines.append("  <b>⏰ KL theo giờ:</b>")
        max_hv = max(ta["hourly_vol"].values()) or 1
        for h in sorted(ta["hourly_vol"].keys()):
            v   = ta["hourly_vol"][h]
            bv  = ta["hourly_buy"].get(h, 0)
            sv  = ta["hourly_sell"].get(h, 0)
            icon = "🟢" if bv > sv * 1.1 else ("🔴" if sv > bv * 1.1 else "⚪")
            bar_len = max(1, int(v / max_hv * 8))
            bar = "█" * bar_len + "░" * (8 - bar_len)
            star = " ⭐" if h == ta["top_hour"] else ""
            lines.append(f"    {h} {icon}|{bar}| {fmt_vol(v)}{star}")

    # Vùng giá hot
    if ta["top_prices"]:
        lines.append("")
        lines.append("  <b>💰 Vùng giá giao dịch nhiều nhất:</b>")
        rank_icons = ["①","②","③","④","⑤"]
        for i, (p, v) in enumerate(ta["top_prices"][:5]):
            bv  = ta["price_buy"].get(p, 0)
            sv  = ta["price_sell"].get(p, 0)
            tot = bv + sv or 1
            b10 = int(bv / tot * 10)
            bar = "🟢" * b10 + "🔴" * (10 - b10)
            mk  = " ← hiện tại" if price > 0 and abs(p - price) / price < 0.004 else ""
            lines.append(f"    {rank_icons[i]} {p:>8,.0f}đ  {fmt_vol(v):>7}  {bar}{mk}")

    # Diễn biến & kết luận intraday
    events = []
    if buy_pct >= 60:
        events.append(f"🟢 Mua CĐ {buy_pct:.0f}% — BÊN MUA đang THẮNG thế")
    elif sell_pct >= 60:
        events.append(f"🔴 Bán CĐ {sell_pct:.0f}% — BÊN BÁN đang THẮNG thế")
    else:
        events.append(f"⚖ Mua {buy_pct:.0f}% / Bán {sell_pct:.0f}% — Hai bên GIẰNG CO")

    v1, v2 = ta["v1"], ta["v2"]
    b1, b2 = ta["b1"], ta["b2"]
    s1, s2 = ta["s1"], ta["s2"]
    if v2 > v1 * 1.3:
        events.append("📈 Dòng tiền TĂNG DẦN cuối ngày — cầu mạnh lên")
    elif v1 > v2 * 1.3:
        events.append("📉 Dòng tiền GIẢM DẦN — lực tham gia yếu đi")
    if b2 > b1 * 1.4 and v2 > v1:
        events.append("💪 Lực MUA tăng mạnh nửa sau — có thể đang tích lũy")
    elif s2 > s1 * 1.4 and v2 > v1:
        events.append("⚠️ Lực BÁN tăng mạnh nửa sau — có thể xả hàng")
    if fn_net_v > 50_000:
        events.append(f"🌍 NN MUA RÒNG mạnh {fmt_vol(fn_net_v)} cp (+{fmt_val(fn_net_val)})")
    elif fn_net_v < -50_000:
        events.append(f"🌍 NN BÁN RÒNG {fmt_vol(abs(fn_net_v))} cp (-{fmt_val(abs(fn_net_val))})")
    vol_ratio = total_vol / vm20 if vm20 > 0 else 1
    if vol_ratio >= 2.0:
        events.append(f"🔥 KL gấp {vol_ratio:.1f}x TB — đột biến, có sự kiện lớn")
    elif vol_ratio < 0.5:
        events.append(f"😴 KL rất thấp {vol_ratio:.1f}x TB — thị trường thờ ơ")

    if events:
        lines.append("")
        lines.append("  <b>🔍 Diễn biến intraday:</b>")
        for e in events:
            lines.append(f"  {e}")

    return "\n".join(lines)

# ═══════════════════════════════════════════════════════
# CHỈ BÁO KỸ THUẬT
# ═══════════════════════════════════════════════════════

def add_indicators(df):
    df["ma20"]     = df["close"].rolling(20).mean()
    df["ma50"]     = df["close"].rolling(50).mean()
    df["vol_ma20"] = df["volume"].rolling(20).mean()
    df["vol_ma5"]  = df["volume"].rolling(5).mean()
    delta = df["close"].diff()
    gain  = delta.clip(lower=0).rolling(14).mean()
    loss  = (-delta.clip(upper=0)).rolling(14).mean()
    rs    = gain / loss.replace(0, np.nan)
    df["rsi"]  = 100 - (100 / (1 + rs))
    ema12 = df["close"].ewm(span=12, adjust=False).mean()
    ema26 = df["close"].ewm(span=26, adjust=False).mean()
    df["macd"]        = ema12 - ema26
    df["macd_signal"] = df["macd"].ewm(span=9, adjust=False).mean()
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    df["atr"] = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(14).mean()
    return df

def calc_psar(df, af_start=0.02, af_step=0.02, af_max=0.2):
    high  = df["high"].values
    low   = df["low"].values
    n     = len(df)
    sar   = np.zeros(n)
    ep    = np.zeros(n)
    af    = np.zeros(n)
    trend = np.zeros(n, dtype=int)
    trend[0] = 1; sar[0] = low[0]; ep[0] = high[0]; af[0] = af_start
    for i in range(1, n):
        ps = sar[i-1]; pe = ep[i-1]; pa = af[i-1]; pt = trend[i-1]
        ns = ps + pa * (pe - ps)
        if pt == 1:
            ns = min(ns, low[i-1], low[max(0, i-2)])
            if low[i] < ns:
                trend[i]=-1; sar[i]=pe; ep[i]=low[i]; af[i]=af_start
            else:
                trend[i]=1; sar[i]=ns
                if high[i] > pe:
                    ep[i]=high[i]; af[i]=min(pa+af_step, af_max)
                else:
                    ep[i]=pe; af[i]=pa
        else:
            ns = max(ns, high[i-1], high[max(0, i-2)])
            if high[i] > ns:
                trend[i]=1; sar[i]=pe; ep[i]=high[i]; af[i]=af_start
            else:
                trend[i]=-1; sar[i]=ns
                if low[i] < pe:
                    ep[i]=low[i]; af[i]=min(pa+af_step, af_max)
                else:
                    ep[i]=pe; af[i]=pa
    df = df.copy()
    df["psar"]       = sar
    df["psar_trend"] = trend
    return df

def calc_heikin_ashi(df):
    ha            = pd.DataFrame(index=df.index)
    ha["ha_close"]= (df["open"] + df["high"] + df["low"] + df["close"]) / 4
    ha["ha_open"] = df["open"].astype(float).copy()
    for i in range(1, len(df)):
        ha.loc[i, "ha_open"] = (ha.loc[i-1, "ha_open"] + ha.loc[i-1, "ha_close"]) / 2
    ha["ha_high"] = pd.concat([df["high"], ha["ha_open"], ha["ha_close"]], axis=1).max(axis=1)
    ha["ha_low"]  = pd.concat([df["low"],  ha["ha_open"], ha["ha_close"]], axis=1).min(axis=1)
    return ha

def interpret_ha(ha):
    last3    = ha.tail(3)
    last     = ha.iloc[-1]
    prev     = ha.iloc[-2]
    is_bull  = last["ha_close"] > last["ha_open"]
    was_bull = prev["ha_close"] > prev["ha_open"]
    body     = abs(last["ha_close"] - last["ha_open"])
    rng      = last["ha_high"] - last["ha_low"]
    is_doji  = (rng > 0) and (body / rng < 0.2)
    no_lower = (min(last["ha_close"], last["ha_open"]) - last["ha_low"]) < body * 0.1
    no_upper = (last["ha_high"] - max(last["ha_close"], last["ha_open"])) < body * 0.1
    c_bull   = all(r["ha_close"] > r["ha_open"] for _, r in last3.iterrows())
    c_bear   = all(r["ha_close"] < r["ha_open"] for _, r in last3.iterrows())
    if is_doji:
        return {"signal":"DOJI_HA",    "desc":"⚠ HA Doji — Đảo chiều tiềm năng",               "pts":0}
    elif c_bull and no_lower:
        return {"signal":"STRONG_BULL","desc":"✅ HA 3 nến xanh liên tiếp, không bóng dưới — Tăng MẠNH","pts":3}
    elif c_bear and no_upper:
        return {"signal":"STRONG_BEAR","desc":"🔴 HA 3 nến đỏ liên tiếp, không bóng trên — Giảm MẠNH","pts":-3}
    elif is_bull and not was_bull:
        return {"signal":"FLIP_BULL",  "desc":"✅ HA vừa đổi sang xanh — Đảo chiều TĂNG",       "pts":2}
    elif not is_bull and was_bull:
        return {"signal":"FLIP_BEAR",  "desc":"🔴 HA vừa đổi sang đỏ — Đảo chiều GIẢM",        "pts":-2}
    elif is_bull:
        return {"signal":"BULL",       "desc":"✅ HA nến xanh — Xu hướng tăng duy trì",          "pts":1}
    else:
        return {"signal":"BEAR",       "desc":"🔴 HA nến đỏ — Xu hướng giảm duy trì",           "pts":-1}

def interpret_psar(df):
    last  = df.iloc[-1]
    prev  = df.iloc[-2]
    price = last["close"]
    sar   = last["psar"]
    trend = int(last["psar_trend"])
    pt    = int(prev["psar_trend"])
    flipped = (trend != pt)
    if trend == 1 and flipped:
        return {"signal":"FLIP_BULL","desc":f"✅ SAR đảo chiều TĂNG — SAR dưới giá ({sar:,.0f})","pts":3,"sar":sar,"trend":trend}
    elif trend == -1 and flipped:
        return {"signal":"FLIP_BEAR","desc":f"🔴 SAR đảo chiều GIẢM — SAR trên giá ({sar:,.0f})","pts":-3,"sar":sar,"trend":trend}
    elif trend == 1:
        g = (price - sar) / price * 100
        return {"signal":"BULL","desc":f"✅ SAR Bull — Giá {price:,.0f} trên SAR {sar:,.0f} ({g:.1f}%)","pts":1,"sar":sar,"trend":trend}
    else:
        g = (sar - price) / price * 100
        return {"signal":"BEAR","desc":f"🔴 SAR Bear — Giá {price:,.0f} dưới SAR {sar:,.0f} ({g:.1f}%)","pts":-1,"sar":sar,"trend":trend}

def fibonacci_levels(df):
    r  = df.tail(60)
    hi = r["high"].max(); lo = r["low"].min(); d = hi - lo
    return {"high":hi,"low":lo,"0.382":hi-0.382*d,"0.500":hi-0.5*d,"0.618":hi-0.618*d}

def analyze_trend(df):
    last = df.iloc[-1]
    if pd.isna(last["ma50"]): return "sideways"
    if last["ma20"] > last["ma50"] and last["close"] > last["ma20"]: return "uptrend"
    if last["ma20"] < last["ma50"] and last["close"] < last["ma20"]: return "downtrend"
    return "sideways"

def detect_candle(df):
    if len(df) < 2: return "—"
    c = df.iloc[-1]; c1 = df.iloc[-2]
    body = abs(c["close"] - c["open"]); rng = c["high"] - c["low"]
    if rng == 0: return "—"
    lo = min(c["close"], c["open"]) - c["low"]
    up = c["high"] - max(c["close"], c["open"])
    if lo >= 2*body and up <= body*0.5:
        return "Hammer"
    if (c["close"] > c["open"] and c1["close"] < c1["open"]
            and c["open"] <= c1["close"] and c["close"] >= c1["open"]):
        return "Bullish Engulfing"
    if up >= 2*body and lo <= body*0.5 and c["close"] < c["open"]:
        return "Shooting Star"
    if (c["close"] < c["open"] and c1["close"] > c1["open"]
            and c["open"] >= c1["close"] and c["close"] <= c1["open"]):
        return "Bearish Engulfing"
    return "—"

def timeframe_signal(df, period):
    sub = df.tail(period).copy().reset_index(drop=True)
    if len(sub) < 10: return "—"
    sub["ms"] = sub["close"].rolling(5).mean()
    sub["ml"] = sub["close"].rolling(10).mean()
    d = sub["close"].diff()
    g = d.clip(lower=0).rolling(7).mean()
    l = (-d.clip(upper=0)).rolling(7).mean()
    sub["rsi"] = 100 - (100 / (1 + g / l.replace(0, np.nan)))
    last = sub.iloc[-1]
    if pd.isna(last["ml"]) or pd.isna(last["rsi"]): return "—"
    if last["ms"] > last["ml"] and last["rsi"] < 70: return "MUA"
    if last["ms"] < last["ml"] and last["rsi"] < 35: return "MUA"
    if last["ms"] < last["ml"] and last["rsi"] > 30: return "BAN"
    return "TRUNG TINH"

def volume_analysis(df):
    last = df.iloc[-1]; prev = df.iloc[-2]
    vt   = safe_float(last["volume"])
    vm20 = safe_float(last["vol_ma20"]) or 1
    vm5  = safe_float(last["vol_ma5"])
    chg  = safe_float(last["close"]) - safe_float(prev["close"])
    vw   = safe_float(df["volume"].iloc[-10:-5].mean()) if len(df) >= 10 else vm20
    vmth = safe_float(df["volume"].iloc[-40:-20].mean()) if len(df) >= 40 else vm20
    rt   = vt / vm20
    rw   = (vm5 / vw - 1) * 100 if vw > 0 else 0
    rm   = (vm20 / vmth - 1) * 100 if vmth > 0 else 0

    if rt >= 1.5:   iT = "🌵"; nT = f"RẤT CAO ({rt:.1f}x TB)"
    elif rt >= 1.0: iT = "🌵"; nT = f"CAO HƠN TB ({rt:.1f}x)"
    elif rt >= 0.7: iT = "🔻"; nT = f"THẤP HƠN TB ({rt:.1f}x)"
    else:           iT = "🔻"; nT = f"RẤT THẤP ({rt:.1f}x TB)"

    iW  = "🌵" if rw >= 0 else "🔻"; wt = f"{'tăng' if rw>=0 else 'giảm'} {abs(rw):.0f}%"
    iM  = "🌵" if rm >= 0 else "🔻"; mt = f"{'tăng' if rm>=0 else 'giảm'} {abs(rm):.0f}%"

    lines = [
        f"  Hôm nay:  {fmt_vol_vn(vt)}   {iT} {nT}",
        f"  TB tuần:  {fmt_vol_vn(vm5)}   {iW} Tuần này KL {wt}",
        f"  TB tháng: {fmt_vol_vn(vm20)}  {iM} Tháng này KL {mt}",
    ]
    if rt >= 1.5 and chg > 0:   beh=["✅ Giá tăng + KL đột biến = MUA VÀO mạnh"];           flow="GOM HANG"
    elif rt >= 1.5 and chg < 0: beh=["🔻 Giá giảm + KL đột biến = XẢ HÀNG lớn"];            flow="XA HANG"
    elif rt < 0.6 and chg > 0:  beh=["⚠ Giá tăng + KL thấp = PHÂN KỲ chưa xác nhận"];      flow="CHO DOI"
    elif rt < 0.6 and chg < 0:  beh=["⚠ Giá giảm + KL thấp = Thị trường CHỜ ĐỢI"];         flow="CHO DOI"
    elif rt >= 1.0 and chg > 0: beh=["✅ Giá tăng + KL tốt = Xu hướng tăng xác nhận"];      flow="MUA VAO"
    elif rt >= 1.0 and chg < 0: beh=["🔻 Giá giảm + KL cao = Áp lực bán còn mạnh"];         flow="BAN RA"
    else:                        beh=["⚠ KL bình thường — chưa có tín hiệu rõ"];             flow="BINH THUONG"
    if rw >= 20:    beh.append("✅ KL tuần tăng mạnh — tích lũy bền vững")
    elif rw <= -20: beh.append("🔻 KL tuần giảm mạnh — dòng tiền rút lui")
    return {"lines": lines, "behavior": beh, "ratio_today": rt, "flow": flow}

# ═══════════════════════════════════════════════════════
# PHÂN TÍCH VNINDEX
# ═══════════════════════════════════════════════════════

def analyze_vnindex():
    """VNINDEX dùng logic đã ghép từ VNINDEX2026-main, không phụ thuộc riêng Yahoo ^VNINDEX."""
    df = fetch_vnindex_history(days=200, min_bars=20)
    if df.empty or len(df) < 2:
        return None

    d = parse_latest_vnindex(df)
    if not d:
        return None

    price = d["price"]
    chg = d["change"]
    chgp = d["pct"]
    volume = d["volume"]
    picon = "🌵" if chg >= 0 else "🔻"

    trend_txt, bias = vnindex_trend_bias(price, chgp)
    momentum = vnindex_momentum_label(chgp)
    sup, res = vnindex_support_resistance(price)
    fib_sup, fib_res = vnindex_fib_nearest(price)

    # Giữ keyword TÍCH CỰC / TIÊU CỰC / THẬN TRỌNG để phần KẾT LUẬN TỔNG cũ vẫn hiểu.
    if bias == "bullish" or (bias == "neutral_bullish" and chgp >= 0.3):
        market_conclusion = "THỊ TRƯỜNG TÍCH CỰC — Ưu tiên mã khỏe hơn thị trường."
        market_icon = "✅"
    elif bias in ("bearish", "neutral_bearish") or chgp <= -0.8:
        market_conclusion = "THỊ TRƯỜNG TIÊU CỰC — Hạn chế mua mới, ưu tiên quản trị rủi ro."
        market_icon = "🔻"
    elif bias == "neutral_bullish" or chgp > 0:
        market_conclusion = "THỊ TRƯỜNG THẬN TRỌNG — Có hồi phục nhưng cần thêm xác nhận."
        market_icon = "⚠"
    else:
        market_conclusion = "THỊ TRƯỜNG ĐI NGANG — Chờ tín hiệu rõ hơn."
        market_icon = "⚠"

    lines = [
        "━━━━━━━━━━━━━━━━━━━━━━━",
        "📊 VNINDEX — THỊ TRƯỜNG CHUNG",
        "━━━━━━━━━━━━━━━━━━━━━━━",
        "",
        f"  Giá: <b>{price:,.2f}</b>  {picon} {chg:+.2f} ({chgp:+.2f}%)",
        f"  Cao: {d['high']:,.2f}   Thấp: {d['low']:,.2f}   KL: {volume/1e6:.0f}M CP",
        "",
        "  <b>Xu hướng:</b>",
        f"  {trend_txt}",
        f"  {momentum}",
    ]

    # Nếu đủ dữ liệu, thêm chỉ báo kỹ thuật từ Mua_Ban-main: RSI/MA/HA/SAR.
    try:
        tech = add_indicators(df.copy())
        tech = calc_psar(tech)
        ha = calc_heikin_ashi(tech)
        last = tech.iloc[-1]
        raw_rsi = last.get("rsi")
        rsi_txt = f"{float(raw_rsi):.0f}" if pd.notna(raw_rsi) else "—"
        ma20 = safe_float(last.get("ma20"))
        ma50 = safe_float(last.get("ma50"))
        psar = interpret_psar(tech)
        ha_i = interpret_ha(ha)
        if ma20 or ma50 or rsi_txt != "—":
            lines += [
                "",
                f"  RSI: {rsi_txt}   MA20: {ma20:,.0f}   MA50: {ma50:,.0f}",
                f"  <b>🕯 Heikin Ashi:</b>  {ha_i['desc']}",
                f"  <b>📍 SAR:</b>  {psar['desc']}",
            ]
    except Exception as e:
        lines += ["", f"  ⚠ Không tính được RSI/MA/SAR: {esc(e)}"]

    lines += ["", "  <b>Kháng cự / Hỗ trợ:</b>"]
    if res:
        lines.append("  🔴 Kháng cự: " + " | ".join(res[:2]))
    if sup:
        lines.append("  🟢 Hỗ trợ: " + " | ".join(sup[:2]))

    lines += ["", "  <b>Fibonacci:</b>"]
    if fib_res:
        name, val = fib_res
        lines.append(f"  🔴 Kháng cự Fib gần nhất: <b>{val:,.2f}</b> ({name})")
    if fib_sup:
        name, val = fib_sup
        lines.append(f"  🟢 Hỗ trợ Fib gần nhất:   <b>{val:,.2f}</b> ({name})")

    lines += ["", "  <b>Khối lượng 30 ngày:</b>"]
    for ln in vnindex_volume_analysis_text(df).split("\n"):
        lines.append(f"  {ln}")

    lines += [
        "",
        "  <b>Khung thời gian:</b>",
        f"  Ngày:  {'Tích cực' if chgp > 0 else 'Tiêu cực' if chgp < 0 else 'Trung lập'}",
        f"  Tuần:  {vnindex_weekly_change(df)}",
        f"  Tháng: {vnindex_monthly_change(df)}",
        "",
        "  <b>Dự báo 2 tuần:</b>",
    ]
    for ln in vnindex_forecast(bias).split("\n"):
        lines.append(f"  {ln}")

    lines += ["", f"  <b>{market_icon} {market_conclusion}</b>", ""]
    for ln in vnindex_advice(bias).split("\n"):
        lines.append(f"  {ln}")

    news = fetch_vnindex_news(limit=3)
    if news:
        lines += ["", "  <b>📰 Tin thị trường:</b>"]
        for item in news:
            title = esc(item.get("title", "")[:100])
            url = item.get("url", "")
            if url:
                lines.append(f"  • <a href='{esc(url)}'>{title}</a>")
            else:
                lines.append(f"  • {title}")

    lines += [
        "",
        "  🔗 Nguồn giá: vnstock (KBS/TCBS/VCI), fallback Yahoo nếu vnstock lỗi",
        "  ⚠️ Phân tích tham khảo, không phải tư vấn đầu tư.",
    ]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════
# PHÂN TÍCH TỪNG MÃ
# ═══════════════════════════════════════════════════════

def analyze(symbol):
    df = fetch_ohlcv(symbol)
    if df.empty or len(df) < 30:
        return {"symbol": symbol, "error": True}
    df     = add_indicators(df)
    df     = calc_psar(df)
    ha     = calc_heikin_ashi(df)
    last   = df.iloc[-1]; prev = df.iloc[-2]
    psar_i = interpret_psar(df); ha_i = interpret_ha(ha)

    price   = safe_float(last["close"])
    vm20    = safe_float(last["vol_ma20"]) or 1
    vol_r   = safe_float(last["volume"]) / vm20
    rsi     = safe_float(last["rsi"])
    macd_b  = safe_float(last["macd"]) > safe_float(last["macd_signal"])
    trend   = analyze_trend(df)
    candle  = detect_candle(df)
    fib     = fibonacci_levels(df)
    atr     = safe_float(last["atr"]) or price * 0.02
    change  = price - safe_float(prev["close"])
    chgp    = change / safe_float(prev["close"]) * 100 if safe_float(prev["close"]) else 0
    near_f  = any(abs(price - fib[k]) / price < 0.02 for k in ["0.382","0.500","0.618"])
    vi      = volume_analysis(df)

    # Intraday
    ticks   = fetch_intraday_ticks(symbol)
    foreign = fetch_foreign_vndirect(symbol)
    ta      = analyze_intraday(ticks)
    fn_net  = safe_float(foreign.get("foreignBuyVolume")) - safe_float(foreign.get("foreignSellVolume"))

    buy_pts = 0; buy_why = []
    sel_pts = 0; sel_why = []

    # Kỹ thuật MUA
    if trend == "uptrend":              buy_pts+=2; buy_why.append(("Xu hướng tăng (MA20 trên MA50)",True))
    if near_f:                          buy_pts+=2; buy_why.append(("Gần vùng Fibonacci hỗ trợ",True))
    if "Hammer" in candle or "Bullish" in candle: buy_pts+=2; buy_why.append((f"Nến đảo chiều: {candle}",True))
    if macd_b:                          buy_pts+=1; buy_why.append(("MACD cắt lên (tích cực)",True))
    if 35 < rsi < 65:                   buy_pts+=1; buy_why.append((f"RSI an toàn ({rsi:.0f})",True))
    if vol_r > 1.5 and change > 0:      buy_pts+=1; buy_why.append((f"Volume đột biến ({vol_r:.1f}x)",True))
    if not pd.isna(last["ma50"]) and safe_float(last["ma20"]) > safe_float(last["ma50"]):
        buy_pts+=1; buy_why.append(("MA20 trên MA50",True))
    if psar_i["pts"] > 0:               buy_pts+=psar_i["pts"]; buy_why.append((psar_i["desc"].replace("✅ ",""),True))
    if ha_i["pts"]   > 0:               buy_pts+=ha_i["pts"];   buy_why.append((ha_i["desc"].replace("✅ ",""),True))
    if ta and ta["buy_vol"] > ta["sell_vol"] * 1.3:
        buy_pts+=2; buy_why.append((f"Mua CĐ nhiều hơn bán ({ta['buy_vol']/max(ta['sell_vol'],1):.1f}x)",True))
    if fn_net > 50_000:                 buy_pts+=1; buy_why.append((f"NN mua ròng {fmt_vol(fn_net)} cp",True))

    # Kỹ thuật BÁN
    if trend == "downtrend":            sel_pts+=3; sel_why.append(("Xu hướng giảm (MA20 dưới MA50)",False))
    if "Shooting" in candle or "Bearish" in candle: sel_pts+=2; sel_why.append((f"Nến đảo chiều: {candle}",False))
    if rsi > 72:                        sel_pts+=2; sel_why.append((f"RSI quá mua ({rsi:.0f})",False))
    if not macd_b:                      sel_pts+=1; sel_why.append(("MACD cắt xuống",False))
    if vol_r < 0.5 and change > 0:      sel_pts+=2; sel_why.append(("Giá tăng nhưng KL cạn (phân kỳ)",False))
    if chgp < -3:                       sel_pts+=1; sel_why.append((f"Giảm mạnh hôm nay ({chgp:.1f}%)",False))
    if psar_i["pts"] < 0:               sel_pts+=abs(psar_i["pts"]); sel_why.append((psar_i["desc"].replace("🔴 ",""),False))
    if ha_i["pts"]   < 0:               sel_pts+=abs(ha_i["pts"]);   sel_why.append((ha_i["desc"].replace("🔴 ",""),False))
    if ta and ta["sell_vol"] > ta["buy_vol"] * 1.3:
        sel_pts+=2; sel_why.append((f"Bán CĐ nhiều hơn mua ({ta['sell_vol']/max(ta['buy_vol'],1):.1f}x)",False))
    if fn_net < -50_000:                sel_pts+=1; sel_why.append((f"NN bán ròng {fmt_vol(abs(fn_net))} cp",False))

    # Verdict
    if buy_pts >= 4 and buy_pts > sel_pts:
        verdict,emoji,score,why = "NÊN MUA","🟢",buy_pts,buy_why
        sl=price-1.5*atr; tp=price+3.0*atr; concl="KL và kỹ thuật xác nhận. Cân nhắc vào hàng."
    elif sel_pts >= 4 and sel_pts > buy_pts:
        verdict,emoji,score,why = "NÊN BÁN","🔴",sel_pts,sel_why
        sl=price+1.5*atr; tp=price-3.0*atr; concl="Tránh mua. Xem xét cắt lỗ nếu đang giữ."
    elif buy_pts >= 2:
        verdict,emoji,score,why = "THEO DÕI","🟡",buy_pts,buy_why
        sl=price-1.5*atr; tp=price+2.0*atr; concl="Chờ thêm tín hiệu xác nhận."
    else:
        verdict,emoji,score,why = "TRUNG TÍNH","⚪",max(buy_pts,sel_pts),sel_why or buy_why
        sl=price-atr; tp=price+atr; concl="Chưa có tín hiệu rõ. Đứng ngoài quan sát."

    return {
        "symbol":symbol,"error":False,
        "price":price,"change":change,"change_pct":chgp,
        "vol_ratio":vol_r,"rsi":rsi,"trend":trend,"candle":candle,
        "verdict":verdict,"emoji":emoji,"score":score,"why":why,
        "sl":sl,"tp":tp,"fib":fib,"vol_info":vi,"conclusion":concl,
        "psar":psar_i,"ha":ha_i,"vm20":vm20,"total_vol":safe_float(last["volume"]),
        "ta":ta,"foreign":foreign,
        "sig_day":timeframe_signal(df,5),
        "sig_week":timeframe_signal(df,25),
        "sig_month":timeframe_signal(df,60),
    }

# ═══════════════════════════════════════════════════════
# FORMAT TIN NHẮN
# ═══════════════════════════════════════════════════════

def format_all(results, now, vnindex_block):
    buy_s   = [r["symbol"] for r in results if not r.get("error") and r["verdict"]=="NÊN MUA"]
    sell_s  = [r["symbol"] for r in results if not r.get("error") and r["verdict"]=="NÊN BÁN"]
    watch_s = [r["symbol"] for r in results if not r.get("error") and r["verdict"]=="THEO DÕI"]
    icons   = "🟢"*len(buy_s)+"🔴"*len(sell_s)+"🟡"*len(watch_s) or "⚪"

    lines = [
        f"<b>{esc(now)}</b>",
        f"<b>BÁO CÁO CHỨNG KHOÁN</b>  {icons}",
        f"Nên mua: {len(buy_s)}   Nên bán: {len(sell_s)}   Theo dõi: {len(watch_s)}","",
        vnindex_block if vnindex_block else "⚠ Không lấy được dữ liệu VNINDEX",
    ]

    order    = {"NÊN MUA":0,"NÊN BÁN":1,"THEO DÕI":2,"TRUNG TÍNH":3}
    sorted_r = sorted([r for r in results if not r.get("error")], key=lambda x: order.get(x["verdict"],4))
    errors   = [r for r in results if r.get("error")]

    for a in sorted_r:
        picon = "🌵" if a["change"] >= 0 else "🔻"
        fib   = a["fib"]
        why_lines = [f"  {'✅' if pos else '🔻'} {esc(txt)}" for txt,pos in a["why"]]
        why_txt   = "\n".join(why_lines) or "  (Không có tín hiệu rõ)"
        vol_lines = "\n".join(a["vol_info"]["lines"])
        beh_lines = "\n".join(f"  {b}" for b in a["vol_info"]["behavior"])
        news      = format_news_block(a["symbol"])
        news_sec  = f"\n{news}\n" if news else ""
        intraday  = build_intraday_block(
            a.get("ta"), a.get("foreign",{}),
            a["price"], a["vm20"], a["total_vol"]
        )
        block = (
            "\n—————————————————\n\n"
            f"{a['emoji']} <b>{esc(a['symbol'])}</b>        <b>{esc(a['verdict'])}</b>\n\n"
            f"  Giá: <b>{a['price']:,.0f}</b>  {picon} {a['change']:+,.0f} ({a['change_pct']:+.1f}%)\n"
            f"  RSI: {a['rsi']:.0f}   |   Điểm: {a['score']}/10\n"
            f"  Fib: {fib['0.382']:,.0f} / {fib['0.500']:,.0f} / {fib['0.618']:,.0f}\n\n"
            "  <b>Phân tích khối lượng:</b>\n"
            f"{vol_lines}\n\n"
            "  <b>Nhận xét KL:</b>\n"
            f"{beh_lines}\n\n"
            f"  <b>🕯 Heikin Ashi:</b>  {a['ha']['desc']}\n"
            f"  <b>📍 SAR:</b>  {a['psar']['desc']}\n\n"
            "  <b>Lý do kỹ thuật:</b>\n"
            f"{why_txt}\n"
            f"{news_sec}\n"
            f"{intraday}\n\n"
            f"  ✅ Chốt lời: <b>{a['tp']:,.0f}</b>   🔻 Cắt lỗ: <b>{a['sl']:,.0f}</b>\n\n"
            f"  Ngày: <b>{tf_label(a['sig_day'])}</b>"
            f"   Tuần: <b>{tf_label(a['sig_week'])}</b>"
            f"   Tháng: <b>{tf_label(a['sig_month'])}</b>\n\n"
            f"  <b>⟹ {esc(a['conclusion'])}</b>"
        )
        lines.append(block)

    for a in errors:
        lines.append(f"\n—————————————————\n❌ {esc(a['symbol'])} — Không lấy được dữ liệu")

    # Bảng tổng hợp
    ha_lbl = {"STRONG_BULL":"HA🟢🟢","FLIP_BULL":"HA🟢","STRONG_BEAR":"HA🔴🔴",
               "FLIP_BEAR":"HA🔴","BULL":"HA▲","BEAR":"HA▼","DOJI_HA":"HA⚠"}
    fl_lbl = {"GOM HANG":"🌵Gom","XA HANG":"🔻Xả","MUA VAO":"🌵Mua",
               "BAN RA":"🔻Bán","CHO DOI":"⚪Chờ","BINH THUONG":"⚪BT"}
    vd_lbl = {"NÊN MUA":"🟢Mua","NÊN BÁN":"🔴Bán","THEO DÕI":"🟡TDõi","TRUNG TÍNH":"⚪TT"}
    rows = []
    for a in sorted_r:
        vi = a["vol_info"]
        rows.append(
            f"  <b>{esc(a['symbol']):<5}</b>"
            f"  {vd_lbl.get(a['verdict'],a['verdict']):<8}"
            f"  {vi['ratio_today']:.1f}x"
            f"  {'SAR↑' if a['psar']['trend']==1 else 'SAR↓'}"
            f"  {ha_lbl.get(a['ha']['signal'],'—'):<8}"
            f"  {fl_lbl.get(vi.get('flow',''),'—')}"
        )
    lines.append(
        "\n━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📋 <b>BẢNG TỔNG HỢP</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━\n"
        "  <b>Mã     Lệnh    KL/TB  SAR   HA       Dòng tiền</b>\n"
        "  ─────────────────────────────────────────────\n"
        + "\n".join(rows)
    )

    # Kết luận tổng
    if vnindex_block:
        if "TÍCH CỰC" in vnindex_block:
            vs="✅ TÍCH CỰC"; va="→ Ưu tiên mở vị thế mới."; vw="→ Dừng mua nếu VNIndex dưới MA20."
        elif "TIÊU CỰC" in vnindex_block:
            vs="🔻 TIÊU CỰC"; va="→ Hạn chế mua, bảo toàn vốn."; vw="→ Cắt lỗ sớm các vị thế yếu."
        elif "THẬN TRỌNG" in vnindex_block:
            vs="⚠ THẬN TRỌNG"; va="→ Vào hàng từng phần."; vw="→ Theo dõi KL để xác nhận."
        else:
            vs="⚠ ĐI NGANG"; va="→ Chờ tín hiệu rõ."; vw="→ Không giao dịch ồ ạt."
    else:
        vs="❓ Không có dữ liệu"; va="→ Phân tích từng mã riêng."; vw="→ Thận trọng hơn."

    act = []
    for sym in buy_s:
        r = next((x for x in sorted_r if x["symbol"]==sym), None)
        if r: act.append(f"  • <b>{esc(sym)}</b> — Vào hàng, TP {r['tp']:,.0f}  SL {r['sl']:,.0f}")
    for sym in sell_s:
        act.append(f"  • <b>{esc(sym)}</b> — Thoát / giảm tỷ trọng")
    if watch_s:
        act.append(f"  • {', '.join(esc(s) for s in watch_s)} — Chờ xác nhận thêm")

    concl = (
        "\n━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🔮 <b>KẾT LUẬN TỔNG</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"  VNIndex: <b>{vs}</b>\n  {va}\n  {vw}\n\n"
    )
    if buy_s:   concl += f"  🟢 Nên mua:  {', '.join(esc(s) for s in buy_s)}\n"
    if sell_s:  concl += f"  🔴 Nên bán:  {', '.join(esc(s) for s in sell_s)}\n"
    if watch_s: concl += f"  🟡 Theo dõi: {', '.join(esc(s) for s in watch_s)}\n"
    if not buy_s and not sell_s: concl += "  ⚪ Không có tín hiệu rõ hôm nay.\n"
    if act: concl += "\n  ⚡ <b>Gợi ý hành động:</b>\n" + "\n".join(act)
    lines.append(concl)
    lines.append("\n\n— — — — — — — — — — — —\n")
    return "\n".join(lines)

# ═══════════════════════════════════════════════════════
# GỬI TELEGRAM
# ═══════════════════════════════════════════════════════

def send_telegram(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(text); return
    MAX = 4000
    chunks, cur = [], ""
    for ln in text.split("\n"):
        if len(cur) + len(ln) + 1 > MAX:
            chunks.append(cur); cur = ln + "\n"
        else:
            cur += ln + "\n"
    if cur: chunks.append(cur)
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for chunk in chunks:
        r = requests.post(url, data={
            "chat_id": TELEGRAM_CHAT_ID, "text": chunk,
            "parse_mode": "HTML", "disable_web_page_preview": True
        }, timeout=10)
        if r.status_code != 200:
            print(f"TG lỗi: {r.text[:80]}")
        time.sleep(0.3)

# ═══════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════

def run_scan():
    now = datetime.now(VN_TZ).strftime("%d/%m/%Y  %H:%M")
    print(f"\nQuét {len(WATCHLIST)} mã lúc {now}\n")
    print("  VNINDEX...", end=" ", flush=True)
    vnindex_block = analyze_vnindex()
    print("OK" if vnindex_block else "LỖI")
    results = []
    for sym in WATCHLIST:
        sym = sym.strip().upper()
        if not sym: continue
        print(f"  {sym}...", end=" ", flush=True)
        a = analyze(sym)
        results.append(a)
        print(a.get("verdict","LỖI"))
        time.sleep(1.0)
    send_telegram(format_all(results, now, vnindex_block))
    print(f"\nĐã gửi Telegram.")

if __name__ == "__main__":
    run_scan()
