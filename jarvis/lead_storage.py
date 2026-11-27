import csv
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

import pandas as pd
import requests

from config import settings


VALID_STATUSES = {"new", "qualified", "contacted", "replied", "converted", "rejected"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_domain(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = parsed.netloc.lower().lstrip("www.")
    path = parsed.path.rstrip("/")
    return f"{host}{path}"


class LeadStorage:
    """SQLite CRM + CSV/Excel export + Cloud sync (Supabase / Webhook)."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or settings.db_path
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    business_name TEXT NOT NULL,
                    niche TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    website TEXT DEFAULT '',
                    normalized_url TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    social_links TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    score INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'new',
                    outreach_draft TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    source TEXT DEFAULT 'web_search',
                    synced_to_cloud INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _find_duplicate(self, conn: sqlite3.Connection, lead: dict[str, Any]) -> Optional[sqlite3.Row]:
        norm_url = _normalize_domain(lead.get("website", ""))
        email = (lead.get("email") or "").strip().lower()
        name = (lead.get("business_name") or "").strip().lower()
        location = (lead.get("location") or "").strip().lower()

        if norm_url:
            row = conn.execute(
                "SELECT * FROM leads WHERE normalized_url = ? LIMIT 1", (norm_url,)
            ).fetchone()
            if row:
                return row

        if email:
            row = conn.execute(
                "SELECT * FROM leads WHERE LOWER(email) = ? LIMIT 1", (email,)
            ).fetchone()
            if row:
                return row

        if name:
            row = conn.execute(
                "SELECT * FROM leads WHERE LOWER(business_name) = ? AND LOWER(location) = ? LIMIT 1",
                (name, location),
            ).fetchone()
            if row:
                return row

        return None

    def save_lead(self, lead_data: dict[str, Any]) -> dict[str, Any]:
        """Insert a new lead or merge non-empty fields into an existing duplicate."""
        business_name = (lead_data.get("business_name") or "").strip()
        if not business_name:
            raise ValueError("business_name is required")

        now = _now_iso()
        website = (lead_data.get("website") or "").strip()
        norm_url = _normalize_domain(website)
        status = (lead_data.get("status") or "new").strip().lower()
        if status not in VALID_STATUSES:
            status = "new"

        social = lead_data.get("social_links") or ""
        if isinstance(social, (list, dict)):
            social = json.dumps(social)

        with self._connect() as conn:
            existing = self._find_duplicate(conn, lead_data)
            if existing:
                updates = {
                    "niche": lead_data.get("niche") or existing["niche"],
                    "location": lead_data.get("location") or existing["location"],
                    "website": website or existing["website"],
                    "normalized_url": norm_url or existing["normalized_url"],
                    "email": lead_data.get("email") or existing["email"],
                    "phone": lead_data.get("phone") or existing["phone"],
                    "social_links": social or existing["social_links"],
                    "summary": lead_data.get("summary") or existing["summary"],
                    "score": int(lead_data["score"]) if lead_data.get("score") else existing["score"],
                    "notes": lead_data.get("notes") or existing["notes"],
                    "outreach_draft": lead_data.get("outreach_draft") or existing["outreach_draft"],
                    "updated_at": now,
                }
                conn.execute(
                    """
                    UPDATE leads
                    SET niche=:niche, location=:location, website=:website,
                        normalized_url=:normalized_url, email=:email, phone=:phone,
                        social_links=:social_links, summary=:summary, score=:score,
                        notes=:notes, outreach_draft=:outreach_draft, updated_at=:updated_at
                    WHERE id=:id
                    """,
                    {**updates, "id": existing["id"]},
                )
                conn.commit()
                updated = self.get_lead_by_id(existing["id"])
                return {"action": "updated_existing", "lead": updated}

            cursor = conn.execute(
                """
                INSERT INTO leads (
                    business_name, niche, location, website, normalized_url,
                    email, phone, social_links, summary, score, status,
                    outreach_draft, notes, source, synced_to_cloud, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    business_name,
                    (lead_data.get("niche") or "").strip(),
                    (lead_data.get("location") or "").strip(),
                    website,
                    norm_url,
                    (lead_data.get("email") or "").strip(),
                    (lead_data.get("phone") or "").strip(),
                    social,
                    (lead_data.get("summary") or "").strip(),
                    int(lead_data.get("score") or 0),
                    status,
                    (lead_data.get("outreach_draft") or "").strip(),
                    (lead_data.get("notes") or "").strip(),
                    (lead_data.get("source") or "web_search").strip(),
                    now,
                    now,
                ),
            )
            conn.commit()
            created = self.get_lead_by_id(cursor.lastrowid)
            return {"action": "created", "lead": created}

    def get_lead_by_id(self, lead_id: int) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            return dict(row) if row else None

    def get_leads(
        self,
        status: Optional[str] = None,
        niche: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM leads WHERE 1=1"
        params: list[Any] = []
        if status:
            query += " AND LOWER(status) = ?"
            params.append(status.strip().lower())
        if niche:
            query += " AND LOWER(niche) LIKE ?"
            params.append(f"%{niche.strip().lower()}%")
        if location:
            query += " AND LOWER(location) LIKE ?"
            params.append(f"%{location.strip().lower()}%")
        query += " ORDER BY score DESC, id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def update_lead(self, lead_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {"status", "score", "notes", "outreach_draft", "email", "phone", "summary"}
        clean = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not clean:
            return self.get_lead_by_id(lead_id)

        if "status" in clean:
            st = str(clean["status"]).strip().lower()
            if st not in VALID_STATUSES:
                raise ValueError(f"Invalid status '{st}'. Allowed: {sorted(VALID_STATUSES)}")
            clean["status"] = st

        clean["updated_at"] = _now_iso()
        assignments = ", ".join(f"{col} = :{col}" for col in clean)
        clean["id"] = lead_id

        with self._connect() as conn:
            conn.execute(f"UPDATE leads SET {assignments} WHERE id = :id", clean)
            conn.commit()
        return self.get_lead_by_id(lead_id)

    def export_leads(self, fmt: str = "xlsx", status: Optional[str] = None) -> dict[str, Any]:
        leads = self.get_leads(status=status, limit=200)
        if not leads:
            return {"ok": False, "message": "Export karne ke liye koi leads maujood nahi hain."}

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        fmt = fmt.lower().strip()
        if fmt == "xlsx":
            out_path = settings.export_dir / f"leads_{stamp}.xlsx"
            try:
                df = pd.DataFrame(leads)
                df.to_excel(out_path, index=False)
                return {"ok": True, "path": str(out_path), "count": len(leads), "format": "xlsx"}
            except ImportError:
                # Fallback to CSV if openpyxl is not installed yet
                fmt = "csv"

        out_path = settings.export_dir / f"leads_{stamp}.csv"
        fieldnames = list(leads[0].keys())
        with out_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(leads)
        return {"ok": True, "path": str(out_path), "count": len(leads), "format": "csv"}

    def sync_to_cloud(
        self, target: str = "auto", unsynced_only: bool = True
    ) -> dict[str, Any]:
        """Push leads to Supabase REST API and/or a configured Cloud Webhook (n8n/Zapier/Sheets)."""
        with self._connect() as conn:
            sql = "SELECT * FROM leads"
            if unsynced_only:
                sql += " WHERE synced_to_cloud = 0"
            sql += " ORDER BY id ASC LIMIT 100"
            rows = [dict(r) for r in conn.execute(sql).fetchall()]

        if not rows:
            return {"ok": True, "synced_count": 0, "message": "Saari leads pehle se cloud par synced hain."}

        results: dict[str, Any] = {"ok": False, "synced_count": 0, "targets": []}
        synced_ids: list[int] = []

        use_supabase = target in ("auto", "supabase") and settings.supabase_url and settings.supabase_key
        use_webhook = target in ("auto", "webhook") and settings.cloud_webhook_url

        if not use_supabase and not use_webhook:
            return {
                "ok": False,
                "message": (
                    "Cloud sync configured nahi hai. .env mein SUPABASE_URL + SUPABASE_KEY "
                    "ya CLOUD_WEBHOOK_URL (n8n/Make/Zapier/Google Apps Script) set karein."
                ),
            }

        if use_supabase:
            endpoint = f"{settings.supabase_url}/rest/v1/{settings.supabase_table}"
            headers = {
                "apikey": settings.supabase_key,
                "Authorization": f"Bearer {settings.supabase_key}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            }
            payload = [
                {k: v for k, v in row.items() if k not in ("id", "synced_to_cloud")}
                for row in rows
            ]
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=15)
            if resp.status_code in (200, 201, 204):
                results["targets"].append("supabase")
                synced_ids = [r["id"] for r in rows]
            else:
                results["supabase_error"] = f"HTTP {resp.status_code}: {resp.text[:200]}"

        if use_webhook:
            resp = requests.post(
                settings.cloud_webhook_url,
                json={"leads": rows, "count": len(rows), "synced_at": _now_iso()},
                timeout=15,
            )
            if 200 <= resp.status_code < 300:
                results["targets"].append("webhook")
                synced_ids = [r["id"] for r in rows]
            else:
                results["webhook_error"] = f"HTTP {resp.status_code}: {resp.text[:200]}"

        if synced_ids:
            with self._connect() as conn:
                placeholders = ",".join("?" for _ in synced_ids)
                conn.execute(
                    f"UPDATE leads SET synced_to_cloud = 1, updated_at = ? WHERE id IN ({placeholders})",
                    [_now_iso(), *synced_ids],
                )
                conn.commit()
            results["ok"] = True
            results["synced_count"] = len(synced_ids)

        return results
