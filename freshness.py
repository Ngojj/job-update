"""Chỉ giữ job CÒN TUYỂN: còn hạn nộp, chưa đóng, và tin không quá cũ.

Nguồn có sẵn hạn nộp trong danh sách (VietnamWorks, CareerViet) thì dùng luôn.
Các job board còn lại phải mở trang chi tiết để đọc hạn (`validThrough`).
Trang công ty (VNG, SmartRecruiters, Workday, Amazon) không ghi hạn, nhưng job
đóng là bị gỡ khỏi danh sách nên chỉ cần kiểm tra tuổi tin.
"""
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

from scrapers.common import get

VN_TZ = timezone(timedelta(hours=7))
LIVE_LISTING = {"vng", "sr", "wd", "amazon"}  # tiền tố id của trang công ty
LINKEDIN_DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{id}"

_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_DMY = re.compile(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})")
_AGO = re.compile(r"(\d+)\+?\s*(minute|hour|day|week|month|year|phút|giờ|ngày|tuần|tháng|năm)")
_UNIT_DAYS = {"minute": 0, "hour": 0, "phút": 0, "giờ": 0, "day": 1, "ngày": 1,
              "week": 7, "tuần": 7, "month": 30, "tháng": 30, "year": 365, "năm": 365}
_VALID_THROUGH = re.compile(r'"validThrough"\s*:\s*"([^"]+)"')
_DATE_POSTED = re.compile(r'"datePosted"\s*:\s*"([^"]+)"')


def today_vn() -> date:
    return datetime.now(VN_TZ).date()


def parse_date(text, today: date) -> date | None:
    """Hiểu '2027-01-31', '31-01-2027', 'August 31, 2026', 'Posted 21 Days Ago', '1 tuần trước'."""
    s = str(text or "").strip().lower()
    try:
        if m := _ISO.search(s):
            # Có múi giờ thì đổi sang giờ VN ('...T17:00:00Z' là 0h hôm sau ở VN)
            try:
                dt = datetime.fromisoformat(s.upper())
                if dt.tzinfo:
                    return dt.astimezone(VN_TZ).date()
            except ValueError:
                pass
            return date(*map(int, m.groups()))
        if m := _DMY.search(s):
            d, mth, y = map(int, m.groups())
            return date(y, mth, d)
        if m := _AGO.search(s):
            return today - timedelta(days=int(m[1]) * _UNIT_DAYS[m[2]])
        if "yesterday" in s or "hôm qua" in s:
            return today - timedelta(days=1)
        if "today" in s or "hôm nay" in s:
            return today
        return datetime.strptime(s, "%B %d, %Y").date()
    except (ValueError, OverflowError):
        return None


def _prefix(job: dict) -> str:
    return job["id"].split(":", 1)[0]


def _read_detail(job: dict) -> None:
    """Mở trang chi tiết, điền deadline / posted / closed vào job."""
    url = job["url"]
    if _prefix(job) == "linkedin":
        url = LINKEDIN_DETAIL.format(id=job["id"].split(":", 1)[1])
    try:
        html = get(url, retries=2).text
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code in (404, 410):
            job["closed"] = True  # tin đã bị gỡ
            return
        raise
    if _prefix(job) == "linkedin" and "closed-job__" in html:
        job["closed"] = True  # "No longer accepting applications"
    if m := _VALID_THROUGH.search(html):
        job["deadline"] = m[1]
    if not job.get("posted") and (m := _DATE_POSTED.search(html)):
        job["posted"] = m[1]


def _read_details(source: str, jobs: list[dict]) -> None:
    """Đọc lần lượt các job của một nguồn; lỗi liên tiếp 3 lần thì coi như bị chặn và dừng."""
    fails = streak = 0
    for i, job in enumerate(jobs):
        try:
            _read_detail(job)
            streak = 0
        except requests.RequestException:
            fails += 1
            streak += 1
            if streak == 3:
                fails += len(jobs) - i - 1
                break
        time.sleep(0.5)
    if fails:
        print(f"[{source}] không đọc được hạn nộp của {fails}/{len(jobs)} job", file=sys.stderr)


def reject_reason(job: dict, cfg: dict, today: date) -> str | None:
    """Lý do loại job, hoặc None nếu job còn tuyển."""
    if job.get("closed"):
        return "đã đóng"
    deadline = parse_date(job.get("deadline"), today)
    if deadline and deadline < today:
        return "hết hạn nộp"
    posted = parse_date(job.get("posted"), today)
    age = (today - posted).days if posted else None
    # Áp dụng cả khi còn hạn: Glints tự gia hạn nên tin từ 2024 vẫn ghi hạn tuần sau
    if age is not None and age > cfg.get("max_age_days", 60):
        return "tin quá cũ"
    if not deadline and _prefix(job) not in LIVE_LISTING:
        if age is None or age > cfg.get("max_age_days_no_deadline", 30):
            return "không rõ hạn nộp và tin cũ"
    return None


def keep_open(jobs: list[dict], cfg: dict, today: date | None = None) -> list[dict]:
    today = today or today_vn()
    dropped = Counter()

    # Loại trước job quá cũ / hết hạn đã biết để đỡ phải mở trang chi tiết
    by_source = defaultdict(list)
    for j in jobs:
        known_bad = reject_reason(j, cfg, today) in ("đã đóng", "hết hạn nộp", "tin quá cũ")
        if not known_bad and not j.get("deadline") and _prefix(j) not in LIVE_LISTING:
            by_source[_prefix(j)].append(j)
    if by_source:
        with ThreadPoolExecutor(len(by_source)) as ex:
            list(ex.map(lambda kv: _read_details(*kv), by_source.items()))

    kept = []
    for j in jobs:
        if reason := reject_reason(j, cfg, today):
            dropped[reason] += 1
            print(f"  [loại: {reason}] {j['source']} — {j['title']}"
                  f" (đăng {j.get('posted') or '?'}, hạn {j.get('deadline') or '?'})")
        else:
            kept.append(j)
    print("Đã loại: " + (", ".join(f"{n} {r}" for r, n in dropped.items()) or "0 job"))
    return kept
