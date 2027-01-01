"""Gộp job trùng giữa các nguồn, chia nhóm ngành, và nhớ job nào đã báo."""
import re
import unicodedata
from datetime import date

from freshness import LIVE_LISTING, parse_date

# Từ không giúp phân biệt job ("Developer (Fresher/Junior)" = "Developer [Fresher]")
_TITLE_FILLER = set("fresher freshers junior and or the for of good english tieng anh hcm hcmc tphcm "
                    "ho chi minh nhan vien full time fulltime accepted open".split())
# Từ chung chung trong tên công ty
_COMPANY_FILLER = set("cong ty tnhh co phan cp mtv tm dv thuong mai dich vu cong nghe phan mem giai phap "
                      "viet nam vietnam vina company limited ltd jsc joint stock corporation corp inc llc "
                      "pte group global technology technologies software solution solutions the of and "
                      "rep office".split())

_CATEGORIES = [  # xét từ trên xuống, nhóm đầu tiên khớp thì lấy
    ("🧪 QA / Tester", r"qa|qc|tester|test|testing|quality control"),
    ("🤖 Data / AI", r"data|dữ liệu|ai|ml|machine learning|deep learning|analyst|analytics"),
    ("💻 Software", r"software|developer|dev|lập trình|phần mềm|web|website|android|ios|mobile|embedded|"
                    r"firmware|devops|cloud|java|python|php|\.net|c#|c\+\+|react|nodejs|"
                    r"backend|back[- ]end|frontend|front[- ]end|full[- ]?stack"),
]
_CATEGORIES = [(n, re.compile(rf"(?<!\w)(?:{p})(?!\w)")) for n, p in _CATEGORIES]
OTHER = "🔧 IT khác"
CATEGORY_ORDER = ["🤖 Data / AI", "💻 Software", "🧪 QA / Tester", OTHER]


def category(job: dict) -> str:
    title = unicodedata.normalize("NFC", job["title"]).lower()
    return next((n for n, p in _CATEGORIES if p.search(title)), OTHER)


def _tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"\b(thuc tap sinh|thuc tap|internship)\b", "intern", t)
    return re.findall(r"\.net\b|[a-z0-9]+[+#]*", t)


def fingerprint(job: dict) -> tuple[frozenset, frozenset]:
    return (frozenset(_tokens(job["title"])) - _TITLE_FILLER,
            frozenset(_tokens(job.get("company", ""))) - _COMPANY_FILLER)


def same_job(a: tuple, b: tuple) -> bool:
    """Cùng tiêu đề (bỏ từ đệm) và tên công ty trùng phần lớn."""
    if not a[0] or a[0] != b[0] or not a[1] or not b[1]:
        return False
    common, smaller = len(a[1] & b[1]), min(len(a[1]), len(b[1]))
    return common == smaller or (common >= 2 and common / smaller >= 0.5)


def merge_duplicates(jobs: list[dict]) -> list[dict]:
    """Mỗi nhóm trùng còn 1 job; các bản còn lại nằm trong job["also"]."""
    groups: list[list[dict]] = []
    for j in jobs:
        fp = fingerprint(j)
        for g in groups:
            if same_job(fp, fingerprint(g[0])):
                g.append(j)
                break
        else:
            groups.append([j])

    merged = []
    for g in groups:
        # Ưu tiên link trang công ty, rồi tới nguồn có ghi hạn nộp
        g.sort(key=lambda j: (j["id"].split(":", 1)[0] not in LIVE_LISTING, not j.get("deadline")))
        main = dict(g[0], also=g[1:])
        for field in ("deadline", "salary", "posted"):
            main[field] = next((j[field] for j in g if j.get(field)), "")
        merged.append(main)
    return merged


# ---- Nhớ job đã báo. Ngoài id còn lưu "key:<tiêu đề>|<công ty>" để job đã báo
# ---- từ nguồn này không bị coi là mới khi xuất hiện ở nguồn khác.
def _key(job: dict) -> str:
    title, company = fingerprint(job)
    return f"key:{' '.join(sorted(title))}|{' '.join(sorted(company))}"


def _members(job: dict) -> list[dict]:
    return [job, *job.get("also", [])]


def seen_keys(job: dict) -> list[str]:
    return [k for j in _members(job) for k in (j["id"], _key(j))]


def is_seen(job: dict, seen: dict) -> bool:
    if any(j["id"] in seen for j in _members(job)):
        return True
    old = [tuple(frozenset(p.split()) for p in k[4:].split("|")) for k in seen if k.startswith("key:")]
    return any(same_job(fingerprint(j), o) for j in _members(job) for o in old)


def days_left(job: dict, today: date) -> int | None:
    deadline = parse_date(job.get("deadline"), today)
    return (deadline - today).days if deadline else None


def group_by_category(jobs: list[dict]) -> list[tuple[str, list[dict]]]:
    return [(c, g) for c in CATEGORY_ORDER if (g := [j for j in jobs if category(j) == c])]
