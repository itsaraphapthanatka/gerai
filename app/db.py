"""Data layer — SQLite (ดีฟอลต์) หรือ Postgres (เมื่อตั้ง DATABASE_URL).

ตั้ง  DATABASE_URL=postgresql://user:pass@host:5433/dbname  เพื่อใช้ Postgres
ไม่ตั้ง = ใช้ SQLite ไฟล์ GEO_DB_PATH เหมือนเดิม
รองรับทั้งสองด้วย: RETURNING id (SQLite 3.35+ รองรับ), placeholder ?→%s, row แบบ dict
"""
from __future__ import annotations
import os
import datetime
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
IS_PG = DATABASE_URL.startswith("postgres")
DB_PATH = os.getenv("GEO_DB_PATH") or str(Path(__file__).resolve().parents[1] / "geo_platform.db")

if IS_PG:
    import psycopg
    from psycopg.rows import dict_row

_PK = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"


def _tables() -> list[str]:
    return [
        f"""CREATE TABLE IF NOT EXISTS tenants (
            id {_PK},
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            name TEXT,
            is_admin INTEGER NOT NULL DEFAULT 0,
            plan TEXT NOT NULL DEFAULT 'free',
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS brands (
            id {_PK},
            tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            domain TEXT NOT NULL,
            market TEXT,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS target_questions (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            question TEXT NOT NULL,
            lang TEXT DEFAULT 'th'
        )""",
        f"""CREATE TABLE IF NOT EXISTS monitoring_runs (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL DEFAULT 'running',
            questions_total INTEGER DEFAULT 0,
            brand_hits INTEGER DEFAULT 0,
            share_of_voice REAL
        )""",
        f"""CREATE TABLE IF NOT EXISTS run_results (
            id {_PK},
            run_id INTEGER NOT NULL REFERENCES monitoring_runs(id) ON DELETE CASCADE,
            question_id INTEGER REFERENCES target_questions(id) ON DELETE SET NULL,
            question TEXT NOT NULL,
            brand_present INTEGER NOT NULL DEFAULT 0,
            position INTEGER,
            top_domains TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS health_checks (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            checked_at TEXT NOT NULL,
            ok INTEGER NOT NULL DEFAULT 0,
            n_fail INTEGER NOT NULL DEFAULT 0,
            n_warn INTEGER NOT NULL DEFAULT 0,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS ai_visibility (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            checked_at TEXT NOT NULL,
            asked INTEGER NOT NULL DEFAULT 0,
            cited INTEGER NOT NULL DEFAULT 0,
            named INTEGER NOT NULL DEFAULT 0,
            rate INTEGER,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS gsc_snapshots (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            synced_at TEXT NOT NULL,
            linked INTEGER NOT NULL DEFAULT 0,
            indexed INTEGER NOT NULL DEFAULT 0,
            total INTEGER NOT NULL DEFAULT 0,
            clicks INTEGER NOT NULL DEFAULT 0,
            impressions INTEGER NOT NULL DEFAULT 0,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS pagespeed_scans (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            checked_at TEXT NOT NULL,
            perf_mobile INTEGER,
            perf_desktop INTEGER,
            seo_mobile INTEGER,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS ai_serp_checks (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            checked_at TEXT NOT NULL,
            asked INTEGER NOT NULL DEFAULT 0,
            overview_shown INTEGER NOT NULL DEFAULT 0,
            overview_hit INTEGER NOT NULL DEFAULT 0,
            mode_hit INTEGER NOT NULL DEFAULT 0,
            searches INTEGER NOT NULL DEFAULT 0,
            report TEXT
        )""",
        # ลิงก์ที่ AI อ้างอิง 1 แถวต่อ 1 ลิงก์ (app/citation_types.py) — ประเภทจัดตอนอ่าน ไม่เก็บ
        # เพื่อให้แก้คู่แข่ง/เพจโซเชียล/ประเภทโดเมนแล้วรายงานย้อนหลังเปลี่ยนตาม
        f"""CREATE TABLE IF NOT EXISTS citations (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            source TEXT NOT NULL,
            engine TEXT NOT NULL,
            question_id INTEGER,
            question TEXT,
            checked_at TEXT NOT NULL,
            url TEXT NOT NULL,
            host TEXT NOT NULL
        )""",
        # ประเภทของโดเมน ใช้ร่วมทุกแบรนด์ · source = llm | admin
        """CREATE TABLE IF NOT EXISTS host_types (
            host TEXT PRIMARY KEY,
            type TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # การ์ดรูปแบบการเขียนของหน้าที่ AI อ้าง (เดือนละครั้งต่อแบรนด์) · cards = JSON ลักษณะ+ตัวเลข ไม่มีข้อความต้นฉบับ
        f"""CREATE TABLE IF NOT EXISTS pattern_cards (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            cards TEXT NOT NULL
        )""",
        # โพสต์นอกเว็บของแบรนด์ลูกค้า (ระยะ 4) · status ready → posted (มี post_url) / skipped
        f"""CREATE TABLE IF NOT EXISTS offsite_posts (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            channel TEXT NOT NULL,
            question TEXT,
            text TEXT NOT NULL,
            link TEXT,
            source TEXT,
            status TEXT NOT NULL DEFAULT 'ready',
            due_at TEXT,
            created_at TEXT NOT NULL,
            posted_at TEXT,
            post_url TEXT
        )""",
        # คลังภาพแบรนด์ (app/brand_art.py): source = รูปจริงต้นทาง · queued → making → review → approved / rejected / failed
        f"""CREATE TABLE IF NOT EXISTS brand_art (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            recipe TEXT NOT NULL,
            status TEXT NOT NULL,
            source_id INTEGER,
            name TEXT,
            origin TEXT,
            page_url TEXT,
            file TEXT,
            tone TEXT,
            cost_usd REAL,
            error TEXT,
            made_by TEXT,
            reviewed_by TEXT,
            created_at TEXT NOT NULL
        )""",
        # บัญชีโซเชียลที่ลูกค้าเชื่อมให้ระบบโพสต์แทน (app/social_connect.py) · token เข้ารหัส · status active / expired
        f"""CREATE TABLE IF NOT EXISTS brand_channels (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            channel TEXT NOT NULL,
            account_id TEXT NOT NULL,
            account_name TEXT,
            token_enc TEXT NOT NULL,
            extra TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            last_error TEXT,
            connected_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # ตัวเลือกเพจ/โปรไฟล์ที่ได้จาก OAuth รอเจ้าของเลือก (เข้ารหัส · ใช้ครั้งเดียว · อายุสั้น)
        f"""CREATE TABLE IF NOT EXISTS channel_pending (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            data_enc TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""",
        # ลิงก์เชื่อมเพจที่ส่งให้ลูกค้ากดเอง (ไม่ต้องล็อกอิน) · เก็บแฮชของรหัส + รหัสเข้ารหัสไว้แสดงซ้ำ · หมดอายุ/ยกเลิกได้
        f"""CREATE TABLE IF NOT EXISTS connect_links (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            token_enc TEXT NOT NULL,
            created_by TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            sent_at TEXT,
            sent_via TEXT,
            sent_count INTEGER DEFAULT 0,
            opened_at TEXT,
            used_at TEXT,
            used_note TEXT,
            revoked_at TEXT
        )""",
        # LINE ของลูกค้าที่ผูกกับแบรนด์ (app/brand_line.py) · รับข้อความอย่างเดียว ไม่ใช่สิทธิ์เข้าระบบ (ดู tenant_lines)
        f"""CREATE TABLE IF NOT EXISTS brand_lines (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            line_user_id TEXT NOT NULL,
            display_name TEXT,
            via TEXT,
            created_at TEXT NOT NULL,
            welcomed_at TEXT,
            UNIQUE (brand_id, line_user_id)
        )""",
        # ลิงก์ผูก LINE ล่าสุดของแบรนด์ (แบรนด์ละลิงก์ · สร้างใหม่ = ทับของเก่า)
        """CREATE TABLE IF NOT EXISTS brand_line_links (
            brand_id INTEGER PRIMARY KEY REFERENCES brands(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            token_enc TEXT NOT NULL,
            created_by TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            opened_at TEXT
        )""",
        # รายชื่อลูกค้าของแบรนด์ที่ยินยอมรับข้อความ (ระยะ 5 ขอรีวิว) · status pending → sent / unsubscribed
        f"""CREATE TABLE IF NOT EXISTS review_contacts (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            name TEXT,
            email TEXT NOT NULL,
            consent_source TEXT NOT NULL,
            consent_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            token TEXT NOT NULL UNIQUE,
            sent_at TEXT,
            error TEXT,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS chat_messages (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS email_campaigns (
            id {_PK},
            name TEXT NOT NULL,
            subject TEXT NOT NULL,
            body_md TEXT NOT NULL,
            audience TEXT NOT NULL DEFAULT 'all',
            schedule TEXT NOT NULL DEFAULT 'monthly',
            attach_report INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            next_at TEXT,
            last_sent_at TEXT,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS email_log (
            id {_PK},
            campaign_id INTEGER REFERENCES email_campaigns(id) ON DELETE SET NULL,
            tenant_id INTEGER,
            to_email TEXT NOT NULL,
            brand_id INTEGER,
            sent_at TEXT NOT NULL,
            ok INTEGER NOT NULL DEFAULT 0,
            error TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS autopilot_runs (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            ok INTEGER NOT NULL DEFAULT 0,
            summary TEXT,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS leads (
            id {_PK},
            created_at TEXT NOT NULL,
            updated_at TEXT,
            site_url TEXT NOT NULL,
            domain TEXT NOT NULL,
            name TEXT,
            email TEXT,
            contact TEXT,
            consent INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'audit',
            status TEXT NOT NULL DEFAULT 'new',
            score INTEGER,
            audit_json TEXT,
            audit_at TEXT,
            token TEXT,
            notes TEXT,
            ip TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS decisions (
            id {_PK},
            created_at TEXT NOT NULL,
            agent TEXT NOT NULL,
            kind TEXT NOT NULL,
            lead_id INTEGER,
            brand_id INTEGER,
            title TEXT NOT NULL,
            proposal TEXT,
            payload_json TEXT,
            status TEXT NOT NULL DEFAULT 'proposed',
            decided_at TEXT,
            decided_by TEXT,
            result TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS lead_events (
            id {_PK},
            lead_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            note TEXT,
            actor TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS quotes (
            id {_PK},
            created_at TEXT NOT NULL,
            lead_id INTEGER NOT NULL,
            number TEXT NOT NULL,
            token TEXT NOT NULL,
            package TEXT NOT NULL,
            price INTEGER NOT NULL,
            discount_pct REAL NOT NULL DEFAULT 0,
            net INTEGER NOT NULL,
            setup INTEGER NOT NULL DEFAULT 0,
            setup_price INTEGER NOT NULL DEFAULT 0,
            first_total INTEGER NOT NULL,
            valid_until TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            sent_at TEXT,
            viewed_at TEXT,
            accepted_at TEXT,
            accepted_name TEXT,
            accepted_ip TEXT,
            claimed_at TEXT,
            slip_path TEXT,
            paid_at TEXT,
            tenant_id INTEGER,
            brand_id INTEGER,
            decision_id INTEGER,
            notes TEXT,
            created_by TEXT,
            stripe_session_id TEXT,
            stripe_customer_id TEXT,
            stripe_subscription_id TEXT,
            paid_via TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS stripe_invoices (
            id {_PK},
            created_at TEXT NOT NULL,
            quote_id INTEGER,
            tenant_id INTEGER,
            invoice_id TEXT UNIQUE,
            number TEXT,
            amount INTEGER,
            status TEXT,
            hosted_url TEXT,
            pdf_url TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS inbox_messages (
            id {_PK},
            received_at TEXT NOT NULL,
            message_id TEXT UNIQUE,
            from_addr TEXT,
            subject TEXT,
            body TEXT,
            lead_id INTEGER,
            category TEXT,
            action TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS partners (
            id {_PK},
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'prospect',
            kind TEXT,
            name TEXT,
            company TEXT,
            email TEXT,
            phone TEXT,
            website TEXT,
            domain TEXT,
            clients TEXT,
            code TEXT UNIQUE,
            token TEXT NOT NULL,
            source TEXT,
            touches INTEGER NOT NULL DEFAULT 0,
            last_contacted_at TEXT,
            replied_at TEXT,
            applied_at TEXT,
            activated_at TEXT,
            payout TEXT,
            notes TEXT
        )""",
        # ต้องอยู่หลังตาราง partners (Postgres ตรวจ REFERENCES ตอน CREATE) — ตัวแทนที่เจ้าของแบรนด์ให้สิทธิ์ดูแล (ระยะ 6) · revoked_at = ถอนแล้ว
        f"""CREATE TABLE IF NOT EXISTS brand_partners (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            partner_id INTEGER NOT NULL REFERENCES partners(id) ON DELETE CASCADE,
            granted_at TEXT NOT NULL,
            revoked_at TEXT
        )""",
        # ทุกการกระทำของตัวแทนบนแบรนด์ลูกค้า — เจ้าของแบรนด์ดูย้อนหลังได้
        f"""CREATE TABLE IF NOT EXISTS partner_actions (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            partner_id INTEGER NOT NULL REFERENCES partners(id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS partner_commissions (
            id {_PK},
            created_at TEXT NOT NULL,
            partner_id INTEGER NOT NULL,
            lead_id INTEGER,
            quote_id INTEGER,
            receipt_id INTEGER UNIQUE,
            base REAL NOT NULL DEFAULT 0,
            pct REAL NOT NULL DEFAULT 0,
            amount REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            eligible_at TEXT,
            paid_at TEXT,
            note TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS sales_chats (
            id {_PK},
            created_at TEXT NOT NULL,
            channel TEXT NOT NULL,
            user_ref TEXT,
            lead_id INTEGER,
            question TEXT,
            answer TEXT,
            escalated INTEGER NOT NULL DEFAULT 0,
            reason TEXT,
            source TEXT,
            contact TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS result_tasks (
            id {_PK},
            created_at TEXT NOT NULL,
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            detail TEXT,
            owner TEXT NOT NULL DEFAULT 'client',
            check_kind TEXT,
            check_url TEXT,
            check_text TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            done_at TEXT,
            last_check_at TEXT,
            last_check_note TEXT,
            nudged_at TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS result_reviews (
            id {_PK},
            created_at TEXT NOT NULL,
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            state TEXT NOT NULL,
            report TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS acct_docs (
            id {_PK},
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            number TEXT NOT NULL,
            token TEXT NOT NULL,
            quote_id INTEGER,
            lead_id INTEGER,
            tenant_id INTEGER,
            invoice_id INTEGER,
            period_start TEXT,
            period_end TEXT,
            description TEXT,
            items_json TEXT,
            subtotal REAL NOT NULL DEFAULT 0,
            vat REAL NOT NULL DEFAULT 0,
            total REAL NOT NULL DEFAULT 0,
            wht REAL NOT NULL DEFAULT 0,
            vat_mode TEXT NOT NULL DEFAULT 'none',
            buyer_name TEXT,
            buyer_tax_id TEXT,
            buyer_branch TEXT,
            buyer_address TEXT,
            buyer_email TEXT,
            source TEXT,
            stripe_ref TEXT,
            status TEXT NOT NULL DEFAULT 'issued',
            due_date TEXT,
            paid_at TEXT,
            slip_path TEXT,
            sent_at TEXT,
            reminders INTEGER NOT NULL DEFAULT 0,
            void_reason TEXT,
            decision_id INTEGER,
            UNIQUE(kind, number)
        )""",
        f"""CREATE TABLE IF NOT EXISTS agent_tasks (
            id {_PK},
            created_at TEXT NOT NULL,
            agent TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            reason TEXT,
            args_json TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            started_at TEXT,
            finished_at TEXT,
            result TEXT,
            created_by TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS posts (
            id {_PK},
            created_at TEXT NOT NULL,
            channel TEXT NOT NULL,
            kind TEXT NOT NULL,
            content_id INTEGER,
            title TEXT,
            text TEXT,
            link TEXT,
            status TEXT NOT NULL DEFAULT 'proposed',
            decision_id INTEGER,
            published_at TEXT,
            external_id TEXT,
            result TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS rank_results (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            question_id INTEGER REFERENCES target_questions(id) ON DELETE SET NULL,
            question TEXT NOT NULL,
            position INTEGER,
            url TEXT,
            engine TEXT,
            checked_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS content_items (
            id {_PK},
            brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
            question_id INTEGER REFERENCES target_questions(id) ON DELETE SET NULL,
            lang TEXT NOT NULL DEFAULT 'th',
            title TEXT, meta_title TEXT, meta_desc TEXT,
            body_md TEXT, schema_json TEXT, source TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            wp_post_id INTEGER, wp_link TEXT,
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            val TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS contacts (
            id {_PK},
            name TEXT NOT NULL,
            contact TEXT NOT NULL,
            plan TEXT,
            message TEXT,
            status TEXT NOT NULL DEFAULT 'new',
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS notifications (
            id {_PK},
            tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            type TEXT,
            message TEXT NOT NULL,
            link TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS payments (
            id {_PK},
            tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            plan TEXT NOT NULL,
            amount INTEGER NOT NULL,
            slip_path TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            confirmed_at TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS wp_connections (
            id {_PK},
            brand_id INTEGER NOT NULL UNIQUE REFERENCES brands(id) ON DELETE CASCADE,
            site_url TEXT NOT NULL,
            auth_user TEXT NOT NULL,
            auth_secret TEXT NOT NULL,
            status TEXT,
            mode TEXT NOT NULL DEFAULT 'rest',
            api_key TEXT,
            created_at TEXT NOT NULL
        )""",
        # LINE ส่ง event ซ้ำได้ (redelivery) — จำ webhookEventId ที่ทำไปแล้ว กันตอบ/ตรวจซ้ำ
        """CREATE TABLE IF NOT EXISTS line_events_seen (
            event_id TEXT PRIMARY KEY,
            seen_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS plan_requests (
            id {_PK},
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            idem_key TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            role TEXT,
            contact_channel TEXT NOT NULL,
            contact_value TEXT NOT NULL,
            desired_window TEXT,
            web_readiness TEXT,
            budget TEXT,
            message TEXT,
            consents_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'stored',
            ip TEXT,
            created_at TEXT NOT NULL
        )""",
        # stage 04B: ข้อมูลธุรกิจที่ลูกค้ายืนยัน — เก็บทุกเวอร์ชัน ไม่แก้ทับ (DATA_CONTRACTS §1)
        f"""CREATE TABLE IF NOT EXISTS business_contexts (
            id {_PK},
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            updated_by TEXT NOT NULL,
            fields_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (lead_id, version)
        )""",
        # stage 06A-2: นัดคุย (DATA_CONTRACTS §6) — แยกจากสถานะดีล · version + history ทุกครั้งที่เปลี่ยน · นัดสำเร็จ = ทีมยืนยันเท่านั้น
        f"""CREATE TABLE IF NOT EXISTS appointments (
            id {_PK},
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            plan_id INTEGER,
            line_user_id TEXT,
            status TEXT NOT NULL,
            slot_start TEXT,
            duration_min INTEGER NOT NULL DEFAULT 30,
            timezone TEXT NOT NULL DEFAULT 'Asia/Bangkok',
            format TEXT NOT NULL DEFAULT 'video',
            version INTEGER NOT NULL DEFAULT 1,
            history_json TEXT NOT NULL DEFAULT '[]',
            confirmed_by TEXT,
            confirmed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS ix_appointments_slot ON appointments(slot_start, status)""",
        # stage 18: lease ของตัวตั้งเวลา (กันหลายโปรเซสวิ่งรอบเดียวกัน)
        """CREATE TABLE IF NOT EXISTS scheduler_leases (
            name TEXT PRIMARY KEY,
            owner TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # stage 17: คืนเงิน/ลดหนี้ (กันซ้ำด้วย ref) และต้นทุนที่กรอกเอง (จริง/ประมาณ) — ไม่แก้เอกสารบัญชีเดิม
        f"""CREATE TABLE IF NOT EXISTS finance_adjustments (
            id {_PK},
            kind TEXT NOT NULL,
            amount REAL NOT NULL,
            ref TEXT NOT NULL UNIQUE,
            lead_id INTEGER,
            quote_id INTEGER,
            receipt_id INTEGER,
            note TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS cost_entries (
            id {_PK},
            category TEXT NOT NULL,
            alloc TEXT NOT NULL,
            amount_thb REAL NOT NULL,
            period TEXT NOT NULL,
            basis TEXT NOT NULL,
            note TEXT,
            lead_id INTEGER,
            created_by TEXT,
            created_at TEXT NOT NULL
        )""",
        # stage 16: คำขอเผยแพร่ — อนุมัติผูกเนื้อหา/ปลายทาง/เวอร์ชัน · ต้องยืนยันจากปลายทาง · เก็บเวอร์ชันที่เผยแพร่ไว้คืนได้
        f"""CREATE TABLE IF NOT EXISTS publish_requests (
            id {_PK},
            content_id INTEGER NOT NULL,
            brand_id INTEGER NOT NULL,
            destination TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            idem_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL,
            checks_json TEXT,
            approval_id INTEGER,
            prior_request_id INTEGER,
            remote_id TEXT,
            remote_link TEXT,
            published_snapshot_json TEXT,
            error TEXT,
            requested_by TEXT,
            reviewed_by TEXT,
            approved_by TEXT,
            published_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS ix_publish_requests_content ON publish_requests(content_id, status)""",
        # stage 15: พื้นที่งานส่งมอบต่อแบรนด์ · ขอบเขตมีเวอร์ชัน · งานแต่ละชิ้น (ไม่แตะสิทธิ์แพ็กเกจเดิม)
        f"""CREATE TABLE IF NOT EXISTS delivery_workspaces (
            id {_PK},
            brand_id INTEGER NOT NULL UNIQUE,
            tenant_id INTEGER,
            lead_id INTEGER,
            quote_id INTEGER,
            state TEXT NOT NULL,
            approver TEXT,
            facts_version INTEGER,
            facts_hash TEXT,
            access_json TEXT,
            publish_allowed INTEGER NOT NULL DEFAULT 0,
            baseline_json TEXT,
            baseline_at TEXT,
            plan_approved_at TEXT,
            plan_approved_by TEXT,
            blocked_reason TEXT,
            cancelled_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE IF NOT EXISTS delivery_scopes (
            id {_PK},
            workspace_id INTEGER NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL,
            scope_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            accepted_at TEXT,
            accepted_by TEXT,
            UNIQUE(workspace_id, version)
        )""",
        f"""CREATE TABLE IF NOT EXISTS delivery_items (
            id {_PK},
            workspace_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            target TEXT,
            evidence_json TEXT,
            owner TEXT NOT NULL,
            acceptance TEXT,
            status TEXT NOT NULL,
            depends_on INTEGER,
            facts_hash TEXT,
            scope_version INTEGER,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE INDEX IF NOT EXISTS ix_delivery_items_ws ON delivery_items(workspace_id, status)""",
        # stage 14: บันทึกทุกครั้งที่เอเจนต์ขอทำงาน — ใครขอ ระดับอำนาจ ผลการตัดสิน เหตุผล (ข้อมูลส่วนตัวถูกปิดก่อนบันทึก)
        f"""CREATE TABLE IF NOT EXISTS agent_actions (
            id {_PK},
            created_at TEXT NOT NULL,
            source TEXT NOT NULL,
            actor TEXT,
            tool TEXT NOT NULL,
            level TEXT,
            lead_id INTEGER,
            task_id INTEGER,
            args_redacted TEXT,
            args_hash TEXT,
            decision TEXT NOT NULL,
            reason TEXT,
            approval_id INTEGER,
            cost_est REAL NOT NULL DEFAULT 0,
            status TEXT,
            result TEXT,
            finished_at TEXT
        )""",
        """CREATE INDEX IF NOT EXISTS ix_agent_actions_tool ON agent_actions(tool, args_hash, created_at)""",
        # stage 04C: คำตอบ AI ที่จ่ายแล้วต่องาน — งานเดิมที่ทำซ้ำหลังเครื่องล่มใช้ของเดิม ไม่จ่ายซ้ำ
        """CREATE TABLE IF NOT EXISTS ai_answer_cache (
            cache_key TEXT PRIMARY KEY,
            job_key TEXT NOT NULL,
            response_json TEXT NOT NULL,
            cost_usd REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )""",
        # stage 10: คิวงานถาวร — at-least-once + lease + idempotency (ผลภายนอกต้อง idempotent เอง ผ่าน outbox)
        f"""CREATE TABLE IF NOT EXISTS jobs (
            id {_PK},
            kind TEXT NOT NULL,
            idem_key TEXT NOT NULL UNIQUE,
            payload_json TEXT NOT NULL DEFAULT '{{}}',
            lead_id INTEGER,
            channel TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            available_at TEXT NOT NULL,
            lease_owner TEXT,
            lease_until TEXT,
            cancel_requested INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            note TEXT,
            result_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT
        )""",
        """CREATE INDEX IF NOT EXISTS ix_jobs_due ON jobs(status, available_at)""",
        # จุดหยุด: global (kill switch) / workflow (kind) / channel / account (lead) — เช็กทั้งตอนเข้าคิวและตอนจะทำ
        """CREATE TABLE IF NOT EXISTS job_pauses (
            scope TEXT NOT NULL,
            key TEXT NOT NULL,
            reason TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (scope, key)
        )""",
        # การอนุมัติแบบผูกกับการกระทำเป๊ะ ๆ: เปลี่ยนเนื้อหา/ผู้รับ/ช่องทาง = ใช้ไม่ได้ · ใช้ได้ครั้งเดียว · หมดอายุ
        f"""CREATE TABLE IF NOT EXISTS approvals (
            id {_PK},
            action TEXT NOT NULL,
            lead_id INTEGER,
            recipient_hash TEXT,
            channel TEXT,
            content_hash TEXT NOT NULL,
            content_version INTEGER NOT NULL DEFAULT 1,
            evidence_ref TEXT,
            max_cost REAL NOT NULL DEFAULT 0,
            policy TEXT NOT NULL,
            approver TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'granted',
            expires_at TEXT NOT NULL,
            consumed_at TEXT,
            consumed_job_id INTEGER,
            created_at TEXT NOT NULL
        )""",
        # จองงบก่อนเรียกบริการที่เสียเงิน → ปิดยอดด้วยค่าจริง / คืนเมื่อล้ม
        f"""CREATE TABLE IF NOT EXISTS budget_reservations (
            id {_PK},
            budget_key TEXT NOT NULL,
            day TEXT NOT NULL,
            amount REAL NOT NULL,
            actual REAL,
            status TEXT NOT NULL DEFAULT 'reserved',
            job_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # outbox ผลภายนอก — stage 10 เป็นโหมดทดสอบเท่านั้น (บันทึก ไม่ส่งจริง) · idem_key กันผลซ้ำเมื่องานถูกทำซ้ำ
        f"""CREATE TABLE IF NOT EXISTS outbox (
            id {_PK},
            idem_key TEXT NOT NULL UNIQUE,
            job_id INTEGER,
            lead_id INTEGER,
            channel TEXT NOT NULL,
            recipient_hash TEXT,
            content_hash TEXT NOT NULL,
            preview TEXT,
            mode TEXT NOT NULL DEFAULT 'test',
            status TEXT NOT NULL DEFAULT 'recorded',
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )""",
        # stage 08B: เหตุการณ์ funnel ภายใน — ไม่มี IP/UA/token/URL/ข้อมูลติดต่อ · lead_id ใช้ภายในเท่านั้น
        f"""CREATE TABLE IF NOT EXISTS analytics_events (
            id {_PK},
            created_at TEXT NOT NULL,
            name TEXT NOT NULL,
            origin TEXT NOT NULL,
            lead_id INTEGER REFERENCES leads(id) ON DELETE SET NULL,
            source TEXT NOT NULL,
            utm_source TEXT,
            props_json TEXT NOT NULL DEFAULT '{{}}'
        )""",
        # stage 05-full: ประวัติเวอร์ชันรายงาน — เพิ่มอย่างเดียว · บันทึกเมื่อผลวัดเปลี่ยน (fingerprint) · ข้อมูลดิบเดิมใน leads ไม่แตะ
        f"""CREATE TABLE IF NOT EXISTS report_versions (
            id {_PK},
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            fingerprint TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (lead_id, version),
            UNIQUE (lead_id, fingerprint)
        )""",
        # stage 06A-1: รหัสสั้นใช้ครั้งเดียว ผูกแชต LINE OA กับรายงาน (ไม่ส่ง token รายงานเข้า LINE)
        """CREATE TABLE IF NOT EXISTS line_plan_codes (
            code TEXT PRIMARY KEY,
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            used_by TEXT
        )""",
        # เป็นเพื่อน OA อยู่ไหม (follow/unfollow จาก webhook) · บล็อกแล้ว = ไม่ push อีก ให้ช่องทางอื่นทำงานแทน
        """CREATE TABLE IF NOT EXISTS line_friends (
            user_id TEXT PRIMARY KEY,
            is_friend INTEGER NOT NULL DEFAULT 1,
            followed_at TEXT,
            blocked_at TEXT,
            updated_at TEXT NOT NULL
        )""",
        # เมนูล่างที่ตั้งให้แต่ละคนล่าสุด (app/line_menu.py) · ไม่มีแถวหรือ menu_id ว่าง = เห็นเมนูเริ่มต้น · preview_until = แอดมินกำลังลองเมนู
        """CREATE TABLE IF NOT EXISTS line_menus (
            user_id TEXT PRIMARY KEY,
            menu_key TEXT NOT NULL,
            menu_id TEXT NOT NULL DEFAULT '',
            preview_until TEXT,
            updated_at TEXT NOT NULL
        )""",
        # คนที่เป็นทั้งตัวแทนและทีมงาน: เมนูด้านที่เลือกล่าสุด (agent/staff) · แยกตารางเพราะ line_menus ถูกลบทุกครั้งที่บล็อก/เพิ่มเพื่อนใหม่
        """CREATE TABLE IF NOT EXISTS line_menu_picks (
            user_id TEXT PRIMARY KEY,
            side TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # คนที่เข้าด้วย LINE Login (หนึ่งแถวต่อ LINE userId) · staff_tenant_id = ทีมงานคนนี้เปิดเข้าหลังบ้านด้วย LINE แล้ว
        # ตัวแทนดูจาก partners.line_uid และลีดดูจาก leads.line_user_id (ที่เดียว ไม่เก็บซ้ำ)
        """CREATE TABLE IF NOT EXISTS line_identities (
            line_user_id TEXT PRIMARY KEY,
            display_name TEXT,
            picture_url TEXT,
            staff_tenant_id INTEGER,
            created_at TEXT NOT NULL,
            last_login_at TEXT
        )""",
        # ลิงก์ผูก LINE ของตัวแทน (ใช้ครั้งเดียว · เก็บแค่ hash)
        """CREATE TABLE IF NOT EXISTS line_invites (
            token_hash TEXT PRIMARY KEY,
            partner_id INTEGER NOT NULL,
            via TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT
        )""",
        # สถานะคุยต่อใน LINE ต่อผู้ใช้ 1 คน: คำถามข้อไหน · คำขอแผนไหน · บอทพักอยู่ไหม (คนในทีมตอบเอง)
        """CREATE TABLE IF NOT EXISTS line_plan_sessions (
            user_id TEXT PRIMARY KEY,
            lead_id INTEGER,
            plan_id INTEGER,
            step TEXT,
            paused_until TEXT,
            fails INTEGER NOT NULL DEFAULT 0,
            fail_at TEXT,
            updated_at TEXT NOT NULL
        )""",
    ]


def now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def q(sql: str) -> str:
    """แปลง placeholder ? -> %s เมื่อใช้ Postgres (SQL เราไม่มี ? ที่เป็น literal)."""
    return sql.replace("?", "%s") if IS_PG else sql


def get_conn():
    if IS_PG:
        return psycopg.connect(DATABASE_URL, row_factory=dict_row)
    import sqlite3

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_column(c, table: str, col: str, ddl: str) -> None:
    if IS_PG:
        # ALTER ... IF NOT EXISTS ยังขอ AccessExclusiveLock แม้คอลัมน์มีอยู่แล้ว — งาน cron หลายตัวที่เริ่มนาทีเดียวกัน
        # (เช่น --ai กับ --followup 10:00) เคย deadlock กันจนรอบตรวจ AI รายสัปดาห์ล้ม → เช็กใน catalog ก่อน ไม่มีค่อย ALTER
        if c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                     "AND table_name = %s AND column_name = %s", (table, col)).fetchone():
            return
        c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl}")
    else:
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    with get_conn() as c:
        if IS_PG:   # ทีละโปรเซส: migration ของโปรเซสอื่นต้องเสร็จก่อน (ล็อกหลุดเองเมื่อจบ transaction)
            c.execute("SELECT pg_advisory_xact_lock(7710421)")
        for stmt in _tables():
            c.execute(stmt)
        # migrations สำหรับ DB เก่า (DB ใหม่มีคอลัมน์ครบตั้งแต่ CREATE แล้ว)
        _ensure_column(c, "tenants", "is_admin", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "tenants", "plan", "TEXT NOT NULL DEFAULT 'free'")
        _ensure_column(c, "tenants", "requested_plan", "TEXT")
        _ensure_column(c, "content_items", "wp_link", "TEXT")
        _ensure_column(c, "content_items", "published_at", "TEXT")
        _ensure_column(c, "wp_connections", "mode", "TEXT NOT NULL DEFAULT 'rest'")
        _ensure_column(c, "wp_connections", "api_key", "TEXT")
        _ensure_column(c, "brands", "embed_key", "TEXT")
        _ensure_column(c, "brands", "auto_run_days", "INTEGER DEFAULT 7")
        _ensure_column(c, "brands", "auto_run_time", "TEXT DEFAULT '08:00'")
        _ensure_column(c, "brands", "auto_content_weekly", "INTEGER DEFAULT 0")
        _ensure_column(c, "brands", "last_auto_content_at", "TEXT")
        _ensure_column(c, "brands", "auto_publish_days", "INTEGER DEFAULT -1")
        _ensure_column(c, "brands", "auto_image", "INTEGER DEFAULT 0")
        _ensure_column(c, "brands", "facts", "TEXT")           # ข้อมูลจริงของแบรนด์ (ลูกค้ากรอกเอง)
        _ensure_column(c, "brands", "site_context", "TEXT")    # เนื้อหาจากเว็บจริง (cache สำหรับ grounding)
        _ensure_column(c, "brands", "schema_type", "TEXT")     # schema.org @type ขององค์กร (ว่าง = เดาจากชื่อ/ตลาด)
        _ensure_column(c, "brands", "theme", "TEXT")           # ธีมหน้าบทความใต้โดเมนลูกค้า (JSON · ดู app/hosted_theme.py) ว่าง = ชุดสีของเจอ.AI
        _ensure_column(c, "ai_visibility", "cost_usd", "REAL")  # ค่าใช้จ่ายจริงต่อรอบ จาก usage ที่ API ส่งกลับ
        _ensure_column(c, "brands", "autopilot", "INTEGER DEFAULT 0")            # เปิด Autopilot รายสัปดาห์
        _ensure_column(c, "brands", "autopilot_mode", "TEXT DEFAULT 'draft'")    # draft | publish
        for col, ddl in (("line_user_id", "TEXT"), ("package", "TEXT"), ("monthly_thb", "INTEGER"),
                         ("last_contacted_at", "TEXT"), ("unsub_at", "TEXT")):
            _ensure_column(c, "leads", col, ddl)      # เฟส 2: ช่องทาง LINE · ดีล · ขอไม่รับการติดต่อ
        for col in ("stripe_session_id", "stripe_customer_id", "stripe_subscription_id", "paid_via"):
            _ensure_column(c, "quotes", col, "TEXT")  # Stripe: session/ลูกค้า/การสมัคร และช่องทางที่จ่าย
        _ensure_column(c, "tenants", "stripe_customer_id", "TEXT")    # ลูกค้าเปิด Customer Portal ของ Stripe จากในแอป
        for col in ("unlocked_at", "line_report_at"):                  # ปลดล็อกรายงานเต็มด้วย LINE · ส่งรายงานเข้า LINE แล้ว
            _ensure_column(c, "leads", col, "TEXT")
        _ensure_column(c, "leads", "src", "TEXT")                      # ช่องทางที่ลีดมา (line, fb, article, direct, line_chat, prospect)
        _ensure_column(c, "leads", "deep_json", "TEXT")                # รายงานเต็มชั้น 1: ไต่เว็บ 100 หน้า + อันดับ Google
        _ensure_column(c, "leads", "deep_ai_json", "TEXT")             # รายงานเต็มชั้น 2: 20 คำถาม AI
        _ensure_column(c, "leads", "snapshot_json", "TEXT")            # stage 04A: สถานะตรวจเว็บแบบเร็วทีละขั้น (เพิ่มอย่างเดียว)
        for col in ("buyer_name", "buyer_tax_id", "buyer_branch", "buyer_address"):   # ข้อมูลออกใบเสร็จ/ใบกำกับภาษีของผู้ซื้อ
            _ensure_column(c, "quotes", col, "TEXT")
        _ensure_column(c, "quotes", "vat_pct", "REAL DEFAULT 0")             # VAT ที่บวกเพิ่มจากราคา ณ วันออกใบ (ราคาไม่รวม VAT · 0 = ไม่บวก)
        _ensure_column(c, "leads", "email_src", "TEXT")                     # ที่มาของอีเมล: site | search (เดาจากผลค้นหา = เสี่ยงเด้ง) | manual | form | email | partner
        _ensure_column(c, "tenants", "trial_until", "TEXT")                  # ต่อเวลาทดลองใช้แผนฟรี (YYYY-MM-DD) · ว่าง = วันสร้างบัญชี + 14 วัน
        _ensure_column(c, "leads", "exp_arm", "TEXT")
        _ensure_column(c, "leads", "partner_id", "INTEGER")                  # ลีดที่พันธมิตรแนะนำมา (ลิงก์ /p/<code> หรือส่งผ่านแดชบอร์ดพันธมิตร)                     # การทดลองข้อความทัก "<exp>:<A|B>" ตอนส่งจริง
        _ensure_column(c, "quotes", "cycle", "TEXT DEFAULT 'month'")     # รอบบิล month | year
        _ensure_column(c, "quotes", "period_total", "INTEGER")           # ยอดต่อรอบบิล (รายปี = ทั้งปี)
        for col, ddl in (("custom_price", "INTEGER"), ("custom_setup", "INTEGER"), ("custom_year", "INTEGER"), ("custom_label", "TEXT"), ("scope_json", "TEXT")):
            _ensure_column(c, "quotes", col, ddl)    # โหมดเอเจนซี: ราคา/เดือนที่เจ้าของตั้งเอง · Setup · ยอดรายปีที่ใส่เอง · ชื่อบริการ · ขอบเขตงาน (ว่าง = ใบแบบตาราง)
        _ensure_column(c, "posts", "image", "TEXT")                    # การ์ดรูปของโพสต์ (URL ใต้ /static/gen/posts)
        _ensure_column(c, "leads", "call_json", "TEXT")                # บทโทรปิดดีล: เบอร์ที่หาได้ + ผลโทรแต่ละครั้ง
        _ensure_column(c, "brands", "case_study_ok", "INTEGER DEFAULT 0")   # อนุญาตให้ใช้ชื่อแบรนด์ในเคสศึกษาของเจอ.AI
        _ensure_column(c, "brands", "autopilot_content", "INTEGER DEFAULT 1")    # เขียนคอนเทนต์กี่ชิ้นต่อรอบ (0 = วัดอย่างเดียว)
        _ensure_column(c, "brands", "aiserp_auto", "INTEGER DEFAULT 0")          # เช็ค Google AI Overview/Mode อัตโนมัติรายสัปดาห์ (กินโควตา SerpApi — เลือกเป็นรายแบรนด์)
        _ensure_column(c, "target_questions", "source", "TEXT DEFAULT 'manual'")   # manual | auto (ระบบคิดเพิ่มเองเมื่อปิดครบทุกข้อ)
        _ensure_column(c, "target_questions", "created_at", "TEXT")                # ของเดิมก่อนมีคอลัมน์นี้ = NULL
        _ensure_column(c, "content_items", "image_note", "TEXT")                   # ผลการหารูป: ได้จากไหน / ไม่ได้เพราะอะไร (ไม่เงียบ)
        for t in ("leads", "tenants", "partners", "contacts", "sales_chats"):
            _ensure_column(c, t, "lang", "TEXT DEFAULT 'th'")
        _ensure_column(c, "tenants", "self_serve", "INTEGER")   # ใช้แอปเองได้ไหมในโหมดเอเจนซี: NULL = ตามแผน (Agency/ไม่จำกัด ใช้เอง) · 1 ใช้เอง · 0 ทีมดูแล                     # ภาษาที่ลูกค้าเลือกบนเว็บ (th en zh ja ko) — อีเมลถึงเขาใช้ภาษานี้
        # CRM งานขาย (หน้า /admin/deals): มูลค่าดีล/เดือน · งานถัดไป + เวลา (เวลาเครื่องแบบไม่มีโซน เหมือน now()) · เตือนแล้วเมื่อไร · คำขอนัดคุยผูกกับดีลไหน
        for col, ddl in (("deal_value", "INTEGER"), ("next_action", "TEXT"), ("next_at", "TEXT"), ("next_kind", "TEXT"), ("next_alerted_at", "TEXT")):
            _ensure_column(c, "leads", col, ddl)
        _ensure_column(c, "contacts", "lead_id", "INTEGER")
        _ensure_column(c, "leads", "audit_by", "INTEGER")
        _ensure_column(c, "leads", "owner_staff_id", "INTEGER")
        _ensure_column(c, "leads", "self_reported_source", "TEXT")       # stage 17: ลูกค้าบอกเองว่ารู้จักเราจากไหน (ทีมกรอก)
        _ensure_column(c, "agent_tasks", "approval_id", "INTEGER")      # stage 14: การอนุมัติที่ผูกกับงานนี้ (ตรงทุกช่อง ใช้ครั้งเดียว)
        _ensure_column(c, "leads", "opp_override", "TEXT")              # stage 11: ขั้นที่ทีมตั้งเอง (nurture) · NULL = คำนวณจากข้อมูล
        _ensure_column(c, "leads", "lost_reason", "TEXT")               # stage 11: เหตุผลที่ไม่ได้ดีล/รอจังหวะ
        # ค้นเว็บไม่สำเร็จ ≠ ไม่โผล่: แถวที่ค้นพลาดติด error=1 และไม่นับใน SoV · questions_total = ข้อที่วัดได้จริง
        _ensure_column(c, "run_results", "error", "INTEGER DEFAULT 0")
        # แหล่งอ้างอิงของ AI (app/citation_types.py): เพจโซเชียลของแบรนด์ (นับเป็น "เรา") · คู่แข่ง (NULL = ให้ระบบเดา)
        _ensure_column(c, "brands", "social_urls", "TEXT")
        _ensure_column(c, "brands", "competitors", "TEXT")
        _ensure_column(c, "brands", "review_url", "TEXT")
        _ensure_column(c, "brands", "review_auto", "INTEGER DEFAULT 0")
        _ensure_column(c, "brands", "brand_kit", "TEXT")            # ชุดแบรนด์ (JSON: โลโก้ สี ฟอนต์) สำหรับการ์ดโพสต์
        # โพสต์อัตโนมัติ: approved = เจ้าของ/ตัวแทนอนุมัติแล้ว รอถึงเวลา · error = โพสต์ไม่สำเร็จครั้งล่าสุด (กลับเป็น ready)
        _ensure_column(c, "offsite_posts", "approved_at", "TEXT")
        _ensure_column(c, "offsite_posts", "approved_by", "TEXT")
        _ensure_column(c, "offsite_posts", "error", "TEXT")
        _ensure_column(c, "offsite_posts", "image_url", "TEXT")
        _ensure_column(c, "offsite_posts", "art_id", "INTEGER")     # ภาพจากคลังภาพแบรนด์ที่ใช้กับโพสต์นี้
        # อนุมัติโพสต์อัตโนมัติ (app/post_auto.py): post_auto = JSON {by, at, cancels} ว่าง = ปิด · auto_hold = เหตุผลที่ระบบไม่อนุมัติเอง · auto_at = ตรวจล่าสุด
        _ensure_column(c, "brands", "post_auto", "TEXT")
        _ensure_column(c, "offsite_posts", "auto_hold", "TEXT")
        _ensure_column(c, "offsite_posts", "auto_at", "TEXT")
        _ensure_column(c, "brand_art", "check_json", "TEXT")        # ผลที่ AI เทียบภาพกับรูปจริง (app/brand_art_check.py) · ว่าง = ยังไม่ได้ตรวจ
        _ensure_column(c, "brands", "art_brief", "TEXT")            # แบรนด์ขายอะไร (บริบทให้โมเดลภาพ)
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_brand_art_brand ON brand_art(brand_id, status)"))
        c.execute(q("CREATE UNIQUE INDEX IF NOT EXISTS idx_brand_channels_bc ON brand_channels(brand_id, channel)"))
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_citations_brand ON citations(brand_id, checked_at)"))
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_pattern_cards_brand ON pattern_cards(brand_id, created_at)"))
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_offsite_posts_brand ON offsite_posts(brand_id, status, due_at)"))
        c.execute(q("CREATE UNIQUE INDEX IF NOT EXISTS idx_review_contacts_email ON review_contacts(brand_id, email)"))
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_brand_partners_partner ON brand_partners(partner_id, revoked_at)"))
        c.execute(q("CREATE INDEX IF NOT EXISTS idx_partner_actions_brand ON partner_actions(brand_id, created_at)"))
        _ensure_column(c, "monitoring_runs", "questions_failed", "INTEGER DEFAULT 0")
        c.execute(f"""CREATE TABLE IF NOT EXISTS lead_contacts (
            id {_PK}, lead_id INTEGER NOT NULL, name TEXT, role TEXT, phone TEXT, email TEXT, line_id TEXT, note TEXT, created_at TEXT NOT NULL)""")
        # ทีมงานหลังบ้าน (app/staff.py): บทบาท · สิทธิ์รายหมวดถ้ากำหนดเอง (JSON) · ปิดบัญชี · ประวัติการทำงาน
        _ensure_column(c, "tenants", "staff_role", "TEXT")
        _ensure_column(c, "tenants", "staff_perms", "TEXT")
        _ensure_column(c, "tenants", "disabled", "INTEGER NOT NULL DEFAULT 0")
        c.execute(f"""CREATE TABLE IF NOT EXISTS staff_log (
            id {_PK}, tenant_id INTEGER NOT NULL, method TEXT, path TEXT, created_at TEXT NOT NULL)""")
        # ประวัติการแก้ไข (app/staff_audit.py): ทำอะไร · กับแถวไหน (ตาราง:id) · ค่าก่อน→หลัง (JSON) · ฟอร์มที่ส่ง (ซ่อนรหัส) · ok/error/denied
        for col in ("action", "target", "target_label", "changes", "form", "status"):
            _ensure_column(c, "staff_log", col, "TEXT")
        # ผู้ดูแลของลูกค้า (app/people.py): ตัวแทนหรือพนักงาน + ประวัติการย้าย
        _ensure_column(c, "tenants", "owner_partner_id", "INTEGER")
        _ensure_column(c, "tenants", "owner_staff_id", "INTEGER")
        c.execute(f"""CREATE TABLE IF NOT EXISTS owner_history (
            id {_PK}, created_at TEXT NOT NULL, tenant_id INTEGER NOT NULL, from_label TEXT, to_label TEXT, reason TEXT, by_who TEXT)""")
        # ตัวแทนขาย (app/agents.py · flag sales_agents): พาร์ตเนอร์ kind='agent' + หน้า sale page + ทีม 1 ชั้น · เพิ่มอย่างเดียว
        for col, ddl in (("team_lead_id", "INTEGER"), ("is_team_lead", "INTEGER DEFAULT 0"), ("slug", "TEXT"), ("invite_code", "TEXT"),
                         ("display_name", "TEXT"), ("line_id", "TEXT"), ("photo", "TEXT"), ("photo_pending", "TEXT"),
                         ("bio", "TEXT"), ("bio_pending", "TEXT"), ("bio_status", "TEXT"), ("template", "TEXT"), ("industries", "TEXT"),
                         ("photo_orig", "TEXT"), ("photo_ai", "TEXT"), ("photo_ai_status", "TEXT"),
                         ("gate_waived", "INTEGER DEFAULT 0"), ("line_uid", "TEXT"), ("line_link_code", "TEXT"),
                         ("payout_enc", "TEXT"), ("payout_at", "TEXT"), ("meet_json", "TEXT"), ("closing_pilot", "INTEGER DEFAULT 0"),
                         ("welcome_seen_at", "TEXT"), ("password_hash", "TEXT"), ("password_temp", "INTEGER DEFAULT 0")):   # password_hash = bcrypt ไม่อยู่ใน PARTNER_FIELDS (แก้ผ่าน agents.set_password เท่านั้น)                     # ข้อมูลรับเงินของตัวแทน (เข้ารหัส)                                  # ผู้ดูแลเปิดหน้าให้โดยไม่ต้องรอบทบังคับ   # รูปที่อัปโหลด · รูปที่ AI แต่ง (หน้าเดิม) · สถานะ
            _ensure_column(c, "partners", col, ddl)
        _ensure_column(c, "sales_chats", "partner_id", "INTEGER")
        for col, ddl in (("agent_follow_at", "TEXT"), ("agent_lost_reason", "TEXT"), ("agent_call_json", "TEXT"), ("agent_follow_json", "TEXT"), ("agent_prep_json", "TEXT")):   # ตัวแทนปิดการขายเอง: วันกลับมาคุย (รอจังหวะ) · เหตุผลไม่ได้ดีล
            _ensure_column(c, "leads", col, ddl)
        for col, ddl in (("catalog", "TEXT"), ("languages", "TEXT"), ("promo_id", "INTEGER"), ("promo_label", "TEXT"),
                         ("agent_id", "INTEGER"), ("approval", "TEXT"), ("approved_by", "TEXT"), ("approved_at", "TEXT"), ("work_plan", "TEXT"), ("handoff_json", "TEXT")):
            _ensure_column(c, "quotes", col, ddl)     # ใบจากแคตตาล็อกตาม Bible (ราคาต่อภาษา · 1/2/4 งวด) · ตัวแทนที่ออก · การอนุมัติก่อนส่ง
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_help (
            id {_PK},
            created_at TEXT NOT NULL,
            partner_id INTEGER NOT NULL,
            lead_id INTEGER,
            kind TEXT NOT NULL,
            body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            answer TEXT,
            answered_by TEXT,
            answered_at TEXT
        )""")                                          # ตัวแทนขอความช่วยเหลือจากทีม (SLA 4 ชม. ทำการ)
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_meetings (
            id {_PK},
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            token TEXT NOT NULL UNIQUE,
            lead_id INTEGER NOT NULL,
            partner_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'offered',
            offered_json TEXT,
            slot_start TEXT,
            duration_min INTEGER NOT NULL DEFAULT 30,
            format TEXT NOT NULL DEFAULT 'video',
            url TEXT,
            contact_name TEXT,
            consent_at TEXT,
            consent_text TEXT,
            booked_by TEXT,
            confirmed_at TEXT,
            cancelled_by TEXT,
            reason TEXT,
            reminded_24h TEXT,
            reminded_1h TEXT,
            nudged_at TEXT
        )""")                                          # นัดคุยของตัวแทนแต่ละคน (คนละปฏิทินกับ appointments ของทีม)
        # แผน LINE OA รอบ 4 (app/meet.py): เรื่องที่อยากคุย · ยืนยันว่ามา · สรุปหลังคุย · นัดของทีมมีหน้านัดและตัวเตือนของตัวเอง
        for _tb, _cols in (("appointments", ("token", "url", "topic", "attend_at", "recap", "recap_at", "reminded_24h", "reminded_1h", "nudged_at")),
                           ("agent_meetings", ("topic", "attend_at", "recap", "recap_at", "line_user_id"))):
            for _col in _cols:
                _ensure_column(c, _tb, _col, "TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS ix_appointments_token ON appointments(token)")
        # แผน LINE OA รอบ 5 (app/deal_line.py): เหตุผลที่สลิปไม่ผ่าน · ลูกค้าพิมพ์/กดปุ่มใน LINE ล่าสุด · การ์ดที่ส่งแล้ว (กันซ้ำ + จำกัดจำนวนทวง) · LINE ที่เข้าบัญชีลูกค้าได้
        _ensure_column(c, "quotes", "slip_note", "TEXT")
        # แผน LINE OA รอบ 6: วันสุดท้ายที่จ่ายแล้ว/วันครบสัญญา (accounting.refresh_dates คำนวณให้) · ไม่ต่ออายุ = วันสุดท้ายที่ใช้ได้ · รอบบิลล่าสุดที่ Stripe เก็บเงินแล้ว
        _ensure_column(c, "tenants", "paid_until", "TEXT")
        _ensure_column(c, "tenants", "contract_end", "TEXT")
        _ensure_column(c, "quotes", "cancel_at", "TEXT")
        _ensure_column(c, "quotes", "stripe_until", "TEXT")
        _ensure_column(c, "acct_docs", "slip_note", "TEXT")
        _ensure_column(c, "line_friends", "last_in_at", "TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS line_deal_msgs (
            k TEXT PRIMARY KEY, lead_id INTEGER, kind TEXT, nudge INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_line_deal_msgs_lead ON line_deal_msgs(lead_id, nudge)")
        c.execute("""CREATE TABLE IF NOT EXISTS tenant_lines (
            tenant_id INTEGER NOT NULL, line_user_id TEXT NOT NULL, via TEXT, created_at TEXT NOT NULL, PRIMARY KEY (tenant_id, line_user_id))""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_agent_meetings_lead ON agent_meetings(lead_id)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_agent_meetings_partner ON agent_meetings(partner_id, status)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS promos (
            id {_PK}, created_at TEXT NOT NULL, label TEXT NOT NULL, pct REAL NOT NULL, cycles TEXT, starts_on TEXT, ends_on TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1, created_by TEXT)""")    # โปรที่เจ้าของเปิด (มีวันหมดเขตเสมอ) — ตัวแทนเลือกได้ ตั้งเองไม่ได้
        _ensure_column(c, "leads", "agent_status", "TEXT")
        for col in ("industry", "pool_at", "pool_claimed_at"):          # กองลีดให้ตัวแทน (agent_pool): กลุ่มธุรกิจ · เข้ากองเมื่อ · รับเมื่อ
            _ensure_column(c, "leads", col, "TEXT")                # สถานะที่ตัวแทนอัปเดตเอง (แยกจากสถานะดีลของทีม)        # แชตจากหน้า sale page ของตัวแทนคนไหน (แยกของใครของมัน)
        c.execute(f"""CREATE TABLE IF NOT EXISTS commission_lines (
            id {_PK}, created_at TEXT NOT NULL, receipt_id INTEGER NOT NULL, lead_id INTEGER, partner_id INTEGER NOT NULL,
            level INTEGER NOT NULL, base REAL NOT NULL DEFAULT 0, pct REAL NOT NULL DEFAULT 0, amount REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending', eligible_at TEXT, paid_at TEXT, wht REAL, note TEXT)""")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_commission_lines ON commission_lines(receipt_id, partner_id, level)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_contract_accepts (
            id {_PK}, partner_id INTEGER NOT NULL, version INTEGER NOT NULL, text_sha TEXT NOT NULL, accepted_at TEXT NOT NULL,
            ip TEXT, ua TEXT)""")                                     # หลักฐานการยอมรับสัญญาตัวแทน: ฉบับไหน เมื่อไหร่ จากที่ไหน
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_agent_contract_accepts ON agent_contract_accepts(partner_id, version)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS academy_lessons (
            id {_PK}, created_at TEXT NOT NULL, module INTEGER NOT NULL, ord INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL,
            video_url TEXT, summary TEXT, quiz_json TEXT, required INTEGER NOT NULL DEFAULT 0, published INTEGER NOT NULL DEFAULT 1)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS academy_progress (
            id {_PK}, partner_id INTEGER NOT NULL, lesson_id INTEGER NOT NULL, passed INTEGER NOT NULL DEFAULT 0, score INTEGER, at TEXT NOT NULL)""")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_academy_progress ON academy_progress(partner_id, lesson_id)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS academy_exams (
            id {_PK}, partner_id INTEGER NOT NULL, scenario TEXT NOT NULL, objections_json TEXT, transcript_json TEXT,
            status TEXT NOT NULL DEFAULT 'running', score INTEGER, passed INTEGER NOT NULL DEFAULT 0, breakdown_json TEXT, critical_json TEXT,
            feedback_json TEXT, started_at TEXT NOT NULL, graded_at TEXT)""")             # สอบปลายทาง Roleplay: บทสนทนาเก็บฝั่งเซิร์ฟเวอร์ · ผ่าน = 70+ และไม่มีข้อห้ามร้ายแรง
        c.execute("CREATE INDEX IF NOT EXISTS ix_academy_exams_partner ON academy_exams(partner_id, status)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_assets (
            id {_PK}, created_at TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', body TEXT, url TEXT,
            active INTEGER NOT NULL DEFAULT 1)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_login_tokens (
            id {_PK}, partner_id INTEGER NOT NULL, token_hash TEXT NOT NULL UNIQUE, via TEXT, created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL, used_at TEXT)""")                   # ลิงก์เข้าสู่ระบบตัวแทนใช้ครั้งเดียว (เก็บเฉพาะ hash)
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_login_fails (
            id {_PK}, partner_id INTEGER NOT NULL, created_at TEXT NOT NULL)""")   # กรอกอีเมลผิดตอนเข้าด้วยลิงก์เดิม (จำกัดครั้ง/ชม.)
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_slugs (
            id {_PK}, slug TEXT NOT NULL UNIQUE, partner_id INTEGER NOT NULL, created_at TEXT NOT NULL)""")  # ชื่อลิงก์เก่าของตัวแทน → พาไปลิงก์ใหม่ (ไม่ให้คนอื่นเอาไปใช้)
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_replies (
            id {_PK}, chat_id INTEGER NOT NULL, partner_id INTEGER NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL)""")  # ตัวแทนตอบแชตจากแดชบอร์ด
        c.execute("CREATE INDEX IF NOT EXISTS ix_agent_replies_chat ON agent_replies(chat_id)")
        c.execute(f"""CREATE TABLE IF NOT EXISTS agent_ai_log (
            id {_PK}, partner_id INTEGER NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL)""")
        # สร้าง embed_key ให้แบรนด์เก่าที่ยังไม่มี
        import secrets as _s
        rows = c.execute(q("SELECT id FROM brands WHERE embed_key IS NULL")).fetchall()
        for row in rows:
            c.execute(q("UPDATE brands SET embed_key=? WHERE id=?"),
                      (_s.token_urlsafe(16), row["id"]))
    try:
        record_schema_versions()                          # stage 10: บันทึกว่าโครงสร้างแต่ละขั้นถูกสร้างแล้ว (ไม่มีผลกับข้อมูล)
    except Exception:
        pass


# ---- tenants ----
def create_tenant(email: str, password_hash: str, name: str = "", is_admin: bool = False) -> int:
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO tenants(email,password_hash,name,is_admin,created_at) VALUES(?,?,?,?,?) RETURNING id"),
            (email.lower().strip(), password_hash, name, 1 if is_admin else 0, now()),
        )
        return cur.fetchone()["id"]


def get_tenant_by_email(email: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM tenants WHERE email=?"), (email.lower().strip(),)).fetchone()


def set_admin(tenant_id: int, is_admin: bool = True) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET is_admin=? WHERE id=?"), (1 if is_admin else 0, tenant_id))


def set_email(tenant_id: int, email: str) -> bool:
    """เปลี่ยนอีเมลบัญชี — False ถ้าซ้ำกับบัญชีอื่น (email เป็น UNIQUE) · บัญชีตัวอย่าง/ทดสอบใช้ @…local ซึ่งส่งอีเมลไม่ถึงใคร"""
    with get_conn() as c:
        dup = c.execute(q("SELECT id FROM tenants WHERE email=? AND id<>?"), (email, tenant_id)).fetchone()
        if dup:
            return False
        c.execute(q("UPDATE tenants SET email=? WHERE id=?"), (email, tenant_id))
    return True


def set_password(tenant_id: int, password_hash: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET password_hash=? WHERE id=?"), (password_hash, tenant_id))


def set_staff(tenant_id: int, role: str, perms_json=None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET staff_role=?, staff_perms=? WHERE id=?"), (role, perms_json, tenant_id))


def set_disabled(tenant_id: int, disabled: bool) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET disabled=? WHERE id=?"), (1 if disabled else 0, tenant_id))


def list_staff():
    """บัญชีทีมงาน + เวลาทำงานล่าสุด (จาก staff_log)"""
    with get_conn() as c:
        return c.execute(
            "SELECT t.*, (SELECT MAX(l.created_at) FROM staff_log l WHERE l.tenant_id=t.id) AS last_seen "
            "FROM tenants t WHERE t.is_admin=1 ORDER BY t.disabled, t.id").fetchall()


def log_staff(tenant_id: int, method: str, path: str, action: str = None, target: str = None, target_label: str = None,
              changes: list = None, form: dict = None, status: str = "ok") -> None:
    import json as _json
    with get_conn() as c:
        c.execute(q("INSERT INTO staff_log(tenant_id,method,path,action,target,target_label,changes,form,status,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)"),
                  (tenant_id, method, path[:300], action, target, target_label,
                   _json.dumps(changes, ensure_ascii=False) if changes else None,
                   _json.dumps(form, ensure_ascii=False) if form else None, status, now()))


def list_staff_log(limit: int = 100, tenant_id: int = None, target: str = None, status: str = None,
                   q_text: str = None, before_id: int = None):
    """ประวัติทีมงาน ใหม่สุดก่อน · กรองตามคน / แถวที่แก้ (เช่น 'leads:12') / ผล / คำค้น · before_id = หน้าถัดไป"""
    where, args = [], []
    if tenant_id:
        where.append("l.tenant_id=?"); args.append(int(tenant_id))
    if target:
        where.append("l.target=?"); args.append(target)
    if status:
        where.append("l.status=?"); args.append(status)
    if q_text:
        like = f"%{q_text}%"
        where.append("(l.action LIKE ? OR l.target_label LIKE ? OR l.path LIKE ? OR l.changes LIKE ?)"); args += [like] * 4
    if before_id:
        where.append("l.id<?"); args.append(int(before_id))
    sql = "SELECT l.*, t.email, t.name FROM staff_log l LEFT JOIN tenants t ON t.id=l.tenant_id"
    if where:
        sql += " WHERE " + " AND ".join(where)
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY l.id DESC LIMIT ?"), tuple(args) + (int(limit),)).fetchall()


def count_admins() -> int:
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM tenants WHERE is_admin=1").fetchone()["n"]


def get_tenant(tenant_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM tenants WHERE id=?"), (tenant_id,)).fetchone()


def set_service_dates(tenant_id: int, paid_until: str | None, contract_end: str | None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET paid_until=?, contract_end=? WHERE id=?"), (paid_until, contract_end, tenant_id))


def set_plan(tenant_id: int, plan: str) -> None:
    with get_conn() as c:
        # ตั้งแผน = เคลียร์คำขออัปเกรด (admin จัดการแล้ว)
        c.execute(q("UPDATE tenants SET plan=?, requested_plan=NULL WHERE id=?"), (plan, tenant_id))


def set_tenant_lang(tenant_id: int, lang: str) -> None:
    """ภาษาของบัญชี (อีเมลถึงลูกค้าใช้ภาษานี้) · ภาษาที่ไม่รู้จักไม่บันทึก"""
    from . import i18n
    if i18n.valid(lang):
        with get_conn() as c:
            c.execute(q("UPDATE tenants SET lang=? WHERE id=?"), (i18n.valid(lang), tenant_id))


def set_tenant_self_serve(tenant_id: int, value) -> None:
    """None = ตามแผน · True/1 = ใช้แอปเอง (เอเจนซี/พันธมิตร) · False/0 = ทีมเจอ.AI ดูแลให้ ลูกค้าดูผลอย่างเดียว"""
    v = None if value is None else (1 if value else 0)
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET self_serve=? WHERE id=?"), (v, tenant_id))


SELF_SERVE_PLANS = ("agency", "unlimited")      # แพ็กเกจที่ขายให้เอเจนซี/พันธมิตรไว้ดูแลเว็บลูกค้าของเขาเอง


def tenant_self_serve(t) -> bool:
    """ใช้แอปเองได้ไหม (ตอนโหมดเอเจนซีเปิด) · ตั้งรายบัญชีไว้ = ตามนั้น · ไม่ได้ตั้ง = แผน Agency/ไม่จำกัดใช้เอง แผนอื่นทีมดูแล"""
    if not t:
        return False
    try:
        v = t["self_serve"]
    except (KeyError, IndexError):
        v = None
    if v is not None:
        return bool(v)
    try:
        plan = t["plan"] or "free"
    except (KeyError, IndexError):
        plan = "free"
    return plan in SELF_SERVE_PLANS


def row_lang(row) -> str:
    """ภาษาที่บันทึกไว้ในแถว (ลีด/บัญชี/พันธมิตร) · ไม่มี/ไม่รู้จัก = th"""
    from . import i18n
    try:
        v = row["lang"] if row is not None else None
    except (KeyError, IndexError, TypeError):
        v = None
    return i18n.valid(v) or "th"


def customer_lang(lead=None, tenant=None) -> str:
    """ภาษาของอีเมลถึงลูกค้า: บัญชี (ถ้ามี — คัดลอกจากลีดตอนเปิดบัญชี และเปลี่ยนตาม ?lang= ตอนล็อกอิน) > ลีด > ไทย"""
    return row_lang(tenant) if tenant is not None else row_lang(lead)


def set_requested_plan(tenant_id: int, plan) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET requested_plan=? WHERE id=?"), (plan, tenant_id))


# ---- settings (key-value) ----
def get_setting(key: str, default: str = None):
    with get_conn() as c:
        r = c.execute(q("SELECT val FROM settings WHERE key=?"), (key,)).fetchone()
    return r["val"] if (r and r["val"] is not None) else default


def set_setting(key: str, val: str) -> None:
    with get_conn() as c:
        exists = c.execute(q("SELECT 1 FROM settings WHERE key=?"), (key,)).fetchone()
        if exists:
            c.execute(q("UPDATE settings SET val=? WHERE key=?"), (val, key))
        else:
            c.execute(q("INSERT INTO settings(key,val) VALUES(?,?)"), (key, val))


# ---- contacts (leads จากหน้า landing) ----
def add_contact(name: str, contact: str, plan: str = "", message: str = "", lang: str = "th") -> int:
    with get_conn() as c:
        row = c.execute(
            q("INSERT INTO contacts(name,contact,plan,message,status,created_at,lang) "
              "VALUES(?,?,?,?,'new',?,?) RETURNING id"),
            (name, contact, plan, message, now(), lang or "th"),
        ).fetchone()
        return row["id"]


def list_contacts(limit: int = 100):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM contacts ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def count_new_contacts() -> int:
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM contacts WHERE status='new'").fetchone()["n"]


def set_contact_status(cid: int, status: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE contacts SET status=? WHERE id=?"), (status, cid))


# ---- notifications ----
def add_notification(tenant_id: int, message: str, link: str = None, type_: str = "info") -> None:
    with get_conn() as c:
        c.execute(
            q("INSERT INTO notifications(tenant_id,type,message,link,is_read,created_at) VALUES(?,?,?,?,0,?)"),
            (tenant_id, type_, message, link, now()),
        )


def notify_admins(message: str, link: str = None, type_: str = "info") -> None:
    with get_conn() as c:
        from . import staff                        # ทีมงานได้เฉพาะเรื่องที่เปิดลิงก์นั้นได้ · บัญชีที่ปิดแล้วไม่ได้
        ids = [r["id"] for r in c.execute("SELECT * FROM tenants WHERE is_admin=1").fetchall() if staff.receives(r, link)]
        for tid in ids:
            c.execute(
                q("INSERT INTO notifications(tenant_id,type,message,link,is_read,created_at) VALUES(?,?,?,?,0,?)"),
                (tid, type_, message, link, now()),
            )


def count_unread(tenant_id: int) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM notifications WHERE tenant_id=? AND is_read=0"),
                         (tenant_id,)).fetchone()["n"]


def list_notifications(tenant_id: int, limit: int = 40):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM notifications WHERE tenant_id=? ORDER BY id DESC LIMIT ?"),
                         (tenant_id, limit)).fetchall()


def mark_all_read(tenant_id: int) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE notifications SET is_read=1 WHERE tenant_id=? AND is_read=0"), (tenant_id,))


# ---- payments (PromptPay) ----
def create_payment(tenant_id: int, plan: str, amount: int, slip_path) -> int:
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO payments(tenant_id,plan,amount,slip_path,status,created_at) VALUES(?,?,?,?,?,?) RETURNING id"),
            (tenant_id, plan, amount, slip_path, "pending", now()),
        )
        return cur.fetchone()["id"]


def get_payment(pid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM payments WHERE id=?"), (pid,)).fetchone()


def list_pending_payments():
    with get_conn() as c:
        return c.execute(
            "SELECT p.*, t.email AS tenant_email FROM payments p JOIN tenants t ON t.id=p.tenant_id "
            "WHERE p.status='pending' ORDER BY p.id DESC"
        ).fetchall()


def confirm_payment(pid: int) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE payments SET status='confirmed', confirmed_at=? WHERE id=?"), (now(), pid))


def list_confirmed_payments():
    with get_conn() as c:
        return c.execute("SELECT * FROM payments WHERE status='confirmed' ORDER BY id").fetchall()


# ---- usage counters (billing) ----
def count_brands(tenant_id: int) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM brands WHERE tenant_id=?"), (tenant_id,)).fetchone()["n"]


def count_runs_month(tenant_id: int, ym: str) -> int:
    with get_conn() as c:
        return c.execute(
            q("SELECT COUNT(*) AS n FROM monitoring_runs r JOIN brands b ON b.id=r.brand_id "
              "WHERE b.tenant_id=? AND r.started_at LIKE ?"),
            (tenant_id, ym + "%"),
        ).fetchone()["n"]


def count_content_month(tenant_id: int, ym: str) -> int:
    with get_conn() as c:
        return c.execute(
            q("SELECT COUNT(*) AS n FROM content_items ci JOIN brands b ON b.id=ci.brand_id "
              "WHERE b.tenant_id=? AND ci.created_at LIKE ?"),
            (tenant_id, ym + "%"),
        ).fetchone()["n"]


def list_all_tenants():
    with get_conn() as c:
        return c.execute(
            "SELECT t.*, (SELECT COUNT(*) FROM brands b WHERE b.tenant_id=t.id) AS brand_count "
            "FROM tenants t ORDER BY t.is_admin DESC, t.id"
        ).fetchall()


def list_all_brands():
    with get_conn() as c:
        return c.execute(
            "SELECT b.*, t.email AS owner_email, "
            "(SELECT brand_hits FROM monitoring_runs r WHERE r.brand_id=b.id AND r.status='done' ORDER BY r.id DESC LIMIT 1) AS last_hits, "
            "(SELECT questions_total FROM monitoring_runs r WHERE r.brand_id=b.id AND r.status='done' ORDER BY r.id DESC LIMIT 1) AS last_total, "
            "(SELECT share_of_voice FROM monitoring_runs r WHERE r.brand_id=b.id AND r.status='done' ORDER BY r.id DESC LIMIT 1) AS last_sov, "
            "(SELECT started_at FROM monitoring_runs r WHERE r.brand_id=b.id ORDER BY r.id DESC LIMIT 1) AS last_run_at "
            "FROM brands b JOIN tenants t ON t.id=b.tenant_id ORDER BY b.id DESC"
        ).fetchall()


# ---- brands ----
def create_brand(tenant_id: int, name: str, domain: str, market: str = "") -> int:
    import secrets as _s
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO brands(tenant_id,name,domain,market,embed_key,created_at) VALUES(?,?,?,?,?,?) RETURNING id"),
            (tenant_id, name, domain.lower().strip(), market, _s.token_urlsafe(16), now()),
        )
        return cur.fetchone()["id"]


def get_brand_by_embed_key(key: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brands WHERE embed_key=?"), (key,)).fetchone()


def list_brands(tenant_id: int):
    with get_conn() as c:
        return c.execute(q(
            "SELECT b.*, "
            "(SELECT share_of_voice FROM monitoring_runs r WHERE r.brand_id=b.id AND r.status='done' ORDER BY r.id DESC LIMIT 1) AS last_sov, "
            "(SELECT started_at FROM monitoring_runs r WHERE r.brand_id=b.id AND r.status='done' ORDER BY r.id DESC LIMIT 1) AS last_run_at "
            "FROM brands b WHERE b.tenant_id=? ORDER BY b.id DESC"
        ), (tenant_id,)).fetchall()


def get_brand(brand_id: int, tenant_id: int | None = None):
    with get_conn() as c:
        if tenant_id is None:
            return c.execute(q("SELECT * FROM brands WHERE id=?"), (brand_id,)).fetchone()
        return c.execute(q("SELECT * FROM brands WHERE id=? AND tenant_id=?"), (brand_id, tenant_id)).fetchone()


def delete_brand(brand_id: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM brands WHERE id=?"), (brand_id,))


def set_auto_schedule(brand_id: int, days: int, time_str: str) -> None:
    """ตั้งตาราง auto-run ต่อแบรนด์: days (0=ปิด, >0=ทุก N วัน) + time_str 'HH:MM' (เวลาไทย)"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET auto_run_days=?, auto_run_time=? WHERE id=?"), (days, time_str, brand_id))


def set_auto_content(brand_id: int, weekly: int) -> None:
    """ตั้งจำนวนร่างคอนเทนต์ที่ระบบสร้างอัตโนมัติต่อสัปดาห์ (0 = ปิด)"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET auto_content_weekly=? WHERE id=?"), (weekly, brand_id))


def touch_auto_content(brand_id: int, ts: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET last_auto_content_at=? WHERE id=?"), (ts, brand_id))


def count_content_since(brand_id: int, ts: str) -> int:
    with get_conn() as c:
        return c.execute(
            q("SELECT COUNT(*) AS n FROM content_items WHERE brand_id=? AND created_at >= ?"), (brand_id, ts)
        ).fetchone()["n"]


def set_auto_image(brand_id: int, on: int) -> None:
    """เปิด/ปิด แนบรูปอัตโนมัติเมื่อสร้างคอนเทนต์ (0/1)"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET auto_image=? WHERE id=?"), (1 if on else 0, brand_id))


def set_brand_facts(brand_id: int, facts: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET facts=? WHERE id=?"), (facts, brand_id))


def set_schema_type(brand_id: int, t) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET schema_type=? WHERE id=?"), (t or None, brand_id))


def set_brand_theme(brand_id: int, theme) -> None:
    """ธีมหน้าบทความใต้โดเมนลูกค้า (JSON) — None = กลับไปใช้ชุดสีของเจอ.AI"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET theme=? WHERE id=?"), (theme or None, brand_id))


def set_brand_site_context(brand_id: int, ctx: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET site_context=? WHERE id=?"), (ctx, brand_id))


def update_content_body(content_id: int, body_md: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE content_items SET body_md=? WHERE id=?"), (body_md, content_id))


def set_image_note(content_id: int, note: str) -> None:
    """บันทึกผลการหารูปประกอบของชิ้นงาน — หน้าคอนเทนต์โชว์ให้คนรู้ว่าทำไมไม่มีรูป"""
    with get_conn() as c:
        c.execute(q("UPDATE content_items SET image_note=? WHERE id=?"), ((note or "")[:300], content_id))


def update_content(content_id: int, title, meta_title, meta_desc, body_md, schema_json, source) -> None:
    """เขียนทับคอนเทนต์ทั้งชิ้น (ใช้ตอน regenerate)"""
    with get_conn() as c:
        c.execute(
            q("UPDATE content_items SET title=?, meta_title=?, meta_desc=?, body_md=?, schema_json=?, source=? WHERE id=?"),
            (title, meta_title, meta_desc, body_md, schema_json, source, content_id),
        )


def set_auto_publish(brand_id: int, days: int) -> None:
    """โหมดเผยแพร่ร่าง auto: -1 = ร่างเท่านั้น, 0 = ทันที, N = หลัง N วัน (review window)"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET auto_publish_days=? WHERE id=?"), (days, brand_id))


def due_auto_drafts(brand_id: int, cutoff_ts: str):
    """ร่างที่ระบบสร้าง (source='auto') ยังเป็น draft และถึงกำหนดเผยแพร่ (created_at <= cutoff)"""
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM content_items WHERE brand_id=? AND status='draft' AND source='auto' AND created_at <= ? ORDER BY id"),
            (brand_id, cutoff_ts),
        ).fetchall()


# ---- questions ----
def add_question(brand_id: int, question: str, lang: str = "th", source: str = "manual") -> int:
    """source: manual (คนเพิ่ม/กดปุ่มสร้าง) | auto (ระบบคิดเพิ่มเองเมื่อปิดครบทุกข้อ — หน้าเว็บติดป้ายให้ลบได้)"""
    import datetime
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO target_questions(brand_id,question,lang,source,created_at) VALUES(?,?,?,?,?) RETURNING id"),
            (brand_id, question.strip(), lang, source, datetime.datetime.now().isoformat(timespec="seconds")),
        )
        return cur.fetchone()["id"]


def list_questions(brand_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM target_questions WHERE brand_id=? ORDER BY id"), (brand_id,)).fetchall()


def published_question_ids(brand_id: int) -> set:
    with get_conn() as c:
        return {r["question_id"] for r in c.execute(
            q("SELECT DISTINCT question_id FROM content_items WHERE brand_id=? AND status='published' AND question_id IS NOT NULL"), (brand_id,)).fetchall()}


def delete_question(qid: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM target_questions WHERE id=?"), (qid,))


# ---- runs / results ----
def list_runs(brand_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM monitoring_runs WHERE brand_id=? ORDER BY id DESC"), (brand_id,)).fetchall()


def get_run(run_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM monitoring_runs WHERE id=?"), (run_id,)).fetchone()


def get_results(run_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM run_results WHERE run_id=? ORDER BY id"), (run_id,)).fetchall()


# ---- site health ----
def add_health_check(brand_id: int, res: dict) -> None:
    import json as _j
    with get_conn() as c:
        c.execute(
            q("INSERT INTO health_checks(brand_id,checked_at,ok,n_fail,n_warn,report) VALUES(?,?,?,?,?,?)"),
            (brand_id, res["checked_at"], 1 if res["ok"] else 0,
             res["n_fail"], res["n_warn"], _j.dumps(res, ensure_ascii=False)),
        )


def add_ai_visibility(brand_id: int, res: dict) -> None:
    import json as _j
    with get_conn() as c:
        c.execute(
            q("INSERT INTO ai_visibility(brand_id,checked_at,asked,cited,named,rate,cost_usd,report)"
              " VALUES(?,?,?,?,?,?,?,?)"),
            (brand_id, res["checked_at"], res["asked"], res["cited"], res["named"],
             res["rate"], res.get("cost_usd") or 0.0, _j.dumps(res, ensure_ascii=False)),
        )
    record_citations(brand_id, "ai", res)


def ai_cost_30d(brand_id: int) -> float:
    """ค่าใช้จ่ายรวม 30 วันล่าสุดของแบรนด์ (USD) — ตอบคำถาม "แพงไหม" ด้วยของจริงแทนการประเมิน"""
    since = (datetime.datetime.now() - datetime.timedelta(days=30)).isoformat(timespec="seconds")
    with get_conn() as c:
        r = c.execute(q("SELECT COALESCE(SUM(cost_usd),0) AS s FROM ai_visibility WHERE brand_id=? AND checked_at>=?"),
                      (brand_id, since)).fetchone()
    return float(r["s"] or 0)


def last_ai_visibility(brand_id: int):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM ai_visibility WHERE brand_id=? ORDER BY checked_at DESC LIMIT 1"),
            (brand_id,),
        ).fetchone()


# ---- Google Search Console ----
def add_gsc_snapshot(brand_id: int, res: dict) -> None:
    """เก็บผลซิงค์ทั้งก้อน (JSON) + ตัวเลขหัว ๆ แยกคอลัมน์ให้หน้าแบรนด์อ่านได้โดยไม่ต้องแกะ JSON"""
    import json as _j
    idx, an = res.get("index") or {}, (res.get("analytics") or {}).get("site") or {}
    with get_conn() as c:
        c.execute(
            q("INSERT INTO gsc_snapshots(brand_id,synced_at,linked,indexed,total,clicks,impressions,report)"
              " VALUES(?,?,?,?,?,?,?,?)"),
            (brand_id, res["synced_at"], 1 if res.get("linked") else 0,
             int(idx.get("indexed") or 0), int(idx.get("total") or 0),
             int(an.get("clicks") or 0), int(an.get("impressions") or 0),
             _j.dumps(res, ensure_ascii=False)),
        )


def last_gsc(brand_id: int):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM gsc_snapshots WHERE brand_id=? ORDER BY synced_at DESC LIMIT 1"),
            (brand_id,),
        ).fetchone()


# ---- Page speed ----
def add_pagespeed(brand_id: int, res: dict) -> None:
    import json as _j
    m, d = res.get("mobile") or {}, res.get("desktop") or {}
    with get_conn() as c:
        c.execute(
            q("INSERT INTO pagespeed_scans(brand_id,checked_at,perf_mobile,perf_desktop,seo_mobile,report) VALUES(?,?,?,?,?,?)"),
            (brand_id, res["checked_at"], (m.get("scores") or {}).get("performance"),
             (d.get("scores") or {}).get("performance"), (m.get("scores") or {}).get("seo"),
             _j.dumps(res, ensure_ascii=False)),
        )


def last_pagespeed(brand_id: int):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM pagespeed_scans WHERE brand_id=? ORDER BY checked_at DESC LIMIT 1"), (brand_id,)
        ).fetchone()


def pagespeed_history(brand_id: int, limit: int = 8):
    with get_conn() as c:
        return c.execute(
            q("SELECT checked_at, perf_mobile, perf_desktop, seo_mobile FROM pagespeed_scans "
              "WHERE brand_id=? ORDER BY checked_at DESC LIMIT ?"), (brand_id, limit)
        ).fetchall()


# ---- Autopilot ----
def set_autopilot(brand_id: int, on: bool, mode: str, content_n: int) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET autopilot=?, autopilot_mode=?, autopilot_content=? WHERE id=?"),
                  (1 if on else 0, mode, content_n, brand_id))


def autopilot_brands():
    with get_conn() as c:
        return c.execute("SELECT * FROM brands WHERE autopilot=1 ORDER BY id").fetchall()


def add_autopilot_run(brand_id: int, log: dict) -> None:
    import json as _j
    with get_conn() as c:
        c.execute(q("INSERT INTO autopilot_runs(brand_id,started_at,finished_at,ok,summary,report) VALUES(?,?,?,?,?,?)"),
                  (brand_id, log["started_at"], log.get("finished_at"), 1 if log.get("ok") else 0,
                   (log.get("summary") or "")[:600], _j.dumps(log, ensure_ascii=False)))


def list_autopilot_runs(brand_id: int, limit: int = 10):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM autopilot_runs WHERE brand_id=? ORDER BY id DESC LIMIT ?"), (brand_id, limit)).fetchall()


def last_autopilot_run(brand_id: int):
    rows = list_autopilot_runs(brand_id, 1)
    return rows[0] if rows else None


# ---- Email campaigns ----
def create_campaign(name, subject, body_md, audience, schedule, attach_report, next_at) -> int:
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO email_campaigns(name,subject,body_md,audience,schedule,attach_report,status,next_at,created_at)"
              " VALUES(?,?,?,?,?,?,'active',?,?) RETURNING id"),
            (name, subject, body_md, audience, schedule, 1 if attach_report else 0, next_at, now()))
        return cur.fetchone()["id"]


def list_campaigns():
    with get_conn() as c:
        return c.execute(
            "SELECT ec.*, (SELECT COUNT(*) FROM email_log l WHERE l.campaign_id=ec.id AND l.ok=1) AS sent_ok, "
            "(SELECT COUNT(*) FROM email_log l WHERE l.campaign_id=ec.id AND l.ok=0) AS sent_fail "
            "FROM email_campaigns ec ORDER BY ec.id DESC").fetchall()


def get_campaign(cid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM email_campaigns WHERE id=?"), (cid,)).fetchone()


def due_campaigns(now_iso: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM email_campaigns WHERE status='active' AND next_at IS NOT NULL AND next_at<=? ORDER BY id"),
                         (now_iso,)).fetchall()


def touch_campaign(cid: int, last_sent_at: str, next_at, status: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE email_campaigns SET last_sent_at=?, next_at=?, status=? WHERE id=?"), (last_sent_at, next_at, status, cid))


def set_campaign_status(cid: int, status: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE email_campaigns SET status=? WHERE id=?"), (status, cid))


def delete_campaign(cid: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM email_campaigns WHERE id=?"), (cid,))


def add_email_log(campaign_id, tenant_id, to_email, brand_id, ok: bool, error: str) -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO email_log(campaign_id,tenant_id,to_email,brand_id,sent_at,ok,error) VALUES(?,?,?,?,?,?,?)"),
                  (campaign_id, tenant_id, to_email, brand_id, now(), 1 if ok else 0, error or None))


def list_email_log(limit: int = 30):
    with get_conn() as c:
        return c.execute(
            "SELECT l.*, ec.name AS campaign_name, b.name AS brand_name FROM email_log l "
            "LEFT JOIN email_campaigns ec ON ec.id=l.campaign_id LEFT JOIN brands b ON b.id=l.brand_id "
            + q("ORDER BY l.id DESC LIMIT ?"), (limit,)).fetchall()


# ---- Analytics chat ----
def add_chat_message(brand_id: int, role: str, content: str) -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO chat_messages(brand_id,role,content,created_at) VALUES(?,?,?,?)"),
                  (brand_id, role, content, now()))


def list_chat_messages(brand_id: int, limit: int = 40):
    with get_conn() as c:
        rows = c.execute(q("SELECT * FROM chat_messages WHERE brand_id=? ORDER BY id DESC LIMIT ?"), (brand_id, limit)).fetchall()
    return list(reversed(rows))


def clear_chat(brand_id: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM chat_messages WHERE brand_id=?"), (brand_id,))


# ---- Google AI Overview / AI Mode ----
def set_aiserp_auto(brand_id: int, on: bool) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET aiserp_auto=? WHERE id=?"), (1 if on else 0, brand_id))


def aiserp_auto_brands():
    """แบรนด์ที่เปิดเช็ค Google AI อัตโนมัติ พร้อมจำนวนคำถาม — ไว้ประเมินโควตา SerpApi ต่อรอบ"""
    with get_conn() as c:
        return c.execute(
            "SELECT b.id, b.name, (SELECT COUNT(*) FROM target_questions t WHERE t.brand_id=b.id) AS n_questions "
            "FROM brands b WHERE b.aiserp_auto=1 ORDER BY b.id").fetchall()


def add_ai_serp(brand_id: int, res: dict) -> None:
    import json as _j
    bk = res.get("by_kind") or {}
    ov, md = bk.get("overview") or {}, bk.get("mode") or {}
    with get_conn() as c:
        c.execute(
            q("INSERT INTO ai_serp_checks(brand_id,checked_at,asked,overview_shown,overview_hit,mode_hit,searches,report)"
              " VALUES(?,?,?,?,?,?,?,?)"),
            (brand_id, res["checked_at"], res.get("asked") or 0, ov.get("shown") or 0,
             (ov.get("cited") or 0) + (ov.get("named") or 0), (md.get("cited") or 0) + (md.get("named") or 0),
             res.get("searches") or 0, _j.dumps(res, ensure_ascii=False)),
        )
    record_citations(brand_id, "aiserp", res)


# ---- แหล่งอ้างอิงของ AI (app/citation_types.py) ----
def record_citations(brand_id: int, source: str, report: dict) -> int:
    """บันทึกลิงก์ที่ AI อ้างจากรายงาน 1 รอบ — ลบของรอบเดียวกัน (brand+source+checked_at) ก่อน จึงเรียกซ้ำได้
    ล้มแล้วไม่ทำให้การบันทึกรายงานหลักพัง (รายงานยังอยู่ ดึงย้อนหลังได้)"""
    from . import citation_types as ct
    try:
        rows = ct.rows_from_report(source, report)
        at = (report or {}).get("checked_at")
        with get_conn() as c:
            if at:
                c.execute(q("DELETE FROM citations WHERE brand_id=? AND source=? AND checked_at=?"), (brand_id, source, at))
            for r in rows:
                c.execute(q("INSERT INTO citations(brand_id,source,engine,question_id,question,checked_at,url,host)"
                            " VALUES(?,?,?,?,?,?,?,?)"),
                          (brand_id, source, r["engine"], r["question_id"], r["question"], r["checked_at"], r["url"], r["host"]))
        return len(rows)
    except Exception:
        return 0


def backfill_citations(brand_id: int) -> int:
    """ดึงลิงก์จากรายงานเก่าที่ยังไม่อยู่ในตาราง citations (รายงานก่อนมีฟีเจอร์นี้) — ไม่ถาม AI ใหม่ ไม่เสียเงิน"""
    import json as _j
    with get_conn() as c:
        have = {(r["source"], r["checked_at"]) for r in c.execute(
            q("SELECT DISTINCT source, checked_at FROM citations WHERE brand_id=?"), (brand_id,)).fetchall()}
        reports = [("ai", r) for r in c.execute(q("SELECT checked_at, report FROM ai_visibility WHERE brand_id=?"), (brand_id,)).fetchall()]
        reports += [("aiserp", r) for r in c.execute(q("SELECT checked_at, report FROM ai_serp_checks WHERE brand_id=?"), (brand_id,)).fetchall()]
    n = 0
    for source, r in reports:
        if (source, r["checked_at"]) in have or not r["report"]:
            continue
        try:
            n += record_citations(brand_id, source, _j.loads(r["report"]))
        except Exception:
            continue
    return n


def list_citations(brand_id: int, since: str | None = None) -> list:
    with get_conn() as c:
        if since:
            return c.execute(q("SELECT source, engine, question_id, question, checked_at, url, host FROM citations"
                               " WHERE brand_id=? AND checked_at>=? ORDER BY checked_at"), (brand_id, since)).fetchall()
        return c.execute(q("SELECT source, engine, question_id, question, checked_at, url, host FROM citations"
                           " WHERE brand_id=? ORDER BY checked_at"), (brand_id,)).fetchall()


def host_types() -> dict:
    with get_conn() as c:
        return {r["host"]: r["type"] for r in c.execute("SELECT host, type FROM host_types").fetchall()}


def set_host_type(host: str, type_: str, source: str = "admin") -> None:
    """ตั้งประเภทของโดเมน (ใช้ทุกแบรนด์) — ค่าที่แอดมินตั้งไม่ถูก LLM เขียนทับ"""
    host = (host or "").strip().lower()
    if not host:
        return
    with get_conn() as c:
        cur = c.execute(q("SELECT source FROM host_types WHERE host=?"), (host,)).fetchone()
        if cur and cur["source"] == "admin" and source != "admin":
            return
        if cur:
            c.execute(q("UPDATE host_types SET type=?, source=?, updated_at=? WHERE host=?"), (type_, source, now(), host))
        else:
            c.execute(q("INSERT INTO host_types(host,type,source,updated_at) VALUES(?,?,?,?)"), (host, type_, source, now()))


def set_brand_citation_profile(brand_id: int, social_urls: str, competitors: str | None) -> None:
    """เพจโซเชียลของแบรนด์ + รายชื่อคู่แข่ง · competitors None = กลับไปให้ระบบเดา"""
    with get_conn() as c:
        c.execute(q("UPDATE brands SET social_urls=?, competitors=? WHERE id=?"), (social_urls or None, competitors, brand_id))


def add_pattern_cards(brand_id: int, cards: list) -> None:
    """บันทึกการ์ดรอบใหม่ · เก็บแค่ 3 รอบล่าสุดต่อแบรนด์"""
    import json as _json
    with get_conn() as c:
        c.execute(q("INSERT INTO pattern_cards(brand_id, created_at, cards) VALUES(?,?,?)"),
                  (brand_id, now(), _json.dumps(cards, ensure_ascii=False)))
        old = c.execute(q("SELECT id FROM pattern_cards WHERE brand_id=? ORDER BY id DESC"), (brand_id,)).fetchall()[3:]
        for r in old:
            c.execute(q("DELETE FROM pattern_cards WHERE id=?"), (r["id"],))


def last_pattern_cards(brand_id: int):
    """{created_at, cards} ของรอบล่าสุด หรือ None"""
    import json as _json
    with get_conn() as c:
        r = c.execute(q("SELECT created_at, cards FROM pattern_cards WHERE brand_id=? ORDER BY id DESC LIMIT 1"),
                      (brand_id,)).fetchone()
    if not r:
        return None
    try:
        return {"created_at": r["created_at"], "cards": _json.loads(r["cards"])}
    except Exception:
        return None


def add_offsite_post(brand_id: int, channel: str, question: str, text: str, link: str, source: str, due_at: str) -> int:
    with get_conn() as c:
        return c.execute(q("INSERT INTO offsite_posts(brand_id,channel,question,text,link,source,status,due_at,created_at) "
                           "VALUES(?,?,?,?,?,?,'ready',?,?) RETURNING id"),
                         (brand_id, channel, question, text, link, source, due_at, now())).fetchone()["id"]


def list_offsite_posts(brand_id: int, status: str | None = None, since: str | None = None):
    sql, args = "SELECT * FROM offsite_posts WHERE brand_id=?", [brand_id]
    if status:
        sql, args = sql + " AND status=?", args + [status]
    if since:
        sql, args = sql + " AND created_at>=?", args + [since]
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY COALESCE(due_at, created_at), id"), tuple(args)).fetchall()


def get_offsite_post(post_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM offsite_posts WHERE id=?"), (post_id,)).fetchone()


def set_offsite_post(post_id: int, status: str, post_url: str | None = None, text: str | None = None) -> None:
    with get_conn() as c:
        if text is not None:
            c.execute(q("UPDATE offsite_posts SET text=? WHERE id=?"), (text, post_id))
        c.execute(q("UPDATE offsite_posts SET status=?, post_url=?, posted_at=? WHERE id=?"),
                  (status, post_url, now() if status == "posted" else None, post_id))


def approve_offsite_post(post_id: int, channel: str, by: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE offsite_posts SET status='approved', channel=?, approved_at=?, approved_by=?, error=NULL, auto_hold=NULL WHERE id=?"),
                  (channel, now(), by, post_id))


def auto_approve_offsite_post(post_id: int, channel: str, by: str, due_at: str) -> bool:
    """ระบบอนุมัติเอง — เฉพาะที่ยังรออยู่ และแบรนด์ยังเปิดอนุมัติอัตโนมัติ (กันชนกับคนที่เพิ่งกดข้าม/ปิด)"""
    with get_conn() as c:
        return c.execute(q("UPDATE offsite_posts SET status='approved', channel=?, approved_at=?, approved_by=?, due_at=?, auto_hold=NULL, auto_at=? "
                           "WHERE id=? AND status='ready' AND brand_id IN (SELECT id FROM brands WHERE post_auto IS NOT NULL)"),
                         (channel, now(), by, due_at, now(), post_id)).rowcount > 0


def hold_offsite_post(post_id: int, why: str, at: str | None = None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE offsite_posts SET auto_hold=?, auto_at=? WHERE id=? AND status='ready'"), (why, at or now(), post_id))


def post_auto_brands():
    with get_conn() as c:
        return c.execute("SELECT * FROM brands WHERE post_auto IS NOT NULL ORDER BY id").fetchall()


def set_post_auto(brand_id: int, val: str | None) -> None:
    """ปิด (None) = โพสต์ที่ระบบอนุมัติไว้กลับไปรอคน · เปิด = ตรวจโพสต์ที่รออยู่ใหม่ทันที"""
    with get_conn() as c:
        was = c.execute(q("SELECT post_auto FROM brands WHERE id=?"), (brand_id,)).fetchone()
        c.execute(q("UPDATE brands SET post_auto=? WHERE id=?"), (val, brand_id))
        if val is None:
            c.execute(q("UPDATE offsite_posts SET status='ready', approved_at=NULL, approved_by=NULL WHERE brand_id=? AND status='approved' AND approved_by='auto'"), (brand_id,))
        elif was and not was["post_auto"]:
            c.execute(q("UPDATE offsite_posts SET auto_at=NULL WHERE brand_id=? AND status='ready'"), (brand_id,))


def unapprove_offsite_post(post_id: int, error: str | None = None) -> None:
    """กลับเป็น ready (ยกเลิกอนุมัติ หรือโพสต์ไม่สำเร็จ — error บอกเหตุ)"""
    with get_conn() as c:
        c.execute(q("UPDATE offsite_posts SET status='ready', approved_at=NULL, approved_by=NULL, error=? WHERE id=?"),
                  (error, post_id))


def due_approved_posts(before: str, limit: int = 10):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM offsite_posts WHERE status='approved' AND (due_at IS NULL OR due_at<=?) "
                           "ORDER BY due_at, id LIMIT ?"), (before, limit)).fetchall()


def set_brand_kit(brand_id: int, kit_json: str | None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET brand_kit=? WHERE id=?"), (kit_json, brand_id))


def clear_offsite_images(brand_id: int) -> None:
    """ชุดแบรนด์เปลี่ยน → ทิ้งการ์ดที่ทำไว้ของโพสต์ที่ยังไม่ได้โพสต์ ให้ทำใหม่ด้วยค่าใหม่"""
    with get_conn() as c:
        c.execute(q("UPDATE offsite_posts SET image_url=NULL WHERE brand_id=? AND status IN ('ready','approved')"), (brand_id,))


def set_offsite_image(post_id: int, url: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE offsite_posts SET image_url=? WHERE id=?"), (url, post_id))


def save_brand_channel(brand_id: int, channel: str, account_id: str, account_name: str, token_enc: str,
                       extra: str | None, by: str) -> None:
    """เชื่อมใหม่ทับของเดิม (หนึ่งแบรนด์ หนึ่งบัญชีต่อช่องทาง)"""
    was = get_brand_channel(brand_id, channel)
    if was and was["account_id"] != account_id:          # เพจใหม่ = ต้องไว้ใจกันใหม่ ปิดอนุมัติอัตโนมัติ
        set_post_auto(brand_id, None)
    with get_conn() as c:
        c.execute(q("DELETE FROM brand_channels WHERE brand_id=? AND channel=?"), (brand_id, channel))
        c.execute(q("INSERT INTO brand_channels(brand_id,channel,account_id,account_name,token_enc,extra,status,connected_by,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,'active',?,?,?)"),
                  (brand_id, channel, account_id, account_name, token_enc, extra, by, now(), now()))


def list_brand_channels(brand_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_channels WHERE brand_id=? ORDER BY channel"), (brand_id,)).fetchall()


def get_brand_channel(brand_id: int, channel: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_channels WHERE brand_id=? AND channel=?"), (brand_id, channel)).fetchone()


def set_brand_channel_status(brand_id: int, channel: str, status: str, error: str | None = None, token_enc: str | None = None) -> None:
    with get_conn() as c:
        if token_enc:
            c.execute(q("UPDATE brand_channels SET token_enc=? WHERE brand_id=? AND channel=?"), (token_enc, brand_id, channel))
        c.execute(q("UPDATE brand_channels SET status=?, last_error=?, updated_at=? WHERE brand_id=? AND channel=?"),
                  (status, error, now(), brand_id, channel))


def delete_brand_channel(brand_id: int, channel: str) -> None:
    """ยกเลิกการเชื่อม: ลบโทเคน · โพสต์ที่อนุมัติไว้ทางช่องทางนี้กลับเป็น ready · ปิดอนุมัติอัตโนมัติ"""
    set_post_auto(brand_id, None)
    with get_conn() as c:
        c.execute(q("DELETE FROM brand_channels WHERE brand_id=? AND channel=?"), (brand_id, channel))
        c.execute(q("UPDATE offsite_posts SET status='ready', approved_at=NULL, approved_by=NULL WHERE brand_id=? AND channel=? AND status='approved'"),
                  (brand_id, channel))


def put_channel_pending(brand_id: int, kind: str, data_enc: str) -> int:
    with get_conn() as c:
        c.execute(q("DELETE FROM channel_pending WHERE brand_id=? AND kind=?"), (brand_id, kind))
        return c.execute(q("INSERT INTO channel_pending(brand_id,kind,data_enc,created_at) VALUES(?,?,?,?) RETURNING id"),
                         (brand_id, kind, data_enc, now())).fetchone()["id"]


# ---- ลิงก์เชื่อมเพจ (app/connect_link.py) ----
def add_connect_link(brand_id: int, token_hash: str, token_enc: str, created_by: str, expires_at: str) -> int:
    with get_conn() as c:
        return c.execute(q("INSERT INTO connect_links(brand_id,token_hash,token_enc,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?) RETURNING id"),
                         (brand_id, token_hash, token_enc, (created_by or "")[:120], now(), expires_at)).fetchone()["id"]


def get_connect_link(token_hash: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM connect_links WHERE token_hash=?"), (token_hash,)).fetchone()


def connect_links_of_brand(brand_id: int, limit: int = 10):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM connect_links WHERE brand_id=? ORDER BY id DESC LIMIT ?"), (brand_id, limit)).fetchall()


CONNECT_LINK_FIELDS = {"expires_at", "sent_at", "sent_via", "sent_count", "opened_at", "used_at", "used_note", "revoked_at"}


def update_connect_link(link_id: int, **f) -> None:
    cols = [k for k in f if k in CONNECT_LINK_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE connect_links SET {', '.join(k + '=?' for k in cols)} WHERE id=?"), (*[f[k] for k in cols], link_id))


def revoke_connect_links(brand_id: int, except_id: int | None = None) -> int:
    with get_conn() as c:
        cur = c.execute(q("UPDATE connect_links SET revoked_at=? WHERE brand_id=? AND revoked_at IS NULL AND id<>?"),
                        (now(), brand_id, except_id or 0))
        return cur.rowcount or 0


def line_users_of_brand(brand_id: int) -> list[str]:
    """บัญชี LINE ของลูกค้าแบรนด์นี้ (ที่ผูกกับแบรนด์เอง + ลีดในใบเสนอราคาของแบรนด์ + บัญชีที่คุยเรื่องลีดนั้น) · ไม่รวมลีดที่ขอไม่รับข้อความ"""
    with get_conn() as c:
        rows = c.execute(q("SELECT DISTINCT l.id FROM quotes qt JOIN leads l ON l.id=qt.lead_id WHERE qt.brand_id=? AND l.unsub_at IS NULL"),
                         (brand_id,)).fetchall()
    out: list[str] = [r["line_user_id"] for r in brand_lines(brand_id)]
    for r in rows:
        for uid in line_users_of_lead(r["id"]):
            if uid and uid not in out:
                out.append(uid)
    return out


# ---- LINE ที่ผูกกับแบรนด์ (app/brand_line.py) ----
def set_brand_line_link(brand_id: int, token_hash: str, token_enc: str, by: str, expires_at: str) -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO brand_line_links(brand_id,token_hash,token_enc,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?) ON CONFLICT (brand_id) DO UPDATE SET "
                    "token_hash=excluded.token_hash, token_enc=excluded.token_enc, created_by=excluded.created_by, created_at=excluded.created_at, "
                    "expires_at=excluded.expires_at, opened_at=NULL"), (brand_id, token_hash, token_enc, (by or "")[:120], now(), expires_at))


def get_brand_line_link(token_hash: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_line_links WHERE token_hash=?"), (token_hash,)).fetchone()


def brand_line_link_of(brand_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_line_links WHERE brand_id=?"), (brand_id,)).fetchone()


def open_brand_line_link(brand_id: int) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brand_line_links SET opened_at=? WHERE brand_id=? AND opened_at IS NULL"), (now(), brand_id))


def drop_brand_line_link(brand_id: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM brand_line_links WHERE brand_id=?"), (brand_id,))


def brand_lines(brand_id: int) -> list:
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_lines WHERE brand_id=? ORDER BY id"), (brand_id,)).fetchall()


def link_brand_line(brand_id: int, uid: str, name: str, via: str) -> bool:
    """True = เพิ่งผูกใหม่ · ผูกอยู่แล้ว = อัปเดตชื่อเท่านั้น"""
    with get_conn() as c:
        if c.execute(q("INSERT INTO brand_lines(brand_id,line_user_id,display_name,via,created_at) VALUES(?,?,?,?,?) ON CONFLICT (brand_id, line_user_id) DO NOTHING RETURNING id"),
                     (brand_id, uid, (name or "")[:120], via, now())).fetchone():
            return True
        c.execute(q("UPDATE brand_lines SET display_name=? WHERE brand_id=? AND line_user_id=?"), ((name or "")[:120], brand_id, uid))
        return False


def unlink_brand_line(brand_id: int, row_id: int) -> bool:
    with get_conn() as c:
        return bool(c.execute(q("DELETE FROM brand_lines WHERE id=? AND brand_id=? RETURNING id"), (row_id, brand_id)).fetchone())


def claim_brand_line_welcome(brand_id: int, uid: str):
    """จองส่งการ์ดต้อนรับ (callback กับ follow มาพร้อมกันได้) · None = ส่งไปแล้ว"""
    with get_conn() as c:
        return c.execute(q("UPDATE brand_lines SET welcomed_at=? WHERE brand_id=? AND line_user_id=? AND welcomed_at IS NULL RETURNING via"), (now(), brand_id, uid)).fetchone()


def reset_brand_line_welcome(brand_id: int, uid: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brand_lines SET welcomed_at=NULL WHERE brand_id=? AND line_user_id=?"), (brand_id, uid))


def brand_lines_waiting(uid: str) -> list:
    with get_conn() as c:
        return c.execute(q("SELECT * FROM brand_lines WHERE line_user_id=? AND welcomed_at IS NULL ORDER BY id"), (uid,)).fetchall()


def get_channel_pending(brand_id: int, kind: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM channel_pending WHERE brand_id=? AND kind=?"), (brand_id, kind)).fetchone()


def drop_channel_pending(brand_id: int, kind: str) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM channel_pending WHERE brand_id=? AND kind=?"), (brand_id, kind))


def offsite_post_urls(brand_id: int) -> list[str]:
    """ลิงก์โพสต์ที่ลูกค้าโพสต์แล้ว — นับเป็น "อ้างเรา" เมื่อ AI อ้าง"""
    with get_conn() as c:
        return [r["post_url"] for r in c.execute(
            q("SELECT post_url FROM offsite_posts WHERE brand_id=? AND status='posted' AND post_url IS NOT NULL"),
            (brand_id,)).fetchall()]


def add_review_contacts(brand_id: int, rows: list, consent_source: str) -> int:
    """เพิ่มรายชื่อที่ยินยอมแล้ว · อีเมลที่มีอยู่แล้ว (รวมคนที่เลิกรับ) ไม่เพิ่มซ้ำ ไม่ปลุกคนที่เลิกรับ · คืนจำนวนที่เพิ่ม"""
    import secrets as _sec
    added = 0
    with get_conn() as c:
        have = {r["email"] for r in c.execute(q("SELECT email FROM review_contacts WHERE brand_id=?"), (brand_id,)).fetchall()}
        for r in rows:
            if r["email"] in have:
                continue
            c.execute(q("INSERT INTO review_contacts(brand_id,name,email,consent_source,consent_at,status,token,created_at) "
                        "VALUES(?,?,?,?,?,'pending',?,?)"),
                      (brand_id, r.get("name") or None, r["email"], consent_source[:300], now(), _sec.token_urlsafe(18), now()))
            have.add(r["email"])
            added += 1
    return added


def review_contact_counts(brand_id: int) -> dict:
    with get_conn() as c:
        rows = c.execute(q("SELECT status, COUNT(*) n FROM review_contacts WHERE brand_id=? GROUP BY status"), (brand_id,)).fetchall()
    out = {"pending": 0, "sent": 0, "unsubscribed": 0, "failed": 0}
    out.update({r["status"]: r["n"] for r in rows})
    return out


def list_review_contacts(brand_id: int, status: str | None = None, limit: int = 200):
    sql, args = "SELECT * FROM review_contacts WHERE brand_id=?", [brand_id]
    if status:
        sql, args = sql + " AND status=?", args + [status]
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY id LIMIT ?"), tuple(args + [limit])).fetchall()


def review_sent_since(brand_id: int, since: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) n FROM review_contacts WHERE brand_id=? AND sent_at>=?"), (brand_id, since)).fetchone()["n"]


def set_review_contact(contact_id: int, status: str, error: str | None = None, at: str | None = None) -> None:
    with get_conn() as c:
        if status == "sent":
            c.execute(q("UPDATE review_contacts SET status=?, error=?, sent_at=? WHERE id=?"), (status, error, at or now(), contact_id))
        else:
            c.execute(q("UPDATE review_contacts SET status=?, error=? WHERE id=?"), (status, error, contact_id))


def review_contact_by_token(token: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM review_contacts WHERE token=?"), (token,)).fetchone()


def unsubscribe_review_contact(token: str) -> bool:
    with get_conn() as c:
        r = c.execute(q("UPDATE review_contacts SET status='unsubscribed' WHERE token=?"), (token,))
        return (r.rowcount or 0) > 0


def delete_review_contact(brand_id: int, contact_id: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM review_contacts WHERE id=? AND brand_id=?"), (contact_id, brand_id))


def set_brand_reviews(brand_id: int, review_url: str | None, auto: bool) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET review_url=?, review_auto=? WHERE id=?"), (review_url or None, 1 if auto else 0, brand_id))


def grant_brand_partner(brand_id: int, partner_id: int) -> bool:
    """ให้สิทธิ์ตัวแทนดูแลแบรนด์ · มีสิทธิ์อยู่แล้ว = ไม่ทำซ้ำ (คืน False)"""
    with get_conn() as c:
        if c.execute(q("SELECT 1 FROM brand_partners WHERE brand_id=? AND partner_id=? AND revoked_at IS NULL"),
                     (brand_id, partner_id)).fetchone():
            return False
        c.execute(q("INSERT INTO brand_partners(brand_id, partner_id, granted_at) VALUES(?,?,?)"), (brand_id, partner_id, now()))
        return True


def revoke_brand_partner(brand_id: int, partner_id: int) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brand_partners SET revoked_at=? WHERE brand_id=? AND partner_id=? AND revoked_at IS NULL"),
                  (now(), brand_id, partner_id))


def brand_partner_ok(brand_id: int, partner_id: int) -> bool:
    with get_conn() as c:
        return bool(c.execute(q("SELECT 1 FROM brand_partners WHERE brand_id=? AND partner_id=? AND revoked_at IS NULL"),
                              (brand_id, partner_id)).fetchone())


def partners_of_brand(brand_id: int):
    """ตัวแทนที่มีสิทธิ์อยู่ตอนนี้"""
    with get_conn() as c:
        return c.execute(q("SELECT p.id, p.name, p.company, p.display_name, p.code, p.email, bp.granted_at FROM brand_partners bp "
                           "JOIN partners p ON p.id=bp.partner_id WHERE bp.brand_id=? AND bp.revoked_at IS NULL ORDER BY bp.id"),
                         (brand_id,)).fetchall()


def brands_of_partner(partner_id: int):
    """แบรนด์ที่ตัวแทนดูแลอยู่ (สิทธิ์ยังไม่ถูกถอน)"""
    with get_conn() as c:
        return c.execute(q("SELECT b.id, b.name, b.domain, bp.granted_at FROM brand_partners bp JOIN brands b ON b.id=bp.brand_id "
                           "WHERE bp.partner_id=? AND bp.revoked_at IS NULL ORDER BY b.name"), (partner_id,)).fetchall()


def owner_agent_of_tenant(tenant_id: int):
    """ตัวแทนขายที่ปิดการขายลูกค้ารายนี้ (ใบเสนอราคาที่จ่ายแล้วล่าสุด) · ยัง active เท่านั้น · ไม่มี = None"""
    with get_conn() as c:
        return c.execute(q("SELECT p.* FROM quotes qt LEFT JOIN leads l ON l.id=qt.lead_id "
                           "JOIN partners p ON p.id=COALESCE(qt.agent_id, l.partner_id) "
                           "WHERE qt.tenant_id=? AND qt.status='paid' AND p.kind='agent' AND p.status='active' "
                           "ORDER BY qt.id DESC LIMIT 1"), (tenant_id,)).fetchone()


def log_partner_action(brand_id: int, partner_id: int, action: str, detail: str = "") -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO partner_actions(brand_id, partner_id, action, detail, created_at) VALUES(?,?,?,?,?)"),
                  (brand_id, partner_id, action, (detail or "")[:300], now()))


def partner_actions(brand_id: int, limit: int = 50):
    with get_conn() as c:
        return c.execute(q("SELECT a.*, p.name AS partner_name, p.company AS partner_company, p.display_name AS partner_display FROM partner_actions a "
                           "JOIN partners p ON p.id=a.partner_id WHERE a.brand_id=? ORDER BY a.id DESC LIMIT ?"),
                         (brand_id, limit)).fetchall()


def last_ai_serp(brand_id: int):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM ai_serp_checks WHERE brand_id=? ORDER BY checked_at DESC LIMIT 1"), (brand_id,)
        ).fetchone()


def last_health_check(brand_id: int):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM health_checks WHERE brand_id=? ORDER BY checked_at DESC LIMIT 1"), (brand_id,)
        ).fetchone()


def last_published_at(brand_id: int):
    with get_conn() as c:
        r = c.execute(
            q("SELECT MAX(published_at) AS d FROM content_items WHERE brand_id=? AND status='published'"),
            (brand_id,),
        ).fetchone()
        return r["d"] if r else None


# ---- Google rank tracking ----
# 1 รอบเช็ค = หลายแถวที่ใช้ checked_at เดียวกัน (ไม่มีตาราง run แยก — group ด้วย checked_at)
def add_rank_result(brand_id, question_id, question, position, url, engine, checked_at) -> None:
    with get_conn() as c:
        c.execute(
            q("INSERT INTO rank_results(brand_id,question_id,question,position,url,engine,checked_at) "
              "VALUES(?,?,?,?,?,?,?)"),
            (brand_id, question_id, question, position, url, engine, checked_at),
        )


def rank_batches(brand_id: int, limit: int = 12):
    """สรุปรายรอบ (ใหม่→เก่า): กี่คำถาม, ติดกี่คำถาม, อันดับเฉลี่ยเฉพาะที่ติด"""
    with get_conn() as c:
        return c.execute(
            q("SELECT checked_at, COUNT(*) AS total, "
              "SUM(CASE WHEN position IS NOT NULL THEN 1 ELSE 0 END) AS ranked, "
              "AVG(position) AS avg_pos "
              "FROM rank_results WHERE brand_id=? GROUP BY checked_at ORDER BY checked_at DESC LIMIT ?"),
            (brand_id, limit),
        ).fetchall()


def rank_results_at(brand_id: int, checked_at: str):
    with get_conn() as c:
        return c.execute(
            q("SELECT * FROM rank_results WHERE brand_id=? AND checked_at=? ORDER BY "
              "CASE WHEN position IS NULL THEN 1 ELSE 0 END, position, id"),
            (brand_id, checked_at),
        ).fetchall()


def last_rank_check(brand_id: int):
    with get_conn() as c:
        row = c.execute(
            q("SELECT MAX(checked_at) AS ts FROM rank_results WHERE brand_id=?"), (brand_id,)
        ).fetchone()
        return row["ts"] if row else None


# ---- content items ----
def create_content_item(brand_id, question_id, lang, title, meta_title, meta_desc, body_md, schema_json, source) -> int:
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO content_items(brand_id,question_id,lang,title,meta_title,meta_desc,body_md,schema_json,source,status,created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?) RETURNING id"),
            (brand_id, question_id, lang, title, meta_title, meta_desc, body_md, schema_json, source, "draft", now()),
        )
        return cur.fetchone()["id"]


def list_content(brand_id):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM content_items WHERE brand_id=? ORDER BY id DESC"), (brand_id,)).fetchall()


def get_content(content_id):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM content_items WHERE id=?"), (content_id,)).fetchone()


def delete_content(content_id) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM content_items WHERE id=?"), (content_id,))


def mark_content_published(content_id, wp_post_id, wp_link) -> None:
    with get_conn() as c:
        c.execute(
            q("UPDATE content_items SET status='published', wp_post_id=?, wp_link=?, published_at=? WHERE id=?"),
            (wp_post_id, wp_link, now(), content_id),
        )


def get_sov_impact(brand_id: int):
    """คืน dict: runs ทั้งหมด + จุด publish + per-question before/after"""
    with get_conn() as c:
        runs = c.execute(
            q("SELECT id, started_at, share_of_voice, brand_hits, questions_total "
              "FROM monitoring_runs WHERE brand_id=? AND status='done' ORDER BY id"),
            (brand_id,),
        ).fetchall()
        publishes = c.execute(
            q("SELECT id, title, published_at, wp_link, question_id "
              "FROM content_items WHERE brand_id=? AND status='published' AND published_at IS NOT NULL ORDER BY published_at"),
            (brand_id,),
        ).fetchall()
        # per-question SoV: นับ brand_present ต่อ run
        q_rows = c.execute(
            q("SELECT rr.run_id, rr.question_id, rr.question, rr.brand_present, rr.position "
              "FROM run_results rr "
              "JOIN monitoring_runs mr ON mr.id=rr.run_id "
              "WHERE mr.brand_id=? AND mr.status='done' AND COALESCE(rr.error,0)=0 ORDER BY rr.run_id"),
            (brand_id,),
        ).fetchall()
    return {
        "runs": [dict(r) for r in runs],
        "publishes": [dict(p) for p in publishes],
        "question_results": [dict(r) for r in q_rows],
    }


def get_content_gaps(brand_id: int):
    """หา 'ช่องว่าง' คอนเทนต์: คำถามที่แบรนด์ยังไม่ปรากฏในผลค้นเว็บ (SoV = web_search_presence ไม่ใช่ AI) จาก run ล่าสุด
    จัดระดับ: critical (ไม่มีคอนเทนต์) > draft (มีร่าง) > stale (เผยแพร่แล้วยังไม่โผล่) > unmeasured
    คืน dict: has_run, last_run_at, gaps[], critical, total_gaps, q_total
    """
    with get_conn() as c:
        run = c.execute(
            q("SELECT id, started_at FROM monitoring_runs WHERE brand_id=? AND status='done' ORDER BY id DESC LIMIT 1"),
            (brand_id,),
        ).fetchone()
        questions = c.execute(
            q("SELECT id, question, lang FROM target_questions WHERE brand_id=? ORDER BY id"), (brand_id,)
        ).fetchall()
        content_rows = c.execute(
            q("SELECT question_id, status FROM content_items WHERE brand_id=?"), (brand_id,)
        ).fetchall()
        present_map = {}
        if run:
            for r in c.execute(q("SELECT question_id, brand_present FROM run_results WHERE run_id=? AND COALESCE(error,0)=0"), (run["id"],)).fetchall():
                if r["question_id"] is not None:
                    present_map[r["question_id"]] = bool(r["brand_present"])
    has_content, has_published = set(), set()
    for r in content_rows:
        if r["question_id"] is not None:
            has_content.add(r["question_id"])
            if r["status"] == "published":
                has_published.add(r["question_id"])
    gaps = []
    if run:
        for qq in questions:
            qid = qq["id"]
            if present_map.get(qid):
                continue  # โผล่แล้ว ไม่ใช่ gap
            if qid not in present_map:
                level, reason = "unmeasured", "ยังไม่เคยวัด — รัน monitor"
            elif qid not in has_content:
                level, reason = "critical", "ยังไม่โผล่ + ยังไม่มีคอนเทนต์"
            elif qid not in has_published:
                level, reason = "draft", "มีร่างแล้ว ยังไม่เผยแพร่"
            else:
                level, reason = "stale", "เผยแพร่แล้วแต่ยังไม่โผล่"
            gaps.append({"question_id": qid, "question": qq["question"], "lang": qq["lang"],
                         "level": level, "reason": reason})
        order = {"critical": 0, "draft": 1, "stale": 2, "unmeasured": 3}
        gaps.sort(key=lambda g: order.get(g["level"], 9))
    return {
        "has_run": bool(run),
        "last_run_at": run["started_at"] if run else None,
        "gaps": gaps,
        "critical": sum(1 for g in gaps if g["level"] == "critical"),
        "total_gaps": len(gaps),
        "q_total": len(questions),
    }


# ---- ลูกค้าเป้าหมาย (leads) + การตัดสินใจของผู้บริหารเอเจนต์ ----
LEAD_FIELDS = {"name", "email", "contact", "consent", "status", "score", "audit_json", "audit_at", "token", "notes", "ip", "site_url", "domain",
               "line_user_id", "package", "monthly_thb", "last_contacted_at", "unsub_at", "src", "deep_json", "deep_ai_json", "call_json", "exp_arm", "partner_id", "email_src", "lang", "snapshot_json",
               "deal_value", "next_action", "next_at", "next_kind", "next_alerted_at", "audit_by", "agent_status",
               "agent_follow_at", "agent_lost_reason", "agent_call_json", "agent_follow_json", "agent_prep_json",
               "industry", "pool_at", "pool_claimed_at", "unlocked_at", "line_report_at"}


def add_lead(site_url: str, domain: str, source: str = "audit", name: str = "", email: str = "", contact: str = "",
             ip: str = "", token: str = None, audit_json: str = None, score: int = None) -> int:
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO leads(created_at,updated_at,site_url,domain,name,email,contact,source,status,score,audit_json,audit_at,token,ip) "
              "VALUES(?,?,?,?,?,?,?,?,'new',?,?,?,?,?) RETURNING id"),
            (now(), now(), site_url, domain, name or None, email or None, contact or None, source, score, audit_json,
             now() if audit_json else None, token, ip or None),
        )
        return cur.fetchone()["id"]


def get_lead(lead_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE id=?"), (lead_id,)).fetchone()


def get_lead_by_token(token: str):
    if not token:
        return None
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE token=?"), (token,)).fetchone()


# มีแถวในตารางพวกนี้ = มีเงิน เอกสาร หรือลูกค้าติดต่อเข้ามาแล้ว → ตัวแทนลบลีดไม่ได้ (key = เหตุผลใน agents.DELETE_WHY)
_LEAD_KEEP = (("money", ("quotes", "acct_docs", "partner_commissions", "commission_lines", "finance_adjustments", "delivery_workspaces")),
              ("talk", ("plan_requests", "appointments", "inbox_messages", "sales_chats", "contacts", "outbox", "approvals", "line_plan_sessions")))


def lead_in_use(lead_id: int, c=None) -> str:
    """"" = ลบได้ · ไม่ว่าง = เหตุผลที่ลบไม่ได้ (money | talk | team | meet)"""
    if c is None:
        with get_conn() as c2:
            return lead_in_use(lead_id, c2)
    for why, tables in _LEAD_KEEP:
        for t in tables:
            if c.execute(q(f"SELECT 1 FROM {t} WHERE lead_id=? LIMIT 1"), (lead_id,)).fetchone():
                return why
    if c.execute(q("SELECT 1 FROM decisions WHERE lead_id=? AND status<>'cancelled' LIMIT 1"), (lead_id,)).fetchone():
        return "team"
    if c.execute(q("SELECT 1 FROM agent_meetings WHERE lead_id=? AND status NOT IN ('offered','cancelled') LIMIT 1"), (lead_id,)).fetchone():
        return "meet"
    return ""


def delete_own_lead(lead_id: int, pid: int) -> bool:
    """ลบลีดที่ตัวแทนเพิ่มเองถาวร พร้อมข้อมูลติดต่อ โน้ต และผลตรวจ · เช็กซ้ำในธุรกรรมเดียวกัน (กันใบเสนอราคาที่เพิ่งออกอีกแท็บ)"""
    with get_conn() as c:
        if lead_in_use(lead_id, c):
            return False
        for t in ("lead_events", "lead_contacts", "report_versions", "business_contexts", "line_plan_codes", "line_deal_msgs", "agent_meetings"):
            c.execute(q(f"DELETE FROM {t} WHERE lead_id=?"), (lead_id,))
        c.execute(q("UPDATE agent_help SET lead_id=NULL WHERE lead_id=?"), (lead_id,))
        c.execute(q("UPDATE analytics_events SET lead_id=NULL WHERE lead_id=?"), (lead_id,))
        if c.execute(q("DELETE FROM leads WHERE id=? AND partner_id=? AND source='agent' RETURNING id"), (lead_id, pid)).fetchone() is None:
            raise LookupError("lead not owned")          # ถูกโอนไปพอดี → ยกเลิกทั้งธุรกรรม
        return True


def find_lead_by_domain(domain: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE domain=? ORDER BY id DESC LIMIT 1"), (domain,)).fetchone()


def list_leads(status: str = None, limit: int = 200):
    with get_conn() as c:
        if status:
            return c.execute(q("SELECT * FROM leads WHERE status=? ORDER BY id DESC LIMIT ?"), (status, limit)).fetchall()
        return c.execute(q("SELECT * FROM leads ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def update_lead(lead_id: int, **fields) -> None:
    """อัปเดตเฉพาะคอลัมน์ที่อนุญาต (กันชื่อคอลัมน์หลุดมาจากฟอร์ม)"""
    cols = [k for k in fields if k in LEAD_FIELDS]
    if not cols:
        return
    sets = ", ".join(f"{k}=?" for k in cols) + ", updated_at=?"
    with get_conn() as c:
        c.execute(q(f"UPDATE leads SET {sets} WHERE id=?"), tuple(fields[k] for k in cols) + (now(), lead_id))


def count_audits_since(ip: str, since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM leads WHERE ip=? AND audit_at >= ? AND audit_by IS NULL"), (ip, since_ts)).fetchone()["n"]


def count_account_audits_since(tenant_id: int, since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM leads WHERE audit_by=? AND audit_at >= ?"), (tenant_id, since_ts)).fetchone()["n"]


def count_leads_since(since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM leads WHERE created_at >= ?"), (since_ts,)).fetchone()["n"]


def add_decision(agent: str, kind: str, title: str, proposal: str, payload: dict, lead_id: int = None,
                 brand_id: int = None, status: str = "proposed") -> int:
    import json as _json
    with get_conn() as c:
        cur = c.execute(
            q("INSERT INTO decisions(created_at,agent,kind,lead_id,brand_id,title,proposal,payload_json,status) "
              "VALUES(?,?,?,?,?,?,?,?,?) RETURNING id"),
            (now(), agent, kind, lead_id, brand_id, title[:200], proposal, _json.dumps(payload or {}, ensure_ascii=False), status),
        )
        return cur.fetchone()["id"]


def get_decision(did: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM decisions WHERE id=?"), (did,)).fetchone()


def list_decisions(status: str = None, limit: int = 100):
    with get_conn() as c:
        if status:
            return c.execute(q("SELECT * FROM decisions WHERE status=? ORDER BY id DESC LIMIT ?"), (status, limit)).fetchall()
        return c.execute(q("SELECT * FROM decisions ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def count_decisions_for_lead(lead_id: int, status: str = "proposed") -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM decisions WHERE lead_id=? AND status=?"), (lead_id, status)).fetchone()["n"]


def set_decision(did: int, status: str, decided_by: str = None, result: str = None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE decisions SET status=?, decided_at=?, decided_by=?, result=? WHERE id=?"),
                  (status, now(), decided_by, result, did))


def decision_stats(kind: str = None) -> dict:
    """ตรงกับเจ้าของ = อนุมัติ (approved/executed) ÷ ที่ตัดสินแล้วทั้งหมด — ตัวเลขด่าน (ต้อง ≥ 95%) · kind = นับเฉพาะเรื่องนั้น"""
    with get_conn() as c:
        if kind:
            rows = c.execute(q("SELECT status, COUNT(*) AS n FROM decisions WHERE kind=? GROUP BY status"), (kind,)).fetchall()
        else:
            rows = c.execute("SELECT status, COUNT(*) AS n FROM decisions WHERE kind != 'digest' GROUP BY status").fetchall()
    by = {r["status"]: r["n"] for r in rows}
    agreed = by.get("approved", 0) + by.get("executed", 0)
    decided = agreed + by.get("rejected", 0)
    return {"proposed": by.get("proposed", 0), "agreed": agreed, "rejected": by.get("rejected", 0), "decided": decided,
            "agreement_pct": round(agreed / decided * 100) if decided else None}



def list_decisions_since(since_ts: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM decisions WHERE created_at >= ? AND kind != 'digest' ORDER BY id DESC"), (since_ts,)).fetchall()


# ---- ไทม์ไลน์ลูกค้าเป้าหมาย (เฟส 2) ----
def add_lead_event(lead_id: int, kind: str, note: str = "", actor: str = "system") -> int:
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO lead_events(lead_id,created_at,kind,note,actor) VALUES(?,?,?,?,?) RETURNING id"),
                        (lead_id, now(), kind, (note or "")[:1000], actor))
        return cur.fetchone()["id"]


def list_lead_events(lead_id: int, limit: int = 100):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM lead_events WHERE lead_id=? ORDER BY id DESC LIMIT ?"), (lead_id, limit)).fetchall()


def leads_with_event(kind: str, since_ts: str) -> set:
    with get_conn() as c:
        rows = c.execute(q("SELECT DISTINCT lead_id FROM lead_events WHERE kind=? AND created_at >= ?"), (kind, since_ts)).fetchall()
    return {r["lead_id"] for r in rows}


def count_events(kind: str, since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM lead_events WHERE kind=? AND created_at >= ?"), (kind, since_ts)).fetchone()["n"]


def count_actor_events(kind: str, actor: str, since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM lead_events WHERE kind=? AND actor=? AND created_at >= ?"), (kind, actor, since_ts)).fetchone()["n"]


def get_lead_by_line_user(uid: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE line_user_id=? ORDER BY id DESC LIMIT 1"), (uid,)).fetchone()


def claim_line_event(event_id: str) -> bool:
    """True = event นี้ยังไม่เคยทำ (จองไว้แล้ว) · False = เคยรับแล้ว ให้ข้าม · ไม่มี id = ทำได้เสมอ"""
    if not event_id:
        return True
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO line_events_seen(event_id, seen_at) VALUES(?,?) ON CONFLICT (event_id) DO NOTHING"),
                        (event_id, now()))
        return (cur.rowcount or 0) > 0


# ---- คำขอแผน (stage 06) · idem_key กันกดส่งซ้ำ ----
PLAN_REQUEST_FIELDS = ("name", "role", "contact_channel", "contact_value", "desired_window", "web_readiness", "budget", "message", "consents_json", "ip")


def add_plan_request(lead_id: int, idem_key: str, **f) -> tuple[int, bool]:
    """คืน (id, สร้างใหม่ไหม) · idem_key เดิม = คืนแถวเดิม ไม่สร้างซ้ำ"""
    cols = [k for k in PLAN_REQUEST_FIELDS if k in f]
    with get_conn() as c:
        row = c.execute(q(f"INSERT INTO plan_requests(lead_id,idem_key,{','.join(cols)},status,created_at) "
                          f"VALUES(?,?,{','.join('?' * len(cols))},'stored',?) ON CONFLICT (idem_key) DO NOTHING RETURNING id"),
                        (lead_id, idem_key, *[f[k] for k in cols], now())).fetchone()
        if row:
            return row["id"], True
        old = c.execute(q("SELECT id, lead_id FROM plan_requests WHERE idem_key=?"), (idem_key,)).fetchone()
        if not old or old["lead_id"] != lead_id:
            raise ValueError("idem_key ถูกใช้กับรายงานอื่น")
        return old["id"], False


def update_plan_request(pid: int, **f) -> None:
    cols = [k for k in ("contact_channel", "contact_value", "desired_window", "web_readiness", "consents_json", "status") if k in f]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE plan_requests SET {', '.join(k + '=?' for k in cols)} WHERE id=?"), (*[f[k] for k in cols], pid))


def get_plan_request(pid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM plan_requests WHERE id=?"), (pid,)).fetchone()


# ---- ข้อมูลธุรกิจ (stage 04B) · เพิ่มเวอร์ชันใหม่เสมอ ----
def latest_business_context(lead_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM business_contexts WHERE lead_id=? ORDER BY version DESC LIMIT 1"), (lead_id,)).fetchone()


def count_business_contexts(lead_id: int) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM business_contexts WHERE lead_id=?"), (lead_id,)).fetchone()["n"]


def add_business_context(lead_id: int, updated_by: str, fields_json: str) -> int:
    """คืนเลขเวอร์ชันใหม่ · ชนกันพร้อมกัน (UNIQUE lead_id+version) = ลองเลขถัดไป"""
    last = None
    for _ in range(3):
        try:
            with get_conn() as c:                        # error ใน with = rollback ทั้งก้อน แล้วลองใหม่ด้วย connection ใหม่
                row = c.execute(q("SELECT COALESCE(MAX(version), 0) AS v FROM business_contexts WHERE lead_id=?"), (lead_id,)).fetchone()
                ver = (row["v"] or 0) + 1
                c.execute(q("INSERT INTO business_contexts(lead_id, version, updated_by, fields_json, created_at) VALUES(?,?,?,?,?)"),
                          (lead_id, ver, updated_by, fields_json, now()))
            return ver
        except Exception as e:
            last = e
    raise RuntimeError(f"บันทึกข้อมูลธุรกิจไม่สำเร็จ ({type(last).__name__})")


# ---- schema_migrations (stage 10): บันทึกว่าโครงสร้างของแต่ละขั้นถูกสร้างแล้ว (สร้างเองทั้งหมดใน init_db) ----
SCHEMA_VERSIONS = ("2026-11-14-04a-snapshot", "2026-11-15-06-plan-requests", "2026-11-15-04b-business-contexts",
                   "2026-11-15-06a1-line-plan", "2026-11-15-05-report-versions", "2026-11-15-08b-analytics", "2026-11-15-10-jobs", "2026-11-16-06a2-appointments", "2026-11-16-09-lead-owner", "2026-11-16-11-opportunity", "2026-11-16-04c-ai-answer-cache", "2026-11-16-14-agent-actions", "2026-11-16-15-delivery", "2026-11-16-16-publish-requests", "2026-11-16-17-revenue", "2026-11-16-18-scheduler-lease")


def record_schema_versions() -> None:
    with get_conn() as c:
        for v in SCHEMA_VERSIONS:
            if not c.execute(q("SELECT 1 FROM schema_migrations WHERE version=?"), (v,)).fetchone():
                c.execute(q("INSERT INTO schema_migrations(version, applied_at) VALUES(?,?)"), (v, now()))


def list_schema_versions():
    with get_conn() as c:
        return c.execute(q("SELECT * FROM schema_migrations ORDER BY version")).fetchall()


# ---- เหตุการณ์ funnel ภายใน (stage 08B) ----
def add_analytics_event(name: str, origin: str, lead_id, source: str, utm_source, props_json: str) -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO analytics_events(created_at, name, origin, lead_id, source, utm_source, props_json) VALUES(?,?,?,?,?,?,?)"),
                  (now(), name, origin, lead_id, source, utm_source, props_json))


def analytics_source_of(lead_id: int) -> str | None:
    """ที่มาของลีด = ของ audit_started ครั้งแรก"""
    with get_conn() as c:
        r = c.execute(q("SELECT source FROM analytics_events WHERE lead_id=? AND name='audit_started' ORDER BY id LIMIT 1"), (lead_id,)).fetchone()
    return r["source"] if r else None


def analytics_recent(name: str, lead_id: int, props_json: str, since: str) -> bool:
    with get_conn() as c:
        return c.execute(q("SELECT 1 FROM analytics_events WHERE name=? AND lead_id=? AND props_json=? AND created_at>=? LIMIT 1"),
                         (name, lead_id, props_json, since)).fetchone() is not None


def analytics_count_since(lead_id: int, since: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM analytics_events WHERE lead_id=? AND created_at>=?"), (lead_id, since)).fetchone()["n"]


def list_analytics_events(limit: int = 50):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM analytics_events ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def analytics_summary(since: str):
    with get_conn() as c:
        return c.execute(q("SELECT name, source, COUNT(*) AS n, COUNT(DISTINCT lead_id) AS leads FROM analytics_events "
                           "WHERE created_at>=? GROUP BY name, source"), (since,)).fetchall()


# ---- ประวัติเวอร์ชันรายงาน (stage 05-full) ----
def list_report_versions(lead_id: int, limit: int = 20):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM report_versions WHERE lead_id=? ORDER BY version DESC LIMIT ?"), (lead_id, limit)).fetchall()


def add_report_version(lead_id: int, fingerprint: str, summary_json: str, cap: int = 100) -> int | None:
    """คืนเลขเวอร์ชันใหม่ · fingerprint เดิม (ผลวัดไม่เปลี่ยน) หรือครบเพดาน = None · ชนกันพร้อมกัน = ลองใหม่"""
    for _ in range(3):
        try:
            with get_conn() as c:
                if c.execute(q("SELECT 1 FROM report_versions WHERE lead_id=? AND fingerprint=?"), (lead_id, fingerprint)).fetchone():
                    return None
                row = c.execute(q("SELECT COALESCE(MAX(version), 0) AS v, COUNT(*) AS n FROM report_versions WHERE lead_id=?"), (lead_id,)).fetchone()
                if (row["n"] or 0) >= cap:
                    return None
                ver = (row["v"] or 0) + 1
                c.execute(q("INSERT INTO report_versions(lead_id, version, fingerprint, summary_json, created_at) VALUES(?,?,?,?,?)"),
                          (lead_id, ver, fingerprint, summary_json, now()))
            return ver
        except Exception:
            continue
    return None


# ---- LINE: รหัสใช้ครั้งเดียว + สถานะแชต (stage 06A-1) ----
def active_line_code(lead_id: int, at: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM line_plan_codes WHERE lead_id=? AND used_at IS NULL AND expires_at>=? ORDER BY created_at DESC LIMIT 1"),
                         (lead_id, at)).fetchone()


def add_line_code(code: str, lead_id: int, expires_at: str) -> None:
    with get_conn() as c:
        c.execute(q("INSERT INTO line_plan_codes(code, lead_id, created_at, expires_at) VALUES(?,?,?,?)"), (code, lead_id, now(), expires_at))


def get_line_code(code: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM line_plan_codes WHERE code=?"), (code,)).fetchone()


def redeem_line_code(code: str, user_id: str, at: str) -> int | None:
    """ใช้รหัสได้ครั้งเดียว (ทำในคำสั่งเดียว กันสองคนใช้พร้อมกัน) · คืน lead_id หรือ None"""
    with get_conn() as c:
        row = c.execute(q("UPDATE line_plan_codes SET used_at=?, used_by=? WHERE code=? AND used_at IS NULL AND expires_at>=? RETURNING lead_id"),
                        (at, user_id, code, at)).fetchone()
        return row["lead_id"] if row else None


def set_line_friend(user_id: str, friend: bool) -> None:
    """follow = เป็นเพื่อน (ล้างวันบล็อก) · unfollow = บล็อก/ลบเพื่อน"""
    if not user_id:
        return
    t = now()
    with get_conn() as c:
        c.execute(q("INSERT INTO line_friends(user_id, is_friend, followed_at, blocked_at, updated_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT (user_id) DO UPDATE SET is_friend=excluded.is_friend, "
                    "followed_at=COALESCE(excluded.followed_at, line_friends.followed_at), blocked_at=excluded.blocked_at, updated_at=excluded.updated_at"),
                  (user_id, 1 if friend else 0, t if friend else None, None if friend else t, t))


def line_blocked(user_id: str) -> bool:
    """บล็อก OA อยู่ไหม · ไม่เคยเห็น follow/unfollow = ถือว่าเป็นเพื่อน"""
    if not user_id:
        return False
    with get_conn() as c:
        r = c.execute(q("SELECT is_friend FROM line_friends WHERE user_id=?"), (user_id,)).fetchone()
    return bool(r) and not r["is_friend"]


def note_line_friendship(user_id: str, friend: bool) -> None:
    """LINE Login บอกว่าเป็นเพื่อน OA ไหม · ยังไม่เคยเพิ่มเพื่อน ≠ บล็อก จึงไม่ใส่วันบล็อก"""
    if friend:
        return set_line_friend(user_id, True)
    with get_conn() as c:
        c.execute(q("INSERT INTO line_friends(user_id, is_friend, updated_at) VALUES(?,0,?) "
                    "ON CONFLICT (user_id) DO UPDATE SET is_friend=0, updated_at=excluded.updated_at"), (user_id, now()))


# ---- LINE Login (app/line_login.py) ----
def note_line_in(user_id: str) -> None:
    """ลูกค้าพิมพ์หรือกดปุ่มในแชต → จำเวลาล่าสุด (ตัวทวงใบเสนอราคาหยุดเมื่อคุยกันอยู่แล้ว)"""
    if not user_id:
        return
    t = now()
    with get_conn() as c:
        c.execute(q("INSERT INTO line_friends(user_id, is_friend, updated_at, last_in_at) VALUES(?,1,?,?) ON CONFLICT (user_id) DO UPDATE SET last_in_at=excluded.last_in_at"),
                  (user_id, t, t))


def line_last_in(user_id: str) -> str:
    with get_conn() as c:
        r = c.execute(q("SELECT last_in_at FROM line_friends WHERE user_id=?"), (user_id,)).fetchone()
    return (r["last_in_at"] if r else "") or ""


def link_tenant_line(tenant_id: int, uid: str, via: str) -> None:
    """LINE นี้เข้าบัญชีลูกค้านี้ได้ (บัญชีหนึ่งมีได้หลาย LINE)"""
    with get_conn() as c:
        c.execute(q("INSERT INTO tenant_lines(tenant_id, line_user_id, via, created_at) VALUES(?,?,?,?) ON CONFLICT (tenant_id, line_user_id) DO NOTHING"),
                  (tenant_id, uid, via, now()))


def unlink_tenant_lines(tenant_id: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM tenant_lines WHERE tenant_id=?"), (tenant_id,))


def tenant_line_uids(tenant_id: int) -> list[str]:
    with get_conn() as c:
        return [r["line_user_id"] for r in c.execute(q("SELECT line_user_id FROM tenant_lines WHERE tenant_id=? ORDER BY created_at"), (tenant_id,)).fetchall()]


def tenants_of_line(uid: str) -> list:
    """บัญชีลูกค้าที่ LINE นี้เข้าได้ ใหม่สุดก่อน · ไม่รวมทีมงานและบัญชีที่ปิด"""
    with get_conn() as c:
        rows = c.execute(q("SELECT t.* FROM tenant_lines x JOIN tenants t ON t.id=x.tenant_id WHERE x.line_user_id=? ORDER BY x.created_at DESC, t.id DESC"), (uid,)).fetchall()
    return [t for t in rows if not t["is_admin"] and not t["disabled"]]


def save_line_identity(uid: str, name: str, picture: str) -> None:
    t = now()
    with get_conn() as c:
        c.execute(q("INSERT INTO line_identities(line_user_id, display_name, picture_url, created_at, last_login_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT (line_user_id) DO UPDATE SET display_name=excluded.display_name, picture_url=excluded.picture_url, last_login_at=excluded.last_login_at"),
                  (uid, name, picture, t, t))


def get_line_identity(uid: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM line_identities WHERE line_user_id=?"), (uid,)).fetchone()


def set_line_staff(uid: str | None, tid: int) -> None:
    """ทีมงานหนึ่งคนเข้าด้วย LINE ได้บัญชีเดียว · uid None = ปิด"""
    with get_conn() as c:
        c.execute(q("UPDATE line_identities SET staff_tenant_id=NULL WHERE staff_tenant_id=?"), (tid,))
        if uid:
            c.execute(q("UPDATE line_identities SET staff_tenant_id=? WHERE line_user_id=?"), (tid, uid))


def line_staff_identities() -> dict:
    """{tenant_id: แถว line_identities} ของทีมงานที่เปิดเข้าด้วย LINE"""
    with get_conn() as c:
        return {r["staff_tenant_id"]: r for r in c.execute("SELECT * FROM line_identities WHERE staff_tenant_id IS NOT NULL").fetchall()}


def partners_by_line(uid: str) -> list:
    with get_conn() as c:
        return c.execute(q("SELECT * FROM partners WHERE line_uid=? ORDER BY id"), (uid,)).fetchall()


def add_line_invite(token_hash: str, partner_id: int, via: str, expires_at: str) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM line_invites WHERE partner_id=? AND used_at IS NULL"), (partner_id,))
        c.execute(q("INSERT INTO line_invites(token_hash, partner_id, via, created_at, expires_at) VALUES(?,?,?,?,?)"), (token_hash, partner_id, via, now(), expires_at))


def get_line_invite(token_hash: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM line_invites WHERE token_hash=? AND used_at IS NULL AND expires_at>=?"), (token_hash, now())).fetchone()


def use_line_invite(token_hash: str) -> bool:
    with get_conn() as c:
        return bool(c.execute(q("UPDATE line_invites SET used_at=? WHERE token_hash=? AND used_at IS NULL AND expires_at>=? RETURNING partner_id"),
                              (now(), token_hash, now())).fetchone())


def claim_line_report(lead_id: int) -> bool:
    with get_conn() as c:
        return bool(c.execute(q("UPDATE leads SET line_report_at=? WHERE id=? AND line_report_at IS NULL AND line_user_id IS NOT NULL RETURNING id"), (now(), lead_id)).fetchone())


def lead_unlocked_by_line(uid: str, since: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE line_user_id=? AND unlocked_at>=? ORDER BY unlocked_at DESC LIMIT 1"), (uid, since)).fetchone()


def leads_of_line_user(user_id: str) -> list[int]:
    """ลีดที่ผูกกับ LINE นี้ (ตรง + ผ่านรหัสในรายงาน)"""
    with get_conn() as c:
        a = c.execute(q("SELECT id FROM leads WHERE line_user_id=?"), (user_id,)).fetchall()
        b = c.execute(q("SELECT lead_id FROM line_plan_sessions WHERE user_id=? AND lead_id IS NOT NULL"), (user_id,)).fetchall()
    return sorted({r["id"] for r in a} | {r["lead_id"] for r in b})


def get_line_session(user_id: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM line_plan_sessions WHERE user_id=?"), (user_id,)).fetchone()


def save_line_session(user_id: str, **f) -> None:
    cols = [k for k in ("lead_id", "plan_id", "step", "paused_until", "fails", "fail_at") if k in f]
    vals = [f[k] for k in cols]
    with get_conn() as c:
        c.execute(q(f"INSERT INTO line_plan_sessions(user_id,{''.join(k + ',' for k in cols)}updated_at) VALUES(?,{'?,' * len(cols)}?) "
                    f"ON CONFLICT (user_id) DO UPDATE SET {''.join(k + '=excluded.' + k + ',' for k in cols)}updated_at=excluded.updated_at"),
                  (user_id, *vals, now()))


def line_users_of_lead(lead_id: int) -> list[str]:
    """บัญชี LINE ที่คุยเรื่องลีดนี้ (ผูกตรงกับลีด + ที่มาจากรหัสในรายงาน)"""
    with get_conn() as c:
        rows = c.execute(q("SELECT user_id FROM line_plan_sessions WHERE lead_id=?"), (lead_id,)).fetchall()
        lead = c.execute(q("SELECT line_user_id FROM leads WHERE id=?"), (lead_id,)).fetchone()
    out = [r["user_id"] for r in rows]
    if lead and lead["line_user_id"] and lead["line_user_id"] not in out:
        out.append(lead["line_user_id"])
    return out


def list_plan_requests(lead_id: int, limit: int = 20):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM plan_requests WHERE lead_id=? ORDER BY id DESC LIMIT ?"), (lead_id, limit)).fetchall()


def count_line_audits_since(uid: str, since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM leads WHERE line_user_id=? AND audit_at >= ?"), (uid, since_ts)).fetchone()["n"]


# ---- ใบเสนอราคา (เฟส 2) ----
QUOTE_FIELDS = {"status", "sent_at", "viewed_at", "accepted_at", "accepted_name", "accepted_ip", "claimed_at", "slip_path",
                "paid_at", "tenant_id", "brand_id", "decision_id", "notes", "valid_until",
                "stripe_session_id", "stripe_customer_id", "stripe_subscription_id", "paid_via",
                "buyer_name", "buyer_tax_id", "buyer_branch", "buyer_address",
                "cycle", "period_total", "net", "setup_price", "first_total",        # เปลี่ยนรอบบิลก่อนยืนยัน
                "package", "price", "discount_pct", "setup", "vat_pct",                          # เจ้าของสั่งปรับใบเดิม
                "custom_price", "custom_setup", "custom_year", "custom_label", "scope_json",
                "catalog", "languages", "promo_id", "promo_label", "agent_id", "approval", "approved_by", "approved_at", "work_plan", "handoff_json", "slip_note", "cancel_at", "stripe_until"}     # ราคาที่เจ้าของตั้งเอง (โหมดเอเจนซี)


def add_quote(lead_id: int, number: str, token: str, package: str, price: int, discount_pct: float, net: int,
              setup: bool, setup_price: int, first_total: int, valid_until: str, created_by: str = "ceo", notes: str = "",
              cycle: str = "month", period_total: int | None = None, vat_pct: float = 0) -> int:
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO quotes(created_at,lead_id,number,token,package,price,discount_pct,net,setup,setup_price,"
                          "first_total,valid_until,status,created_by,notes,cycle,period_total,vat_pct) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?) RETURNING id"),
                        (now(), lead_id, number, token, package, price, discount_pct, net, 1 if setup else 0, setup_price,
                         first_total, valid_until, created_by, notes or None, cycle, period_total if period_total is not None else net, vat_pct or 0))
        return cur.fetchone()["id"]


def get_quote(qid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM quotes WHERE id=?"), (qid,)).fetchone()


def get_quote_by_token(token: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM quotes WHERE token=?"), (token,)).fetchone()


def get_quote_by_customer(customer_id: str):
    if not customer_id:
        return None
    with get_conn() as c:
        return c.execute(q("SELECT * FROM quotes WHERE stripe_customer_id=? ORDER BY id DESC LIMIT 1"), (customer_id,)).fetchone()


def set_tenant_stripe_customer(tenant_id: int, customer_id: str) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET stripe_customer_id=? WHERE id=?"), (customer_id, tenant_id))


def add_stripe_invoice(quote_id, tenant_id, invoice_id: str, amount: int, status: str, hosted_url, pdf_url, number=None) -> None:
    """เก็บใบแจ้งหนี้/ใบเสร็จของ Stripe ไว้โชว์ให้ลูกค้า (ส่งซ้ำไม่ซ้ำ)"""
    if not invoice_id:
        return
    with get_conn() as c:
        if c.execute(q("SELECT id FROM stripe_invoices WHERE invoice_id=?"), (invoice_id,)).fetchone():
            c.execute(q("UPDATE stripe_invoices SET status=?, hosted_url=?, pdf_url=?, amount=? WHERE invoice_id=?"),
                      (status, hosted_url, pdf_url, amount, invoice_id))
            return
        c.execute(q("INSERT INTO stripe_invoices(created_at,quote_id,tenant_id,invoice_id,number,amount,status,hosted_url,pdf_url) VALUES(?,?,?,?,?,?,?,?,?)"),
                  (now(), quote_id, tenant_id, invoice_id, number, amount, status, hosted_url, pdf_url))


def list_stripe_invoices(tenant_id: int, limit: int = 50):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM stripe_invoices WHERE tenant_id=? ORDER BY id DESC LIMIT ?"), (tenant_id, limit)).fetchall()


def get_quote_by_subscription(sub_id: str):
    if not sub_id:
        return None
    with get_conn() as c:
        return c.execute(q("SELECT * FROM quotes WHERE stripe_subscription_id=? ORDER BY id DESC LIMIT 1"), (sub_id,)).fetchone()


def list_quotes(lead_id: int = None, status: str = None, limit: int = 100):
    sql, args = "SELECT * FROM quotes WHERE 1=1", []
    if lead_id is not None:
        sql += " AND lead_id=?"
        args.append(lead_id)
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with get_conn() as c:
        return c.execute(q(sql), tuple(args)).fetchall()


def update_quote(qid: int, **fields) -> None:
    cols = [k for k in fields if k in QUOTE_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE quotes SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (qid,))


def count_quotes_month(ym: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM quotes WHERE created_at LIKE ?"), (ym + "%",)).fetchone()["n"]


def count_audits_by_src(since_ts: str) -> dict:
    """ลีดที่ตรวจเว็บในช่วงนี้ แยกตามช่องทางที่มา (ไม่ระบุ = direct)"""
    with get_conn() as c:
        rows = c.execute(q("SELECT COALESCE(src, 'direct') AS s, COUNT(*) AS n FROM leads WHERE audit_at >= ? GROUP BY COALESCE(src, 'direct') ORDER BY n DESC"),
                         (since_ts,)).fetchall()
    return {r["s"]: r["n"] for r in rows}


def set_brand_case_study(brand_id: int, ok: bool) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE brands SET case_study_ok=? WHERE id=?"), (1 if ok else 0, brand_id))


# ---- โพสต์การตลาด (CMO) ----
POST_FIELDS = {"status", "decision_id", "published_at", "external_id", "result", "text", "title", "link", "image"}


def add_post(channel: str, kind: str, content_id, title: str, text: str, link: str | None, status: str = "proposed") -> int:
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO posts(created_at,channel,kind,content_id,title,text,link,status) VALUES(?,?,?,?,?,?,?,?) RETURNING id"),
                        (now(), channel, kind, content_id, (title or "")[:200], text, link, status))
        return cur.fetchone()["id"]


def get_post(pid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM posts WHERE id=?"), (pid,)).fetchone()


def list_posts(limit: int = 100, channel: str = None):
    with get_conn() as c:
        if channel:
            return c.execute(q("SELECT * FROM posts WHERE channel=? ORDER BY id DESC LIMIT ?"), (channel, limit)).fetchall()
        return c.execute(q("SELECT * FROM posts ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def update_post(pid: int, **fields) -> None:
    cols = [k for k in fields if k in POST_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE posts SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (pid,))


def count_posts_since(channel: str, since_ts: str, kind: str = None) -> int:
    """โพสต์ที่ยังเดินอยู่ (ไม่นับที่ถูกปฏิเสธ/ล้ม) ในช่วงเวลา — ใช้คุมโควตาต่อสัปดาห์"""
    sql, args = "SELECT COUNT(*) AS n FROM posts WHERE channel=? AND created_at >= ? AND status NOT IN ('rejected','failed','cancelled')", [channel, since_ts]
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    with get_conn() as c:
        return c.execute(q(sql), tuple(args)).fetchone()["n"]


def posted_keys() -> set:
    """(channel, kind, content_id) ที่เคยเสนอ/โพสต์แล้ว (ยกเว้นที่ล้ม) — กันโพสต์บทความเดิมซ้ำ"""
    with get_conn() as c:
        rows = c.execute("SELECT channel, kind, content_id FROM posts WHERE status NOT IN ('failed','cancelled')").fetchall()
    return {(r["channel"], r["kind"], r["content_id"]) for r in rows}


def count_quotes_paid_since(since_ts: str) -> int:
    with get_conn() as c:
        return c.execute(q("SELECT COUNT(*) AS n FROM quotes WHERE status='paid' AND paid_at >= ?"), (since_ts,)).fetchone()["n"]

# ---- WordPress connections ----
def upsert_wp_connection(brand_id, site_url, auth_user, auth_secret, status, mode="rest", api_key=None) -> None:
    with get_conn() as c:
        exists = c.execute(q("SELECT id FROM wp_connections WHERE brand_id=?"), (brand_id,)).fetchone()
        if exists:
            c.execute(
                q("UPDATE wp_connections SET site_url=?,auth_user=?,auth_secret=?,status=?,mode=?,api_key=? WHERE brand_id=?"),
                (site_url, auth_user, auth_secret, status, mode, api_key, brand_id),
            )
        else:
            c.execute(
                q("INSERT INTO wp_connections(brand_id,site_url,auth_user,auth_secret,status,mode,api_key,created_at) VALUES(?,?,?,?,?,?,?,?)"),
                (brand_id, site_url, auth_user, auth_secret, status, mode, api_key, now()),
            )


def get_wp_connection(brand_id):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM wp_connections WHERE brand_id=?"), (brand_id,)).fetchone()


def delete_wp_connection(brand_id) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM wp_connections WHERE brand_id=?"), (brand_id,))


if __name__ == "__main__":
    init_db()
    print(f"DB initialised ({'Postgres' if IS_PG else 'SQLite: ' + DB_PATH})")


# ---- งานที่ CEO แจกให้เอเจนต์ (orchestrator) ----
TASK_FIELDS = {"status", "started_at", "finished_at", "result", "approval_id"}


def add_task(agent: str, kind: str, title: str, reason: str, args: dict, created_by: str = "ceo") -> int:
    import json as _json
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO agent_tasks(created_at,agent,kind,title,reason,args_json,status,created_by) VALUES(?,?,?,?,?,?,?,?) RETURNING id"),
                        (now(), agent, kind, title[:200], (reason or "")[:500], _json.dumps(args or {}, ensure_ascii=False), "queued", created_by))
        return cur.fetchone()["id"]


def update_task(tid: int, **fields) -> None:
    cols = [k for k in fields if k in TASK_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE agent_tasks SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (tid,))


def get_task(tid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM agent_tasks WHERE id=?"), (tid,)).fetchone()


def list_tasks(since_ts: str = None, status: str = None, limit: int = 200):
    sql, args = "SELECT * FROM agent_tasks WHERE 1=1", []
    if since_ts:
        sql += " AND created_at >= ?"
        args.append(since_ts)
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with get_conn() as c:
        return c.execute(q(sql), tuple(args)).fetchall()


# ---------- ฝ่ายบัญชี: ใบแจ้งหนี้ · ใบเสร็จรับเงิน/ใบกำกับภาษี ----------
ACCT_FIELDS = {"slip_note", "status", "paid_at", "slip_path", "sent_at", "reminders", "void_reason", "decision_id", "wht", "invoice_id",
               "buyer_name", "buyer_tax_id", "buyer_branch", "buyer_address", "buyer_email"}


def add_acct_doc(**f) -> int:
    cols = ["created_at"] + [k for k in f]
    vals = [now()] + [f[k] for k in f]
    with get_conn() as c:
        cur = c.execute(q(f"INSERT INTO acct_docs({','.join(cols)}) VALUES({','.join('?' * len(cols))}) RETURNING id"), tuple(vals))
        return cur.fetchone()["id"]


def update_acct_doc(did: int, **fields) -> None:
    cols = [k for k in fields if k in ACCT_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE acct_docs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (did,))


def get_acct_doc(did: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM acct_docs WHERE id=?"), (did,)).fetchone()


def get_acct_doc_by_token(token: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM acct_docs WHERE token=?"), (token,)).fetchone()


def find_acct_doc(kind: str, **where):
    sql, args = "SELECT * FROM acct_docs WHERE kind=?", [kind]
    for k, v in where.items():
        sql += f" AND {k}=?"
        args.append(v)
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY id DESC LIMIT 1"), tuple(args)).fetchone()


def list_acct_docs(kind: str = None, status: str = None, lead_id: int = None, tenant_id: int = None,
                   since: str = None, until: str = None, limit: int = 500):
    sql, args = "SELECT * FROM acct_docs WHERE 1=1", []
    for col, v in (("kind", kind), ("status", status), ("lead_id", lead_id), ("tenant_id", tenant_id)):
        if v is not None:
            sql += f" AND {col}=?"
            args.append(v)
    if since:
        sql += " AND created_at >= ?"
        args.append(since)
    if until:
        sql += " AND created_at < ?"
        args.append(until)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with get_conn() as c:
        return c.execute(q(sql), tuple(args)).fetchall()


def last_acct_number(kind: str, prefix: str):
    with get_conn() as c:
        r = c.execute(q("SELECT number FROM acct_docs WHERE kind=? AND number LIKE ? ORDER BY number DESC LIMIT 1"), (kind, prefix + "%")).fetchone()
        return r["number"] if r else None


def events_since(kinds, since_ts: str):
    kinds = list(kinds)
    with get_conn() as c:
        return c.execute(q(f"SELECT lead_id, kind, note, created_at FROM lead_events WHERE kind IN ({','.join('?' * len(kinds))}) AND created_at >= ? ORDER BY id"),
                         tuple(kinds) + (since_ts,)).fetchall()


def get_lead_by_email(email: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE LOWER(email)=? ORDER BY id DESC LIMIT 1"), ((email or "").strip().lower(),)).fetchone()


def leads_with_arm(prefix: str):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE exp_arm LIKE ? ORDER BY id"), (prefix + "%",)).fetchall()


# ---------- ฝ่ายพันธมิตร ----------
PARTNER_FIELDS = {"closing_pilot", "status", "kind", "name", "company", "email", "phone", "website", "domain", "clients", "code", "touches",
                  "last_contacted_at", "replied_at", "applied_at", "activated_at", "payout", "notes", "source", "lang",
                  # ตัวแทนขาย (app/agents.py)
                  "team_lead_id", "is_team_lead", "slug", "invite_code", "display_name", "line_id", "photo", "photo_pending",
                  "bio", "bio_pending", "bio_status", "template", "industries", "photo_orig", "photo_ai", "photo_ai_status", "gate_waived", "line_uid", "line_link_code", "payout_enc", "payout_at", "meet_json", "welcome_seen_at"}


def add_partner(**f) -> int:
    import secrets as _s
    f.setdefault("token", _s.token_urlsafe(12))
    cols = ["created_at"] + list(f)
    with get_conn() as c:
        cur = c.execute(q(f"INSERT INTO partners({','.join(cols)}) VALUES({','.join('?' * len(cols))}) RETURNING id"), tuple([now()] + list(f.values())))
        return cur.fetchone()["id"]


def update_partner(pid: int, **fields) -> None:
    cols = [k for k in fields if k in PARTNER_FIELDS]
    if cols:
        with get_conn() as c:
            c.execute(q(f"UPDATE partners SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (pid,))


def get_partner(pid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM partners WHERE id=?"), (pid,)).fetchone()


def find_partner(**where):
    k, v = next(iter(where.items()))
    with get_conn() as c:
        if k in ("email", "domain", "code"):
            return c.execute(q(f"SELECT * FROM partners WHERE LOWER({k})=? ORDER BY id LIMIT 1"), ((v or "").lower(),)).fetchone()
        return c.execute(q(f"SELECT * FROM partners WHERE {k}=? ORDER BY id LIMIT 1"), (v,)).fetchone()


def list_partners(status: str = None, limit: int = 1000):
    with get_conn() as c:
        if status:
            return c.execute(q("SELECT * FROM partners WHERE status=? ORDER BY id DESC LIMIT ?"), (status, limit)).fetchall()
        return c.execute(q("SELECT * FROM partners ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()


def add_commission(**f) -> int:
    cols = ["created_at"] + list(f)
    with get_conn() as c:
        cur = c.execute(q(f"INSERT INTO partner_commissions({','.join(cols)}) VALUES({','.join('?' * len(cols))}) RETURNING id"), tuple([now()] + list(f.values())))
        return cur.fetchone()["id"]


def update_commission(cid: int, **fields) -> None:
    cols = [k for k in fields if k in ("status", "paid_at", "note", "eligible_at")]
    if cols:
        with get_conn() as c:
            c.execute(q(f"UPDATE partner_commissions SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (cid,))


def list_commissions(partner_id: int = None, status: str = None, limit: int = 2000):
    sql, args = "SELECT * FROM partner_commissions WHERE 1=1", []
    if partner_id is not None:
        sql += " AND partner_id=?"
        args.append(partner_id)
    if status:
        sql += " AND status=?"
        args.append(status)
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY id DESC LIMIT ?"), tuple(args) + (limit,)).fetchall()


def commission_for_receipt(receipt_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM partner_commissions WHERE receipt_id=?"), (receipt_id,)).fetchone()


def leads_of_partner(pid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM leads WHERE partner_id=? ORDER BY id DESC"), (pid,)).fetchall()


def set_trial_until(tenant_id: int, date_iso: str | None) -> None:
    with get_conn() as c:
        c.execute(q("UPDATE tenants SET trial_until=? WHERE id=?"), (date_iso, tenant_id))


# ---- ฝ่ายผลลัพธ์ลูกค้า: งานที่ฝั่งเว็บลูกค้าต้องทำ + รีวิวรายสัปดาห์ ----
RESULT_TASK_FIELDS = ("title", "detail", "owner", "check_kind", "check_url", "check_text", "status", "done_at",
                      "last_check_at", "last_check_note", "nudged_at")


def add_result_task(brand_id: int, title: str, created_at: str | None = None, **f) -> int:
    f = {k: v for k, v in f.items() if k in RESULT_TASK_FIELDS}
    cols = ["created_at", "brand_id", "title"] + list(f)
    with get_conn() as c:
        cur = c.execute(q(f"INSERT INTO result_tasks({','.join(cols)}) VALUES({','.join('?' * len(cols))}) RETURNING id"),
                        tuple([created_at or now(), brand_id, title] + list(f.values())))
        return cur.fetchone()["id"]


def update_result_task(tid: int, **fields) -> None:
    cols = [k for k in fields if k in RESULT_TASK_FIELDS]
    if cols:
        with get_conn() as c:
            c.execute(q(f"UPDATE result_tasks SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?"), tuple(fields[k] for k in cols) + (tid,))


def get_result_task(tid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM result_tasks WHERE id=?"), (tid,)).fetchone()


def list_result_tasks(brand_id: int | None = None, status: str | None = None) -> list:
    sql, args = "SELECT * FROM result_tasks WHERE 1=1", []
    if brand_id is not None:
        sql += " AND brand_id=?"; args.append(brand_id)
    if status:
        sql += " AND status=?"; args.append(status)
    with get_conn() as c:
        return c.execute(q(sql + " ORDER BY id"), tuple(args)).fetchall()


def delete_result_task(tid: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM result_tasks WHERE id=?"), (tid,))


def add_result_review(brand_id: int, state: str, report: str, created_at: str | None = None) -> int:
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO result_reviews(created_at,brand_id,state,report) VALUES(?,?,?,?) RETURNING id"),
                        (created_at or now(), brand_id, state, report))
        return cur.fetchone()["id"]


def last_result_review(brand_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM result_reviews WHERE brand_id=? ORDER BY id DESC LIMIT 1"), (brand_id,)).fetchone()


def list_ai_visibility(brand_id: int, limit: int = 12) -> list:
    with get_conn() as c:
        return c.execute(q("SELECT * FROM ai_visibility WHERE brand_id=? ORDER BY checked_at DESC LIMIT ?"), (brand_id, limit)).fetchall()


def list_ai_serp(brand_id: int, limit: int = 12) -> list:
    with get_conn() as c:
        return c.execute(q("SELECT * FROM ai_serp_checks WHERE brand_id=? ORDER BY checked_at DESC LIMIT ?"), (brand_id, limit)).fetchall()


# ---- CRM: ผู้ติดต่อของแต่ละบริษัท (ลีด) · คำขอนัดคุยจากหน้าเว็บ ----
LEAD_CONTACT_FIELDS = ("name", "role", "phone", "email", "line_id", "note")


def add_lead_contact(lead_id: int, **f) -> int:
    vals = [((f.get(k) or "").strip() or None) for k in LEAD_CONTACT_FIELDS]
    with get_conn() as c:
        cur = c.execute(q("INSERT INTO lead_contacts(lead_id,name,role,phone,email,line_id,note,created_at) VALUES(?,?,?,?,?,?,?,?) RETURNING id"),
                        (lead_id, *vals, now()))
        return cur.fetchone()["id"]


def list_lead_contacts(lead_id: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM lead_contacts WHERE lead_id=? ORDER BY id"), (lead_id,)).fetchall()


def get_lead_contact(cid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM lead_contacts WHERE id=?"), (cid,)).fetchone()


def update_lead_contact(cid: int, **f) -> None:
    cols = [k for k in f if k in LEAD_CONTACT_FIELDS]
    if not cols:
        return
    with get_conn() as c:
        c.execute(q(f"UPDATE lead_contacts SET {', '.join(k + '=?' for k in cols)} WHERE id=?"),
                  tuple(((f[k] or "").strip() or None) for k in cols) + (cid,))


def delete_lead_contact(cid: int) -> None:
    with get_conn() as c:
        c.execute(q("DELETE FROM lead_contacts WHERE id=?"), (cid,))


def get_contact(cid: int):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM contacts WHERE id=?"), (cid,)).fetchone()


def link_contact(cid: int, lead_id, status: str = "handled") -> None:
    with get_conn() as c:
        c.execute(q("UPDATE contacts SET status=?, lead_id=? WHERE id=?"), (status, lead_id, cid))


def list_new_contacts(limit: int = 50):
    with get_conn() as c:
        return c.execute(q("SELECT * FROM contacts WHERE status='new' ORDER BY id DESC LIMIT ?"), (limit,)).fetchall()
