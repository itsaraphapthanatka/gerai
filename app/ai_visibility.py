"""ถาม AI ผู้ช่วยจริง ๆ ว่าแบรนด์ถูกเอ่ยถึงหรือถูกอ้างอิงไหม

ต่างจาก geo_worker ที่วัด Share of Voice: ตัวนั้นถาม *search engine* (ddgs/brave/serper)
แล้วดูว่าโดเมนแบรนด์โผล่ในผลค้นไหม ซึ่งเป็นตัวแทนที่ใช้ได้แต่ไม่ใช่สิ่งเดียวกัน —
สิ่งที่ลูกค้าซื้อคือ "พิมพ์ถาม ChatGPT แล้วแบรนด์ถูกแนะนำไหม" โมดูลนี้วัดอันนั้นตรง ๆ

ต้องเปิด web search ของแต่ละเจ้าเสมอ:
  โมเดลเปล่า ๆ ตอบจากข้อมูลที่จำมาตอนเทรน ซึ่งเก่าและไม่มีแหล่งอ้างอิง ธุรกิจ SME
  ไทยแทบไม่มีทางอยู่ในนั้น ผลที่ได้จะเป็น "ไม่ถูกเอ่ยถึง" ทุกแบรนด์ทุกคำถามจนไร้ความหมาย
  สิ่งที่วัดได้จริงคือ "พอผู้ช่วยไปค้นเว็บมาตอบ มันหยิบแบรนด์นี้มาอ้างไหม"

ฟังก์ชัน parse_* และ judge_mention รับข้อมูลที่ดึงมาแล้ว ไม่ยิงเน็ตเอง — เทสต์ได้
โดยไม่ต้องมีคีย์ (ตัวตรวจที่ฟ้องผิดอันตรายกว่าไม่มีตัวตรวจ)
"""
from __future__ import annotations
from .redact import redact
import os
import re
import json
import datetime

from .site_health import host_of   # ตัดโดเมนให้เหลือ host เปล่า ใช้ตัวเดียวกันทั้งระบบ

CITED, NAMED, ABSENT, SKIP, ERROR = "cited", "named", "absent", "skip", "error"
# สองสถานะนี้ "ไม่ใช่คำตอบที่วัดได้" จึงไม่เข้าตัวหาร — ถ้านับเป็น absent จะได้ 0% ปลอม
UNSEARCHED = "unsearched"   # โมเดลตอบโดยไม่ค้นเว็บเลย (ถามกลับ/ตอบจากความจำ) — รอบแรกจริง 4 ใน 8 คำถามเป็นแบบนี้
NO_ANSWER = "no_answer"     # ตอบว่างเปล่า เช่น reasoning กินโควตา output จนหมด (OpenAI status=incomplete)

TIMEOUT = int(os.getenv("GEO_AI_TIMEOUT", "90"))     # ค้นเว็บ+เรียบเรียง ใช้เวลาหลายสิบวินาที
MAX_Q = int(os.getenv("GEO_AI_MAX_QUESTIONS", "8"))  # เพดานคำถามต่อรอบ — ทุกคำถามมีค่าใช้จ่าย
MIN_KEY_LEN = 16                                      # สั้นกว่านี้ไม่ใช่คีย์จริงของเจ้าไหนเลย

# คำสั่งระบบเดียวกันทุกเจ้า — รอบแรกจริง gpt-5 "ถามกลับ" แทนที่จะแนะนำ 4 ใน 8 คำถาม ซึ่งวัดอะไรไม่ได้
# สิ่งที่เราวัดคือ "พอมันแนะนำ มันแนะนำใคร" จึงบังคับให้แนะนำเป็นรายชื่อพร้อมแหล่งอ้างอิงเสมอ
SYSTEM_PROMPT = ("คุณคือผู้ช่วยค้นหาสินค้า/บริการ ตอบทันทีเป็นรายชื่อผู้ให้บริการหรือเว็บไซต์ที่แนะนำ 3–5 ราย "
                 "พร้อมลิงก์แหล่งอ้างอิงจากการค้นเว็บ กระชับ ห้ามถามกลับหรือขอข้อมูลเพิ่ม "
                 "ถ้าคำถามกว้างให้เลือกตีความที่พบบ่อยที่สุดแล้วตอบเลย")
MAX_OUT = int(os.getenv("GEO_AI_MAX_OUT", "3000"))              # เพดาน output ต่อคำตอบ — ลดค่าใช้จ่าย
ANSWER_CHARS = int(os.getenv("GEO_AI_ANSWER_CHARS", "6000"))    # เก็บคำตอบกี่ตัวอักษร — 1,500 ตัดลิงก์ท้ายคำตอบหาย
OPENAI_EFFORT = os.getenv("GEO_AI_OPENAI_EFFORT", "low")        # reasoning ของ gpt-5: low พอสำหรับงานแนะนำ
SEARCH_CTX = os.getenv("GEO_AI_SEARCH_CTX", "low")              # ขนาดผลค้นที่ป้อนโมเดล (OpenAI) — low ถูกสุด
# ตำแหน่งผู้ถาม: ไม่บอก = ผู้ให้บริการเดาเป็นสหรัฐ คำถามไทยครึ่งหนึ่งได้คำตอบอ้าง avvo.com/americanbar.org
# ซึ่งไม่ใช่สิ่งที่คนไทยเห็นตอนถาม ChatGPT จริง → ส่งตำแหน่งประมาณ (ประเทศ/เมือง) ไปกับเครื่องมือค้นเว็บทุกเจ้า
USER_COUNTRY = os.getenv("GEO_AI_COUNTRY", "TH")
USER_CITY = os.getenv("GEO_AI_CITY", "Bangkok")
USER_TZ = os.getenv("GEO_AI_TIMEZONE", "Asia/Bangkok")
USER_LATLNG = (13.7563, 100.5018)                               # กรุงเทพฯ — Gemini รับเป็นพิกัด
USER_LOCATION = {"type": "approximate", "country": USER_COUNTRY, "city": USER_CITY, "timezone": USER_TZ}

# แต่ละเจ้าใช้คีย์คนละตัว ไม่มีคีย์ = ข้าม ไม่ใช่ตก (แบบเดียวกับ Serper ใน site_health)
# db_key = ชื่อใน settings ที่แอดมินวางคีย์ผ่านหน้าเว็บ · env = ทางเลือกใน .env
ENGINES = {
    "chatgpt":    {"label": "ChatGPT",    "db_key": "ai_key_openai",    "env": "OPENAI_API_KEY",
                   "hint": "platform.openai.com"},
    "claude":     {"label": "Claude",     "db_key": "ai_key_anthropic", "env": "ANTHROPIC_API_KEY",
                   "hint": "console.anthropic.com"},
    "perplexity": {"label": "Perplexity", "db_key": "ai_key_pplx",      "env": "PERPLEXITY_API_KEY",
                   "hint": "perplexity.ai/settings/api"},
    "gemini":     {"label": "Gemini",     "db_key": "ai_key_gemini",    "env": "GEMINI_API_KEY",
                   "hint": "aistudio.google.com"},
}


# OpenRouter: คีย์เดียวถึงทั้ง 4 เจ้า — ใช้ตัวค้นของเจ้าของโมเดล ("native search" ตามเอกสาร)
# ไม่ใช่ตัวค้นของ OpenRouter เอง ราคา token เท่าซื้อตรง (+5.5% ตอนเติมเครดิต)
# และส่ง usage.cost = เงินที่หักจริงกลับมา ซึ่งแม่นกว่าตารางราคาที่เราฝังไว้
OPENROUTER = {"label": "OpenRouter", "db_key": "ai_key_openrouter", "env": "OPENROUTER_API_KEY",
              "hint": "openrouter.ai/keys"}
# slug บน OpenRouter — Gemini ต้องเป็น 3.x เพราะ 2.5 ไม่อยู่ในรายชื่อที่รองรับ native search
OR_MODELS = {
    "claude":     os.getenv("GEO_OR_MODEL_CLAUDE", "anthropic/claude-opus-5.5"),
    "chatgpt":    os.getenv("GEO_OR_MODEL_OPENAI", "openai/gpt-6.2-sol"),
    "perplexity": os.getenv("GEO_OR_MODEL_PPLX", "perplexity/sonar"),
    "gemini":     os.getenv("GEO_OR_MODEL_GEMINI", "google/gemini-3-flash"),
}


def _read_key(spec: dict):
    """DB settings ก่อน (แอดมินวางผ่านหน้าเว็บ) แล้วค่อย .env — ลำดับเดียวกับ geo_worker._cfg
    เพื่อให้เปิดใช้ได้โดยไม่ต้องแตะเซิร์ฟเวอร์"""
    v = None
    try:
        from . import db
        v = (db.get_setting(spec["db_key"]) or "").strip() or None
    except Exception:
        pass
    v = v or (os.getenv(spec["env"]) or "").strip() or None
    # คีย์จริงของทุกเจ้ายาวหลายสิบตัวอักษร ค่าสั้น ๆ คือ placeholder ที่ถูกวางค้างไว้
    # (เกิดจริง: "..." จากคำสั่งตัวอย่างหลุดเข้า .env แล้วระบบยิง API จริง 48 ครั้งได้ 401 หมด)
    # ถือว่าไม่มีคีย์ดีกว่ายิงทิ้ง — และบอกเหตุผลให้ชัดแทนที่จะเงียบ
    if v and len(v) < MIN_KEY_LEN:
        return None
    return v


def _key(engine: str):
    return _read_key(ENGINES[engine])


def _or_key():
    return _read_key(OPENROUTER)


def route(engine: str):
    """ทางที่จะใช้ถามเจ้านี้ — คีย์ตรงมาก่อน (ไม่มีค่าธรรมเนียม) ไม่มีค่อยไป OpenRouter
    ไม่มีทั้งคู่ = None แล้ว ask() จะข้ามพร้อมเหตุผล"""
    if _key(engine):
        return "direct"
    if _or_key():
        return "openrouter"
    return None


def _raw_key(spec: dict) -> str:
    raw = ""
    try:
        from . import db
        raw = (db.get_setting(spec["db_key"]) or "").strip()
    except Exception:
        pass
    return raw or (os.getenv(spec["env"]) or "").strip()


def mask_key(raw: str) -> str:
    """รูปปิดกลางของคีย์สำหรับให้คนยืนยันว่า "ในระบบคือตัวไหน" โดยไม่ส่งคีย์เต็มออกหน้าเว็บ
    คีย์จริงทุกเจ้ายาว 39–100+ ตัว โชว์หัว 4 ท้าย 4 พอให้เทียบกับหน้า console ของผู้ให้บริการได้
    คีย์สั้นผิดปกติ (placeholder) บอกตรง ๆ ว่าไม่ถูกใช้ แทนที่จะปิดเป็นจุดให้ดูเหมือนปกติ"""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if len(raw) < MIN_KEY_LEN:
        return f"สั้นผิดปกติ ({len(raw)} ตัวอักษร) — ไม่ถูกใช้"
    if len(raw) >= 20:
        return f"{raw[:4]}••••••••{raw[-4:]}"
    return f"••••{raw[-4:]}"


def stored_key_preview(spec: dict) -> str:
    """คีย์ที่บันทึกไว้ (DB ก่อน แล้ว .env) ในรูปปิดกลาง — ว่าง = ยังไม่ได้ตั้ง"""
    return mask_key(_raw_key(spec))


def key_problem(engine: str) -> str:
    """เหตุผลที่เจ้านี้ใช้ไม่ได้ — แยก "ไม่ได้ตั้ง" กับ "ตั้งแต่ใช้ไม่ได้" ให้คนอ่านรู้ว่าต้องทำอะไร
    ตรวจทั้งคีย์ตรงและ OpenRouter เพราะ placeholder ค้างได้ทั้งสองที่"""
    spec = ENGINES[engine]
    for sp in (spec, OPENROUTER):
        raw = _raw_key(sp)
        if raw and len(raw) < MIN_KEY_LEN:
            return f"คีย์ {sp['env']} สั้นผิดปกติ ({len(raw)} ตัวอักษร) — น่าจะเป็น placeholder ค้างอยู่"
    return f"ยังไม่ได้ตั้ง {spec['env']}"


def available_engines() -> list[str]:
    """เจ้าที่ถามได้ (คีย์ตรงหรือผ่าน OpenRouter) — ที่เหลือจะถูกบันทึกเป็น skip พร้อมเหตุผล"""
    return [e for e in ENGINES if route(e)]


# ---------- judge: ตัดสินจากคำตอบที่ได้มาแล้ว ----------
def judge_mention(text: str, citations: list, apex: str, brand_name: str,
                  aliases=(), own_urls=()) -> dict:
    """แยก 3 ระดับ เพราะความหมายทางธุรกิจต่างกันมาก

    cited  = ผู้ช่วยเอาเว็บแบรนด์ไปเป็นแหล่งอ้างอิง (ดีที่สุด คอนเทนต์เราถูกใช้จริง)
    named  = ถูกเอ่ยชื่อแต่อ้างจากที่อื่น (ดี แต่เราไม่ได้คุมเนื้อหาที่เขาอ่าน)
    absent = ไม่ถูกพูดถึงเลย

    ถ้าเหมารวมเป็น "เห็น/ไม่เห็น" จะมองไม่ออกว่าต้องแก้อะไร — cited ต่ำแต่ named สูง
    แปลว่าคอนเทนต์เราไม่ถูกหยิบ ส่วน named ต่ำทั้งคู่แปลว่าแบรนด์ยังไม่อยู่ในบทสนทนา
    """
    apex = (apex or "").lower()
    cited_hosts = [host_of(u) for u in (citations or []) if u]
    cited = apex in cited_hosts if apex else False
    # AI อ้างโพสต์บนเพจโซเชียลของแบรนด์ = อ้างเรา (ก่อนหน้านี้นับเป็น "ไม่ถูกอ้าง" เพราะดูแค่โดเมนเว็บ)
    if not cited and own_urls:
        from .citation_types import own_url
        cited = any(own_url(u, own_urls) for u in citations or [] if u)

    body = (text or "").lower()
    # ชื่อสั้นกว่า 3 ตัวอักษรเจอโดยบังเอิญได้ง่ายเกินไป เลยไม่นับ
    names = [n.strip().lower() for n in (brand_name, *aliases) if n and len(n.strip()) >= 3]
    named = any(n in body for n in names)

    status = CITED if cited else (NAMED if named else ABSENT)
    return {
        "status": status,
        "cited": cited,
        "named": named,
        # โดเมนอื่นที่ถูกอ้าง = คู่แข่งที่ชนะคำถามนี้ มีค่าพอ ๆ กับผลของเราเอง
        "others": sorted({h for h in cited_hosts if h and h != apex}),
    }


# ---------- parser: แปลง response ดิบของแต่ละเจ้าเป็น (text, citations) ----------
def parse_claude(resp: dict) -> tuple[str, list]:
    """Anthropic Messages API + web_search tool

    ผล search มาเป็นบล็อก web_search_tool_result ซึ่ง .content เป็น *list* ตอนสำเร็จ
    แต่เป็น *object* ตอนพลาด (เช่น {"error_code": "max_uses_exceeded"}) และไม่ raise
    เพราะตอบ HTTP 200 — ต้องแยกก่อน index ไม่งั้นพังตอนโควตาหมดเท่านั้น ซึ่งหายาก
    """
    text, urls = [], []
    for block in resp.get("content") or []:
        t = block.get("type")
        if t == "text":
            text.append(block.get("text") or "")
            for c in block.get("citations") or []:
                if c.get("url"):
                    urls.append(c["url"])
        elif t == "web_search_tool_result":
            content = block.get("content")
            if isinstance(content, list):          # object = error block, ข้าม
                for r in content:
                    if r.get("url"):
                        urls.append(r["url"])
    return "\n".join(text), _dedupe(urls)


def parse_openai(resp: dict) -> tuple[str, list]:
    """OpenAI Responses API + web_search tool — ลิงก์อยู่ใน annotations ชนิด url_citation"""
    text, urls = [], []
    for item in resp.get("output") or []:
        for part in item.get("content") or []:
            if part.get("type") in ("output_text", "text"):
                text.append(part.get("text") or "")
            for a in part.get("annotations") or []:
                if a.get("type") == "url_citation" and a.get("url"):
                    urls.append(a["url"])
    return "\n".join(text), _dedupe(urls)


def parse_perplexity(resp: dict) -> tuple[str, list]:
    """Perplexity Agent API — คำตอบอยู่ใน output[].content[] (type output_text) พร้อม annotations
    url_citation ส่วนแหล่งที่ค้นเจอทั้งหมดอยู่ใน output item ชนิด search_results → results[].url
    เอาทั้งสองชุด: annotations คือที่ "ถูกอ้างในคำตอบ" search_results คือที่ "ถูกอ่าน" — รวมแล้ว dedupe"""
    text, cited, read = [], [], []
    for item in resp.get("output") or []:
        t = item.get("type")
        if t == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text.append(part.get("text") or "")
                    for a in part.get("annotations") or []:
                        if a.get("url"):
                            cited.append(a["url"])
        elif t == "search_results":
            for r in item.get("results") or []:
                if r.get("url"):
                    read.append(r["url"])
    body = "\n".join(text)
    # ของจริง (4 ต.ค. 2026): annotations ว่าง แต่ sonar ใส่ลิงก์ markdown ไว้ในข้อความ — นั่นคือ "ที่ถูกอ้าง"
    # ส่วน search_results คือ "ที่ถูกอ่าน" (15 หน้า) ใช้เฉพาะเมื่อในคำตอบไม่มีลิงก์เลย เพื่อให้ cited
    # มีความหมายเดียวกับเจ้าอื่น = ปรากฏเป็นแหล่งของคำตอบ ไม่ใช่แค่ถูกเปิดอ่าน
    cited += _md_links(body)
    return body, _dedupe(cited or read)


def _md_links(text: str) -> list:
    return [m.group(1).rstrip(".,)") for m in re.finditer(r"\]\((https?://[^\s)]+)\)", text or "")]


def parse_gemini(resp: dict) -> tuple[str, list]:
    """Gemini + google_search grounding — ลิงก์อยู่ใน groundingChunks[].web.uri"""
    text, urls = [], []
    for cand in resp.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            if part.get("text"):
                text.append(part["text"])
        for chunk in (cand.get("groundingMetadata") or {}).get("groundingChunks") or []:
            web = chunk.get("web") or {}
            uri, title = web.get("uri") or "", (web.get("title") or "").strip()
            # uri ที่ได้จริงเป็น vertexaisearch.cloud.google.com/grounding-api-redirect/... ทุกอัน
            # ถ้าใช้ตรง ๆ judge จะไม่มีวันเห็นว่าเว็บเราถูกอ้าง และคู่แข่งจะกลายเป็น "vertexaisearch" ตัวเดียว
            # แต่ Google ใส่ชื่อโดเมนจริงไว้ใน title (เช่น "wha-logistics.com") จึงใช้แทน
            if "grounding-api-redirect" in uri:
                # redirect ที่ title ไม่บอกโดเมน = ไม่รู้ว่าเว็บไหน ทิ้งดีกว่าให้ vertexaisearch ไปโผล่เป็น "คู่แข่ง"
                if _looks_like_domain(title):
                    urls.append(f"https://{title}")
            elif uri:
                urls.append(uri)
    return "\n".join(text), _dedupe(urls)


def _looks_like_domain(t: str) -> bool:
    return bool(t) and " " not in t and "." in t and "/" not in t and len(t) <= 100


PARSERS = {"claude": parse_claude, "chatgpt": parse_openai,
           "perplexity": parse_perplexity, "gemini": parse_gemini}


def _dedupe(urls: list) -> list:
    seen, out = set(), []
    for u in urls:
        u = (u or "").strip()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


# ---------- usage: ดึง token/จำนวนค้นจาก response ของแต่ละเจ้า ----------
# ค่าใช้จ่ายจริงต้องมาจาก usage ที่ API ส่งกลับ ไม่ใช่ประมาณจากความยาวข้อความ —
# ตอนประเมินด้วยมือสมมติ 5,000 token/คำถาม ซึ่งอาจคลาดได้เป็นเท่าตัว
def _i(x) -> int:
    try:
        return int(x or 0)
    except (TypeError, ValueError):
        return 0


def usage_claude(resp: dict) -> dict:
    u = resp.get("usage") or {}
    # cache write/read มีราคาต่างจาก input ปกติ แต่เราไม่ได้ใช้ cache ในการเรียกนี้ จึงรวมเข้า in
    # ให้ภาพรวมถูก (ถ้าวันหน้าเปิด cache ค่อยแยก)
    return {"in": _i(u.get("input_tokens")) + _i(u.get("cache_creation_input_tokens"))
                  + _i(u.get("cache_read_input_tokens")),
            "out": _i(u.get("output_tokens")),
            "searches": _i((u.get("server_tool_use") or {}).get("web_search_requests"))}


def usage_openai(resp: dict) -> dict:
    u = resp.get("usage") or {}
    # Responses API ไม่สรุปจำนวนค้นใน usage — นับจาก output item ชนิด web_search_call
    n = sum(1 for it in (resp.get("output") or []) if it.get("type") == "web_search_call")
    return {"in": _i(u.get("input_tokens")), "out": _i(u.get("output_tokens")), "searches": n}


def usage_perplexity(resp: dict) -> dict:
    u = resp.get("usage") or {}
    calls = u.get("tool_calls_details") or {}
    # เอกสารเรียก tool ว่า web_search แต่ response จริงใช้คีย์ "search_web" — รับทั้งสองและทุกคีย์ที่มีคำว่า search
    n = sum(_i((v or {}).get("invocation")) for k, v in calls.items() if "search" in k.lower())
    out = {"in": _i(u.get("input_tokens")), "out": _i(u.get("output_tokens")), "searches": n}
    # Agent API ส่งเงินที่หักจริงมาใน usage.cost.total_cost — ชนะตารางราคา (ดู ask)
    cost = u.get("cost")
    try:
        if isinstance(cost, dict) and cost.get("total_cost") is not None:
            out["cost_usd"] = float(cost["total_cost"])
        elif isinstance(cost, (int, float)):
            out["cost_usd"] = float(cost)
    except (TypeError, ValueError):
        pass
    return out


def usage_gemini(resp: dict) -> dict:
    u = resp.get("usageMetadata") or {}
    grounded = any(((c.get("groundingMetadata") or {}).get("groundingChunks"))
                   for c in (resp.get("candidates") or []))
    # thoughtsTokenCount คือ thinking ซึ่งถูกคิดเงินเป็น output — 3.8-flash ใช้มากกว่าคำตอบจริงเสียอีก
    return {"in": _i(u.get("promptTokenCount")),
            "out": _i(u.get("candidatesTokenCount")) + _i(u.get("thoughtsTokenCount")),
            "searches": 1 if grounded else 0}


USAGE = {"claude": usage_claude, "chatgpt": usage_openai,
         "perplexity": usage_perplexity, "gemini": usage_gemini}

# ราคาทางการ ณ 4 ต.ค. 2026 (USD) — in/out ต่อ 1M token · search ต่อ 1,000 ครั้ง
# ตั้งทับได้ด้วย GEO_AI_PRICES เป็น JSON รูปเดียวกัน เพราะราคาเปลี่ยนบ่อยกว่าที่จะ deploy ตาม
# ที่มา: docs.perplexity.ai/getting-started/pricing · developers.openai.com/api/docs/pricing
#        ai.google.dev/gemini-api/docs/pricing · platform.claude.com/docs/en/about-claude/pricing
_DEFAULT_PRICES = {
    "claude": {
        "claude-opus-5-5":   {"in": 4.00, "out": 20.00, "search": 10.0},
        "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "search": 10.0},
        "claude-haiku-4-5":  {"in": 1.00, "out": 5.00,  "search": 10.0},
    },
    "chatgpt": {   # web search $10/1k สำหรับ reasoning model + token ของผลค้นคิดตามโมเดล
        "gpt-6.2-sol":   {"in": 2.00, "out": 10.00, "search": 10.0},   # 6.x: ราคา ณ 29 ธ.ค. 2026
        "gpt-6.1-terra": {"in": 1.00, "out": 5.00,  "search": 10.0},
        "gpt-6-luna":    {"in": 0.10, "out": 0.50,  "search": 10.0},
        "gpt-5":      {"in": 1.25, "out": 10.00, "search": 10.0},
        "gpt-5-mini": {"in": 0.25, "out": 2.00,  "search": 10.0},
        "gpt-5-nano": {"in": 0.05, "out": 0.40,  "search": 10.0},
    },
    "perplexity": {   # Agent API (4 ต.ค. 2026): token + web_search $0.0025/ครั้ง — ไม่มี request fee แบบ Sonar เดิมแล้ว
        "perplexity/sonar": {"in": 0.25, "out": 2.50, "search": 2.5},
        "sonar":            {"in": 0.25, "out": 2.50, "search": 2.5},   # ชื่อเก่า เผื่อ env ยังตั้งไว้
    },
    "gemini": {   # grounding ฟรี 1,500 ครั้ง/วันสำหรับ 2.5 (เราใช้ไม่ถึง 200/สัปดาห์) จึงคิด 0
        "gemini-2.5-flash": {"in": 0.30, "out": 2.50,  "search": 0.0},
        # 3.8-flash: $0.75/$3.75 ถึง 31 ธ.ค. 2026 (รวม thinking) · grounding ฟรี 5,000 ครั้ง/เดือนสำหรับ 3.x
        "gemini-3.8-flash": {"in": 0.75, "out": 3.75,  "search": 0.0},
        "gemini-2.5-pro":   {"in": 1.25, "out": 10.00, "search": 0.0},
    },
}


def prices() -> dict:
    raw = os.getenv("GEO_AI_PRICES", "").strip()
    if not raw:
        return _DEFAULT_PRICES
    try:
        over = json.loads(raw)
        out = {e: dict(m) for e, m in _DEFAULT_PRICES.items()}
        for e, models in over.items():
            out.setdefault(e, {}).update(models or {})
        return out
    except Exception:
        return _DEFAULT_PRICES


def estimate_cost(engine: str, model: str, usage: dict) -> float:
    """USD ของการเรียก 1 ครั้ง — โมเดลที่ไม่รู้ราคาใช้ราคาของโมเดลตั้งต้นของเจ้านั้น
    (ดีกว่าให้เป็น 0 แล้วหลอกว่าฟรี)"""
    table = prices().get(engine) or {}
    p = table.get(model) or table.get(MODELS.get(engine, "")) or next(iter(table.values()), None)
    if not p or not usage:
        return 0.0
    return round(usage.get("in", 0) / 1e6 * p["in"]
                 + usage.get("out", 0) / 1e6 * p["out"]
                 + usage.get("searches", 0) / 1000 * p["search"], 6)


# ---------- เรียก API จริง ----------
# โมเดลและ endpoint ตั้งทับได้ด้วย env — สเปกของแต่ละเจ้าเปลี่ยนบ่อยกว่าที่โค้ดนี้จะตามทัน
# และแก้ env ง่ายกว่ารอ deploy ใหม่เวลาผู้ให้บริการขยับชื่อโมเดล
MODELS = {
    "claude":     os.getenv("GEO_AI_MODEL_CLAUDE", "claude-opus-5-5"),
    # gpt-5 ถูกปิด 11 ธ.ค. 2026 — OpenAI ให้ใช้ 6.2-sol แทน (developers.openai.com/api/docs/deprecations)
    "chatgpt":    os.getenv("GEO_AI_MODEL_OPENAI", "gpt-6.2-sol"),
    # Agent API ใช้ชื่อแบบ provider/model — preset (fast/low/...) ใช้โมเดล OpenAI จึงไม่ใช้ เพราะเราวัด "Perplexity"
    "perplexity": os.getenv("GEO_AI_MODEL_PPLX", "perplexity/sonar"),
    # 2.5-flash ถูกปิดสำหรับคีย์ใหม่ (404 "no longer available to new users" 4 ต.ค. 2026) Google ชี้ให้ใช้ 3.8
    "gemini":     os.getenv("GEO_AI_MODEL_GEMINI", "gemini-3.8-flash"),
}


# ปลายทางตั้งทับได้ — ใช้ยิงผ่าน gateway/พร็อกซีขององค์กร และใช้ชี้ไปเซิร์ฟเวอร์จำลอง
# ตอนทดสอบเส้นทางทั้งเส้นโดยไม่ต้องจ่ายเงินจริง
BASES = {
    "claude":     os.getenv("GEO_AI_BASE_CLAUDE", "https://api.anthropic.com"),
    "chatgpt":    os.getenv("GEO_AI_BASE_OPENAI", "https://api.openai.com"),
    "perplexity": os.getenv("GEO_AI_BASE_PPLX", "https://api.perplexity.ai"),
    "gemini":     os.getenv("GEO_AI_BASE_GEMINI", "https://generativelanguage.googleapis.com"),
    "openrouter": os.getenv("GEO_AI_BASE_OPENROUTER", "https://openrouter.ai"),
}


def _post(url: str, headers: dict, payload: dict) -> dict:
    import httpx
    with httpx.Client(timeout=TIMEOUT) as c:
        r = c.post(url, headers=headers, json=payload)
        r.raise_for_status()
        return r.json()


def call_claude(question: str) -> dict:
    return _post(
        f"{BASES['claude']}/v1/messages",
        {"x-api-key": _key("claude"), "anthropic-version": "2023-06-01",
         "content-type": "application/json"},
        {"model": MODELS["claude"], "max_tokens": MAX_OUT, "system": SYSTEM_PROMPT,
         # ต้องมี web search ไม่งั้นตอบจากความจำตอนเทรน ซึ่งไม่ใช่สิ่งที่เราวัด
         "tools": [{"type": "web_search_20260209", "name": "web_search", "user_location": USER_LOCATION}],
         "messages": [{"role": "user", "content": question}]})


def call_openai(question: str) -> dict:
    return _post(
        f"{BASES['chatgpt']}/v1/responses",
        {"Authorization": f"Bearer {_key('chatgpt')}", "Content-Type": "application/json"},
        {"model": MODELS["chatgpt"], "input": question, "instructions": SYSTEM_PROMPT,
         # รอบแรกจริง: ไม่คุม effort → reasoning กิน output จนไม่มีคำตอบ (status=incomplete) และ
         # ค้น 8 ครั้ง/คำถาม อ่าน 36K token ตก $0.16/คำถาม — low + context เล็กลงเหลือ ~$0.03 คำตอบครบ
         "reasoning": {"effort": OPENAI_EFFORT}, "max_output_tokens": MAX_OUT,
         "tools": [{"type": "web_search", "search_context_size": SEARCH_CTX, "user_location": USER_LOCATION}]})


def call_perplexity(question: str) -> dict:
    """Perplexity Agent API — /chat/completions ถูกปิด 2026 (403 "Sonar is now the Agent API")
    สเปก: docs.perplexity.ai/api-reference/agent-post · ต้องส่ง tools เอง เพราะไม่ได้ใช้ preset"""
    return _post(
        f"{BASES['perplexity']}/v1/agent",
        {"Authorization": f"Bearer {_key('perplexity')}", "Content-Type": "application/json"},
        {"model": MODELS["perplexity"], "input": question, "instructions": SYSTEM_PROMPT,
         "max_output_tokens": MAX_OUT,
         "tools": [{"type": "web_search", "search_context_size": SEARCH_CTX, "user_location": USER_LOCATION}]})


def call_gemini(question: str) -> dict:
    return _post(
        f"{BASES['gemini']}/v1beta/models/"
        f"{MODELS['gemini']}:generateContent?key={_key('gemini')}",
        {"Content-Type": "application/json"},
        {"contents": [{"parts": [{"text": question}]}],
         "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
         "generationConfig": {"maxOutputTokens": MAX_OUT},
         "tools": [{"google_search": {}}],
         "toolConfig": {"retrievalConfig": {"latLng": {"latitude": USER_LATLNG[0], "longitude": USER_LATLNG[1]},
                                            "languageCode": "th"}}})


CALLERS = {"claude": call_claude, "chatgpt": call_openai,
           "perplexity": call_perplexity, "gemini": call_gemini}


# ---------- OpenRouter: ทางเดียวถึงทั้ง 4 เจ้า ----------
def call_openrouter(engine: str, question: str) -> dict:
    return _post(
        f"{BASES['openrouter']}/api/v1/chat/completions",
        {"Authorization": f"Bearer {_or_key()}", "Content-Type": "application/json",
         "HTTP-Referer": "https://geo.appreview.cloud", "X-Title": "GEO Platform"},
        {"model": OR_MODELS[engine],
         # engine ต้องเป็น native — ค่าตั้งต้น auto จะ fall back ไป Exa เงียบ ๆ ถ้าโมเดลไม่รองรับ
         # ซึ่งจะทำให้เราวัด "โมเดล + ผลค้นของ Exa" แล้วรายงานเหมือนเป็นคำตอบของเจ้านั้นจริง
         "tools": [{"type": "openrouter:web_search",
                    "parameters": {"engine": "native", "max_results": 5}}],
         "max_tokens": MAX_OUT,
         "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                      {"role": "user", "content": question}]})


def parse_openrouter(resp: dict) -> tuple[str, list]:
    """OpenRouter ทำให้ทุกเจ้าตอบรูปเดียวกัน (OpenAI chat) — ลิงก์อยู่ที่ message.annotations[].url_citation
    จึงใช้ parser ตัวเดียวแทน 4 ตัวที่เขียนตามเอกสารของแต่ละเจ้า"""
    text, urls = "", []
    for ch in resp.get("choices") or []:
        msg = ch.get("message") or {}
        text = msg.get("content") or text
        for a in msg.get("annotations") or []:
            u = (a.get("url_citation") or {}).get("url")
            if u:
                urls.append(u)
    urls += [u for u in (resp.get("citations") or []) if isinstance(u, str)]   # Perplexity ส่งเพิ่มตรงนี้
    return text, _dedupe(urls)


def usage_openrouter(resp: dict) -> dict:
    u = resp.get("usage") or {}
    out = {"in": _i(u.get("prompt_tokens")), "out": _i(u.get("completion_tokens")), "searches": 0}
    # เงินที่หักจริง — ถ้ามีจะชนะตารางราคาใน estimate_cost (ดู ask)
    try:
        if u.get("cost") is not None:
            out["cost_usd"] = float(u["cost"])
    except (TypeError, ValueError):
        pass
    return out


def ask(engine: str, question: str) -> dict:
    """ถาม 1 เจ้า 1 คำถาม — คืน dict เดียวกันหมดไม่ว่าสำเร็จหรือพลาด

    ไม่โยน exception ออกไป เพราะรอบหนึ่งยิงหลายสิบครั้ง ถ้าเจ้าหนึ่งล่มแล้วทั้งรอบพัง
    เราจะเสียผลของเจ้าที่เหลือไปด้วยทั้งที่มันใช้ได้
    """
    via = route(engine)
    if not via:
        return {"ok": False, "skip": True, "text": "", "citations": [],
                "reason": key_problem(engine), "via": None}
    try:
        if via == "openrouter":
            raw = call_openrouter(engine, question)
            text, cites = parse_openrouter(raw)
            usage = usage_openrouter(raw)
            model = OR_MODELS[engine]
        else:
            raw = CALLERS[engine](question)
            text, cites = PARSERS[engine](raw)
            usage = USAGE[engine](raw)
            model = MODELS[engine]
        # เงินที่ผู้ให้บริการบอกเอง (OpenRouter usage.cost) ชนะตารางราคาที่เราประเมิน
        actual = usage.pop("cost_usd", None)
        cost = actual if actual is not None else estimate_cost(engine, model, usage)
        return {"ok": True, "skip": False, "text": text, "citations": cites, "reason": "",
                "usage": usage, "cost_usd": cost, "via": via,
                "cost_source": "billed" if actual is not None else "table"}
    except Exception as e:
        # httpx บอกแค่ "403 Forbidden" — เหตุผลจริงอยู่ใน body (เช่น Perplexity: "Sonar is now the Agent API.
        # Use /v1/responses") ถ้าไม่เก็บ คนต้องยิงซ้ำด้วยมือเพื่อรู้ว่าต้องแก้อะไร
        body = ""
        try:
            body = redact(e.response.text or "")[:300].replace("\n", " ")   # HTTPStatusError
        except Exception:
            pass
        return {"ok": False, "skip": False, "text": "", "citations": [], "via": via,
                "reason": f"{type(e).__name__}: {redact(e)[:120]}" + (f" · body: {body}" if body else "")}


def pick_questions(questions, reports=(), published=(), n: int = MAX_Q) -> list:
    """เลือกคำถามที่จะถามรอบนี้ (ไม่เกิน n) — หมุนเวียนให้ครบทุกข้อ
    เดิมตัดเอา n ข้อแรกตาม id ทุกรอบ แบรนด์ที่มีคำถามเกิน n ข้อจึงถูกถามแต่คำถามชุดแรก (มักกว้างที่สุด)
    ซ้ำทุกสัปดาห์ คำถามที่เพิ่มทีหลัง รวมทั้งข้อที่เขียนบทความไปตอบแล้ว ไม่เคยถูกวัดเลย (แบรนด์หนึ่งค้าง 17 จาก 25 ข้อ พ.ย. 2026)
    ลำดับ: ข้อที่ถูกถามน้อยรอบที่สุด → ข้อที่มีบทความเผยแพร่แล้ว → ข้อเก่ากว่า
    reports = ผลรอบก่อน ๆ (report JSON ที่มี rows[].question_id) · published = id คำถามที่มีบทความเผยแพร่แล้ว"""
    seen: dict = {}
    for rep in reports:
        try:
            data = json.loads(rep) if isinstance(rep, str) else (rep or {})
        except Exception:
            continue
        for qid in {r.get("question_id") for r in data.get("rows") or []}:
            seen[qid] = seen.get(qid, 0) + 1
    qs = [dict(qq) for qq in questions]
    qs.sort(key=lambda qq: (seen.get(qq.get("id"), 0), qq.get("id") not in published, qq.get("id") or 0))
    return sorted(qs[:n], key=lambda qq: qq.get("id") or 0)


def brand_social_urls(brand) -> list[str]:
    """เพจโซเชียลของแบรนด์ (คอลัมน์ brands.social_urls) — แบรนด์ที่เป็น dict ในเทสต์ไม่มีคีย์นี้ก็ได้"""
    from .citation_types import parse_urls
    try:
        raw = brand["social_urls"] if "social_urls" in brand.keys() else None
    except Exception:
        raw = None
    urls = parse_urls(raw or "")
    try:                                    # โพสต์นอกเว็บที่ลูกค้าโพสต์แล้ว (ระยะ 4) ก็นับเป็นของเรา
        if "id" in brand.keys() and brand["id"]:
            from . import db
            urls += [u for u in parse_urls("\n".join(db.offsite_post_urls(brand["id"]))) if u not in urls]
    except Exception:
        pass
    return urls


def check_brand(brand, questions, aliases=()) -> dict:
    """ถามทุกเจ้า × ทุกคำถาม แล้วสรุปผล — brand ต้องมี name กับ domain"""
    from . import geo_content
    apex = host_of(geo_content._site_url(brand))
    own = brand_social_urls(brand)
    engines = list(ENGINES)
    qs = [dict(qq) for qq in questions][:MAX_Q]
    checked_at = datetime.datetime.now().isoformat(timespec="microseconds")
    rows = []
    for e in engines:
        for qq in qs:
            text = qq.get("question") or qq.get("text") or ""
            r = ask(e, text)
            if r["skip"]:
                v = {"status": SKIP, "cited": False, "named": False, "others": []}
            elif not r["ok"]:
                v = {"status": ERROR, "cited": False, "named": False, "others": []}
            elif not (r["text"] or "").strip():
                v = {"status": NO_ANSWER, "cited": False, "named": False, "others": []}
            elif not r["citations"] and (r.get("usage") or {}).get("searches", 0) == 0:
                # ตอบแต่ไม่ได้ค้นเว็บ (ถามกลับ/ตอบจากความจำ) — ไม่ใช่คำตอบที่ grounded จึงไม่ตัดสิน
                v = {"status": UNSEARCHED, "cited": False, "named": False, "others": []}
            else:
                v = judge_mention(r["text"], r["citations"], apex, brand["name"], aliases, own)
            rows.append({"engine": e, "question_id": qq.get("id"), "question": text,
                         "status": v["status"], "cited": v["cited"], "named": v["named"],
                         "others": v["others"], "reason": r["reason"],
                         # เก็บ URL เต็ม ไม่ใช่แค่โดเมน — path บอกว่า AI อ้าง "หน้าแบบไหน" (หน้ารวมประกาศ /
                         # หน้าโครงการ / รายงาน) ซึ่งเป็นสิ่งที่ใช้ตัดสินใจเรื่องคอนเทนต์ได้จริง
                         # รอบแรกต้องถอดจากข้อความคำตอบที่ถูกตัด ได้ 67 จาก ~90 ลิงก์ และของ Gemini ถอดไม่ได้เลย
                         "citations": r.get("citations") or [],
                         "answer": (r["text"] or "")[:ANSWER_CHARS], "checked_at": checked_at,
                         # skip/error ไม่มี usage — บันทึก 0 (error ที่เรียกสำเร็จบางส่วนอาจถูกคิดเงิน
                         # แต่เราไม่มีตัวเลข จึงไม่เดา)
                         "usage": r.get("usage") or {"in": 0, "out": 0, "searches": 0},
                         "cost_usd": r.get("cost_usd") or 0.0,
                         "via": r.get("via"), "cost_source": r.get("cost_source")})
    return summarize(rows, checked_at, apex)


def summarize(rows: list, checked_at: str, apex: str = "") -> dict:
    live = [r for r in rows if r["status"] in (CITED, NAMED, ABSENT)]
    by_engine = {}
    for e in ENGINES:
        er = [r for r in rows if r["engine"] == e]
        el = [r for r in er if r["status"] in (CITED, NAMED, ABSENT)]
        by_engine[e] = {
            "label": ENGINES[e]["label"],
            "asked": len(el),
            "cited": sum(1 for r in el if r["cited"]),
            "named": sum(1 for r in el if r["named"]),
            "skipped": sum(1 for r in er if r["status"] == SKIP),
            "errors": sum(1 for r in er if r["status"] == ERROR),
            "unsearched": sum(1 for r in er if r["status"] == UNSEARCHED),
            "no_answer": sum(1 for r in er if r["status"] == NO_ANSWER),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in er), 4),
            "tokens_in": sum((r.get("usage") or {}).get("in", 0) for r in er),
            "tokens_out": sum((r.get("usage") or {}).get("out", 0) for r in er),
            "searches": sum((r.get("usage") or {}).get("searches", 0) for r in er),
        }
    return {
        "checked_at": checked_at, "apex": apex, "rows": rows, "by_engine": by_engine,
        "asked": len(live),
        "unsearched": sum(1 for r in rows if r["status"] == UNSEARCHED),
        "no_answer": sum(1 for r in rows if r["status"] == NO_ANSWER),
        "cited": sum(1 for r in live if r["cited"]),
        "named": sum(1 for r in live if r["named"]),
        # เอ่ยถึงกี่ % ของคำถามที่ถามได้จริง — ไม่หารด้วยคำถามที่ข้ามเพราะไม่มีคีย์
        "rate": round(100 * sum(1 for r in live if r["named"] or r["cited"]) / len(live)) if live else None,
        # ค่าใช้จ่ายจริงของรอบนี้จาก usage ที่ API ส่งกลับ — ไม่ใช่ประมาณการ
        "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4),
        "tokens_in": sum((r.get("usage") or {}).get("in", 0) for r in rows),
        "tokens_out": sum((r.get("usage") or {}).get("out", 0) for r in rows),
        "searches": sum((r.get("usage") or {}).get("searches", 0) for r in rows),
    }


def engine_errors(rows) -> dict:
    """{ชื่อเจ้า: {"n": จำนวนที่ล้ม, "all": ล้มทุกข้อ, "reason": ข้อความจริงจากผู้ให้บริการ}} — ข้อความดิบ ให้ทีมงานเห็นเท่านั้น"""
    out, asked = {}, {}
    for r in rows or []:
        if r.get("status") == SKIP:
            continue
        e = r.get("engine") or ""
        asked[e] = asked.get(e, 0) + 1
        if r.get("status") == ERROR:
            d = out.setdefault(e, {"n": 0, "reason": ""})
            d["n"] += 1
            d["reason"] = d["reason"] or redact(r.get("reason") or "")[:400]
    return {ENGINES.get(e, {}).get("label") or e or "AI": {**d, "all": d["n"] == asked[e]} for e, d in out.items()}


def history(reports, apex: str = "") -> dict:
    """รวมผลถาม AI ทุกรอบเป็นรายคำถาม — แต่ละรอบหมุนถามไม่เกิน MAX_Q ข้อ รอบล่าสุดรอบเดียวจึงบอกไม่ได้ว่า AI เคยแนะนำข้อไหนบ้าง
    reports = report JSON ใหม่ → เก่า · นับเฉพาะคำตอบที่ตัดสินได้ (เกณฑ์เดียวกับ summarize)"""
    apex = host_of(apex)
    rounds, qs = [], {}
    for rep in reports:
        try:
            data = json.loads(rep) if isinstance(rep, str) else (rep or {})
        except ValueError:
            continue
        rows = [r for r in data.get("rows") or [] if r.get("status") != SKIP]
        if not rows:
            continue
        at = str(data.get("checked_at") or rows[0].get("checked_at") or "")[:10]
        rd = {"at": at, "answered": 0, "hits": 0, "engines": {}, "errors": engine_errors(rows), "failed": sum(1 for r in rows if r.get("status") == ERROR),
              "unusable": sum(1 for r in rows if r.get("status") in (UNSEARCHED, NO_ANSWER))}
        for r in rows:
            if r.get("status") not in (CITED, NAMED, ABSENT):
                continue
            hit = r["status"] != ABSENT
            label = ENGINES.get(r.get("engine"), {}).get("label") or r.get("engine") or "AI"
            e = rd["engines"].setdefault(label, [0, 0])
            e[0] += hit; e[1] += 1
            rd["hits"] += hit; rd["answered"] += 1
            q = qs.setdefault(r.get("question") or "", {"question": r.get("question") or "", "answered": 0, "last_at": at, "hits": []})
            q["answered"] += 1
            if hit:
                own = [u for u in r.get("citations") or [] if re.match(r"https?://", u, re.I)
                       and apex and (host_of(u) == apex or host_of(u).endswith("." + apex))]
                q["hits"].append({"at": at, "engine": label, "status": r["status"], "answer": (r.get("answer") or "").strip(), "own_links": own})
        rounds.append(rd)
    won = sorted((q for q in qs.values() if q["hits"]), key=lambda q: (len(q["hits"]), q["hits"][0]["at"]), reverse=True)
    return {"rounds": rounds, "won": won, "lost": [q for q in qs.values() if not q["hits"]],
            "hits": sum(r["hits"] for r in rounds), "answered": sum(r["answered"] for r in rounds)}
