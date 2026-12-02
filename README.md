# Ultimate JARVIS + Lead Generation Agent 🤖

Ek **agent-based personal AI assistant** jo aap ki baat sun kar khud sahi agent
chalata hai — PC control, web, files, notes, reminders, email/WhatsApp, media,
memory — **aur** ek poora **B2B Lead Generation Agent** (CRM + outreach).

Sab kuch ek hi entry file se chalta hai: **`ultimate_jarvis.py`**.

---

## ✨ Features

### General Jarvis (49 AI tools)
| Agent | Kaam |
|-------|------|
| 🖥️ System | Apps kholna, shutdown/restart/lock, volume, brightness, typing, keys, clipboard, screenshot, battery/CPU |
| 🌐 Web | Google / YouTube / koi bhi URL, weather, news, Wikipedia |
| 📝 Productivity | Date/time, notes, to-do list, reminders, timers |
| 📁 Files | Read/write, search, copy/move, delete (Recycle Bin) |
| 💬 Communication | WhatsApp (Web), Email (SMTP) |
| 🎵 Media | Play/pause/next/previous, YouTube par gaana |
| 🧠 Memory | Aap ki baatein yaad rakhna / recall |
| 🎯 Lead Gen | Business leads, contact scraping, CRM, export, cloud sync, outreach |

### Lead Generation Agent (dedicated module)
- 🔎 **Lead search** — niche + city se businesses (free DuckDuckGo, ya SerpAPI / Google Places API).
- 🕸️ **Enrichment** — website se email, phone, social links scrape.
- 🗄️ **CRM** — SQLite database (`data/leads.db`), duplicate merge, status + score.
- 📤 **Export** — Excel (`.xlsx`) ya CSV, `data/exports/` mein.
- ☁️ **Cloud sync** — Supabase aur/or Webhook (n8n / Zapier / Make / Google Sheets).
- 📨 **Outreach** — personalized WhatsApp Web message aur SMTP cold email.

**AI providers:** OpenAI (ChatGPT) aur Anthropic (Claude) dono supported —
`.env` mein switch karein ya bol kar: *"switch to claude"* / *"switch to chatgpt"*.

---

## 🚀 Setup

1. **Python 3.10+** (3.12 recommended), "Add Python to PATH" tick ho.
2. Is folder mein terminal khol kar:
   ```bat
   python -m pip install -r requirements.txt
   ```
3. `.env` file khol kar apni keys daalein:
   - `OPENAI_API_KEY` **ya** `ANTHROPIC_API_KEY`
   - (optional) `SERPAPI_KEY`, `GOOGLE_PLACES_API_KEY`
   - (optional) `SUPABASE_*`, `CLOUD_WEBHOOK_URL`
   - (optional) `SMTP_USER` / `SMTP_PASSWORD` (Gmail App Password)

---

## ▶️ Chalane ka tareeqa

**Desktop GUI (recommended):**
```bat
python ultimate_jarvis.py
```
ya double-click **`start_gui.bat`**

**Console / voice mode:**
```bat
python ultimate_jarvis.py --console
```
ya double-click **`start_console.bat`**

GUI mein:
- Neeche command type karke **Send**
- **🎤 Mic** se ek dafa bol kar bata dein
- **Always listen** on karne par **"Jarvis"** bolne par hi kaam karega

### Example commands
```
Jarvis, open notepad
Jarvis, weather in Lahore
Jarvis, take a screenshot
Jarvis, set a reminder for 10 minutes
Jarvis, find 10 dental clinics in Lahore and save them as leads
Jarvis, export my leads to Excel
Jarvis, sync leads to cloud
Jarvis, draft a WhatsApp message for lead 1
```

---

## 📁 Project structure

```
jarvis/
├── ultimate_jarvis.py     # ⭐ Main app (voice + brain + 49 tools + GUI)
├── config.py              # Settings loader (.env)      [repo module]
├── ai_client.py           # OpenAI + Anthropic HTTP client  [repo module]
├── lead_agent.py          # Lead Generation AI agent        [repo module]
├── lead_storage.py        # SQLite CRM + export + cloud      [repo module]
├── lead_tools.py          # Scraper + DuckDuckGo + SMTP      [repo module]
├── requirements.txt
├── .env                   # secrets (gitignored)
├── .env.example
├── .gitignore
├── start_gui.bat
├── start_console.bat
├── data/                  # leads.db, exports, notes, todos, memory
└── _legacy_modular/       # pehla modular version (optional, archive)
```

---

## ⚠️ Zaroori baatein

1. **OpenAI credits:** abhi wali key **valid hai lekin credits khatam** hain
   (`429 – no credits`). Credits add karein, ya `.env` mein `AI_PROVIDER=anthropic`
   + `ANTHROPIC_API_KEY` set karein, ya OpenAI-compatible `OPENAI_BASE_URL` use karein.
2. **Security:** purani key code mein hard-coded thi — usay
   https://platform.openai.com/api-keys par **revoke** kar ke nayi banayein.
   Nayi key sirf `.env` mein rakhein (gitignored).
3. `data/` aur `*.db` / `*.xlsx` / `*.csv` gitignored hain — aap ka CRM data safe rahega.

---

## 🧩 Naya tool/agent add karna

`ultimate_jarvis.py` mein (Brain class se pehle) bas:

```python
from core.registry import tool   # (single-file mein `tool` pehle se maujood hai)

@tool("Chota description jo AI ko bataye ye tool kya karta hai.")
def my_tool(text: str, count: int = 1) -> str:
    return f"{text} ko {count} baar process kiya."
```

Schema (parameters) automatically ban jata hai aur AI khud is tool ko use kar leta hai.

---

## 🔧 Troubleshooting

| Problem | Hal |
|---------|-----|
| `No module named pyaudio` | `pip install pyaudio` (Python 3.12 ideal) |
| Mic nahi sun raha | Windows Settings → Privacy → Microphone allow |
| Voice nahi aa rahi | `.env` mein `TTS_VOICE_INDEX=1` try karein |
| `Lead agent load nahi hua` | `pip install pandas openpyxl beautifulsoup4` |
| API 429 | Credits add karein ya `AI_PROVIDER` / key badlein |
| GUI open nahi hota | `pip install customtkinter` |
