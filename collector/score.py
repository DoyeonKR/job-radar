"""공고 하나를 내 조건과 비교해 점수와 이유를 만든다."""
import re

HEADS = [
    ("stop", r"이력서|합류 ?여정|합류해요|한마디|전형|절차|참고해|확인해 ?주세요|복지|혜택|benefit|about (us|the company)|소개"),
    ("nice", r"더 좋|우대|preferred|nice to have|bonus"),
    ("must", r"자격|필요|요건|이런 분|기다립|함께하고 싶|찾고 있|requirement|qualification|who you are|you have"),
    ("task", r"업무|이런 일|하는 일|함께 ?할 일|담당|responsib|what you|role"),
]


def sections(text):
    out, now = {"task": [], "must": [], "nice": []}, None
    for raw in text.split("\n"):
        line = re.sub(r"\*\*|^>+\s*|^✅\s*|\[([^\]]*)\]\([^)]*\)", r"\1", raw).strip()
        if not line:
            continue
        bullet = re.match(r"[-•·*]\s*(.+)", line)
        head = re.match(r"#+\s*(.+)", line)
        if head or (not bullet and len(line) <= 40):
            kind = next((k for k, p in HEADS if re.search(p, line, re.I)), None)
            if kind or head:
                now = kind
                continue
        if now in out:
            out[now].append((bullet[1] if bullet else line).strip())
    return out


def years(title, text):
    """요구 경력을 (최소, 최대)로 읽는다. 적혀 있지 않으면 None."""
    for source, need in ((title, False), (text, True)):
        for line in source.split("\n"):
            if need and not re.search(r"경력|경험|experience", line, re.I):
                continue
            m = re.search(r"(?<!\d)(\d{1,2})\s*년?\s*(?:이상)?\s*[~∼\-–]\s*(\d{1,2})\s*년", line) \
                or re.search(r"(?<!\d)(\d{1,2})\s*년\s*이상\D{0,6}(\d{1,2})\s*년\s*이하", line)
            if m:
                return [int(m[1]), int(m[2])]
            m = re.search(r"(?<!\d)(\d{1,2})\s*(?:년\s*(?:차\s*)?이상|\+\s*(?:년|years?))", line, re.I)
            if m:
                return [int(m[1]), None]
            m = re.search(r"(?<!\d)(\d{1,2})\s*년\s*(?:차\s*)?이하", line)
            if m:
                return [0, int(m[1])]
    return None


def closing(text, today):
    """본문에 '12월 27일(일)에 마감'처럼 적힌 마감일을 읽는다."""
    m = re.search(r"(?:(20\d\d)년\s*)?(\d{1,2})월\s*(\d{1,2})일[^\n]{0,12}마감", text)
    if not m:
        return ""
    year = int(m[1] or today[:4])
    if not m[1] and int(m[2]) < int(today[5:7]) - 6:
        year += 1
    return f"{year}-{int(m[2]):02}-{int(m[3]):02}"


def role(title, cfg):
    return next((r for r in cfg["title_include"] if re.search(r["match"], title, re.I)), None)


def contract(j):
    return bool(re.search(r"계약|기간제|contract|temporary|파견|단기", f"{j['title']} {j['employment']}", re.I))


def judge(j, cfg, today):
    """점수, 이유, 제외 사유를 붙인 공고를 돌려준다. 직무가 다르거나 계약직이면 None."""
    r = role(j["title"], cfg)
    if not r or contract(j):
        return None
    parts = sections(j["text"])
    lines = parts["task"] + parts["must"] + parts["nice"]
    lines = lines or [x.lstrip("-# ") for x in j["text"].split("\n")]
    need = j["years"] or years(j["title"], "\n".join(lines))
    deadline = j["deadline"] or closing(j["text"], today)
    if deadline and deadline < today:
        return None

    hits = []
    for s in cfg["skills"]:
        line = next((x for x in lines if re.search(s["match"], x, re.I)), None)
        if line:
            hits.append({"label": s["label"], "points": s["points"], "line": line[:160]})
    skill = min(45, sum(h["points"] for h in hits))

    mine, out = cfg["years"], ""
    if not need:
        fit, note = 10, "경력 조건이 공고에 없음"
    else:
        low, high = need[0], need[1]
        note = f"{low}~{high}년" if high and low else f"{high}년 이하" if high else f"{low}년 이상"
        if high and high < mine:
            fit, out = 0, f"경력 상한이 {high}년"
        elif low > mine:
            fit, out = 0, f"경력 {low}년 이상 필요"
        else:
            fit = 15 if low >= 3 else 11
    aside = next((x["reason"] for x in cfg["title_out"] if re.search(x["match"], j["title"], re.I)
                  and not re.search(x.get("unless", "$^"), j["title"], re.I)), "")
    out = aside or out
    regular = bool(re.search(r"정규|full.?time", j["employment"], re.I))
    return {
        "id": j["id"], "title": j["title"], "company": j["company"], "url": j["url"], "location": j["location"],
        "employment": j["employment"], "posted": j["posted"], "deadline": deadline, "career": note,
        "score": round(r["points"] + skill + fit + (5 if regular else 2)),
        "breakdown": [["직무", r["points"], 35], ["업무·기술", skill, 45], ["경력", fit, 15], ["고용 형태", 5 if regular else 2, 5]],
        "role": r["label"], "hits": sorted(hits, key=lambda h: -h["points"]), "out": out,
        "task": parts["task"][:cfg["excerpt"]], "must": parts["must"][:cfg["excerpt"]], "nice": parts["nice"][:cfg["excerpt"]],
    }
