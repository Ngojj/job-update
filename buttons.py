"""Nút ⭐ Lưu / ✅ Đã nộp / 🚫 Bỏ qua dưới mỗi job trong Telegram.

Telegram giữ lượt bấm tối đa 24h; workflow `buttons.yml` chạy file này định kỳ để
nhận lượt bấm, lưu trạng thái và đổi chữ trên nút. main.py cũng gọi trước khi quét.

Repo có thể public nên data/job_status.json chỉ chứa mã băm có khoá (HMAC với bot
token): người ngoài không biết bạn đã nộp/bỏ qua job nào. Đổi token = mất trạng thái cũ.
"""
import hashlib
import hmac
import json
import os
import sys
import time

import requests

STATUS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "job_status.json")
RETENTION_DAYS = 120
SAVED, APPLIED, SKIPPED = "s", "a", "x"
LABELS = {  # mã: (chữ khi chưa chọn, chữ khi đã chọn)
    SAVED: ("⭐ Lưu", "✔️ Đã lưu"),
    APPLIED: ("✅ Đã nộp", "✔️ Đã nộp"),
    SKIPPED: ("🚫 Bỏ qua", "✔️ Đã bỏ qua"),
}


def call(method: str, **payload):
    """Gọi Telegram Bot API. Lỗi không kèm URL vì URL chứa token."""
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=25)
    except requests.RequestException as e:
        raise RuntimeError(f"Telegram {method}: {type(e).__name__}") from None
    if not r.ok:
        raise RuntimeError(f"Telegram {method} lỗi {r.status_code}: {r.text[:300]}")
    return r.json()["result"]


def job_hash(key: str) -> str:
    secret = os.environ.get("TELEGRAM_BOT_TOKEN", "").encode()
    return hmac.new(secret, key.encode(), hashlib.sha256).hexdigest()[:16]


# ---- Trạng thái: {mã băm: [trạng thái, thời điểm bấm (ns)]}
def load_status() -> dict:
    if not os.path.exists(STATUS_FILE):
        return {}
    with open(STATUS_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_status(status: dict) -> None:
    cutoff = time.time_ns() - RETENTION_DAYS * 86400 * 10**9
    os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in status.items() if v[1] >= cutoff}, f, indent=0, sort_keys=True)


def sync_status(keys: list[str], status: dict) -> str | None:
    """Trạng thái của job theo lần bấm mới nhất trên mọi bản đăng; chép cho các bản còn lại."""
    hashes = [job_hash(k) for k in keys]
    found = [status[h] for h in hashes if h in status]
    if not found:
        return None
    latest = max(found, key=lambda v: v[1])
    for h in hashes:
        status[h] = latest
    return latest[0]


# ---- Bàn phím
def button_row(hash_: str, number: str, chosen: str | None) -> list[dict]:
    return [{"text": f"{on if code == chosen else off} {number}", "callback_data": f"{code}:{hash_}"}
            for code, (off, on) in LABELS.items()]


def _mark_chosen(keyboard: list, hash_: str, chosen: str) -> list:
    return [button_row(hash_, row[0]["text"].split()[-1], chosen)
            if row[0].get("callback_data", "").endswith(f":{hash_}") else row
            for row in keyboard]


def _quietly(method: str, **payload) -> None:
    """Lỗi hiển thị (lượt bấm quá cũ, tin không đổi) không được làm mất trạng thái đã bấm."""
    try:
        call(method, **payload)
    except RuntimeError as e:
        if "query is too old" not in str(e) and "not modified" not in str(e):
            print(e, file=sys.stderr)


def process_presses() -> int:
    """Nhận mọi lượt bấm đang chờ, trả về số lượt đã ghi."""
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    status, total = load_status(), 0
    while updates := call("getUpdates", timeout=0, limit=100, allowed_updates=["callback_query"]):
        now = time.time_ns()
        keyboards = {}  # message_id -> bàn phím mới nhất (nhiều lượt bấm trên cùng tin)
        for i, u in enumerate(updates):
            cb = u.get("callback_query") or {}
            msg = cb.get("message") or {}
            code, _, hash_ = cb.get("data", "").partition(":")
            # Người khác tìm thấy bot cũng không đổi được trạng thái của bạn
            if str(msg.get("chat", {}).get("id")) != chat_id or code not in LABELS or not hash_:
                continue
            status[hash_] = [code, now + i]
            total += 1
            _quietly("answerCallbackQuery", callback_query_id=cb["id"], text=LABELS[code][1])
            mid = msg["message_id"]
            old = keyboards.get(mid) or (msg.get("reply_markup") or {}).get("inline_keyboard")
            if old:
                keyboards[mid] = _mark_chosen(old, hash_, code)
        save_status(status)
        for mid, kb in keyboards.items():
            _quietly("editMessageReplyMarkup", chat_id=chat_id, message_id=mid,
                     reply_markup={"inline_keyboard": kb})
        # Chỉ báo Telegram "đã nhận" sau khi đã lưu
        call("getUpdates", timeout=0, limit=1, offset=updates[-1]["update_id"] + 1,
             allowed_updates=["callback_query"])
    return total


if __name__ == "__main__":
    print(f"Đã xử lý {process_presses()} lượt bấm")
