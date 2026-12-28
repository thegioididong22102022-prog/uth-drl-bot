from datetime import datetime, timedelta, timezone
import html
import json
import os
import re
import unicodedata
import feedparser
import requests

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()

# Đổi tạm thành True nếu muốn test gửi 1 bài mới nhất mỗi trang dù không có ĐRL.
SEND_TEST_IF_EMPTY = False

# BÁO CÁO MỖI NGÀY: True = bật, False = tắt
ENABLE_DAILY_HEARTBEAT = True
# Giờ gửi báo cáo theo giờ Việt Nam (8 = lượt quét đầu tiên từ 08:00 sáng trở đi)
HEARTBEAT_HOUR = 8

HEARTBEAT_KEY = "__last_heartbeat_date__"
VN_TZ = timezone(timedelta(hours=7))

# Đủ 7 link RSS của bạn
FEEDS = [
    {"name": "", "url": "https://rss.app/feeds/tmOVJHuKCi4pJBij.xml"},
    {"name": "", "url": "https://rss.app/feeds/aN41KUjMck21CZq0.xml"},
    {"name": "", "url": "https://rss.app/feeds/z3gGR8PoYGUergA9.xml"},
    {"name": "", "url": "https://rss.app/feeds/HmeIitsxl9cpcfX0.xml"},
    {"name": "", "url": "https://rss.app/feeds/0CzPFK09hSNPOEWj.xml"},
    {"name": "", "url": "https://rss.app/feeds/NXoajMVkotKEK5on.xml"},
    {"name": "", "url": "https://rss.app/feeds/Pwo1wvLC6Cxr4gcW.xml"},
]

# Từ khóa lọc riêng bài kiếm điểm rèn luyện / share bài
KEYWORDS = [
    "điểm rèn luyện",
    "đrl",
    "drl",
    "cộng điểm",
    "điểm cộng",
    "tính điểm",
    "ghi nhận điểm",
    "tích lũy điểm",
    "minigame",
]

# Từ khóa loại trừ (nếu muốn chặn dạng bài nào thì bỏ dấu # và điền cụm từ vào)
EXCLUDE_KEYWORDS = [
    # "tuyển sinh đại học",
]

HISTORY_FILE = "history.json"
MAX_ENTRIES_PER_FEED = 5
MAX_HISTORY_PER_FEED = 50


def normalize_text(text):
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = html.unescape(clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return unicodedata.normalize("NFC", clean)


def extract_body(entry):
    candidates = [
        entry.get("summary", ""),
        entry.get("description", ""),
    ]
    content_list = entry.get("content", [])
    if isinstance(content_list, list):
        for item in content_list:
            if isinstance(item, dict):
                candidates.append(item.get("value", ""))
    cleaned = [normalize_text(c) for c in candidates if c]
    if not cleaned:
        return ""
    return max(cleaned, key=len)


def get_display_name(custom_name, feed, idx):
    if custom_name and custom_name.strip():
        return custom_name.strip()
    raw_title = normalize_text(feed.feed.get("title", ""))
    if raw_title:
        raw_title = re.sub(
            r"\s*[-|•]\s*(Facebook|RSS\.app).*$",
            "",
            raw_title,
            flags=re.IGNORECASE,
        ).strip()
    return raw_title or f"UTH Page {idx}"


def contains_keyword(content_lower, keywords):
    for kw in keywords:
        kw_norm = unicodedata.normalize("NFC", kw).lower().strip()
        if not kw_norm:
            continue
        # Từ khóa ngắn không dấu cách (đrl, drl) phải đứng độc lập
        if len(kw_norm) <= 5 and " " not in kw_norm:
            pattern = r"(?<!\w)" + re.escape(kw_norm) + r"(?!\w)"
            if re.search(pattern, content_lower):
                return kw
        elif kw_norm in content_lower:
            return kw
    return None


def match_reason(title, body):
    content_lower = f"{title} {body}".lower()
    if contains_keyword(content_lower, EXCLUDE_KEYWORDS):
        return None
    return contains_keyword(content_lower, KEYWORDS)


def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    try:
        res = requests.post(url, data=payload, timeout=20)
        if res.status_code != 200:
            print(f"[LỖI TELEGRAM] HTTP {res.status_code}: {res.text}")
            return False
        return True
    except Exception as e:
        print(f"[LỖI GỬI TELEGRAM] {e}")
        return False


def load_history():
    if not os.path.exists(HISTORY_FILE):
        return {}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"[CẢNH BÁO] Lỗi đọc history.json ({e}), tạo mới.")
        return {}


def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def main():
    if not TELEGRAM_TOKEN or not CHAT_ID:
        raise SystemExit("Thiếu TELEGRAM_TOKEN hoặc CHAT_ID trong GitHub Secrets!")

    history = load_history()
    updated = False
    ok_feeds = 0
    issue_feeds = []

    for idx, page in enumerate(FEEDS, start=1):
        rss_url = page["url"].strip()
        try:
            resp = requests.get(
                rss_url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=20,
            )
            resp.raise_for_status()
            feed = feedparser.parse(resp.content)
        except Exception as e:
            print(f"[LỖI ĐỌC RSS] Page {idx} ({rss_url}): {e}")
            issue_feeds.append(f"Trang {idx} (lỗi đọc RSS)")
            continue

        display_name = get_display_name(page.get("name", ""), feed, idx)

        if not feed.entries:
            print(f"[TRỐNG] Không lấy được bài viết từ: {display_name}")
            issue_feeds.append(f"{display_name} (trống)")
            continue

        ok_feeds += 1
        sent_links = history.get(rss_url, [])
        if isinstance(sent_links, str):
            sent_links = [sent_links]

        sent_any_for_page = False

        for entry in reversed(feed.entries[:MAX_ENTRIES_PER_FEED]):
            post_link = (entry.get("link") or entry.get("id") or "").strip()
            if not post_link or post_link in sent_links:
                continue

            title = normalize_text(entry.get("title", ""))
            body = extract_body(entry)
            matched_kw = match_reason(title, body)

            if matched_kw:
                if not body or body.lower().startswith(title[:25].lower()) or len(title) >= 60:
                    preview_text = title or body[:350]
                else:
                    preview_text = f"{title}\n{body[:350]}"
                preview_text = preview_text[:600].strip()

                message = (
                    f"🎯 <b>KÈO ĐRL MỚI - {html.escape(display_name)}</b>\n"
                    f"<i>(Khớp từ khóa: {html.escape(matched_kw)})</i>\n\n"
                    f"{html.escape(preview_text)}\n\n"
                    f"👉 <a href=\"{html.escape(post_link, quote=True)}\">Mở bài viết trên Facebook để xem &amp; Share</a>"
                )
                if send_telegram_message(message):
                    print(f"[ĐÃ GỬI] {display_name} | từ khóa: {matched_kw} | {title[:60]}")
                    sent_any_for_page = True
                    sent_links.append(post_link)
                    sent_links = sent_links[-MAX_HISTORY_PER_FEED:]
                    history[rss_url] = sent_links
                    updated = True
                else:
                    print(f"[SẼ THỬ LẠI] Gửi Telegram thất bại: {display_name} | {title[:60]}")
            else:
                print(f"[BỎ QUA] {display_name} | {title[:60]}")
                sent_links.append(post_link)
                sent_links = sent_links[-MAX_HISTORY_PER_FEED:]
                history[rss_url] = sent_links
                updated = True

        if SEND_TEST_IF_EMPTY and not sent_any_for_page:
            test_entry = feed.entries[0]
            test_title = normalize_text(test_entry.get("title", ""))[:300]
            test_link = (test_entry.get("link") or test_entry.get("id") or "").strip()
            test_msg = (
                f"🧪 <b>TEST KẾT NỐI - {html.escape(display_name)}</b>\n\n"
                f"{html.escape(test_title)}\n\n"
                f"👉 <a href=\"{html.escape(test_link, quote=True)}\">Xem bài gốc</a>"
            )
            send_telegram_message(test_msg)

    # Gửi tin báo xác nhận hoạt động 1 lần/ngày theo giờ Việt Nam
    if ENABLE_DAILY_HEARTBEAT:
        now_vn = datetime.now(VN_TZ)
        today_str = now_vn.strftime("%Y-%m-%d")
        if now_vn.hour >= HEARTBEAT_HOUR and history.get(HEARTBEAT_KEY) != today_str:
            date_display = now_vn.strftime("%d/%m/%Y")
            time_display = now_vn.strftime("%H:%M")
            if not issue_feeds:
                status_line = f"✅ Cả {ok_feeds}/{len(FEEDS)} trang đang đọc bình thường."
            else:
                issues_text = "\n".join(f"• {html.escape(item)}" for item in issue_feeds)
                status_line = (
                    f"⚠️ Đọc được {ok_feeds}/{len(FEEDS)} trang.\n"
                    f"Trang cần kiểm tra:\n{issues_text}"
                )
            heartbeat_msg = (
                f"🟢 <b>BOT ĐRL UTH VẪN ĐANG HOẠT ĐỘNG</b>\n"
                f"📅 Ngày {date_display} (lúc {time_display})\n\n"
                f"{status_line}"
            )
            if send_telegram_message(heartbeat_msg):
                print(f"[BÁO CÁO NGÀY] Đã gửi xác nhận ngày {date_display}")
                history[HEARTBEAT_KEY] = today_str
                updated = True
            else:
                print("[LỖI] Gửi báo cáo ngày thất bại, sẽ thử lại lượt sau.")

    if updated:
        save_history(history)
        print("Đã cập nhật history.json")
    else:
        print("Không có bài mới nào cần cập nhật.")


if __name__ == "__main__":
    main()
