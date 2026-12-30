"""Stripe — ชำระงวดแรกด้วยบัตรผ่าน Stripe Checkout แบบสมัครสมาชิกรายเดือน (ต่ออายุอัตโนมัติ) + AI SEO Setup ครั้งเดียว
webhook ยืนยันยอดเอง → ระบบเปิดบัญชี+แบรนด์ทันทีโดยไม่ต้องรอคนเช็กบัญชี · ต่ออายุ/ค้างชำระ/ยกเลิก มาทาง webhook เช่นกัน
คีย์เก็บเข้ารหัส (Fernet) ใน settings · ยิง API ตรงด้วย httpx (ไม่เพิ่ม SDK) · PromptPay ของ Stripe ใช้กับรายเดือนไม่ได้ จึงคงช่องทางโอน+สลิปไว้เป็นทางเลือก"""
from __future__ import annotations
import hashlib
import hmac
import json
import time

import httpx

from . import billing, db, wp_client

API = "https://api.stripe.com/v1"
TIMEOUT = 20
TOLERANCE = 300                                    # วินาที — กัน replay ของ webhook เก่า
EVENTS = ("checkout.session.completed", "invoice.paid", "invoice.payment_failed", "customer.subscription.updated",
          "customer.subscription.deleted", "charge.refunded", "credit_note.created")
CURRENCY = "thb"
# แคตตาล็อกใน Stripe (สร้างให้เองครั้งแรกที่ใช้ ผูกด้วย lookup_key ที่มีราคาอยู่ในชื่อ — เปลี่ยนราคาในตาราง = ได้ price ใหม่อัตโนมัติ)
CATALOG = {"pro": ("geo_pro_month", "month"), "agency": ("geo_agency_month", "month"), "setup": ("geo_setup_once", None),
           "pro_year": ("geo_pro_year", "year"), "agency_year": ("geo_agency_year", "year")}   # รายปี = 12 เดือน − ส่วนลดรายปี


def _get(key: str) -> str:
    v = (db.get_setting(key) or "").strip()
    if not v:
        return ""
    try:
        return wp_client.decrypt(v)
    except Exception:
        return ""


def secret_key() -> str:
    return _get("stripe_secret_key")


def webhook_secret() -> str:
    return _get("stripe_webhook_secret")


def save_config(secret: str, whsec: str) -> None:
    """เว้นว่าง = คงค่าเดิม"""
    if secret.strip():
        db.set_setting("stripe_secret_key", wp_client.encrypt(secret.strip()))
    if whsec.strip():
        db.set_setting("stripe_webhook_secret", wp_client.encrypt(whsec.strip()))


def available() -> bool:
    return bool(secret_key())


def mode() -> str:
    sk = secret_key()
    return "live" if ("_live_" in sk) else ("test" if sk else "")


def status() -> str:
    if not secret_key():
        return "ยังไม่มีคีย์"
    if not webhook_secret():
        return f"มีคีย์ ({mode()}) แต่ยังไม่มี webhook secret — ลูกค้าจ่ายได้ แต่ระบบจะยืนยันยอดเองเฉพาะตอนลูกค้ากลับมาหน้าใบเสนอราคา"
    return f"พร้อม ({mode()})"


def _mask(v: str) -> str:
    return (v[:7] + "…" + v[-4:]) if len(v) > 14 else ("ตั้งแล้ว" if v else "")


def public_config() -> dict:
    sk, wh = secret_key(), webhook_secret()
    return {"secret_set": bool(sk), "whsec_set": bool(wh), "ready": bool(sk and wh), "mode": mode(), "status": status(),
            "key_mask": _mask(sk), "whsec_mask": _mask(wh), "webhook_path": "/stripe/webhook", "events": EVENTS,
            "catalog_live": db.get_setting("stripe_catalog_live") == "1"}


# ---------- Stripe API ----------
def _post(path: str, data: dict, idem: str | None = None) -> dict:
    headers = {"Idempotency-Key": idem} if idem else {}
    r = httpx.post(f"{API}{path}", data=data, auth=(secret_key(), ""), timeout=TIMEOUT, headers=headers)
    body = r.json() if r.content else {}
    if r.status_code >= 400:
        raise RuntimeError((body.get("error") or {}).get("message") or f"Stripe HTTP {r.status_code}")
    return body


def _get_json(path: str) -> dict:
    r = httpx.get(f"{API}{path}", auth=(secret_key(), ""), timeout=TIMEOUT)
    body = r.json() if r.content else {}
    if r.status_code >= 400:
        raise RuntimeError((body.get("error") or {}).get("message") or f"Stripe HTTP {r.status_code}")
    return body


# ---------- แคตตาล็อก (Products/Prices/Coupons ใน Stripe) ----------
def _amount(kind: str) -> int:
    if kind == "setup":
        return int(next(a for a in billing.ADDONS if a["key"] == "setup")["price"])
    if kind.endswith("_year"):
        from . import quotes as Q
        return int(Q.price_for(kind[:-5], 0, False, "year")["period_total"])   # ราคาเปลี่ยน → lookup key ใหม่ ราคาเก่าไม่ถูกแก้
    return int(billing.PLANS[kind]["price"])


def _name(kind: str, company: str) -> str:
    if kind == "setup":
        return f"{company} AI SEO Setup (ครั้งเดียว)"
    if kind.endswith("_year"):
        return f"{company} แพ็กเกจ {billing.PLANS[kind[:-5]]['label']} รายปี"
    return f"{company} แพ็กเกจ {billing.PLANS[kind]['label']} รายเดือน"


def ensure_price(kind: str, company: str = "เจอ.AI", amount: int | None = None) -> dict:
    """คืน {price, product} ของรายการนี้ใน Stripe — หาด้วย lookup_key ก่อน ไม่มีค่อยสร้าง (ผลแคชใน settings)
    amount = ยอดต่อรอบที่ตกลงในใบเสนอราคา (รายปี) — ราคาใน Stripe ต้องตรงกับใบเสมอ แม้ส่วนลดรายปีจะเปลี่ยนทีหลัง"""
    base_key, interval = CATALOG[kind]
    amount = int(amount) if amount else _amount(kind)
    key = f"{base_key}_{amount}"
    cached = db.get_setting(f"stripe_price_{key}")
    if cached and "|" in cached:
        pid, prod = cached.split("|", 1)
        return {"price": pid, "product": prod}
    found = _get_json(f"/prices?lookup_keys[]={key}&active=true&limit=1").get("data") or []
    if found:
        pid, prod = found[0]["id"], found[0]["product"] if isinstance(found[0].get("product"), str) else (found[0].get("product") or {}).get("id", "")
    else:
        product = _post("/products", {"name": _name(kind, company), "metadata[geo_kind]": kind}, idem=f"geo-product-{key}")
        data = {"product": product["id"], "currency": CURRENCY, "unit_amount": str(amount * 100), "lookup_key": key, "transfer_lookup_key": "true"}
        if interval:
            data["recurring[interval]"] = interval
        price = _post("/prices", data, idem=f"geo-price-{key}")
        pid, prod = price["id"], product["id"]
    db.set_setting(f"stripe_price_{key}", f"{pid}|{prod}")
    return {"price": pid, "product": prod}


def ensure_coupon(pct: float, product_id: str, package: str) -> str:
    """คูปองลด x% เฉพาะแพ็กเกจรายเดือน (ไม่ลด Setup) — ใช้ซ้ำได้ทุกดีลที่ลดเท่ากัน"""
    pct_i = int(round(pct))
    cid = f"geo-disc-{pct_i}-{package}"
    try:
        _get_json(f"/coupons/{cid}")
        return cid
    except RuntimeError:
        pass
    label = billing.PLANS[package.removesuffix("_year")]["label"] + (" รายปี" if package.endswith("_year") else "")
    _post("/coupons", {"id": cid, "percent_off": str(pct_i), "duration": "forever", "name": f"ส่วนลด {pct_i}% แพ็กเกจ {label}",
                       "applies_to[products][]": product_id}, idem=f"geo-coupon-{cid}")
    return cid


def ensure_tax_rate(pct: float) -> str:
    """อัตรา VAT แบบบวกเพิ่ม (exclusive) ใน Stripe — ราคาแพ็กเกจยังไม่รวม VAT · หาอันที่มีอยู่ก่อน ไม่มีค่อยสร้าง (แคชใน settings)"""
    key = f"stripe_taxrate_{pct:g}"
    cached = db.get_setting(key)
    if cached:
        return cached
    for t in (_get_json("/tax_rates?active=true&limit=100").get("data") or []):
        if not t.get("inclusive") and float(t.get("percentage") or 0) == float(pct) and (t.get("country") in (None, "TH")):
            db.set_setting(key, t["id"])
            return t["id"]
    t = _post("/tax_rates", {"display_name": "VAT", "description": f"ภาษีมูลค่าเพิ่ม {pct:g}%", "percentage": f"{pct:g}", "inclusive": "false",
                             "country": "TH", "tax_type": "vat"}, idem=f"geo-taxrate-{pct:g}")
    db.set_setting(key, t["id"])
    return t["id"]


def _cycle(q) -> str:
    from . import quotes as Q
    return Q.cycle_of(q)


def satang(amount: float) -> str:
    return str(int(round(float(amount) * 100)))


def custom_items(q, company: str = "เจอ.AI") -> dict:
    """ใบราคาที่เจ้าของตั้งเอง: ราคาแบบ inline (price_data) ไม่ใช้แคตตาล็อก/คูปอง — ยอดต่อรอบตามใบ (บาท → สตางค์) ต่ออายุตามรอบบิล
    + AI SEO Setup ครั้งเดียวในบิลแรก (ถ้ามียอด) · VAT ใส่ทีหลังแบบเดียวกับแคตตาล็อก (tax_rates)"""
    from . import quotes as Q
    yearly = _cycle(q) == "year"
    label = Q.label_of(q)
    p = {"line_items[0][price_data][currency]": CURRENCY, "line_items[0][price_data][unit_amount]": satang(Q.period_total(q)),
         "line_items[0][price_data][recurring][interval]": "year" if yearly else "month",
         "line_items[0][price_data][product_data][name]": f"{company} {label} {'รายปี' if yearly else 'รายเดือน'}"[:250],
         "line_items[0][price_data][product_data][metadata][geo_kind]": "custom", "line_items[0][quantity]": "1"}
    if q["setup"] and q["setup_price"]:
        p.update({"line_items[1][price_data][currency]": CURRENCY, "line_items[1][price_data][unit_amount]": satang(q["setup_price"]),
                  "line_items[1][price_data][product_data][name]": f"{company} AI SEO Setup (ครั้งเดียว)", "line_items[1][quantity]": "1"})
    return p


def catalog_ready() -> bool:
    """ใบแคตตาล็อก (ต่อภาษา · 1/2/4 งวด) จ่ายบัตรผ่าน Stripe ได้ไหม: โหมด test เปิดเสมอ · โหมด live ต้องให้เจ้าของเปิดเองในหน้าตั้งค่า"""
    m = mode()
    return m == "test" or (m == "live" and db.get_setting("stripe_catalog_live") == "1")


def catalog_items(q, company: str = "เจอ.AI") -> dict:
    """ใบแคตตาล็อก: ราคา inline ตามใบ (สตางค์) ตัดเงินอัตโนมัติทุกงวด — รายปี = ทุก 12 เดือน · 2 งวด = ทุก 6 เดือน · 4 งวด = ทุก 3 เดือน
    ยอดต่องวด = ราคา/เดือน × จำนวนภาษา × เดือนต่องวด (รวมโปรแล้ว ไม่ใช้คูปอง) · ไม่มี Setup · VAT ใส่ทีหลังด้วย tax_rates"""
    from . import quotes as Q
    c = Q.catalog_info(q)
    p = {"line_items[0][price_data][currency]": CURRENCY, "line_items[0][price_data][unit_amount]": satang(c["per"]),
         "line_items[0][price_data][recurring][interval]": "month",
         "line_items[0][price_data][recurring][interval_count]": str(c["months"]),
         "line_items[0][price_data][product_data][name]": f"{company} AI SEO {c['n_langs']} ภาษา ({c['lang_names']}) {c['short']}"[:250],
         "line_items[0][price_data][product_data][metadata][geo_kind]": "catalog",
         "line_items[0][quantity]": "1"}
    return p


def checkout_params(q, lead, base: str, prices: dict, coupon: str | None = None, items: dict | None = None) -> dict:
    """Checkout แบบ subscription จากแคตตาล็อก: แพ็กเกจรายเดือน (+คูปองส่วนลด) + AI SEO Setup ครั้งเดียวในบิลแรก
    · items = รายการแบบ inline (ใบราคาตั้งเอง — custom_items) แทนราคาแคตตาล็อก
    เก็บเลขผู้เสียภาษีและที่อยู่ออกบิล (ธุรกิจไทยต้องการใบกำกับ) · Stripe เลือกวิธีจ่ายให้เอง (Link, บัตร)"""
    p = {
        "mode": "subscription",
        "client_reference_id": f"quote-{q['id']}",
        "metadata[quote_id]": str(q["id"]), "metadata[lead_id]": str(q["lead_id"]), "metadata[domain]": lead["domain"],
        "subscription_data[metadata][quote_id]": str(q["id"]), "subscription_data[metadata][domain]": lead["domain"],
        "subscription_data[billing_mode][type]": "flexible",            # โหมดเรียกเก็บแบบยืดหยุ่น (ค่าแนะนำของ Stripe)
        "success_url": f"{base}/q/{q['token']}?paid=1", "cancel_url": f"{base}/q/{q['token']}", "locale": "th",
        "tax_id_collection[enabled]": "true", "billing_address_collection": "required",
    }
    if items:
        p.update(items)
    else:
        p["line_items[0][price]"], p["line_items[0][quantity]"] = prices["plan"], "1"
        if q["setup"] and prices.get("setup") and _cycle(q) != "year":      # รายปี Setup ฟรี
            p["line_items[1][price]"] = prices["setup"]
            p["line_items[1][quantity]"] = "1"
    if prices.get("tax_rate"):                                           # ราคาไม่รวม VAT → Stripe บวก VAT ทุกรายการ (รวมบิลต่ออายุ)
        for i in (0, 1):
            if f"line_items[{i}][price]" in p or f"line_items[{i}][price_data][currency]" in p:
                p[f"line_items[{i}][tax_rates][0]"] = prices["tax_rate"]
    if coupon:
        p["discounts[0][coupon]"] = coupon
    if lead["email"] and "@" in lead["email"] and not lead["email"].endswith((".local", ".invalid", ".test")):
        p["customer_email"] = lead["email"]
    return p


def create_checkout(q, lead, base: str, company: str = "เจอ.AI") -> str:
    """สร้าง Checkout Session → คืน URL ให้ลูกค้าไปจ่าย (เก็บ session id ไว้เช็กย้อนหลัง) · idempotent ต่อใบเสนอราคาเป็นช่วง 10 นาที"""
    if not available():
        raise RuntimeError("ยังไม่ได้ตั้งค่า Stripe")
    from . import quotes as Q
    if Q.is_catalog(q):                                                  # ใบแคตตาล็อก → price_data inline ตามรอบจ่ายของใบ
        if not catalog_ready():
            raise RuntimeError("ยังไม่เปิดรับบัตรสำหรับใบเสนอราคาแบบนี้")
        prices = {"tax_rate": ensure_tax_rate(Q.vat_pct(q)) if Q.vat_pct(q) else None}
        params = checkout_params(q, lead, base, prices, items=catalog_items(q, company))
        params["subscription_data[metadata][catalog]"] = "1"
        resp = _post("/checkout/sessions", params, idem=f"geo-checkout-{q['id']}-{Q.cycle_of(q)}-{int(time.time()) // 600}")
        db.update_quote(q["id"], stripe_session_id=resp.get("id"))
        return resp["url"]
    if Q.is_custom(q):                                                   # ราคาตั้งเอง → price_data inline (ยอดตามใบ ไม่สร้างราคาในแคตตาล็อก)
        prices = {"tax_rate": ensure_tax_rate(Q.vat_pct(q)) if Q.vat_pct(q) else None}
        resp = _post("/checkout/sessions", checkout_params(q, lead, base, prices, items=custom_items(q, company)),
                     idem=f"geo-checkout-{q['id']}-{int(time.time()) // 600}")
        db.update_quote(q["id"], stripe_session_id=resp.get("id"))
        return resp["url"]
    yearly = _cycle(q) == "year"
    kind = q["package"] + ("_year" if yearly else "")
    plan = ensure_price(kind, company, Q.period_total(q) if yearly else None)        # รายปี: ยอดตามใบ (รวมส่วนลดพิเศษแล้ว) ไม่ใช้คูปอง
    prices = {"plan": plan["price"], "setup": ensure_price("setup", company)["price"] if q["setup"] and not yearly else None,
              "tax_rate": ensure_tax_rate(Q.vat_pct(q)) if Q.vat_pct(q) else None}
    coupon = ensure_coupon(q["discount_pct"], plan["product"], kind) if q["discount_pct"] and not yearly else None
    resp = _post("/checkout/sessions", checkout_params(q, lead, base, prices, coupon), idem=f"geo-checkout-{q['id']}-{int(time.time()) // 600}")
    db.update_quote(q["id"], stripe_session_id=resp.get("id"))
    return resp["url"]


def _delete(path: str) -> None:
    r = httpx.delete(f"{API}{path}", auth=(secret_key(), ""), timeout=TIMEOUT)
    if r.status_code >= 400:
        body = r.json() if r.content else {}
        raise RuntimeError((body.get("error") or {}).get("message") or f"Stripe HTTP {r.status_code}")


def ensure_webhook(base: str) -> str:
    """ตั้ง webhook endpoint ให้เองด้วย secret key ของเจ้าของ — Stripe คืน signing secret ครั้งเดียวตอนสร้าง ระบบเก็บเข้ารหัสทันที
    (ไม่ต้องคัดลอกผ่านแชต) · มี endpoint ของ URL นี้อยู่แล้วแต่ไม่มี secret → สร้างใหม่แทนอันเก่า"""
    if not available():
        raise RuntimeError("ยังไม่ได้ใส่ secret key")
    url = f"{base}/stripe/webhook"
    allh = _get_json("/webhook_endpoints?limit=100").get("data") or []
    mine = [e for e in allh if e.get("url") == url]
    # ย้ายโดเมน: endpoint ของเราบนโดเมนเดิม (site_url.old_hosts) ลบหลังมีอันใหม่แล้ว · ไม่แตะโดเมนอื่น (เช่นเว็บจริง)
    from . import site_url
    old = [e for e in allh if e.get("url") in {f"https://{h}/stripe/webhook" for h in site_url.old_hosts()}]

    def _drop_old(note: str) -> str:
        for e in old:
            _delete(f"/webhook_endpoints/{e['id']}")
        return note + (f" · ลบ webhook โดเมนเดิม {len(old)} รายการ" if old else "")
    if mine and webhook_secret():
        e = mine[0]
        if set(e.get("enabled_events") or []) != set(EVENTS):
            _post(f"/webhook_endpoints/{e['id']}", {"enabled_events[]": list(EVENTS)})
            return _drop_old("มี webhook อยู่แล้ว — อัปเดตรายการ event ให้ครบ")
        return _drop_old("มี webhook อยู่แล้วและพร้อมใช้")
    for e in mine:                                    # มีแต่เราไม่มี secret (สร้างจากที่อื่น) → แทนที่
        _delete(f"/webhook_endpoints/{e['id']}")
    created = _post("/webhook_endpoints", {"url": url, "description": f"{site_url.host_of(base)} (เจอ.AI) — quotes, subscriptions, invoices",
                                           "enabled_events[]": list(EVENTS)})
    if not created.get("secret"):
        raise RuntimeError("Stripe ไม่คืน signing secret")
    db.set_setting("stripe_webhook_secret", wp_client.encrypt(created["secret"]))
    return _drop_old("สร้าง webhook และเก็บ signing secret แล้ว" + (" (แทนอันเก่าที่ไม่มี secret)" if mine else ""))


def portal_url(customer_id: str, return_url: str) -> str:
    """Customer Portal ของ Stripe: ลูกค้าเปลี่ยนบัตร ดูใบแจ้งหนี้ ยกเลิก ได้เอง (เปิดใช้ครั้งเดียวใน Dashboard → Settings → Customer portal)"""
    return _post("/billing_portal/sessions", {"customer": customer_id, "return_url": return_url, "locale": "th"})["url"]


def _day_of(ts) -> str | None:
    """เวลาสิ้นรอบของ Stripe → วันสุดท้ายที่ใช้ได้"""
    import datetime as _dt
    return (_dt.date.fromtimestamp(int(ts)) - _dt.timedelta(days=1)).isoformat() if ts else None


def _period_end(sub: dict):
    """สิ้นรอบปัจจุบัน — API ใหม่ย้ายไปอยู่ในรายการสินค้าของการสมัคร"""
    return sub.get("current_period_end") or (((sub.get("items") or {}).get("data") or [{}])[0]).get("current_period_end")


def subscription_info(q) -> dict | None:
    """{status, cancel, last4} ของการสมัครนี้ · ถาม Stripe ไม่ได้ = None"""
    if not available() or not q["stripe_subscription_id"]:
        return None
    try:
        s = _get_json(f"/subscriptions/{q['stripe_subscription_id']}?expand[]=default_payment_method&expand[]=customer.invoice_settings.default_payment_method")
    except Exception:
        return None
    cust = s.get("customer") if isinstance(s.get("customer"), dict) else {}
    pm = next((p for p in (s.get("default_payment_method"), (cust.get("invoice_settings") or {}).get("default_payment_method")) if isinstance(p, dict)), {})
    return {"status": s.get("status") or "", "cancel": bool(s.get("cancel_at_period_end") or s.get("cancel_at")), "last4": (pm.get("card") or {}).get("last4") or ""}


def _track_cancel(q, lead, obj: dict) -> None:
    """ลูกค้ากดยกเลิก/เปลี่ยนใจในหน้าของ Stripe → จำวันสุดท้าย แจ้งทีม ลูกค้า และตัวแทน · Stripe ส่ง event ซ้ำได้ จึงทำเมื่อค่าเปลี่ยนเท่านั้น"""
    import datetime as _dt
    from . import pipeline, quotes as Q, renew_line
    if "cancel_at_period_end" not in obj and "cancel_at" not in obj:
        return
    if not (obj.get("cancel_at_period_end") or obj.get("cancel_at")):
        if q["cancel_at"]:
            db.update_quote(q["id"], cancel_at=None)
            pipeline.record(q["lead_id"], "note", "Stripe: ลูกค้าเปลี่ยนใจ ต่ออายุตามเดิม", "stripe")
            db.notify_admins(f"✅ {lead['domain']} เปลี่ยนใจ ต่ออายุตามเดิม", f"/admin/leads/{lead['id']}", "payment")
            renew_line.kept(db.get_quote(q["id"]))
        return
    from . import accounting
    until = _day_of(obj.get("cancel_at") or _period_end(obj)) or (accounting.paid_until(q) or _dt.date.today()).isoformat()
    if q["cancel_at"] == until:
        return
    db.update_quote(q["id"], cancel_at=until)
    if not Q.is_catalog(q):                                           # ใบแบ่งงวดมีแจ้งพร้อมยอดค้างของตัวเองแล้ว (_catalog_cancel_alert)
        pipeline.record(q["lead_id"], "note", f"Stripe: ลูกค้ายกเลิกการต่ออายุ ใช้ได้ถึง {until}", "stripe")
        pipeline.alert_admins(f"⚠️ {lead['domain']} ยกเลิกการต่ออายุ ใช้ได้ถึง {accounting.th_date(until)} — ลองทักถามเหตุผลก่อนหมด", f"/admin/leads/{lead['id']}", "payment",
                              subject=f"⚠️ {lead['domain']} ยกเลิกการต่ออายุ")
    renew_line.cancelled(db.get_quote(q["id"]), _dt.date.fromisoformat(until))


def _on_plan(q) -> bool:
    t = db.get_tenant(q["tenant_id"]) if q["tenant_id"] else None
    return bool(t and t["plan"] != "free")


# ---------- webhook ----------
def verify(payload: bytes, sig_header: str, now: float | None = None) -> bool:
    """Stripe-Signature: t=<ts>,v1=<hex HMAC-SHA256(whsec, '<ts>.<payload>')> — ไม่ตรงหรือเก่ากว่า 5 นาที = ทิ้ง"""
    wh = webhook_secret()
    if not wh or not sig_header:
        return False
    parts = dict(kv.split("=", 1) for kv in sig_header.split(",") if "=" in kv)
    ts = parts.get("t")
    sigs = [v.split("=", 1)[1] for v in sig_header.split(",") if v.startswith("v1=")]
    if not ts or not sigs:
        return False
    try:
        if abs((now or time.time()) - int(ts)) > TOLERANCE:
            return False
    except ValueError:
        return False
    expected = hmac.new(wh.encode("utf-8"), f"{ts}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, s) for s in sigs)


def sign(payload: bytes, whsec: str, ts: int | None = None) -> str:
    """สร้างหัว Stripe-Signature (ใช้ในเทสต์)"""
    ts = ts or int(time.time())
    mac = hmac.new(whsec.encode("utf-8"), f"{ts}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def _invoice_subscription(inv: dict) -> str:
    """id การสมัครของใบแจ้งหนี้ — รองรับทั้ง API เก่า (invoice.subscription) และใหม่ (invoice.parent.subscription_details.subscription)"""
    sub = inv.get("subscription")
    if not sub:
        sub = ((inv.get("parent") or {}).get("subscription_details") or {}).get("subscription")
    if isinstance(sub, dict):
        sub = sub.get("id")
    return sub or ""


def _quote_of_session(obj: dict):
    qid = (obj.get("metadata") or {}).get("quote_id")
    if not qid and str(obj.get("client_reference_id") or "").startswith("quote-"):
        qid = obj["client_reference_id"][6:]
    try:
        return db.get_quote(int(qid)) if qid else None
    except ValueError:
        return None


def _paid_session(obj: dict) -> str:
    """ชำระสำเร็จ → เปิดบัญชี (ครั้งเดียว ส่งซ้ำไม่เป็นไร)"""
    from . import pipeline, quotes as Q
    q = _quote_of_session(obj)
    if not q:
        return "no-quote"
    if obj.get("payment_status") not in ("paid", "no_payment_required"):
        return "unpaid"
    db.update_quote(q["id"], stripe_session_id=obj.get("id"), stripe_customer_id=obj.get("customer"),
                    stripe_subscription_id=obj.get("subscription"), paid_via="stripe")
    if q["status"] == "paid":
        return "already-paid"
    q = db.get_quote(q["id"])
    try:
        from . import accounting
        accounting.capture_stripe_buyer(q, obj)                     # ชื่อ/ที่อยู่/เลขผู้เสียภาษีจาก Checkout → ใบเสร็จ
        q = db.get_quote(q["id"])
    except Exception:
        pass
    note = pipeline.confirm_payment(q, "stripe")
    q = db.get_quote(q["id"])
    if q["tenant_id"] and obj.get("customer"):
        db.set_tenant_stripe_customer(q["tenant_id"], obj["customer"])      # ให้ลูกค้าเปิด Customer Portal ได้จากในแอป
    for d in db.list_decisions("proposed", 300):
        if d["kind"] == "payment" and json.loads(d["payload_json"] or "{}").get("quote_id") == q["id"]:
            db.set_decision(d["id"], "executed", "stripe", note)
    lead = db.get_lead(q["lead_id"])
    pipeline.alert_admins(f"💳 {lead['domain']} ชำระ {Q.baht(Q.payable(q))} บาทผ่าน Stripe แล้ว — {note}", f"/admin/leads/{lead['id']}", "payment",
                          subject=f"💳 {lead['domain']} ชำระผ่าน Stripe {Q.baht(Q.payable(q))} บาท เปิดบัญชีแล้ว")
    return "paid"


def catalog_owed(q, today=None) -> dict:
    """ใบแคตตาล็อกแบ่งงวด: ปีสัญญานี้ตัดเงินไปแล้วกี่งวด เหลือกี่งวด เป็นเงินเท่าไร (ไม่รวม VAT)
    นับจากวันจ่ายงวดแรก — Stripe ตัดเงินต้นงวด จึงนับงวดที่เริ่มแล้วว่าตัดไปแล้ว"""
    import datetime as _dt
    from . import accounting as A, quotes as Q
    c = Q.catalog_info(q)
    paid = A._date(q["paid_at"]) or _dt.date.today()
    today = today or _dt.date.today()
    n, start = 0, paid
    while start <= today and n < 1000:
        n += 1
        start = A.add_months(paid, c["months"] * n)
    k = c["instalments"]
    done = ((n - 1) % k) + 1 if n else 0
    left = k - done
    return {"instalments": k, "paid_in_year": done, "left": left, "amount": left * c["per"], "per": c["per"]}


def _catalog_cancel_alert(q, lead, when: str) -> str:
    """ลูกค้ายกเลิกการตัดบัตรกลางปีสัญญา — สัญญาให้ชำระครบทุกงวดของปีสัญญา → แจ้งทีมพร้อมยอดที่ค้าง (ไม่ตัดเงินเอง)"""
    from . import pipeline, quotes as Q
    o = catalog_owed(q)
    if o["left"] <= 0:
        pipeline.record(q["lead_id"], "note", f"Stripe: ลูกค้ายกเลิกการต่ออายุ{when} — ครบทุกงวดของปีสัญญาแล้ว ไม่มียอดค้าง", "stripe")
        return "end-of-term"
    msg = (f"ลูกค้ายกเลิกการตัดบัตร{when} กลางปีสัญญา — จ่ายแล้ว {o['paid_in_year']} จาก {o['instalments']} งวด "
           f"ยังเหลือ {o['left']} งวด รวม {Q.baht(o['amount'])} บาท (ไม่รวม VAT) ซึ่งสัญญากำหนดให้ชำระครบ — ติดต่อลูกค้าและออกใบแจ้งหนี้")
    pipeline.record(q["lead_id"], "note", "Stripe: " + msg, "stripe")
    pipeline.alert_admins(f"⚠️ {lead['domain']} {msg}", f"/admin/leads/{lead['id']}", "payment",
                          subject=f"⚠️ {lead['domain']} ยกเลิกกลางปีสัญญา ค้าง {o['left']} งวด")
    return "mid-term"


def handle_event(evt: dict) -> str:
    from . import pipeline
    typ = evt.get("type") or ""
    obj = ((evt.get("data") or {}).get("object")) or {}
    if typ == "checkout.session.completed":
        return _paid_session(obj)
    if typ.startswith("invoice."):
        q = db.get_quote_by_subscription(_invoice_subscription(obj))
    elif typ.startswith("customer.subscription."):
        q = db.get_quote_by_subscription(obj.get("id"))
    elif typ in ("charge.refunded", "credit_note.created"):
        q = db.get_quote_by_customer(obj.get("customer")) if obj.get("customer") else None
    else:
        q = None
    if not q:
        return "ignored" if typ not in EVENTS else "no-quote"
    lead = db.get_lead(q["lead_id"])
    if typ == "invoice.paid":
        amt = int(obj.get("amount_paid") or 0) // 100
        db.add_stripe_invoice(q["id"], q["tenant_id"], obj.get("id"), amt, "paid", obj.get("hosted_invoice_url"), obj.get("invoice_pdf"),
                              obj.get("number"))
        if obj.get("billing_reason") == "subscription_create":
            return "first-invoice"                                   # บิลแรกจัดการที่ checkout.session.completed แล้ว
        pipeline.record(q["lead_id"], "paid", f"ต่ออายุผ่าน Stripe {amt:,} บาท", "stripe")
        from . import accounting
        doc, back, per = None, not _on_plan(q), accounting.stripe_period(obj)
        if per and per[1] > (q["stripe_until"] or ""):
            db.update_quote(q["id"], stripe_until=per[1])
        try:
            doc = accounting.stripe_receipt(q, obj)                         # ใบของ Stripe ไม่ใช่ใบกำกับภาษีไทย → ออกของเราเอง
        except Exception as e:
            db.notify_admins(f"⚠️ ออกใบเสร็จต่ออายุ {lead['domain']} ไม่สำเร็จ ({type(e).__name__})", "/admin/accounting", "payment")
        if q["tenant_id"] and db.get_tenant(q["tenant_id"]) and db.get_tenant(q["tenant_id"])["plan"] != q["package"]:
            db.set_plan(q["tenant_id"], q["package"])                 # เคยถูกลดเป็น free เพราะค้างชำระ → คืนแผน
        accounting.refresh_dates(q["tenant_id"])
        from . import renew_line
        if int(obj.get("amount_paid") or 0) > 0:
            renew_line.renewed(db.get_quote(q["id"]), int(obj["amount_paid"]) / 100, doc, back, str(obj.get("id")))
        db.notify_admins(f"🔁 {lead['domain']} ต่ออายุผ่าน Stripe {amt:,} บาท", f"/admin/leads/{lead['id']}", "payment")
        return "renewed"
    if typ == "customer.subscription.updated":
        st, was = obj.get("status") or "", _on_plan(q)
        from . import quotes as _Q, renew_line
        if st in ("active", "trialing"):
            _track_cancel(q, lead, obj)
        if _Q.is_catalog(q) and obj.get("cancel_at_period_end") and st == "active":
            key = f"stripe_cancel_warned_{obj.get('id')}"
            if not db.get_setting(key):                               # Stripe ส่ง updated ซ้ำได้ → แจ้งครั้งเดียวต่อการกดยกเลิก
                db.set_setting(key, db.now())
                return _catalog_cancel_alert(q, lead, " (มีผลสิ้นงวดนี้)")
            return "updated"
        if st == "unpaid":                                          # Stripe หมดความพยายามแล้วทำเครื่องหมายว่าไม่ได้ชำระ → ระงับบริการ
            if q["tenant_id"]:
                db.set_plan(q["tenant_id"], "free")
            if was:
                renew_line.suspended(q)
            pipeline.record(q["lead_id"], "note", "Stripe: การสมัครเป็น unpaid (ค้างชำระจนหมดความพยายาม) — ระงับบริการ", "stripe")
            pipeline.alert_admins(f"⛔ {lead['domain']} ค้างชำระจนหมดความพยายาม — ระงับบริการแล้ว", f"/admin/leads/{lead['id']}", "payment",
                                  subject=f"⛔ {lead['domain']} ค้างชำระ ระงับบริการแล้ว")
            return "unpaid"
        if st == "past_due":
            pipeline.record(q["lead_id"], "note", "Stripe: การสมัครอยู่ในสถานะ past_due (ค้างชำระ) — Smart Retries กำลังลองเก็บเงินใหม่", "stripe")
            pipeline.alert_admins(f"⚠️ {lead['domain']} ค้างชำระรายเดือน (Stripe past_due)", f"/admin/leads/{lead['id']}", "payment",
                                  subject=f"⚠️ {lead['domain']} ค้างชำระรายเดือน")
            return "past_due"
        if st == "active" and q["tenant_id"] and db.get_tenant(q["tenant_id"]) and db.get_tenant(q["tenant_id"])["plan"] != q["package"]:
            db.set_plan(q["tenant_id"], q["package"])
            if q["cancel_at"] and not (obj.get("cancel_at_period_end") or obj.get("cancel_at")):
                db.update_quote(q["id"], cancel_at=None)
            pipeline.record(q["lead_id"], "note", "Stripe: การสมัครกลับมา active — คืนแผน", "stripe")
            return "reactivated"
        return "updated"
    if typ in ("charge.refunded", "credit_note.created"):
        try:
            from . import revenue                        # stage 17: บันทึกคืนเงิน/ลดหนี้จากสถานะที่ Stripe ยืนยัน (กันซ้ำด้วย id ของ Stripe)
            if revenue.on() and obj.get("id"):
                amt_ = int(obj.get("amount_refunded" if typ == "charge.refunded" else "amount") or 0) / 100
                revenue.record_adjustment("refund" if typ == "charge.refunded" else "credit", amt_, ref=f"stripe:{obj['id']}",
                                          lead_id=q["lead_id"], quote_id=q["id"], note=typ, by="stripe")
        except Exception:
            pass
    if typ == "charge.refunded":
        amt = int(obj.get("amount_refunded") or 0) // 100
        pipeline.record(q["lead_id"], "note", f"Stripe คืนเงิน {amt:,} บาท", "stripe")
        pipeline.alert_admins(f"↩️ {lead['domain']} ได้รับเงินคืน {amt:,} บาท (Stripe) — เช็กว่าต้องลดแผนไหม", f"/admin/leads/{lead['id']}", "payment",
                              subject=f"↩️ คืนเงิน {amt:,} บาท ให้ {lead['domain']}")
        return "refunded"
    if typ == "credit_note.created":
        amt = int(obj.get("amount") or 0) // 100
        pipeline.record(q["lead_id"], "note", f"Stripe ออกใบลดหนี้ {amt:,} บาท", "stripe")
        db.notify_admins(f"🧾 {lead['domain']} มีใบลดหนี้ {amt:,} บาท (Stripe)", f"/admin/leads/{lead['id']}", "payment")
        return "credit_note"
    if typ == "invoice.payment_failed":
        from . import renew_line
        was = _on_plan(q)
        final = "next_payment_attempt" in obj and obj["next_payment_attempt"] is None and obj.get("billing_reason") != "subscription_create"
        if final:                                                   # Smart Retries ลองครบแล้วยังไม่ผ่าน → ระงับบริการตามสัญญา (ไม่ต้องพึ่งค่าใน Dashboard)
            if q["tenant_id"]:
                db.set_plan(q["tenant_id"], "free")
            if was:
                renew_line.suspended(q)
            pipeline.record(q["lead_id"], "note", "Stripe เก็บเงินรายเดือนไม่สำเร็จครบทุกครั้ง — ระงับบริการ (ลดแผนเป็น free) จนกว่าจะชำระ", "stripe")
            pipeline.alert_admins(f"⛔ {lead['domain']} เก็บเงินรายเดือนไม่สำเร็จครบทุกครั้ง — ระงับบริการแล้ว", f"/admin/leads/{lead['id']}", "payment",
                                  subject=f"⛔ {lead['domain']} ค้างชำระ ระงับบริการแล้ว")
            return "suspended"
        if was and obj.get("billing_reason") != "subscription_create":
            renew_line.card_failed(q, obj)
        pipeline.record(q["lead_id"], "note", "Stripe เก็บเงินรอบเดือนไม่สำเร็จ — Smart Retries จะลองใหม่เอง ถ้าไม่ผ่านครบทุกครั้งระบบจะระงับบริการ", "stripe")
        pipeline.alert_admins(f"⚠️ {lead['domain']} เก็บเงินรายเดือนผ่าน Stripe ไม่สำเร็จ (กำลังลองใหม่)", f"/admin/leads/{lead['id']}", "payment",
                              subject=f"⚠️ {lead['domain']} เก็บเงินรายเดือนไม่สำเร็จ")
        return "failed"
    if typ == "customer.subscription.deleted":
        from . import quotes as _Q
        if _Q.is_catalog(q) and not db.get_setting(f"stripe_cancel_warned_{obj.get('id')}"):
            _catalog_cancel_alert(q, lead, "")
        was = _on_plan(q)                                             # พักไปก่อนแล้วเพราะค้างชำระ = ลูกค้ารู้แล้ว ไม่ส่งการ์ดซ้ำ
        if was and not q["cancel_at"]:
            import datetime as _dt
            db.update_quote(q["id"], cancel_at=_dt.date.today().isoformat())
        if q["tenant_id"]:
            db.set_plan(q["tenant_id"], "free")                       # ตามสัญญา: ค้างชำระ/ยกเลิก → ระงับบริการ (ลดเป็น free)
        if was:
            from . import renew_line
            renew_line.ended(db.get_quote(q["id"]))
        pipeline.record(q["lead_id"], "note", "การสมัครรายเดือนใน Stripe ถูกยกเลิก — ลดแผนเป็น free", "stripe")
        pipeline.alert_admins(f"⛔ {lead['domain']} ยกเลิกการสมัครรายเดือน (Stripe) — ลดแผนเป็น free แล้ว", f"/admin/leads/{lead['id']}", "payment",
                              subject=f"⛔ {lead['domain']} ยกเลิกการสมัครรายเดือน")
        return "cancelled"
    return "ignored"


def session_paid(q) -> bool | None:
    """ใบนี้มี Stripe Checkout: True = Stripe รับเงินแล้ว · False = ยังไม่จ่าย · None = ไม่มี session/ถาม Stripe ไม่ได้"""
    if not available() or not q["stripe_session_id"]:
        return None
    try:
        obj = _get_json(f"/checkout/sessions/{q['stripe_session_id']}")
    except Exception:
        return None
    return obj.get("payment_status") in ("paid", "no_payment_required")


def sync_session(q) -> str:
    """ลูกค้ากลับมาหน้าใบเสนอราคาหลังจ่าย (?paid=1) แต่ webhook ยังไม่มา/ยังไม่ตั้ง → ถาม Stripe ตรง ๆ แล้วยืนยันให้เลย"""
    if not available() or not q["stripe_session_id"] or q["status"] == "paid":
        return "skip"
    try:
        obj = _get_json(f"/checkout/sessions/{q['stripe_session_id']}")
    except Exception as e:
        return f"error:{type(e).__name__}"
    return _paid_session(obj)
