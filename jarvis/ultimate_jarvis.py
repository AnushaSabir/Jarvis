import datetime
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote

import requests

from ai_client import call_anthropic_chat, call_openai_chat
from config import settings
from lead_agent import LeadGenAgent
from lead_tools import open_whatsapp_chat

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import pyautogui
except ImportError:
    pyautogui = None

try:
    import wikipedia
except ImportError:
    wikipedia = None


# ==========================================
# 1. VOICE ENGINE (KAAN AUR ZABAN)
# ==========================================
def _init_tts():
    if pyttsx3 is None:
        return None
    try:
        eng = pyttsx3.init("sapi5")
        eng.setProperty("rate", 190)
        eng.setProperty("volume", 1.0)
        voices = eng.getProperty("voices")
        if voices:
            eng.setProperty("voice", voices[0].id)
        return eng
    except Exception as exc:
        print(f"[TTS Warning] Voice output unavailable, text-only mode active: {exc}")
        return None


engine = _init_tts()


def speak(text: str) -> None:
    print(f"\n[JARVIS]: {text}")
    if engine is not None:
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception as exc:
            print(f"[TTS Error]: {exc}")


def listen(use_voice: bool = True) -> str:
    if not use_voice or sr is None:
        try:
            return input("\n[YOU]: ").strip().lower()
        except EOFError:
            return "exit"

    recognizer = sr.Recognizer()
    try:
        with sr.Microphone() as source:
            print("\n[Listening...]")
            recognizer.pause_threshold = 1.0
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            audio = recognizer.listen(source, timeout=8, phrase_time_limit=15)
        print("[Recognizing...]")
        query = recognizer.recognize_google(audio, language="en-in")
        print(f"[USER]: {query}")
        return query.lower().strip()
    except sr.WaitTimeoutError:
        return ""
    except sr.UnknownValueError:
        print("[JARVIS]: Awaaz clear nahi aayi, dobara bolein.")
        return ""
    except Exception as exc:
        print(f"[Mic Error]: {exc} -> Type karein:")
        try:
            return input("\n[YOU]: ").strip().lower()
        except EOFError:
            return "exit"


# ==========================================
# 2. SYSTEM TOOLS (WEATHER, WHATSAPP, SCREENSHOT, WIKI)
# ==========================================
def get_weather(city: str) -> str:
    if not city:
        return "Kaunse shehar ka mausam check karna hai? Misal: weather in Lahore."
    try:
        url = f"https://wttr.in/{quote(city)}?format=j1"
        response = requests.get(url, timeout=10).json()
        current = response["current_condition"][0]
        temp = current["temp_C"]
        desc = current["weatherDesc"][0]["value"]
        return f"{city} mein temperature {temp} degrees Celsius hai aur mausam {desc} hai."
    except Exception as exc:
        return f"Mausam ki jankari nahi mil saki ({exc})."


def take_screenshot() -> None:
    if pyautogui is None:
        speak("pyautogui install nahi hai, screenshot nahi liya ja sakta.")
        return
    try:
        img = pyautogui.screenshot()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = Path.home() / "Desktop" / f"jarvis_screenshot_{stamp}.png"
        img.save(path)
        speak(f"Screenshot save ho gaya hai: {path.name}")
    except Exception as exc:
        speak(f"Screenshot lene mein masla hua: {exc}")


def search_wikipedia(topic: str) -> str:
    if wikipedia is None:
        return "wikipedia package install nahi hai."
    if not topic:
        return "Wikipedia par kya search karna hai?"
    try:
        return wikipedia.summary(topic, sentences=2)
    except wikipedia.DisambiguationError as exc:
        options = ", ".join(exc.options[:3])
        return f"Is naam par kai results hain, jaise: {options}."
    except Exception:
        return "Wikipedia par koi clear result nahi mila."


# ==========================================
# 3. GENERAL AI BRAIN (OPENAI CHATGPT & ANTHROPIC CLAUDE)
# ==========================================
SYSTEM_PROMPT = (
    "You are JARVIS, a highly advanced, polite, and helpful AI assistant. "
    "You speak in a mix of English and Roman Urdu/Hindi. "
    "Keep your answers concise (under 3 lines) because they can be spoken aloud."
)
conversation_history: list[dict[str, str]] = []


def get_ai_response(prompt: str) -> str:
    conversation_history.append({"role": "user", "content": prompt})
    recent = conversation_history[-12:]
    provider = settings.ai_provider

    try:
        if provider in ("claude", "anthropic"):
            res = call_anthropic_chat(
                messages=recent, system_prompt=SYSTEM_PROMPT, max_tokens=200
            )
        else:
            res = call_openai_chat(
                messages=[{"role": "system", "content": SYSTEM_PROMPT}, *recent],
                max_tokens=200,
            )
        ai_reply = res["content"]
        conversation_history.append({"role": "assistant", "content": ai_reply})
        return ai_reply
    except Exception as exc:
        return f"AI brain connection error ({provider}): {exc}"


# ==========================================
# 4. LEAD AGENT ROUTER
# ==========================================
LEAD_KEYWORDS = (
    "lead",
    "leads",
    "prospect",
    "scrape",
    "enrich",
    "outreach",
    "cold email",
    "crm",
    "export leads",
    "sync cloud",
    "cloud sync",
    "supabase",
    "webhook",
    "qualify",
    "find businesses",
    "find clients",
)


def is_lead_task(query: str) -> bool:
    return any(kw in query for kw in LEAD_KEYWORDS)


# ==========================================
# 5. MAIN EXECUTION LOOP
# ==========================================
if __name__ == "__main__":
    voice_mode = "--text" not in sys.argv and sr is not None
    lead_agent = LeadGenAgent()

    mode_label = "Voice + Text" if voice_mode else "Text Mode"
    speak(
        f"System online. Ultimate JARVIS initialized ({mode_label}, AI: {settings.ai_provider}). "
        "How can I help you today Sir?"
    )

    while True:
        query = listen(use_voice=voice_mode)
        if not query:
            continue

        if query in ("exit", "quit", "sleep", "bye") or "exit jarvis" in query:
            speak("Shutting down JARVIS. Goodbye Sir!")
            break

        elif "text mode" in query:
            voice_mode = False
            speak("Text mode activate kar diya hai. Ab aap type kar sakte hain.")

        elif "voice mode" in query:
            if sr is None:
                speak("SpeechRecognition package install nahi hai, text mode hi chalega.")
            else:
                voice_mode = True
                speak("Voice mode activate kar diya hai.")

        elif "switch to claude" in query or "use claude" in query:
            settings.ai_provider = "anthropic"
            speak(f"AI brain Claude par switch kar diya hai ({settings.anthropic_model}).")

        elif "switch to chatgpt" in query or "switch to openai" in query or "use openai" in query:
            settings.ai_provider = "openai"
            speak(f"AI brain ChatGPT par switch kar diya hai ({settings.openai_model}).")

        elif "screenshot" in query or "screen capture" in query:
            take_screenshot()

        elif "weather in" in query:
            city = query.split("weather in", 1)[1].strip()
            speak(get_weather(city))

        elif "send whatsapp" in query:
            speak("Kis number par message bhejna hai? Country code ke saath batayein.")
            number = listen(use_voice=voice_mode)
            speak("Kya message bhejna hai?")
            msg = listen(use_voice=voice_mode)
            if number and msg:
                res = open_whatsapp_chat(number, msg)
                if res.get("ok"):
                    speak("WhatsApp par message bhejne ke liye window open kar di hai.")
                else:
                    speak(res.get("error", "WhatsApp message bhejne mein error aaya."))

        elif "open youtube" in query:
            speak("Opening YouTube")
            webbrowser.open("https://www.youtube.com")

        elif "open google" in query:
            speak("Opening Google")
            webbrowser.open("https://www.google.com")

        elif "wikipedia" in query:
            speak("Searching Wikipedia...")
            topic = query.replace("wikipedia", "").strip()
            speak(search_wikipedia(topic))

        elif is_lead_task(query):
            speak("Lead Generation AI Agent kaam shuru kar raha hai...")
            agent_reply = lead_agent.run(query)
            speak(agent_reply)

        else:
            speak("Sochne dein...")
            ai_response = get_ai_response(query)
            speak(ai_response)
