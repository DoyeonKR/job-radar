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

# 오늘 이미 읽은 본문과 목록. 날짜가 바뀌면 pipeline이 비워서 하루 한 번은 모두 다시 읽는다.
CACHE = {}


def once_a_day(key, read):
    if key not in CACHE:
        CACHE[key] = read()
    return CACHE[key]


def slowly(url, accept="text/html"):
    time.sleep(1)
    return fetch(url, accept)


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
    company = re.sub(r"\(주\)|㈜|주식회사|\s*채용$", "", company or "").strip()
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
        url = j["absolute_url"]
        if src.get("job_url"):  # API가 채용 첫 화면 주소만 주는 회사는 공고 주소를 직접 만든다
            slug = re.sub(r"[^0-9a-z가-힣]+", "-", j["title"].lower()).strip("-")
            url = src["job_url"].format(id=j["id"], slug=slug)
        out.append(job(
            f"{src['id']}-{j['id']}", j["title"], pick("소속 자회사|^Corporate$") or src["company"], url,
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


def allowed(url):
    """robots.txt를 확인한다. 파일이 없으면 허용으로 본다."""
    parts = urllib.parse.urlsplit(url)
    robots = urllib.robotparser.RobotFileParser()
    try:
        robots.parse(fetch(f"{parts.scheme}://{parts.netloc}/robots.txt", "text/plain").splitlines())
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise
        return True, []
    return robots.can_fetch(AGENT, url), robots.site_maps() or []


def need_allowed(url):
    ok, maps = once_a_day(f"robots {url}", lambda: allowed(url))
    if not ok:
        raise PermissionError("robots.txt에서 수집을 허용하지 않음")
    return maps


def next_data(page):
    m = re.search(r'(?s)<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page)
    if not m:
        raise ValueError("페이지 자료를 찾지 못함")
    return json.loads(m[1])["props"]["pageProps"]


def queries(page):
    state = next_data(page).get("dehydratedState") or {}
    return {q["queryKey"][1] if len(q["queryKey"]) > 1 else q["queryKey"][0]: q["state"]["data"] for q in state.get("queries", [])}


WORK = {"FULL_TIME_WORKER": "정규직", "full_time": "정규직", "CONTRACT_WORKER": "계약직", "contract": "계약직",
        "SHORT_TERM_WORKER": "단기계약직", "INTERN_WORKER": "인턴", "intern": "인턴", "internship": "인턴"}


def span(low, high):
    return [low or 0, high or None] if low or high else None


def greeting(src, wanted):
    """그리팅 채용 페이지. 목록을 읽고, 제목이 맞는 공고만 1초 간격으로 연다."""
    base = f"https://{src['id']}.career.greetinghr.com"
    need_allowed(base + "/")
    data = queries(fetch(CACHE.get(f"list {base}", base + "/"), "text/html"))
    if "openings" not in data:
        for path in sorted(set(re.findall(r'"path":\s*"([A-Za-z0-9_-]+)"', json.dumps(data))))[:8]:
            time.sleep(1)
            try:
                data |= queries(fetch(f"{base}/ko/{path}", "text/html"))
            except urllib.error.HTTPError:
                continue
            if "openings" in data:
                CACHE[f"list {base}"] = f"{base}/ko/{path}"
                break
        else:
            raise ValueError("공고 목록을 찾지 못함")
    company = src["company"] or ((data.get("getCareerBaseInfo") or {}).get("workspace") or {}).get("name") or src["id"]
    out = []
    for o in data["openings"]:
        spots = (o.get("openingJobPosition") or {}).get("openingJobPositions") or [{}]
        career = spots[0].get("jobPositionCareer") or {}
        kind = (spots[0].get("jobPositionEmployment") or {}).get("employmentType") or ""
        place = (spots[0].get("workspacePlace") or {}).get("place") or "한국"
        url, text = f"{base}/ko/o/{o['openingId']}", ""
        if wanted(o["title"]):
            text = once_a_day(url, lambda: greeting_text(slowly(url)))
        out.append(job(f"{src['id']}-{o['openingId']}", o["title"], (o.get("group") or {}).get("name") or company, url, place, text,
                       WORK.get(kind, kind), o.get("openDate"), "", o.get("dueDate"),
                       span(career.get("careerFrom"), career.get("careerTo"))))
    return out


def greeting_text(page):
    """상세 공고 자료에서 가장 긴 HTML 글을 본문으로 본다."""
    texts = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and "<" in x:
            texts.append(x)
    walk({k: v for k, v in queries(page).items() if k not in ("getCareerBaseInfo", "getCareerBootInfo", "getCareerPageDetail")})
    return plain(max(texts, key=len, default=""))


def ninehire(src, wanted):
    """나인하이어 채용 페이지. 사이트맵에 있는 공고를 1초 간격으로 연다."""
    base = f"https://{src['id']}.ninehire.site"
    maps = need_allowed(base + "/")
    links = re.findall(r"<loc>([^<]+/job_posting/[^<]+)</loc>(?:\s*<lastmod>([^<]*))?", "".join(fetch(m, "application/xml") for m in maps))

    def read(url):
        try:
            data = next_data(slowly(url))
        except urllib.error.HTTPError:
            return {}
        return {k: data.get(k) for k in ("recruitment", "jobPosting")}
    out = []
    for url, changed in links[:60]:
        data = once_a_day(f"{url} {changed}", lambda: read(url))
        r = data.get("recruitment") or {}
        if r.get("status") != "in_progress" or not r.get("jobPostingIsActive"):
            continue
        years = (r.get("career") or {}).get("range") or {}
        place = ", ".join(x.get("addressName") or x.get("placeName") or "" for x in r.get("jobLocations") or [])
        out.append(job(f"{src['id']}-{r['addressKey']}", r.get("externalTitle") or r["title"], src["company"] or r["companyName"], url,
                       place or "한국", plain((data.get("jobPosting") or {}).get("content")),
                       ", ".join(WORK.get(x, x) for x in r.get("employmentType") or []), r.get("createdAt"), "", r.get("endAt"),
                       span(years.get("over"), years.get("below"))))
    return out


def kakao(src, wanted):
    out = {}
    for part in ("TECHNOLOGY", "BUSINESS_SERVICES", "STAFF", "DESIGN"):
        page, pages = 1, 1
        while page <= pages:
            q = urllib.parse.urlencode({"part": part, "company": "ALL", "page": page})
            data = json.loads(fetch(f"https://careers.kakao.com/public/api/job-list?{q}"))
            pages, page = data["totalPage"], page + 1
            for j in data["jobList"]:
                body = [("introduction", ""), ("workContentDesc", "# 업무"), ("qualification", "# 자격 요건")]
                text = "\n".join(f"{head}\n{plain(j[k])}" for k, head in body if j.get(k))
                out[j["realId"]] = job(f"kakao-{j['realId']}", j["jobOfferTitle"], j["companyName"],
                                       f"https://careers.kakao.com/jobs/{j['realId']}", j.get("locationName") or "한국",
                                       re.sub(r"[\u200b\ufeff]", "", text), j.get("employeeTypeName") or "", j.get("regDate"), j.get("uptDate"), j.get("endDate"))
            time.sleep(1)
    return list(out.values())


def naver(src, wanted):
    out, start, total = [], 0, 1
    while start < total:
        data = json.loads(fetch(f"https://recruit.navercorp.com/rcrt/loadJobList.do?sw=&firstIndex={start}"))
        total = data["totalSize"]
        if not data["list"]:
            break
        start += len(data["list"])
        for j in data["list"]:
            text = ""
            if wanted(j["annoSubject"]):
                text = once_a_day(j["jobDetailLink"], lambda: plain(slowly(j["jobDetailLink"]).split('class="detail_wrap"', 1)[-1]))
            iso = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:8]}" if d else ""
            out.append(job(f"naver-{j['annoId']}", j["annoSubject"], j["sysCompanyCdNm"], j["jobDetailLink"], "한국", text,
                           {"정규": "정규직", "비정규": "계약직"}.get(j["empTypeCdNm"], j["empTypeCdNm"]), iso(j["staYmd"]), "", iso(j["endYmd"])))
        time.sleep(1)
    return out


def line(src, wanted):
    base = "https://careers.linecorp.com"
    data = json.loads(fetch(f"{base}/page-data/ko/jobs/page-data.json"))["result"]["data"]
    today, out = datetime.now(timezone.utc).date().isoformat(), []
    for j in (e["node"] for e in data["allStrapiJobs"]["edges"]):
        end = day(j["end_date"])
        if not j["publish"] or not j["is_public"] or end < today:
            continue
        text = ""
        if wanted(j["title"]):
            url = f"{base}/page-data/ko/jobs/{j['strapiId']}/page-data.json"
            text = once_a_day(url, lambda: plain(json.loads(slowly(url))["result"]["data"]["strapiJobs"]["content"]))
        cities = [c["name"] for c in j["cities"]]
        out.append(job(f"line-{j['strapiId']}", j["title"], ", ".join(c["name"] for c in j["companies"]) or src["company"],
                       f"{base}/ko/jobs/{j['strapiId']}/", ", ".join(cities), text,
                       ", ".join(x["name"] for x in j["employment_type"]), j["start_date"], "", "" if end > "2900" else end))
    return out


class SaraminError(Exception):
    """사람인 API가 돌려준 오류 번호를 담는다."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def saramin(src, wanted):
    """사람인 공식 오픈 API. SARAMIN_ACCESS_KEY가 있을 때만 쓰고, 성공하면 그날은 다시 부르지 않는다."""
    return once_a_day("saramin", lambda: read_saramin(src))


def read_saramin(src):
    out = {}
    for word in src["keywords"]:
        q = urllib.parse.urlencode({"access-key": os.environ["SARAMIN_ACCESS_KEY"], "keywords": word, "count": 110,
                                    "fields": "posting-date,expiration-date"})
        data = json.loads(fetch(f"https://oapi.saramin.co.kr/job-search?{q}"))
        if "jobs" not in data:
            raise SaraminError(data.get("code", ""))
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


KINDS = dict(greenhouse=greenhouse, lever=lever, ashby=ashby, greeting=greeting, ninehire=ninehire,
             kakao=kakao, naver=naver, line=line, saramin=saramin)
