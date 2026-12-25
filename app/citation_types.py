"""แยกประเภทแหล่งที่ AI อ้างอิง แล้วดูสัดส่วน — "AI เชื่อแหล่งแบบไหน" สำหรับคำถามของแบรนด์นี้

ai_visibility / ai_serp เก็บลิงก์ที่ผู้ช่วย AI และ AI ของ Google อ้างไว้ทุกคำตอบอยู่แล้ว (ตาราง citations)
โมดูลนี้ตอบคำถามถัดไป: ลิงก์พวกนั้นเป็นเว็บแบบไหน — เว็บเรา คู่แข่ง เว็บธุรกิจอื่น สื่อ โซเชียล
กระทู้/รีวิว หน่วยงาน หรือไดเรกทอรี — เพราะแต่ละแบบแก้ด้วยงานคนละอย่าง
(Corporate → บทความบนเว็บ · Social → โพสต์เพจ · UGC → รีวิวจากลูกค้าจริง · Editorial → ข่าวประชาสัมพันธ์)

จัดประเภท "ตอนอ่าน" ไม่ใช่ตอนบันทึก: ลูกค้าแก้รายชื่อคู่แข่ง/เพจโซเชียล หรือแอดมินแก้ประเภทของโดเมน
แล้วรายงานย้อนหลังเปลี่ยนตามทันที ไม่ต้องถาม AI ใหม่
ลำดับ: เว็บเรา (โดเมน + เพจโซเชียลของแบรนด์) → คู่แข่ง (ต่อแบรนด์) → ประเภทที่ตั้งไว้ใน host_types → กฎในไฟล์นี้
→ ไม่รู้จัก = Corporate (เว็บธุรกิจทั่วไปคือสิ่งที่เจอบ่อยสุด) แต่ติดป้าย "เดา" และส่งให้ LLM จัดทีหลัง
ทุกฟังก์ชันในไฟล์นี้ไม่ยิงเน็ต ยกเว้น llm_classify ซึ่งรับตัวเรียกโมเดลเป็นพารามิเตอร์ได้ — เทสต์ได้โดยไม่ต้องมีคีย์
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

from .site_health import host_of

YOU, COMPETITOR, CORPORATE, EDITORIAL, SOCIAL, UGC, INSTITUTIONAL, REFERENCE, OTHER = (
    "you", "competitor", "corporate", "editorial", "social", "ugc", "institutional", "reference", "other")
# ลำดับนี้ = ลำดับในกราฟ/ตาราง · สีชุดเดียวกันทุกหน้า
TYPES = {
    YOU:           {"label": "เว็บ/เพจของเรา",        "color": "#2563eb", "fix": "รักษาไว้ · ต่อยอดหน้าที่ถูกอ้าง"},
    COMPETITOR:    {"label": "คู่แข่ง",                "color": "#dc2626", "fix": "หน้าเปรียบเทียบ"},
    CORPORATE:     {"label": "เว็บธุรกิจอื่น",         "color": "#16a34a", "fix": "บทความบนเว็บของเรา"},
    EDITORIAL:     {"label": "สื่อ/บทความรีวิว",       "color": "#9333ea", "fix": "ข่าวประชาสัมพันธ์"},
    SOCIAL:        {"label": "โซเชียลมีเดีย",          "color": "#db2777", "fix": "โพสต์บนเพจของเรา"},
    UGC:           {"label": "กระทู้/รีวิวผู้ใช้",      "color": "#ea580c", "fix": "ขอรีวิวจากลูกค้าจริง"},
    INSTITUTIONAL: {"label": "หน่วยงาน/สถาบัน",        "color": "#0891b2", "fix": "ลงทะเบียนสมาคม/หน่วยงาน"},
    REFERENCE:     {"label": "ไดเรกทอรี/แพลตฟอร์มรวม", "color": "#ca8a04", "fix": "ลงข้อมูลในไดเรกทอรี"},
    OTHER:         {"label": "อื่น ๆ",                 "color": "#6b7280", "fix": "—"},
}
# ประเภทที่ตั้งเก็บใน host_types ได้ (YOU/COMPETITOR ขึ้นกับแบรนด์ จึงไม่เก็บเป็นค่ากลาง)
GLOBAL_TYPES = (CORPORATE, EDITORIAL, SOCIAL, UGC, INSTITUTIONAL, REFERENCE, OTHER)

WINDOW_DAYS = 28        # รวมทุกรอบในช่วงนี้ — รอบเดียวได้แค่ ~30 คำตอบ น้อยเกินจะดูสัดส่วน
MIN_ANSWERS = 60        # ต่ำกว่านี้ขึ้นป้าย "ข้อมูลยังน้อย" และยังไม่ใช้วางแผนช่องทาง
LLM_BATCH = 40          # จัดประเภทโดเมนที่ไม่รู้จักครั้งละไม่เกินเท่านี้ต่อรอบ

# ---- กฎ: โดเมนที่รู้จัก (ตรงตัวหรือเป็น subdomain) ----
_SOCIAL = {"facebook.com", "fb.com", "fb.watch", "instagram.com", "tiktok.com", "youtube.com", "youtu.be", "x.com",
           "twitter.com", "linkedin.com", "line.me", "lin.ee", "threads.net", "threads.com", "lemon8-app.com",
           "pinterest.com", "blockdit.com", "telegram.me", "t.me", "snapchat.com"}
_UGC = {"pantip.com", "reddit.com", "quora.com", "wongnai.com", "trustpilot.com", "tripadvisor.com", "tripadvisor.co.th",
        "jeban.com", "stackexchange.com", "stackoverflow.com", "dek-d.com", "glassdoor.com", "g2.com", "capterra.com",
        "producthunt.com", "kaskus.co.id"}
_EDITORIAL = {"thairath.co.th", "dailynews.co.th", "bangkokbiznews.com", "prachachat.net", "khaosod.co.th", "matichon.co.th",
              "mgronline.com", "posttoday.com", "thansettakij.com", "sanook.com", "kapook.com", "mthai.com", "brandinside.asia",
              "marketingoops.com", "positioningmag.com", "thestandard.co", "thematter.co", "the101.world", "workpointtoday.com",
              "pptvhd36.com", "ch3plus.com", "amarintv.com", "nationthailand.com", "bangkokpost.com", "thaipbs.or.th",
              "springnews.co.th", "techsauce.co", "blognone.com", "beartai.com", "droidsans.com", "everydaymarketing.co",
              "longtunman.com", "thepeople.co", "readthecloud.co", "hellokhunmor.com", "hellobacsi.com", "pobpad.com",
              "medium.com", "forbes.com", "reuters.com", "bloomberg.com", "cnbc.com", "bbc.com", "bbc.co.uk", "cnn.com",
              "nytimes.com", "theguardian.com", "techcrunch.com", "theverge.com", "wired.com", "businessinsider.com",
              "investopedia.com", "nerdwallet.com", "healthline.com", "webmd.com", "verywellhealth.com"}
_REFERENCE = {"wikipedia.org", "wikimedia.org", "wikidata.org", "yellowpages.co.th", "dbd.go.th", "creden.co",
              "google.com", "maps.google.com", "goo.gl", "apps.apple.com", "shopee.co.th", "lazada.co.th", "amazon.com",
              "kaidee.com", "ddproperty.com", "livinginsider.com", "hipflat.co.th", "hipflat.com", "propertyhub.in.th",
              "dotproperty.co.th", "baania.com", "fazwaz.com", "thinkofliving.com", "renthub.in.th", "agoda.com",
              "booking.com", "jobthai.com", "jobbkk.com", "jobsdb.com", "fastwork.co", "upwork.com", "fiverr.com",
              "clutch.co", "goodfirms.co", "thaifranchisecenter.com", "trustonline.co.th", "foursquare.com"}
# ส่วนท้ายโดเมนของหน่วยงานรัฐ/การศึกษา/องค์กรไม่แสวงกำไร
_INSTITUTIONAL_SUFFIX = (".go.th", ".ac.th", ".or.th", ".mi.th", ".gov", ".edu", ".int", ".gov.uk", ".ac.uk", ".edu.au")
# subdomain ที่ชี้หน้าเดียวกัน (m.facebook.com = facebook.com) — ตัดออกก่อนเทียบเพจโซเชียลของแบรนด์
_MOBILE_PREFIX = re.compile(r"^(?:m|mobile|web|th|en|business)\.")


def _in(host: str, domains) -> bool:
    return host in domains or any(host.endswith("." + d) for d in domains)


def rule_type(host: str) -> str | None:
    """ประเภทจากกฎในไฟล์ · ไม่รู้จัก = None"""
    h = (host or "").lower().strip(".")
    if not h:
        return None
    if h.endswith(_INSTITUTIONAL_SUFFIX):
        return INSTITUTIONAL
    for t, ds in ((SOCIAL, _SOCIAL), (UGC, _UGC), (EDITORIAL, _EDITORIAL), (REFERENCE, _REFERENCE)):
        if _in(h, ds):
            return t
    return None


def _norm_url(url: str) -> str:
    """host+path ตัวเล็ก ไม่มี scheme/www/m./query/ท้าย / — ไว้เทียบว่า URL อยู่ใต้เพจของแบรนด์ไหม"""
    s = (url or "").strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", s)
    s = s.split("#")[0].split("?")[0]
    host, _, path = s.partition("/")
    host = host.split("@")[-1].split(":")[0]
    host = host[4:] if host.startswith("www.") else host
    host = _MOBILE_PREFIX.sub("", host)
    return (host + "/" + path).rstrip("/")


def parse_urls(text: str) -> list[str]:
    """ข้อความหลายบรรทัด/คั่นด้วยจุลภาค → รายการ URL ที่ใช้เทียบได้ (ตัดซ้ำ ตัดที่ไม่มี path ของเพจ)"""
    out = []
    for part in re.split(r"[\s,]+", text or ""):
        n = _norm_url(part)
        if "/" in n and n.split("/", 1)[1] and n not in out:   # ต้องมี path (facebook.com เฉย ๆ = ทุกเพจในโลก)
            out.append(n)
    return out


def parse_domains(text: str) -> list[str]:
    """รายชื่อคู่แข่ง: รับได้ทั้งโดเมนและ URL → host เปล่า ตัดซ้ำ"""
    out = []
    for part in re.split(r"[\s,]+", text or ""):
        h = host_of(part)
        if h and "." in h and h not in out:
            out.append(h)
    return out


def own_url(url: str, own_prefixes) -> bool:
    """URL นี้อยู่ใต้เพจโซเชียลของแบรนด์ไหม (facebook.com/acme ครอบ facebook.com/acme/posts/1 แต่ไม่ครอบ facebook.com/acmex)"""
    n = _norm_url(url)
    return any(n == p or n.startswith(p + "/") for p in own_prefixes or ())


def classify(url: str, apex: str = "", own_prefixes=(), competitors=(), host_types=None) -> tuple[str, bool]:
    """คืน (ประเภท, เดาหรือไม่) — เดา = ไม่มีกฎ/ค่าตั้งรองรับ ใช้ Corporate ไว้ก่อน"""
    host = host_of(url)
    if apex and (host == apex or host.endswith("." + apex)):
        return YOU, False
    if own_url(url, own_prefixes):
        return YOU, False
    if host and any(host == c or host.endswith("." + c) for c in competitors or ()):
        return COMPETITOR, False
    ht = host_types or {}
    if host in ht and ht[host] in TYPES:
        return ht[host], False
    t = rule_type(host)
    if t:
        return t, False
    return (CORPORATE, True) if host else (OTHER, False)


def suggest_competitors(rows, apex: str, own_prefixes=(), host_types=None, n: int = 5, min_answers: int = 2) -> list[str]:
    """เดาคู่แข่งจากของจริง: เว็บธุรกิจ (ไม่ใช่สื่อ/โซเชียล/ไดเรกทอรี) ที่ AI อ้างแทนเราบ่อยที่สุด
    นับเป็นจำนวนคำตอบ ไม่ใช่จำนวนลิงก์ — เว็บเดียวกันโผล่ 5 ลิงก์ในคำตอบเดียวนับ 1"""
    seen = Counter()
    for key, urls in _answers(rows).items():
        hosts = set()
        for u in urls:
            t, _ = classify(u, apex, own_prefixes, (), host_types)
            if t == CORPORATE:
                hosts.add(host_of(u))
        seen.update(hosts)
    return [h for h, c in seen.most_common() if c >= min_answers][:n]


def _percent(counts) -> dict:
    """เปอร์เซ็นต์จำนวนเต็มที่รวมกันได้ 100 พอดี (ปัดแบบเศษเหลือมากสุดได้ก่อน) — ปัดทีละตัวรวมได้ 102 แล้วกราฟดูผิด"""
    total = sum(counts.values())
    if not total:
        return {}
    raw = {k: 100 * v / total for k, v in counts.items()}
    out = {k: int(x) for k, x in raw.items()}
    for k in sorted(raw, key=lambda k: -(raw[k] - out[k]))[:100 - sum(out.values())]:
        out[k] += 1
    return out


def _answers(rows) -> dict:
    """จัดกลุ่มแถวลิงก์เป็นคำตอบ: (ที่มา, เจ้า, คำถาม, เวลา) → [url…]"""
    out = defaultdict(list)
    for r in rows:
        out[(r["source"], r["engine"], r["question"], r["checked_at"])].append(r["url"])
    return out


def summarize(rows, apex: str = "", own_prefixes=(), competitors=(), host_types=None,
              min_answers: int = MIN_ANSWERS, top: int = 6) -> dict:
    """สรุปสัดส่วนประเภทแหล่งอ้างอิง — rows = แถวจากตาราง citations (source, engine, question, checked_at, url)

    นับ 2 แบบ เพราะตอบคนละคำถาม:
      links   = จำนวนลิงก์ (แบบที่เครื่องมือในตลาดใช้ — "Corporate 922")
      answers = จำนวนคำตอบที่มีแหล่งแบบนี้อย่างน้อย 1 ลิงก์ (บอกว่าแบบนี้โผล่กว้างแค่ไหน)
    gap = นับเฉพาะคำตอบที่ไม่ได้อ้างเรา — ประเภทที่ AI ใช้ตอบ "ตอนที่ไม่มีเรา" คือช่องทางที่ควรไปอยู่
    """
    answers = _answers(rows)
    links, ans, gap = Counter(), Counter(), Counter()
    by_host = defaultdict(Counter)
    by_url = defaultdict(Counter)
    guessed = set()
    by_question = defaultdict(Counter)
    gap_by_question = defaultdict(Counter)       # คำถาม → ประเภทที่ AI ใช้ตอบตอนไม่มีเรา (ระยะ 2 ใช้เลือกคำถามต่อช่องทาง)
    engines = Counter()
    gap_answers = 0
    for (source, engine, question, _at), urls in answers.items():
        types = set()
        engines[engine] += 1
        for u in urls:
            t, guess = classify(u, apex, own_prefixes, competitors, host_types)
            h = host_of(u)
            links[t] += 1
            by_host[t][h] += 1
            by_url[t][u.split("#")[0]] += 1
            types.add(t)
            if guess:
                guessed.add(h)
        ans.update(types)
        by_question[question].update(types)
        if YOU not in types:
            gap_answers += 1
            gap.update(types)
            gap_by_question[question].update(types)
    n_links = sum(links.values())
    n_ans = len(answers)
    shares = _percent(links)
    out_types = []
    for t, spec in TYPES.items():
        out_types.append({
            "type": t, "label": spec["label"], "color": spec["color"], "fix": spec["fix"],
            "links": links[t], "answers": ans[t], "gap": gap[t],
            "share": shares.get(t, 0),
            "gap_share": round(100 * gap[t] / gap_answers) if gap_answers else 0,
            "hosts": [{"host": h, "n": c} for h, c in by_host[t].most_common(top)],
            "urls": [{"url": u, "n": c} for u, c in by_url[t].most_common(top)],
        })
    return {
        "answers": n_ans, "links": n_links, "gap_answers": gap_answers,
        "you_answers": ans[YOU],
        "enough": n_ans >= min_answers, "min_answers": min_answers,
        "types": out_types,
        "guessed": sorted(guessed),
        "engines": dict(engines),
        "questions": [{"question": q, "types": dict(c), "gap_types": dict(gap_by_question[q])}
                      for q, c in sorted(by_question.items())],
    }


def rows_from_report(source: str, report: dict) -> list[dict]:
    """แปลงรายงาน ai_visibility / ai_serp เป็นแถวลิงก์ (ใช้ทั้งตอนบันทึกและตอนดึงย้อนหลังจากรายงานเก่า)
    ai: rows[].engine + citations · aiserp: rows[].kind + sources (เจ้า = google_overview / google_mode)"""
    out = []
    checked_at = (report or {}).get("checked_at") or ""
    for r in (report or {}).get("rows") or []:
        if source == "ai":
            engine, urls = r.get("engine") or "", r.get("citations") or []
        else:
            engine, urls = "google_" + (r.get("kind") or ""), r.get("sources") or []
        seen = set()
        for u in urls:
            if not isinstance(u, str) or not u.strip() or u in seen:
                continue
            seen.add(u)
            out.append({"source": source, "engine": engine, "question_id": r.get("question_id"),
                        "question": r.get("question") or "", "checked_at": r.get("checked_at") or checked_at,
                        "url": u.strip()[:1000], "host": host_of(u)})
    return out


# ---- LLM: จัดประเภทโดเมนที่กฎไม่รู้จัก (ครั้งเดียวต่อโดเมน แล้วเก็บใน host_types) ----
_LLM_PROMPT = """จัดประเภทเว็บไซต์ต่อไปนี้ (ดูจากชื่อโดเมน) ให้แต่ละโดเมนเป็นหนึ่งใน:
corporate = เว็บของบริษัท/ร้าน/ผู้ให้บริการ (ขายสินค้าหรือบริการของตัวเอง)
editorial = สื่อ ข่าว นิตยสาร บล็อกรีวิว เว็บบทความ
social = โซเชียลมีเดีย
ugc = เว็บบอร์ด กระทู้ ถาม-ตอบ รีวิวจากผู้ใช้
institutional = หน่วยงานรัฐ สถาบันการศึกษา สมาคม มูลนิธิ
reference = ไดเรกทอรี ตลาดออนไลน์ แพลตฟอร์มรวมประกาศ สารานุกรม
other = ไม่แน่ใจ

ตอบเป็น JSON object อย่างเดียว เช่น {{"example.com": "corporate"}}

โดเมน:
{hosts}"""


def llm_classify(hosts, chat=None) -> dict:
    """คืน {host: ประเภท} เฉพาะคำตอบที่อ่านได้และเป็นประเภทที่รู้จัก — โมเดลล้ม/ตอบมั่ว = {} (คงเป็น "เดา" ต่อไป)"""
    hosts = [h for h in dict.fromkeys(hosts or []) if h][:LLM_BATCH]
    if not hosts:
        return {}
    if chat is None:
        from . import ai_client
        chat = lambda prompt: ai_client._chat([{"role": "user", "content": prompt}], max_tokens=1500)
    try:
        raw = chat(_LLM_PROMPT.format(hosts="\n".join(hosts)))
    except Exception:
        return {}
    m = re.search(r"\{[\s\S]*\}", raw or "")
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except Exception:
        return {}
    want = set(hosts)
    return {str(h).lower(): str(t).lower() for h, t in data.items()
            if str(h).lower() in want and str(t).lower() in GLOBAL_TYPES}
