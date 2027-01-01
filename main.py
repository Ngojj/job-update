"""Job Alert Bot — quét các trang tuyển dụng, lọc job Intern/Fresher
(software/data/AI) và báo về Telegram.

Cách chạy:
    python main.py            # chạy thật: gửi Telegram + ghi nhớ job đã gửi
    python main.py --dry-run  # chạy thử: chỉ in ra màn hình, không gửi, không ghi nhớ
"""
import argparse
import os
import sys

import yaml

from buttons import (APPLIED, SAVED, SKIPPED, job_hash, load_status, process_presses,
                     save_status, sync_status)
from digest import days_left, group_by_category, is_seen, merge_duplicates, seen_keys
from filters import JobFilter
from freshness import keep_open, parse_date, today_vn
from notifier import send_report
from scrapers import SCRAPERS
from storage import load_seen, mark_seen, save_seen

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")
LAST_FULL = "meta:last_full_report"  # ngày gửi danh sách đầy đủ gần nhất


def expand_queries(source_cfg: dict, search_cfg: dict) -> dict:
    """queries: "@matrix" → tổ hợp (ngành × level) từ mục `search` trong config."""
    if source_cfg.get("queries") == "@matrix":
        source_cfg = dict(source_cfg)
        source_cfg["queries"] = [f"{f} {lv}" for f in search_cfg.get("fields", [])
                                 for lv in search_cfg.get("levels", [])]
    return source_cfg


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="In kết quả ra màn hình, không gửi Telegram, không lưu trạng thái")
    args = parser.parse_args()

    with open(CONFIG_FILE, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 0. Nhận lượt bấm nút đang chờ, để job vừa "Bỏ qua" không hiện lại
    if not args.dry_run:
        try:
            print(f"Đã xử lý {process_presses()} lượt bấm nút")
        except (RuntimeError, KeyError) as e:
            print(f"Không nhận được lượt bấm nút: {e}", file=sys.stderr)

    # 1. Quét từng nguồn (nguồn nào lỗi thì bỏ qua, không làm sập cả job)
    all_jobs, errors = [], []
    for name, source_cfg in cfg.get("sources", {}).items():
        if not source_cfg.get("enabled", False):
            continue
        try:
            jobs = SCRAPERS[name](expand_queries(source_cfg, cfg.get("search", {})))
            print(f"[{name}] lấy được {len(jobs)} job")
            if not jobs:
                print(f"[{name}] CẢNH BÁO: 0 job — nguồn có thể đã đổi cấu trúc", file=sys.stderr)
                errors.append(f"{name} (0 job)")
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"[{name}] LỖI: {type(e).__name__}: {e}", file=sys.stderr)
            errors.append(name)

    # 2. Khử trùng lặp giữa các query/nguồn
    unique = {j["id"]: j for j in all_jobs}
    print(f"Tổng cộng {len(unique)} job (đã khử trùng lặp)")

    # 3. Lọc theo level + ngành + địa điểm
    job_filter = JobFilter(cfg)
    matched = [j for j in unique.values() if job_filter.matches(j)]
    print(f"Khớp bộ lọc Intern/Fresher: {len(matched)} job")

    # 3a. Bỏ job sales/tư vấn/marketing... lọt qua vì tiêu đề có chữ "data", "phần mềm"
    for j in matched:
        if job_filter.is_noise(j):
            print(f"  [loại: nhiễu] {j['source']} — {j['title']}")
    matched = [j for j in matched if not job_filter.is_noise(j)]
    print(f"Sau khi lọc nhiễu: {len(matched)} job")

    # 3b. Bỏ job hết hạn / đã đóng / tin quá cũ
    matched = keep_open(matched, cfg.get("freshness", {}))
    print(f"Còn tuyển: {len(matched)} job")

    # 3c. Gộp job đăng ở nhiều nguồn
    matched = merge_duplicates(matched)
    print(f"Sau khi gộp trùng: {len(matched)} job")

    # 3d. Áp dụng nút đã bấm: bỏ job "Đã nộp" / "Bỏ qua"
    status = load_status()
    for j in matched:
        j["status"] = sync_status(seen_keys(j), status)
        j["hash"] = job_hash(j["id"])
    still_listed = matched
    matched = [j for j in matched if j["status"] not in (APPLIED, SKIPPED)]

    # 4. Chọn nội dung báo:
    #    - thường ngày: job mới + job đã báo nhưng sắp hết hạn (mỗi job nhắc 1 lần,
    #      job đã ⭐ Lưu được nhắc thêm lần nữa khi còn ≤ 1 ngày)
    #    - lần quét đầu mỗi tuần (hoặc report_mode: all): toàn bộ job đang tuyển
    seen = load_seen()
    today = today_vn()
    last_full = parse_date(seen.get(LAST_FULL), today)
    weekly = cfg.get("weekly_full_report", True) and (
        last_full is None or last_full.isocalendar()[:2] != today.isocalendar()[:2])
    full = weekly or cfg.get("report_mode", "new") == "all"

    def closing_soon(j):
        left = days_left(j, today)
        return left is not None and left <= cfg.get("remind_before_days", 3)

    def remind_key(j, key):
        # Nhắc lần 2 chỉ có ở job đã Lưu → băm id, vì seen_jobs.json có thể public
        second = j["status"] == SAVED and days_left(j, today) <= 1
        return f"remind1:{job_hash(key)}" if second else f"remind:{key}"

    def reminded(j):
        return any(remind_key(j, k) in seen for k in seen_keys(j))

    to_send = matched if full else [j for j in matched if not is_seen(j, seen)]
    cap = cfg.get("max_new_per_run", 20)
    if len(to_send) > cap:
        print(f"Chỉ gửi {cap}/{len(to_send)} job (giới hạn max_new_per_run)")
        to_send = to_send[:cap]  # phần còn lại chưa ghi nhớ → báo ở lần sau
    sent_ids = {j["id"] for j in to_send}
    closing = [] if full else sorted(
        (j for j in matched if j["id"] not in sent_ids and is_seen(j, seen)
         and closing_soon(j) and not reminded(j)),
        key=lambda j: days_left(j, today))
    print(f"Chế độ {'toàn bộ' if full else 'job mới'}: {len(to_send)} job, "
          f"nhắc sắp hết hạn: {len(closing)}")

    saved = [j for j in to_send if j["status"] == SAVED]
    sections = [("⭐ Đã lưu", saved)] if saved else []
    sections += group_by_category([j for j in to_send if j["status"] != SAVED])
    if closing:
        sections.append(("⏰ Sắp hết hạn nộp", closing))

    if args.dry_run:
        for heading, jobs in sections:
            print(f"\n{heading} ({len(jobs)})")
            for j in jobs:
                also = f" | trùng: {', '.join(d['source'] for d in j['also'])}" if j["also"] else ""
                print(f"  [{j['source']}] {j['title']} — {j['company']}"
                      f" | {j['location']} | {j['salary']}"
                      f" | hạn: {j.get('deadline') or 'không ghi'}{also} | {j['url']}")
        return 0

    # 5. Gửi Telegram
    send_report(sections, count=len(to_send), full=full, warnings=errors)
    print(f"Đã gửi {len(to_send)} job mới/đang tuyển, {len(closing)} job nhắc hạn")

    # 6. Ghi nhớ job đã báo. Job vẫn còn đăng thì làm mới ngày, để không bị quên
    #    sau seen_retention_days rồi báo lại như job mới.
    #    (still_listed gồm cả job Đã nộp/Bỏ qua: bỏ riêng chúng ra là lộ trạng thái)
    for j in still_listed:
        if j["id"] in sent_ids or is_seen(j, seen):
            for k in seen_keys(j):
                mark_seen(seen, k)
    for j in to_send + closing:
        if closing_soon(j):
            mark_seen(seen, remind_key(j, j["id"]))
    if full and all_jobs:
        seen[LAST_FULL] = today.isoformat()  # giờ VN, không dùng giờ UTC của máy chạy
    save_seen(seen, cfg.get("seen_retention_days", 60))
    save_status(status)

    if errors:
        print(f"Nguồn lỗi/rỗng lần này: {', '.join(errors)}")
    return 1 if errors and not all_jobs else 0


if __name__ == "__main__":
    sys.exit(main())
