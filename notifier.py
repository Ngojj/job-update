"""Gửi thông báo job mới về Telegram."""
import html
import os
import time
from datetime import datetime, timedelta, timezone

from buttons import SAVED, button_row, call
from freshness import parse_date, today_vn

MAX_LEN = 3800  # dưới giới hạn 4096 ký tự/tin nhắn của Telegram
MAX_JOBS = 8  # mỗi job 1 hàng nút; nhiều hơn thì nút nằm quá xa job
VN_TZ = timezone(timedelta(hours=7))  # giờ Việt Nam (GitHub Actions chạy giờ UTC)


def _format_job(job: dict, icon: str = "▪️") -> str:
    title = html.escape(job.get("title", ""))
    company = html.escape(job.get("company", ""))
    lines = [f"{icon} <a href=\"{html.escape(job.get('url', ''))}\"><b>{title}</b></a>"]
    info = f"🏢 {company}" if company else ""
    if job.get("source"):
        info += f" ({job['source']})" if info else f"({job['source']})"
    if info:
        lines.append(info)
    detail = []
    if job.get("location"):
        detail.append(f"📍 {html.escape(job['location'])}")
    if job.get("salary"):
        detail.append(f"💰 {html.escape(job['salary'])}")
    if job.get("posted"):
        detail.append(f"🗓 Đăng: {html.escape(job['posted'])}")
    today = today_vn()
    if deadline := parse_date(job.get("deadline"), today):
        left = (deadline - today).days
        detail.append(f"⏳ Hạn nộp: {deadline:%d/%m/%Y} ({f'còn {left} ngày' if left else 'hôm nay'})")
    else:
        detail.append("⏳ Hạn nộp: không ghi")
    if detail:
        lines.append(" | ".join(detail))
    if job.get("also"):
        links = ", ".join(f"<a href=\"{html.escape(d['url'])}\">{html.escape(d['source'])}</a>"
                          for d in job["also"])
        lines.append(f"🔗 Cũng đăng trên: {links}")
    return "\n".join(lines)


def send_report(sections: list[tuple[str, list[dict]]], count: int, full: bool = False,
                warnings: list[str] | None = None) -> None:
    """sections = [(tên nhóm, danh sách job)]; count = số job mới / đang tuyển."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError(
            "Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID trong biến môi trường."
        )

    now = datetime.now(VN_TZ).strftime("%H:%M %d/%m/%Y")
    if full:
        title = f"💼 <b>Danh sách đầy đủ: {count} việc Intern/Fresher đang tuyển</b>"
    elif count:
        title = f"💼 <b>Có {count} việc làm Intern/Fresher mới!</b>"
    else:
        title = "💤 Không có job mới"
    header = f"{title}\n🕐 Quét lúc {now}"
    if warnings:
        # Báo rõ nguồn nào không quét được để biết danh sách có thể chưa đầy đủ
        header += f"\n⚠️ Không quét được: {html.escape(', '.join(warnings))}"
    icon = "▪️" if full else "🆕"
    blocks = []  # (nội dung, hàng nút)
    for heading, jobs in sections:
        for i, j in enumerate(jobs):
            mark = "⭐" if j.get("status") == SAVED else "▪️" if heading.startswith("⏰") else icon
            number = len(blocks) + 1  # số này cũng in trên nút, để biết nút nào của job nào
            block = f"<b>{number}.</b> " + _format_job(j, mark)
            # Dính tiêu đề nhóm vào job đầu để không bị tách sang tin khác
            if i == 0:
                block = f"<b>━━ {heading} ({len(jobs)}) ━━</b>\n{block}"
            blocks.append((block, button_row(j["hash"], str(number), j.get("status"))))

    # Gom nhiều job vào ít tin nhắn nhất có thể (mỗi tin < 4096 ký tự)
    messages, current, rows = [], header, []
    for block, row in blocks:
        if len(current) + len(block) + 2 > MAX_LEN or len(rows) == MAX_JOBS:
            messages.append((current, rows))
            current, rows = block, [row]
        else:
            current += "\n\n" + block
            rows.append(row)
    messages.append((current, rows))

    for i, (text, rows) in enumerate(messages):
        if i:
            time.sleep(1.1)  # Telegram giới hạn ~1 tin/giây mỗi chat
        call(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            disable_notification=not blocks,  # không có gì mới thì không rung máy
            reply_markup={"inline_keyboard": rows},
        )
