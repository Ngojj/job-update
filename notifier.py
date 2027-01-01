"""Gửi thông báo job mới về Telegram."""
import html
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from freshness import parse_date, today_vn

MAX_LEN = 3800  # dưới giới hạn 4096 ký tự/tin nhắn của Telegram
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
    blocks = []
    for heading, jobs in sections:
        for i, j in enumerate(jobs):
            block = _format_job(j, "▪️" if heading.startswith("⏰") else icon)
            # Dính tiêu đề nhóm vào job đầu để không bị tách sang tin khác
            blocks.append(f"<b>━━ {heading} ({len(jobs)}) ━━</b>\n{block}" if i == 0 else block)

    # Gom nhiều job vào ít tin nhắn nhất có thể (mỗi tin < 4096 ký tự)
    messages, current = [], header
    for block in blocks:
        if len(current) + len(block) + 2 > MAX_LEN:
            messages.append(current)
            current = block
        else:
            current += "\n\n" + block
    messages.append(current)

    for i, text in enumerate(messages):
        if i:
            time.sleep(1.1)  # Telegram giới hạn ~1 tin/giây mỗi chat
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "disable_notification": not blocks,  # không có gì mới thì không rung máy
            },
            timeout=25,
        )
        if not r.ok:
            raise RuntimeError(f"Telegram API lỗi {r.status_code}: {r.text[:300]}")
