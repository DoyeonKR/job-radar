"""채용 사이트별 수집기. 각 함수는 같은 모양의 공고 목록을 돌려준다."""
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone

AGENT = "job-radar/1.0"


def fetch(url, accept="application/json", tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": accept})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if n == tries - 1:
                raise
        time.sleep(2 ** n)


def plain(markup):
    """HTML을 줄 단위 글로 바꾼다. 제목은 '# ', 목록은 '- '로 시작한다."""
    s = html.unescape(markup or "")
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", s)
    s = re.sub(r"(?i)<h[1-6][^>]*>", "\n# ", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"(?i)<br\s*/?>|</?(p|div|ul|ol|h[1-6]|tr|section)\b[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", x).strip() for x in s.split("\n")]
    return "\n".join(x for x in lines if x and x not in "#-")


def day(value):
    if not value:
        return ""
    if isinstance(value, (int, float)) or str(value).isdigit():
        n = int(value)
        return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, timezone.utc).date().isoformat()
    m = re.match(r"\d{4}-\d{2}-\d{2}", str(value))
    return m[0] if m else ""


def job(id, title, company, url, location="", text="", employment="", posted="", updated="", deadline="", years=None):
    return dict(id=id, title=re.sub(r"\s+", " ", title or "").strip(), company=company, url=url, location=location,
                text=text, employment=employment, posted=day(posted), updated=day(updated),
                deadline=day(deadline), years=years)


def greenhouse(src, wanted):
    data = json.loads(fetch(f"https://boards-api.greenhouse.io/v1/boards/{src['id']}/jobs?content=true"))
    out = []
    for j in data["jobs"]:
        meta = {m["name"]: m["value"] for m in j.get("metadata") or [] if m.get("value")}

        def pick(pattern):
            return next((str(v) for k, v in meta.items() if re.search(pattern, k, re.I)), "")

        if pick("미노출") == "True":
            continue
        out.append(job(
            f"{src['id']}-{j['id']}", j["title"], pick("소속 자회사|^Corporate$") or src["company"], j["absolute_url"],
            (j.get("location") or {}).get("name", ""), pick("Job Description") or plain(j.get("content")),
            pick("^Employment[_ ]Type$"), j.get("first_published"), j.get("updated_at"),
            j.get("application_deadline") or pick("클로징 일자|Valid Through")))
    return out


def lever(src, wanted):
    data = json.loads(fetch(f"https://api.lever.co/v0/postings/{src['id']}?mode=json"))
    out = []
    for j in data:
        cat = j.get("categories") or {}
        body = [plain(j.get("description"))]
        body += [f"# {x['text']}\n{plain(x['content'])}" for x in j.get("lists") or []]
        out.append(job(f"{src['id']}-{j['id']}", j["text"], src["company"], j["hostedUrl"],
                       ", ".join(cat.get("allLocations") or [cat.get("location") or ""]), "\n".join(body),
                       cat.get("commitment") or "", j.get("createdAt")))
    return out


def ashby(src, wanted):
    data = json.loads(fetch(f"https://api.ashbyhq.com/posting-api/job-board/{src['id']}"))
    out = []
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        places = [j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
        out.append(job(f"{src['id']}-{j['id']}", j["title"], src["company"], j["jobUrl"], ", ".join(places),
                       plain(j.get("descriptionHtml")), j.get("employmentType") or "", j.get("publishedAt")))
    return out


def ld_posting(page):
    for raw in re.findall(r'(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for x in data if isinstance(data, list) else data.get("@graph", [data]):
            if isinstance(x, dict) and x.get("@type") == "JobPosting":
                return x
    return {}


def greeting(src, wanted):
    """그리팅 채용 페이지. robots.txt를 먼저 확인하고, 제목이 맞는 공고만 1초 간격으로 연다."""
    base = f"https://{src['id']}.career.greetinghr.com"
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(fetch(base + "/robots.txt", "text/plain").splitlines())
    if not robots.can_fetch(AGENT, base + src["path"]):
        raise PermissionError("robots.txt에서 수집을 허용하지 않음")
    page = fetch(base + src["path"], "text/html")
    found = {}
    for num, label in re.findall(r'(?is)<a[^>]+href="[^"]*/o/(\d+)[^"]*"[^>]*>(.*?)</a>', page):
        found.setdefault(num, plain(label).split("\n")[0].lstrip("# -"))
    if not found:
        raise ValueError("공고 목록을 찾지 못함")
    out = []
    for num, title in found.items():
        url = f"{base}/ko/o/{num}"
        if not wanted(title):
            out.append(job(f"{src['id']}-{num}", title, src["company"], url, "한국"))
            continue
        time.sleep(1)
        detail = fetch(url, "text/html")
        ld = ld_posting(detail)
        address = ld.get("jobLocation") or {}
        address = (address[0] if isinstance(address, list) and address else address) or {}
        address = address.get("address") or {} if isinstance(address, dict) else {}
        place = address if isinstance(address, str) else " ".join(
            str(address.get(k) or "") for k in ("addressRegion", "addressLocality", "streetAddress")).strip()
        kind = ld.get("employmentType") or ""
        out.append(job(f"{src['id']}-{num}", ld.get("title") or title, src["company"], url, place or "한국",
                       plain(ld.get("description") or detail), kind if isinstance(kind, str) else ", ".join(kind),
                       ld.get("datePosted"), "", ld.get("validThrough")))
    return out


def saramin(src, wanted):
    """사람인 공식 오픈 API. SARAMIN_ACCESS_KEY가 있을 때만 쓴다."""
    out = {}
    for word in src["keywords"]:
        q = urllib.parse.urlencode({"access-key": os.environ["SARAMIN_ACCESS_KEY"], "keywords": word, "count": 110,
                                    "fields": "posting-date,expiration-date"})
        data = json.loads(fetch(f"https://oapi.saramin.co.kr/job-search?{q}"))
        for j in data["jobs"].get("job", []):
            p = j["position"]
            level = p.get("experience-level") or {}
            low, high = int(level.get("min") or 0), int(level.get("max") or 0)
            out[j["id"]] = job(
                f"saramin-{j['id']}", p["title"], j["company"]["detail"]["name"], j["url"],
                html.unescape((p.get("location") or {}).get("name", "")).replace(",", ", "),
                f"# 공고 정보\n- {level.get('name', '')}\n- {j.get('keyword', '')}", (p.get("job-type") or {}).get("name", ""),
                j.get("posting-timestamp"), "", j.get("expiration-timestamp"),
                [low, high or None] if low or high else None)
        time.sleep(1)
    return list(out.values())


KINDS = dict(greenhouse=greenhouse, lever=lever, ashby=ashby, greeting=greeting, saramin=saramin)
