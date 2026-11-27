import json
from typing import Any, Callable, Optional

from ai_client import call_anthropic_chat, call_openai_chat
from config import settings
from lead_storage import LeadStorage
from lead_tools import (
    open_whatsapp_chat,
    scrape_website_contacts,
    search_business_leads,
    send_smtp_email,
)

AGENT_SYSTEM_PROMPT = (
    "You are JARVIS Lead Generation AI Agent. You help the user find B2B/local business leads, "
    "enrich their contact details (email, phone, social links), qualify and score them (1-10), "
    "save them to the CRM database, export Excel/CSV files, sync leads to the cloud, and draft/send "
    "personalized WhatsApp or Email outreach messages.\n"
    "Rules:\n"
    "- Speak in clear, concise English + Roman Urdu/Hindi mix (under 4-5 lines unless listing leads).\n"
    "- Always use your tools for real data; never invent emails, phone numbers, or websites.\n"
    "- When saving or finding leads, mention how many leads were found and how many have email/phone.\n"
    "- Only send actual SMTP emails if the user explicitly asks to send them; otherwise draft first."
)


class LeadGenAgent:
    """Autonomous multi-step AI Lead Generation Agent supporting OpenAI (ChatGPT) & Anthropic (Claude)."""

    def __init__(self, storage: Optional[LeadStorage] = None) -> None:
        self.storage = storage or LeadStorage()
        self.history: list[dict[str, Any]] = []
        self._tool_specs = self._build_tool_specs()
        self._handlers: dict[str, Callable[..., Any]] = {
            spec["name"]: spec["handler"] for spec in self._tool_specs
        }

    def _build_tool_specs(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_and_save_leads",
                "description": (
                    "Search for business leads by niche and city/location, scrape their websites "
                    "for email/phone/social links, and save them into the local CRM database."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "niche": {"type": "string", "description": "Business type, e.g. 'dental clinic', 'real estate agency'"},
                        "location": {"type": "string", "description": "City or area, e.g. 'Lahore', 'Dubai'"},
                        "max_results": {"type": "integer", "description": "Number of leads to fetch (1-15)", "default": 5},
                    },
                    "required": ["niche", "location"],
                },
                "handler": self._tool_search_and_save,
            },
            {
                "name": "enrich_website",
                "description": "Scrape a specific business website to extract emails, phone numbers, and summary.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Website URL to inspect"},
                        "lead_id": {"type": "integer", "description": "Optional CRM lead ID to update with extracted info"},
                    },
                    "required": ["url"],
                },
                "handler": self._tool_enrich_website,
            },
            {
                "name": "list_saved_leads",
                "description": "List saved leads from the CRM database filtered by status, niche, or location.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "description": "Filter status: new, qualified, contacted, replied, converted, rejected"},
                        "niche": {"type": "string", "description": "Filter by niche"},
                        "location": {"type": "string", "description": "Filter by location"},
                        "limit": {"type": "integer", "description": "Max rows to return", "default": 15},
                    },
                },
                "handler": self._tool_list_leads,
            },
            {
                "name": "update_lead_record",
                "description": "Update a lead's qualification score (1-10), status, notes, or outreach draft in the CRM.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "lead_id": {"type": "integer", "description": "CRM lead ID"},
                        "status": {"type": "string", "description": "new, qualified, contacted, replied, converted, rejected"},
                        "score": {"type": "integer", "description": "Quality score from 1 to 10"},
                        "notes": {"type": "string", "description": "Qualification notes or observations"},
                        "outreach_draft": {"type": "string", "description": "Personalized WhatsApp or Email draft"},
                    },
                    "required": ["lead_id"],
                },
                "handler": self._tool_update_lead,
            },
            {
                "name": "export_leads_file",
                "description": "Export saved CRM leads to an Excel (.xlsx) or CSV (.csv) file.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "fmt": {"type": "string", "enum": ["xlsx", "csv"], "default": "xlsx"},
                        "status": {"type": "string", "description": "Optional status filter"},
                    },
                },
                "handler": self._tool_export_leads,
            },
            {
                "name": "sync_leads_cloud",
                "description": "Sync saved leads to the cloud (Supabase database and/or configured Cloud Webhook for n8n/Zapier/Google Sheets).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "enum": ["auto", "supabase", "webhook"], "default": "auto"},
                        "unsynced_only": {"type": "boolean", "default": True},
                    },
                },
                "handler": self._tool_sync_cloud,
            },
            {
                "name": "prepare_whatsapp_outreach",
                "description": "Save a personalized WhatsApp outreach message for a lead and open WhatsApp Web ready to send.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "lead_id": {"type": "integer", "description": "CRM lead ID"},
                        "message": {"type": "string", "description": "Personalized WhatsApp message"},
                    },
                    "required": ["lead_id", "message"],
                },
                "handler": self._tool_whatsapp_outreach,
            },
            {
                "name": "send_email_outreach",
                "description": "Send a personalized cold email to a lead via configured SMTP and mark lead as contacted.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "lead_id": {"type": "integer", "description": "CRM lead ID"},
                        "subject": {"type": "string", "description": "Email subject line"},
                        "body": {"type": "string", "description": "Email body text"},
                    },
                    "required": ["lead_id", "subject", "body"],
                },
                "handler": self._tool_email_outreach,
            },
        ]

    # --- Tool Handlers ---
    def _tool_search_and_save(self, niche: str, location: str, max_results: int = 5) -> dict[str, Any]:
        search_res = search_business_leads(niche=niche, location=location, max_results=max_results)
        if not search_res.get("ok"):
            return search_res

        saved = []
        for item in search_res.get("leads", []):
            if not item.get("business_name"):
                continue
            res = self.storage.save_lead(item)
            saved.append({"action": res["action"], **res["lead"]})

        return {
            "ok": True,
            "provider": search_res.get("provider"),
            "saved_count": len(saved),
            "leads": saved,
        }

    def _tool_enrich_website(self, url: str, lead_id: Optional[int] = None) -> dict[str, Any]:
        info = scrape_website_contacts(url)
        if info.get("ok") and lead_id is not None:
            self.storage.update_lead(
                lead_id,
                email=(info.get("emails") or [None])[0],
                phone=(info.get("phones") or [None])[0],
                summary=info.get("description") or None,
            )
        return info

    def _tool_list_leads(
        self,
        status: Optional[str] = None,
        niche: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 15,
    ) -> dict[str, Any]:
        leads = self.storage.get_leads(status=status, niche=niche, location=location, limit=limit)
        return {"count": len(leads), "leads": leads}

    def _tool_update_lead(
        self,
        lead_id: int,
        status: Optional[str] = None,
        score: Optional[int] = None,
        notes: Optional[str] = None,
        outreach_draft: Optional[str] = None,
    ) -> dict[str, Any]:
        updated = self.storage.update_lead(
            lead_id, status=status, score=score, notes=notes, outreach_draft=outreach_draft
        )
        if not updated:
            return {"ok": False, "error": f"Lead ID {lead_id} nahi mila."}
        return {"ok": True, "lead": updated}

    def _tool_export_leads(self, fmt: str = "xlsx", status: Optional[str] = None) -> dict[str, Any]:
        return self.storage.export_leads(fmt=fmt, status=status)

    def _tool_sync_cloud(self, target: str = "auto", unsynced_only: bool = True) -> dict[str, Any]:
        return self.storage.sync_to_cloud(target=target, unsynced_only=unsynced_only)

    def _tool_whatsapp_outreach(self, lead_id: int, message: str) -> dict[str, Any]:
        lead = self.storage.get_lead_by_id(lead_id)
        if not lead:
            return {"ok": False, "error": f"Lead ID {lead_id} nahi mila."}
        phone = lead.get("phone", "")
        res = open_whatsapp_chat(phone, message)
        if res.get("ok"):
            self.storage.update_lead(lead_id, outreach_draft=message, status="contacted")
        return res

    def _tool_email_outreach(self, lead_id: int, subject: str, body: str) -> dict[str, Any]:
        lead = self.storage.get_lead_by_id(lead_id)
        if not lead:
            return {"ok": False, "error": f"Lead ID {lead_id} nahi mila."}
        email = lead.get("email", "")
        res = send_smtp_email(email, subject, body)
        if res.get("ok"):
            self.storage.update_lead(
                lead_id, outreach_draft=f"Subject: {subject}\n\n{body}", status="contacted"
            )
        return res

    def _execute_tool(self, name: str, raw_args: Any) -> str:
        handler = self._handlers.get(name)
        if not handler:
            return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            result = handler(**args)
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    # --- Provider Runners ---
    def _run_openai(self, user_prompt: str, max_steps: int = 8) -> str:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": s["name"],
                    "description": s["description"],
                    "parameters": s["parameters"],
                },
            }
            for s in self._tool_specs
        ]

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": AGENT_SYSTEM_PROMPT},
            *self.history[-10:],
            {"role": "user", "content": user_prompt},
        ]

        for _ in range(max_steps):
            resp = call_openai_chat(messages=messages, tools=tools, max_tokens=700)
            if not resp["tool_calls"]:
                reply = resp["content"]
                self.history.extend(
                    [{"role": "user", "content": user_prompt}, {"role": "assistant", "content": reply}]
                )
                return reply

            messages.append(
                {
                    "role": "assistant",
                    "content": resp["content"] or None,
                    "tool_calls": resp["raw_tool_calls"],
                }
            )
            for tc in resp["tool_calls"]:
                print(f"[AGENT TOOL -> {tc['name']}]")
                tool_output = self._execute_tool(tc["name"], tc["arguments"])
                messages.append(
                    {"role": "tool", "tool_call_id": tc["id"], "content": tool_output}
                )

        return "Agent step limit poori ho gayi. Kripya apna task thoda chhota kar ke dein."

    def _run_anthropic(self, user_prompt: str, max_steps: int = 8) -> str:
        tools = [
            {
                "name": s["name"],
                "description": s["description"],
                "input_schema": s["parameters"],
            }
            for s in self._tool_specs
        ]

        messages: list[dict[str, Any]] = [
            *self.history[-10:],
            {"role": "user", "content": user_prompt},
        ]

        for _ in range(max_steps):
            resp = call_anthropic_chat(
                messages=messages,
                system_prompt=AGENT_SYSTEM_PROMPT,
                tools=tools,
                max_tokens=800,
            )
            if not resp["tool_calls"]:
                reply = resp["content"]
                self.history.extend(
                    [{"role": "user", "content": user_prompt}, {"role": "assistant", "content": reply}]
                )
                return reply

            messages.append({"role": "assistant", "content": resp["raw_blocks"]})
            tool_results = []
            for tc in resp["tool_calls"]:
                print(f"[AGENT TOOL -> {tc['name']}]")
                tool_output = self._execute_tool(tc["name"], tc["arguments"])
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": tc["id"], "content": tool_output}
                )
            messages.append({"role": "user", "content": tool_results})

        return "Claude agent step limit poori ho gayi. Kripya apna task thoda chhota kar ke dein."

    def run(self, user_prompt: str, provider: Optional[str] = None) -> str:
        active = (provider or settings.ai_provider or "openai").lower()
        try:
            if active in ("claude", "anthropic"):
                return self._run_anthropic(user_prompt)
            return self._run_openai(user_prompt)
        except Exception as exc:
            return f"Lead Agent mein error aaya ({active}): {exc}"
