"""หน้านโยบายสาธารณะ: /privacy · /terms · /data-deletion (ไทย + ?lang=en)
Meta (App Review) และ Google (OAuth verification) บังคับให้แอปมีลิงก์หน้าเหล่านี้ · เปิดเสมอ ไม่ขึ้นกับ flag ใด ๆ
เนื้อหาเขียนจากสิ่งที่ระบบทำจริง (ตารางในฐานข้อมูล, บริการภายนอกที่ส่งข้อมูลไป, คุกกี้ที่ตั้ง) — แก้ระบบแล้วต้องแก้ที่นี่ด้วย
ชื่อ ที่อยู่ อีเมลบริษัท อ่านจากหน้าตั้งค่าบริษัท (accounting.seller) ไม่พิมพ์ตายตัว"""
from fastapi import APIRouter, Request

from . import accounting

router = APIRouter()

EFFECTIVE = {"th": "30 ธันวาคม 2569", "en": "30 December 2026"}      # เปลี่ยนวันที่ทุกครั้งที่แก้เนื้อหา
LANGS = ("th", "en")
PAGES = ("privacy", "terms", "data-deletion")
TITLES = {
    "privacy": {"th": "นโยบายความเป็นส่วนตัว", "en": "Privacy Policy"},
    "terms": {"th": "ข้อกำหนดการใช้บริการ", "en": "Terms of Service"},
    "data-deletion": {"th": "การขอลบข้อมูล", "en": "Data Deletion Instructions"},
}


def _who(s: dict, lang: str) -> str:
    en = lang == "en"
    parts = [(en and s.get("name_en")) or s["name"]]
    address = (en and s.get("address_en")) or s["address"]
    if address:
        parts.append(address)
    if s["tax_id"]:
        parts.append(("เลขประจำตัวผู้เสียภาษี " if lang == "th" else "Tax ID ") + s["tax_id"])
    return " · ".join(parts)


def footer_line(lang: str = "th") -> str:
    """ท้ายหน้าเว็บทุกหน้า (mk/_footer.html): ชื่อบริษัทตามกฎหมาย + ที่อยู่ จากหน้าตั้งค่าบริษัท
    Meta Business Verification ตรวจว่าชื่อตามกฎหมายปรากฏบนหน้าเว็บ · ยังไม่ตั้งชื่อ = "เจอ.AI" ตามเดิม"""
    s = accounting.seller()
    en = lang == "en"
    name = (en and s.get("name_en")) or s["name"]
    address = (en and s.get("address_en")) or s["address"]
    return " · ".join(x for x in (name, address) if x)


def _contact(s: dict, lang: str) -> str:
    bits = []
    if s["email"]:
        bits.append(("อีเมล " if lang == "th" else "email ") + s["email"])
    if s["phone"]:
        bits.append(("โทร " if lang == "th" else "phone ") + s["phone"])
    if not bits:
        return "ช่องทางติดต่อบนหน้าเว็บ jerai.net" if lang == "th" else "the contact options on jerai.net"
    return (" หรือ " if lang == "th" else " or ").join(bits)


# ---------------- เนื้อหา: แต่ละหน้า = รายการหัวข้อ {h, p: [...], ul: [...]} ----------------
def _privacy(s: dict, lang: str) -> list:
    who, contact = _who(s, lang), _contact(s, lang)
    if lang == "en":
        return [
            {"h": "Who we are", "p": [f"jerai.net (\"JerAI\", \"we\") is operated by {who}. We are the data controller for the personal data described here, except for data our customers upload about their own customers, where we act as a processor on the customer's instructions.",
                                      f"Questions and requests: {contact}."]},
            {"h": "What we collect", "ul": [
                "Account data: name, email, a hashed password (bcrypt), language, plan and account settings.",
                "Billing data: the name, address and tax ID you give us for quotes and tax invoices, payment slips you upload, and Stripe customer IDs. We do not store card numbers; Stripe handles card payments.",
                "Brand data: the brands, website addresses, questions, content and reports you create in the app, and messages you send to the in-app assistant.",
                "Contacts you give us: when you ask for a free website check, a call back or chat with us, we store your name, email, phone or LINE ID, your message, the consent you gave, and the IP address of the request.",
                "LINE sign-in: when you sign in or unlock a report with LINE, LINE gives us your LINE user ID, display name, profile picture and whether you have added our LINE Official Account. We use them to sign you in, send what you asked for and answer you. We never receive your LINE password or read your other chats.",
                "Your customers' contacts: names and emails you upload to send review requests, with the consent source and date you record.",
                "Sales agents: identity, bank and tax details needed to pay commission. These are stored encrypted and shown masked.",
                "Connected accounts: when you connect a WordPress site, Google Search Console, a LINE Official Account, or (once available) a Facebook Page, Instagram account or Google Business Profile, we store the access keys or tokens encrypted.",
                "Usage data: an anonymous count of page and feature events without IP address, browser details or contact data.",
            ]},
            {"h": "Cookies", "ul": [
                "session: keeps you signed in (necessary).",
                "jr_lang: remembers your language (up to 365 days).",
                "jr_ref: remembers which partner or agent referred you, so they can be credited (up to 60 days).",
                "We do not use advertising cookies or third-party tracking pixels.",
            ]},
            {"h": "How we use it", "ul": [
                "To provide the service you signed up for: check how AI assistants and search engines describe your brand, draft content and posts, publish to channels you connect, and send reports (performance of a contract).",
                "To bill you and keep tax records (legal obligation).",
                "To reply to you and send the follow-ups you asked for; you can unsubscribe from any email using its link (consent).",
                "To keep the service secure, prevent abuse and fix problems (legitimate interests).",
            ]},
            {"h": "Facebook, Instagram and Google Business Profile", "p": [
                "If you connect a Facebook Page, an Instagram professional account or a Google Business Profile, we use the permissions you grant only to list the pages or profiles you manage, publish the posts you approve in the app, and read the link and status of those posts. We do not read private messages, and we do not use this data for advertising or sell it.",
                "JerAI's use and transfer of information received from Google APIs will adhere to the Google API Services User Data Policy, including the Limited Use requirements.",
                "You can disconnect at any time in the app, in Facebook settings (Business integrations) or in your Google account permissions. When you disconnect, we delete the stored tokens."]},
            {"h": "Who we share it with", "p": ["We share data only with service providers that help us run the service, and only what each needs:"], "ul": [
                "AI model providers (such as OpenAI, Anthropic, Google Gemini and Perplexity, directly or through an API gateway) receive brand questions, website text and drafts to produce answers and content. We do not send your password or payment data.",
                "Search and web data providers (such as SerpApi, Serper, Brave Search, Google PageSpeed) receive search queries and website addresses.",
                "Stripe for card payments; our email provider for sending email; ThaiBulkSMS for SMS; LINE for LINE messages.",
                "The platforms you connect (WordPress, Google, LINE, Meta) receive the content you choose to publish.",
                "Authorities, when Thai law requires it.",
                "We do not sell personal data.",
            ]},
            {"h": "Transfers outside Thailand", "p": ["Some providers above process data outside Thailand (for example in the United States). We use providers with their own security and privacy commitments and send them only what the task needs."]},
            {"h": "How long we keep it", "ul": [
                "Account and brand data: while your account is active, then deleted within 30 days of a deletion request.",
                "Tax invoices and payment records: as long as Thai tax and accounting law requires (generally 5 years).",
                "Leads who never became customers: until they unsubscribe or ask for deletion.",
                "Backups: overwritten within 30 days.",
            ]},
            {"h": "Security", "p": ["Traffic is encrypted with HTTPS, passwords are hashed, and access keys, tokens and agents' bank details are encrypted at rest. Staff access to customer accounts is logged."]},
            {"h": "Your rights", "p": [f"Under Thailand's Personal Data Protection Act (PDPA) you can ask to access, correct, delete, restrict or port your data, object to processing, and withdraw consent. Contact us at {contact}. We reply within 30 days. You may also complain to the Office of the Personal Data Protection Committee.",
                                       "How to delete your data: see /data-deletion."]},
            {"h": "Changes", "p": ["We will update the date at the top of this page when the policy changes, and tell account holders by email about important changes."]},
        ]
    return [
        {"h": "เราคือใคร", "p": [f"เว็บไซต์ jerai.net (\"เจอ.AI\" หรือ \"เรา\") ดำเนินการโดย {who} เราเป็นผู้ควบคุมข้อมูลส่วนบุคคลตามนโยบายนี้ ยกเว้นข้อมูลที่ลูกค้าอัปโหลดเกี่ยวกับลูกค้าของตัวเอง ซึ่งเราประมวลผลตามคำสั่งของลูกค้าในฐานะผู้ประมวลผลข้อมูล",
                                 f"สอบถามหรือขอใช้สิทธิ์: {contact}"]},
        {"h": "ข้อมูลที่เราเก็บ", "ul": [
            "ข้อมูลบัญชี: ชื่อ อีเมล รหัสผ่านที่เข้ารหัสแบบทางเดียว (bcrypt) ภาษา แพ็กเกจ และการตั้งค่าบัญชี",
            "ข้อมูลการชำระเงิน: ชื่อ ที่อยู่ และเลขประจำตัวผู้เสียภาษีที่คุณให้สำหรับใบเสนอราคาและใบกำกับภาษี สลิปที่คุณอัปโหลด และรหัสลูกค้าของ Stripe เราไม่เก็บเลขบัตร การชำระด้วยบัตรทำผ่าน Stripe",
            "ข้อมูลแบรนด์: แบรนด์ เว็บไซต์ คำถาม คอนเทนต์ และรายงานที่คุณสร้างในระบบ รวมถึงข้อความที่คุณพิมพ์คุยกับผู้ช่วยในระบบ",
            "ข้อมูลติดต่อที่คุณให้เรา: เมื่อขอตรวจเว็บฟรี ขอให้โทรกลับ หรือแชตกับเรา เราเก็บชื่อ อีเมล เบอร์โทรหรือ LINE ID ข้อความ ความยินยอมที่คุณให้ และ IP ของคำขอ",
            "เข้าด้วย LINE: เมื่อคุณเข้าสู่ระบบหรือเปิดรายงานด้วย LINE เราได้รับรหัสผู้ใช้ LINE ชื่อที่แสดง รูปโปรไฟล์ และสถานะว่าเพิ่ม LINE Official Account ของเราเป็นเพื่อนหรือไม่ ใช้เพื่อเข้าระบบ ส่งสิ่งที่คุณขอ และตอบคำถาม เราไม่ได้รับรหัสผ่าน LINE และไม่อ่านแชตอื่นของคุณ",
            "รายชื่อลูกค้าของคุณ: ชื่อและอีเมลที่คุณอัปโหลดเพื่อส่งคำขอรีวิว พร้อมที่มาและวันที่ของความยินยอมที่คุณบันทึก",
            "ตัวแทนขาย: ข้อมูลตัวตน บัญชีธนาคาร และภาษีที่จำเป็นต่อการจ่ายค่าคอมมิชชัน เก็บแบบเข้ารหัสและแสดงแบบปิดบางส่วน",
            "บัญชีที่เชื่อมต่อ: เมื่อคุณเชื่อมเว็บ WordPress, Google Search Console, LINE Official Account หรือ (เมื่อเปิดให้ใช้) เพจ Facebook บัญชี Instagram และ Google Business Profile เราเก็บคีย์หรือโทเคนสำหรับเข้าถึงแบบเข้ารหัส",
            "ข้อมูลการใช้งาน: นับจำนวนการเปิดหน้าและการใช้ฟีเจอร์แบบไม่ระบุตัวตน ไม่เก็บ IP ข้อมูลเบราว์เซอร์ หรือข้อมูลติดต่อ",
        ]},
        {"h": "คุกกี้", "ul": [
            "session: ใช้คงสถานะการเข้าสู่ระบบ (จำเป็นต่อการใช้งาน)",
            "jr_lang: จำภาษาที่คุณเลือก (ไม่เกิน 365 วัน)",
            "jr_ref: จำว่าพาร์ตเนอร์หรือตัวแทนคนใดแนะนำคุณมา เพื่อคิดค่าแนะนำให้ถูกคน (ไม่เกิน 60 วัน)",
            "เราไม่ใช้คุกกี้โฆษณาหรือพิกเซลติดตามของบุคคลที่สาม",
        ]},
        {"h": "เราใช้ข้อมูลทำอะไร", "ul": [
            "ให้บริการตามที่คุณสมัคร: ตรวจว่าผู้ช่วย AI และเครื่องมือค้นหาพูดถึงแบรนด์ของคุณอย่างไร ร่างคอนเทนต์และโพสต์ โพสต์ลงช่องทางที่คุณเชื่อม และส่งรายงาน (ฐานสัญญา)",
            "ออกใบแจ้งหนี้และเก็บหลักฐานทางภาษี (ฐานหน้าที่ตามกฎหมาย)",
            "ตอบกลับและส่งข้อมูลติดตามที่คุณขอ ยกเลิกรับอีเมลได้ทุกฉบับจากลิงก์ในอีเมล (ฐานความยินยอม)",
            "รักษาความปลอดภัย ป้องกันการใช้งานในทางที่ผิด และแก้ปัญหาระบบ (ฐานประโยชน์โดยชอบด้วยกฎหมาย)",
        ]},
        {"h": "Facebook, Instagram และ Google Business Profile", "p": [
            "เมื่อคุณเชื่อมเพจ Facebook บัญชี Instagram แบบมืออาชีพ หรือ Google Business Profile เราใช้สิทธิ์ที่คุณอนุญาตเพียงเพื่อแสดงรายการเพจหรือโปรไฟล์ที่คุณดูแล โพสต์เฉพาะโพสต์ที่คุณอนุมัติในระบบ และอ่านลิงก์กับสถานะของโพสต์เหล่านั้น เราไม่อ่านข้อความส่วนตัว ไม่นำข้อมูลนี้ไปใช้โฆษณา และไม่ขายข้อมูลนี้",
            "การใช้และการส่งต่อข้อมูลที่ได้รับจาก Google API ของเจอ.AI เป็นไปตาม Google API Services User Data Policy รวมถึงข้อกำหนด Limited Use",
            "ยกเลิกการเชื่อมได้ทุกเมื่อในระบบ ในการตั้งค่า Facebook (การเชื่อมต่อธุรกิจ) หรือในหน้าสิทธิ์ของบัญชี Google เมื่อยกเลิก เราลบโทเคนที่เก็บไว้"]},
        {"h": "เราส่งข้อมูลให้ใคร", "p": ["เราส่งข้อมูลให้เฉพาะผู้ให้บริการที่ช่วยให้ระบบทำงาน และส่งเท่าที่แต่ละรายจำเป็นต้องใช้:"], "ul": [
            "ผู้ให้บริการโมเดล AI (เช่น OpenAI, Anthropic, Google Gemini และ Perplexity ทั้งโดยตรงและผ่านเกตเวย์ API) ได้รับคำถามของแบรนด์ ข้อความจากเว็บไซต์ และร่างคอนเทนต์ เพื่อสร้างคำตอบและคอนเทนต์ เราไม่ส่งรหัสผ่านหรือข้อมูลการชำระเงิน",
            "ผู้ให้บริการข้อมูลการค้นหา (เช่น SerpApi, Serper, Brave Search, Google PageSpeed) ได้รับคำค้นและที่อยู่เว็บไซต์",
            "Stripe สำหรับชำระด้วยบัตร ผู้ให้บริการอีเมลสำหรับส่งอีเมล ThaiBulkSMS สำหรับ SMS และ LINE สำหรับข้อความ LINE",
            "แพลตฟอร์มที่คุณเชื่อม (WordPress, Google, LINE, Meta) ได้รับคอนเทนต์ที่คุณเลือกเผยแพร่",
            "หน่วยงานรัฐ เมื่อกฎหมายไทยกำหนด",
            "เราไม่ขายข้อมูลส่วนบุคคล",
        ]},
        {"h": "การส่งข้อมูลไปต่างประเทศ", "p": ["ผู้ให้บริการบางรายข้างต้นประมวลผลข้อมูลนอกประเทศไทย (เช่น สหรัฐอเมริกา) เราเลือกผู้ให้บริการที่มีมาตรการรักษาความปลอดภัยและความเป็นส่วนตัวของตัวเอง และส่งเฉพาะข้อมูลที่งานนั้นต้องใช้"]},
        {"h": "เราเก็บข้อมูลนานแค่ไหน", "ul": [
            "ข้อมูลบัญชีและแบรนด์: ตลอดที่บัญชียังใช้งาน และลบภายใน 30 วันหลังได้รับคำขอลบ",
            "ใบกำกับภาษีและหลักฐานการชำระเงิน: ตามระยะเวลาที่กฎหมายภาษีและบัญชีของไทยกำหนด (โดยทั่วไป 5 ปี)",
            "ข้อมูลผู้สนใจที่ยังไม่ได้เป็นลูกค้า: จนกว่าจะยกเลิกรับข่าวสารหรือขอลบ",
            "ข้อมูลสำรอง: ถูกเขียนทับภายใน 30 วัน",
        ]},
        {"h": "ความปลอดภัย", "p": ["การรับส่งข้อมูลเข้ารหัสด้วย HTTPS รหัสผ่านเข้ารหัสแบบทางเดียว คีย์ โทเคน และข้อมูลบัญชีธนาคารของตัวแทนเข้ารหัสก่อนบันทึก และการเข้าดูบัญชีลูกค้าของพนักงานมีบันทึกทุกครั้ง"]},
        {"h": "สิทธิ์ของคุณ", "p": [f"ตามพระราชบัญญัติคุ้มครองข้อมูลส่วนบุคคล พ.ศ. 2562 คุณขอเข้าถึง ขอสำเนา แก้ไข ลบ ระงับการใช้ หรือโอนย้ายข้อมูล คัดค้านการประมวลผล และถอนความยินยอมได้ ติดต่อเราที่{contact} เราตอบภายใน 30 วัน และคุณร้องเรียนต่อสำนักงานคณะกรรมการคุ้มครองข้อมูลส่วนบุคคลได้",
                                     "วิธีขอลบข้อมูล: ดูหน้า /data-deletion"]},
        {"h": "การเปลี่ยนแปลงนโยบาย", "p": ["เมื่อแก้นโยบาย เราจะเปลี่ยนวันที่ด้านบนของหน้านี้ และแจ้งเจ้าของบัญชีทางอีเมลเมื่อมีการเปลี่ยนแปลงสำคัญ"]},
    ]


def _terms(s: dict, lang: str) -> list:
    who, contact = _who(s, lang), _contact(s, lang)
    if lang == "en":
        return [
            {"h": "About these terms", "p": [f"These terms apply to jerai.net and its services, operated by {who}. By creating an account or using the service you agree to them. If you use the service for a company, you confirm you may accept them for it."]},
            {"h": "The service", "p": ["JerAI helps businesses be found in web search and in AI assistants' answers: website checks, monitoring of AI answers, content drafts, posts to channels you connect, and reports. Features depend on your plan."]},
            {"h": "No guaranteed results", "p": ["Search engines and AI assistants decide their own answers and rankings. We do not guarantee any ranking, mention, citation, traffic or sales. Reports show what we measured at the time."]},
            {"h": "Your account", "ul": [
                "Give accurate information and keep your password secret. You are responsible for activity under your account.",
                "You may invite staff or let our agents manage the account for you; you remain responsible for what they do on your instructions.",
            ]},
            {"h": "Your content and connected accounts", "ul": [
                "You keep the rights to your content. You let us use it only to provide the service.",
                "AI-generated drafts may contain mistakes. Check facts, prices and claims before you publish. Posts go out only after approval in the app.",
                "When you connect Facebook, Instagram, Google, LINE or WordPress, you confirm you are allowed to manage those accounts, and you must follow those platforms' rules.",
                "You must have consent before uploading other people's contact details, for example for review requests.",
            ]},
            {"h": "Acceptable use", "p": ["Do not use the service for unlawful, misleading or infringing content, fake reviews, spam, or to attack or overload any system. We may suspend accounts that do."]},
            {"h": "Fees and payment", "ul": [
                "Prices are shown on the website or in your quote. Monthly plans renew until cancelled.",
                "Unless your quote says otherwise, fees already paid are not refunded. You can cancel before the next billing period.",
                "Tax invoices are issued to the details you provide.",
            ]},
            {"h": "Ending the service", "p": [f"You can stop at any time by contacting {contact}. We may end or suspend the service if you breach these terms or do not pay. After it ends, we delete your data as described in the Privacy Policy."]},
            {"h": "Liability", "p": ["The service is provided as available. To the extent the law allows, we are not liable for indirect or consequential loss, and our total liability is limited to the fees you paid us in the 12 months before the claim."]},
            {"h": "Changes and law", "p": ["We may update these terms and will change the date at the top of this page; continuing to use the service means you accept the update. Thai law governs these terms, and Thai courts have jurisdiction."]},
            {"h": "Contact", "p": [contact[0].upper() + contact[1:] + "."]},
        ]
    return [
        {"h": "เกี่ยวกับข้อกำหนดนี้", "p": [f"ข้อกำหนดนี้ใช้กับเว็บไซต์ jerai.net และบริการทั้งหมดของเจอ.AI ซึ่งดำเนินการโดย {who} การสมัครหรือใช้บริการถือว่าคุณยอมรับข้อกำหนดนี้ หากใช้ในนามบริษัท คุณยืนยันว่ามีอำนาจยอมรับแทนบริษัท"]},
        {"h": "บริการของเรา", "p": ["เจอ.AI ช่วยให้ธุรกิจถูกค้นพบในการค้นเว็บและในคำตอบของผู้ช่วย AI ด้วยการตรวจเว็บไซต์ ติดตามคำตอบของ AI ร่างคอนเทนต์ โพสต์ลงช่องทางที่คุณเชื่อม และส่งรายงาน ฟีเจอร์ที่ใช้ได้ขึ้นกับแพ็กเกจของคุณ"]},
        {"h": "ไม่รับประกันผลลัพธ์", "p": ["เครื่องมือค้นหาและผู้ช่วย AI ตัดสินคำตอบและอันดับเอง เราไม่รับประกันอันดับ การถูกพูดถึง การถูกอ้างอิง ยอดผู้เข้าชม หรือยอดขาย รายงานแสดงสิ่งที่เราวัดได้ ณ เวลาที่วัด"]},
        {"h": "บัญชีของคุณ", "ul": [
            "ให้ข้อมูลที่ถูกต้อง และเก็บรหัสผ่านเป็นความลับ คุณรับผิดชอบการใช้งานภายใต้บัญชีของคุณ",
            "คุณเชิญพนักงานหรือให้ตัวแทนของเราดูแลบัญชีแทนได้ และยังคงรับผิดชอบสิ่งที่ทำตามคำสั่งของคุณ",
        ]},
        {"h": "คอนเทนต์และบัญชีที่เชื่อมต่อ", "ul": [
            "คอนเทนต์ยังเป็นสิทธิ์ของคุณ คุณอนุญาตให้เราใช้เพียงเพื่อให้บริการ",
            "ร่างที่ AI สร้างอาจผิดพลาด โปรดตรวจข้อเท็จจริง ราคา และคำกล่าวอ้างก่อนเผยแพร่ ระบบโพสต์เฉพาะโพสต์ที่ได้รับอนุมัติในระบบแล้ว",
            "เมื่อเชื่อม Facebook, Instagram, Google, LINE หรือ WordPress คุณยืนยันว่ามีสิทธิ์ดูแลบัญชีเหล่านั้น และต้องปฏิบัติตามกฎของแพลตฟอร์มนั้น",
            "ก่อนอัปโหลดข้อมูลติดต่อของผู้อื่น เช่น เพื่อส่งคำขอรีวิว คุณต้องได้รับความยินยอมจากเจ้าของข้อมูลแล้ว",
        ]},
        {"h": "การใช้งานที่ไม่อนุญาต", "p": ["ห้ามใช้บริการกับคอนเทนต์ที่ผิดกฎหมาย หลอกลวง หรือละเมิดสิทธิ์ผู้อื่น รีวิวปลอม สแปม หรือการโจมตีหรือทำให้ระบบใดทำงานหนักเกินไป เราระงับบัญชีที่ฝ่าฝืนได้"]},
        {"h": "ค่าบริการ", "ul": [
            "ราคาเป็นไปตามที่แสดงบนเว็บไซต์หรือในใบเสนอราคา แพ็กเกจรายเดือนต่ออายุจนกว่าจะยกเลิก",
            "เว้นแต่ใบเสนอราคาระบุไว้เป็นอย่างอื่น ค่าบริการที่ชำระแล้วไม่คืน คุณยกเลิกได้ก่อนรอบบิลถัดไป",
            "ใบกำกับภาษีออกตามข้อมูลที่คุณให้",
        ]},
        {"h": "การเลิกใช้บริการ", "p": [f"คุณเลิกใช้ได้ทุกเมื่อโดยติดต่อ{contact} เรายุติหรือระงับบริการได้หากคุณฝ่าฝืนข้อกำหนดนี้หรือไม่ชำระค่าบริการ หลังเลิกใช้ เราลบข้อมูลตามที่ระบุในนโยบายความเป็นส่วนตัว"]},
        {"h": "ความรับผิด", "p": ["เราให้บริการตามสภาพที่มี เท่าที่กฎหมายอนุญาต เราไม่รับผิดต่อความเสียหายทางอ้อมหรือความเสียหายสืบเนื่อง และความรับผิดรวมของเราไม่เกินค่าบริการที่คุณชำระให้เราในช่วง 12 เดือนก่อนเกิดข้อเรียกร้อง"]},
        {"h": "การแก้ไขข้อกำหนดและกฎหมายที่ใช้", "p": ["เราอาจแก้ไขข้อกำหนดนี้และจะเปลี่ยนวันที่ด้านบนของหน้า การใช้บริการต่อถือว่ายอมรับฉบับใหม่ ข้อกำหนดนี้อยู่ภายใต้กฎหมายไทย และให้ศาลไทยมีอำนาจพิจารณา"]},
        {"h": "ติดต่อเรา", "p": [contact]},
    ]


def _deletion(s: dict, lang: str) -> list:
    contact = _contact(s, lang)
    if lang == "en":
        return [
            {"h": "Ask us to delete your data", "p": [f"Send a request to {contact} with the subject \"Data deletion request\", from the email on your account if you have one. Tell us your account email or the brand's website, and whether you want everything deleted or only some data."],
             "ul": ["We confirm the request within 7 days and complete it within 30 days.",
                    "We delete your account, brands, content, reports, contacts and stored tokens. Tax invoices and payment records are kept only as long as Thai law requires.",
                    "Data in backups is overwritten within 30 days."]},
            {"h": "Delete a brand yourself", "p": ["In the app, open the brand and press \"Delete brand\". Its questions, content, reports and review contacts are deleted with it. If our agent manages your account, send the request above instead."]},
            {"h": "If you connected Facebook or Instagram", "ul": [
                "Disconnect in the app, or in Facebook: Settings & privacy → Settings → Business integrations → remove JerAI.",
                "When the connection is removed we delete the Facebook and Instagram tokens we stored. To delete the rest of your data too, send the request above.",
            ]},
            {"h": "If you connected Google Business Profile", "ul": [
                "Disconnect in the app, or remove JerAI at myaccount.google.com/permissions.",
                "We delete the stored Google tokens. To delete the rest of your data too, send the request above.",
            ]},
            {"h": "Stop emails without deleting", "p": ["Every email we send has an unsubscribe link. It works at once and does not need an account."]},
        ]
    return [
        {"h": "ขอให้เราลบข้อมูล", "p": [f"ส่งคำขอมาที่{contact} หัวเรื่อง \"ขอลบข้อมูล\" (ถ้ามีบัญชี ส่งจากอีเมลของบัญชีนั้น) ระบุอีเมลบัญชีหรือเว็บไซต์ของแบรนด์ และบอกว่าต้องการลบทั้งหมดหรือบางส่วน"],
         "ul": ["เรายืนยันรับคำขอภายใน 7 วัน และลบเสร็จภายใน 30 วัน",
                "เราลบบัญชี แบรนด์ คอนเทนต์ รายงาน รายชื่อติดต่อ และโทเคนที่เก็บไว้ ส่วนใบกำกับภาษีและหลักฐานการชำระเงินเก็บไว้เท่าที่กฎหมายไทยกำหนดเท่านั้น",
                "ข้อมูลในไฟล์สำรองถูกเขียนทับภายใน 30 วัน"]},
        {"h": "ลบแบรนด์ด้วยตัวเอง", "p": ["ในระบบ เปิดหน้าแบรนด์แล้วกดปุ่ม \"ลบแบรนด์\" คำถาม คอนเทนต์ รายงาน และรายชื่อสำหรับขอรีวิวของแบรนด์นั้นถูกลบไปด้วย ถ้าตัวแทนของเราดูแลบัญชีให้คุณ ให้ส่งคำขอตามด้านบนแทน"]},
        {"h": "ถ้าคุณเชื่อม Facebook หรือ Instagram", "ul": [
            "ยกเลิกการเชื่อมในระบบ หรือใน Facebook: การตั้งค่าและความเป็นส่วนตัว → การตั้งค่า → การเชื่อมต่อธุรกิจ → ลบ เจอ.AI",
            "เมื่อยกเลิกการเชื่อม เราลบโทเคน Facebook และ Instagram ที่เก็บไว้ หากต้องการลบข้อมูลอื่นด้วย ให้ส่งคำขอตามด้านบน",
        ]},
        {"h": "ถ้าคุณเชื่อม Google Business Profile", "ul": [
            "ยกเลิกการเชื่อมในระบบ หรือลบ เจอ.AI ที่ myaccount.google.com/permissions",
            "เราลบโทเคน Google ที่เก็บไว้ หากต้องการลบข้อมูลอื่นด้วย ให้ส่งคำขอตามด้านบน",
        ]},
        {"h": "หยุดรับอีเมลโดยไม่ลบข้อมูล", "p": ["อีเมลทุกฉบับของเรามีลิงก์ยกเลิกรับ กดแล้วมีผลทันที ไม่ต้องมีบัญชี"]},
    ]


BUILD = {"privacy": _privacy, "terms": _terms, "data-deletion": _deletion}


def sections(page: str, lang: str = "th") -> list:
    return BUILD[page](accounting.seller(), lang)


def _page(request: Request, page: str):
    from .main import templates
    from . import landing_i18n as L
    lang = request.query_params.get("lang")
    lang = lang if lang in LANGS else "th"
    base = str(request.base_url).rstrip("/")
    try:
        from .marketing_web import public_base
        base = public_base(request)
    except Exception:
        pass
    path = "/" + page
    ctx = {"preview": False, "lang": lang, "page": page, "title": TITLES[page][lang], "effective": EFFECTIVE[lang],
           "sections": sections(page, lang), "titles": TITLES, "pages": PAGES,
           "canonical": base + path + ("?lang=en" if lang == "en" else ""),
           "other": {"href": path + ("" if lang == "en" else "?lang=en"), "label": "ภาษาไทย" if lang == "en" else "English"},
           "no_lang": True,
           "home_langs": [{"name": L.NAMES[c], "href": "/?lang=th" if c == "th" else L.PATHS[c],
                           "hreflang": L.HTML_LANG[c], "current": c == "th"} for c in L.LANGS]}
    resp = templates.TemplateResponse(request, "mk/legal.html", ctx)
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@router.get("/privacy")
def privacy(request: Request):
    return _page(request, "privacy")


@router.get("/terms")
def terms(request: Request):
    return _page(request, "terms")


@router.get("/data-deletion")
def data_deletion(request: Request):
    return _page(request, "data-deletion")
