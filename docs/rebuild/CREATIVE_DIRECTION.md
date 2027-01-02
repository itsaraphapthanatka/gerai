# CREATIVE_DIRECTION — ภาษาภาพ "จุดที่ถูกเจอ" (หน้าแรก + หน้าตัวแทน)

ที่มา: วิเคราะห์ prompt 10 ชุดจาก [awesome-frontend-prompts](https://github.com/ohmiler/awesome-frontend-prompts) (ohmiler, ธ.ค. 2026) แล้วดึงเฉพาะ "วิธีคิด" มาใช้กับแบรนด์เดิมของเจอ.AI — ไม่เปลี่ยนสี ฟอนต์ ทรงปุ่ม ไม่เพิ่มไลบรารี (ดู `UI_SYSTEM.md`)
ติดตั้งเป็น skill ไว้ที่ `~/.claude/skills/awesome-frontend-prompts` (ต้นฉบับ 10 ชุด + ภาพ)

## 1. ข้อดีของ prompt ทั้ง 10 ชุด และสิ่งที่ยืมมา

| # | ชุด | สไตล์ | ข้อดีที่โดดเด่น | ยืมมาใช้กับเจอ.AI |
|---|---|---|---|---|
| 01 | VOID (หูฟัง) | Cinematic luxury | ตัวอักษรใหญ่ "ซ่อนหลัง" สินค้า · ลำดับเลื่อนแบบย้อนกลับได้ · เก็บค่าที่เลือกไว้เมื่อเลื่อนกลับ | ชื่อแบรนด์ขนาดโปสเตอร์เหนือหัวเรื่อง · ภาพเปลี่ยนรูปทรงตามการเลื่อนและย้อนกลับได้ |
| 02 | FORMA (สตูดิโอ) | Swiss editorial | รูปทรงสีเดียวที่ "ตามเมาส์" · ตัดขอบตัวอักษรตั้งใจ · ห้าม card grid และเงา · สลับขั้วสีเป็นช่วง ๆ | **จุดส้มในโลโก้เป็นตัวเดินเรื่อง** · เลิกการ์ดกระจก ใช้เส้นบางและแถวดัชนี · ช่วง "กระดาษ" สลับขั้วสี |
| 03 | ORBITAL (อวกาศ) | Sci-fi interface | ติดป้าย "ข้อมูลจำลอง" ชัด · เสียงเปิดเมื่อขอเท่านั้น · การเลื่อนหน้าปกติยังใช้ได้รอบวัตถุ | ตัวอย่างรายงานติดป้าย "ตัวอย่างสาธิต" (กฎเดิม) · การเลื่อนไม่ถูกยึด |
| 04 | BRUT. (สตรีทแวร์) | Neo-brutalism | สลับสีพื้นทั้งส่วนอย่างฉับพลันแต่ราคาและปุ่มยังอ่านได้ · ปุ่ม gravity/reset | สลับดำ → กระดาษ → ดำ → ส้มเต็มจอ · ปุ่ม "หยุดภาพเคลื่อนไหว" |
| 05 | AETHER (สกินแคร์) | Organic minimalism | พื้นผิวน้ำตอบสนองนิ้ว/เมาส์ · ห้ามอ้างทางการแพทย์ · ภาพช้า | จุดถูกเมาส์ผลักเบา ๆ · ไม่มีคำสัญญาผลลัพธ์ (กฎเดิม) |
| 06 | VELOCITY (รถ) | Motorsport | เปิดไฟสตูดิโอทีละดวงตามการเลื่อน · ตัวเลขขนาดยักษ์ · เส้นวัดระยะ | ตัวเลข 1 2 3 ขนาดยักษ์บน "ไม้บรรทัด" ของช่วง 3 ขั้น |
| 07 | NOCTURNE (เรียวกัง) | Japanese minimalism | พื้นที่ว่างกำหนดจังหวะ · สี่ช่วงเวลาของสถานที่เดียว · จำตัวเลือกเมื่อกลับมา | ฉากละหนึ่งจอ หนึ่งประโยค · ไม่ยัดเนื้อหา |
| 08 | FREQUENCY (เทศกาล) | Experimental audio | ทางเข้าสองแบบเท่ากัน (มีเสียง/เงียบ) · ห้ามกะพริบ · โหมดเงียบยังมีการเคลื่อนไหวเบา ๆ | ลดการเคลื่อนไหว = ภาพนิ่งตามฉาก · ไม่มีการกะพริบ · ไม่มี WebGL = หน้ายังครบ |
| 09 | STRATA (สถาปนิก) | Architectural editorial | ไม้บรรทัดและพิกัดกลายเป็นเมนู · เลื่อนแนวตั้งตามปกติบนมือถือ · กลับมาที่เดิมเมื่อปิดรายละเอียด | เส้นบางคั่นทุกส่วน · มือถือเป็นการเลื่อนแนวตั้งธรรมดา |
| 10 | SYNAPSE (แล็บ AI) | Generative design | อนุภาคหลายหมื่นจุดคำนวณตำแหน่งเป้าหมายล่วงหน้าแล้วค่อย ๆ แปลงรูป (7 รูปทรง) · ลดคุณภาพตามเครื่อง · ห้าม gradient blob และการ์ดซ้ำ | **หัวใจของงานนี้:** จุด 17,000 จุด (มือถือ 7,000) แปลงเป็น 4 รูปทรง: คำว่า "เจอ" → กระจาย → หน้าเว็บที่มีช่องว่าง → เป้า |

สรุปสูตรร่วมของทั้ง 10 ชุด (ใช้เขียน prompt ต่อไป): ชื่อแบรนด์ + สแต็ก 1 ประโยค · สี 3–5 ค่า hex มีหน้าที่ · **วัตถุหลักหนึ่งชิ้น** ที่ตอบสนองเมาส์และการเลื่อน · ลำดับการเลื่อนเป็นรายการกริยา · ปิดด้วยงานที่ใช้ได้จริงและข้อห้ามชัดเจน

## 2. ความคิดหลัก: "จุดที่ถูกเจอ"

จุดส้มในโลโก้ เจอ.AI คือ "ธุรกิจหนึ่งเจ้าท่ามกลางจุดนับพัน" — ทั้งหน้าเล่าว่าจุดนั้นถูก AI หาเจอได้อย่างไร

| ฉาก | รูปทรงของจุด | ข้อความ |
|---|---|---|
| เปิด | คำว่า "เจอ" ขนาดโปสเตอร์ + จุดส้ม | หัวเรื่องเดิม + ช่องตรวจเว็บ (บรรทัดเดียว เส้นใต้) |
| 1 | กระจายเป็นกลุ่มเมฆ (จุดส้มหายไปในฝูง) | AI ไม่ได้รู้จักคุณ มันรู้เท่าที่เว็บไซต์ของคุณบอก |
| 2 | หน้าเว็บ มีบรรทัดหนึ่งเป็นส้ม = ช่องว่างที่ต้องแก้ | ปัญหามักเป็นเรื่องเล็กที่มองไม่เห็น |
| 3 | เป้า จุดส้มอยู่กลาง | เราชี้ให้ดู พร้อมหลักฐาน |
| กระดาษ | (สลับขั้วสี) | ตรวจฟรีใน 3 ขั้น · ข้อเท็จจริง · ตัวอย่างรายงาน |
| ดำ | เส้นบาง | ขอบเขต (บัญชีสองคอลัมน์) · 3 ทาง (แถวดัชนี) · ขั้นตอน · FAQ |
| ปิด | จุดส้มขยายเต็มจอ (scroll-driven, CSS ล้วน) | ชวนตรวจอีกครั้ง + ภาพคน |

หน้าตัวแทน (`/s/<slug>`): ฉากเปิดเป็น **รูปตัวแทน** ล้อมด้วยรัศมีจุด (= ตัวแทนคือคนที่พาธุรกิจไปถูกเจอ) แล้วใช้ฉาก 1–3 และช่วงกระดาษชุดเดียวกับหน้าแรก · ไม่มีรูป = วงตัวอักษรสีส้ม (ไม่ใช้รูปคนอื่น)

## 3. Prompt ฉบับเจอ.AI (ภาษาเดียวกับคอลเลกชัน ใช้สั่งงานซ้ำได้)

### 3.1 หน้าแรก — JORAI · "The found dot"

```text
Build the landing page for เจอ.AI, a Thai service that checks whether AI assistants can find and recommend a business from its website. Plain WebGL points (no libraries), CSS scroll-driven animation and the existing design tokens: ink #0a0a0a, paper #f1ede6, one accent #ff5530, Taviraj light serif for headings, Anuphan for text, capsule buttons. Thai first; the copy already exists and must not change.

Make the orange dot of the logo the protagonist. Open with the word "เจอ" drawn from thousands of warm-white points at poster size, the orange dot standing in for the logo mark, the headline and a single-line underlined URL field beneath a hairline. Let pointer movement gently repel nearby points. Then scroll through three full-height scenes with one sentence each, morphing the same points reversibly: scatter into a cloud where the orange dot disappears, reassemble into a web page whose one orange line is the missing information, then into a target with the dot at its centre. Never hijack native scrolling.

Invert to warm paper for the three free steps on a ruler with giant serif numerals and the service facts; keep the sample report labelled as a demo. Return to ink for a two-column ledger of what is and is not checked, an index of three next steps where the dot slides in on hover, the five-step timeline and the FAQ as hairline rows. Avoid card grids, glass and glow. Close by growing the dot into a full-bleed orange section with the URL field and the photograph of a person.

Provide a pause control, a reduced-motion variant with static scenes, and a complete page when WebGL is unavailable. No ranking promises, no invented numbers, no competitor names.
```

### 3.2 หน้าตัวแทน — "The one who finds you"

```text
Build the personal sale page for an independent เจอ.AI sales agent using the same tokens, point stage and scenes as the home page. Open with the agent's approved photograph (or an orange monogram when none exists) ringed by a halo of points that tightens toward the picture, the agent's name set in light serif across the photo's lower edge, the standard headline, the URL field, LINE and call buttons and an "ask the AI assistant" button. Reuse the three story scenes and the paper section unchanged. Add an "about the agent" spread: bio in light serif on the left, four numbered hairline rows on the right. Close with the full-bleed orange dot and the mandatory independent-agent disclosure. Keep the floating assistant chat, the owner preview banner and the three templates (clean, story, bold) working.
```

## 4. ไฟล์

| ไฟล์ | หน้าที่ |
|---|---|
| `app/templates/mk/_jx_styles.html` | สไตล์ทั้งหมดของภาษาภาพนี้ (`.jx-*`) |
| `app/templates/mk/_jx_stage.html` | เวทีจุด: WebGL เขียนเอง ~90 บรรทัด · 4 รูปทรงคำนวณล่วงหน้า · หยุดเมื่อพ้นจอ/สลับแท็บ/กดหยุด |
| `app/templates/mk/_jx_story.html` | ฉาก 1–3 (ข้อความเดิม คำแปลเดิมใช้ได้) |
| `app/templates/mk/_home_value.html` | ช่วงกระดาษ 3 ขั้น + ข้อเท็จจริง (ใช้ร่วมสองหน้า) |
| `app/templates/mk/home.html`, `sale_page.html` | ประกอบหน้า |

## 5. ตรวจแล้ว (17 ธ.ค. 2026, เครื่อง local, ข้อมูลสมมติ)

- 1440×900 และ 390×844: ไม่ล้นจอ · ไทย/อังกฤษ · หน้าตัวแทนทั้งมีรูปและไม่มีรูป
- 60 fps บน Chrome ในเครื่องนี้ · ไม่มี error ใน console · ปุ่มหยุด/เล่นต่อทำงาน
- `prefers-reduced-motion`: ภาพนิ่งตามฉาก · ไม่มี WebGL: หน้าครบ คำว่า "เจอ" เป็นตัวอักษรธรรมดา
- เทสต์: mk, agents, landing, i18n, app_i18n, report, snapshot, release_regression, qa_release, self_site, marketing, security, partners, agent_rollout, service_pages ผ่าน
- **ยังไม่ได้ตรวจ:** Safari/iOS จริง (scroll-driven animation ของส่วนปิดท้ายใช้ได้เฉพาะเบราว์เซอร์ที่รองรับ `animation-timeline`; ที่อื่นเห็นส้มเต็มจอทันที) · screen reader · แซนด์บ็อกซ์
