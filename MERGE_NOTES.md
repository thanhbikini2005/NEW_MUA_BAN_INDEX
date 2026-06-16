# Merge notes — Mua_Ban-main + VNINDEX2026-main

Đã ghép phần VNINDEX chạy ổn từ `VNINDEX2026-main` vào `Mua_Ban-main`.

## Thay đổi chính

1. `stock_analyzer.py`
   - Thêm hàm lấy VNINDEX bằng `vnstock` trước: KBS → TCBS → VCI.
   - Nếu `vnstock` lỗi thì tự fallback về Yahoo `^VNINDEX` như code cũ.
   - Thay `analyze_vnindex()` cũ bằng bản mới lấy logic từ `VNINDEX2026-main`:
     - giá, cao/thấp, volume
     - xu hướng/momentum
     - hỗ trợ/kháng cự
     - Fibonacci dài hạn
     - phân tích khối lượng 30 ngày
     - khung ngày/tuần/tháng
     - dự báo 2 tuần
     - tin thị trường CafeF nếu lấy được
   - Vẫn giữ các keyword `TÍCH CỰC`, `TIÊU CỰC`, `THẬN TRỌNG` để phần kết luận tổng của Mua_Ban-main hoạt động như cũ.

2. `requirements.txt`
   - Thêm `vnstock`, `beautifulsoup4`, `lxml`.

3. `intraday_vndirect.py`
   - Thêm file wrapper vì workflow cũ đang gọi `python intraday_vndirect.py` nhưng project chỉ có `intraday_fetcher.py`.

## Biến môi trường

Vẫn dùng biến của `Mua_Ban-main`:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `WATCHLIST`

Có thể tùy chỉnh mốc Fib VNINDEX nếu cần:

- `VNINDEX_FIB_LOW`
- `VNINDEX_FIB_HIGH`

