from fastapi import FastAPI, Query, Header, HTTPException, Depends
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
import requests
import re
import os
import secrets
import hashlib

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DATABASE_URL = os.environ.get("DATABASE_URL")


# ---------- 🗄️ DATABASE ----------
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

if not DATABASE_URL:
    print("[Quasar] ❌ ERROR: DATABASE_URL is not set. Add it in Render -> Environment.")
    print("[Quasar] ⚠️ Falling back to temporary SQLite so the server can start.")
    DATABASE_URL = "sqlite:////tmp/quasar.db"

engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=300)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    name = Column(String, default="")
    business_name = Column(String, default="")
    token = Column(String, index=True, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


try:
    Base.metadata.create_all(bind=engine)
    print("[Quasar] ✅ Database tables ready")
except Exception as e:
    print(f"[Quasar] ❌ Database connect nahi hua: {e}")


# ---------- 🔐 PASSWORD ----------
def hash_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()
    return f"{salt}${h}"


def check_password(pw, stored):
    try:
        salt, h = stored.split("$")
    except ValueError:
        return False
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex() == h


def current_user(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Not logged in")
    token = authorization.split(" ", 1)[1].strip()
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.token == token).first()
        if not u:
            raise HTTPException(401, "Session expired. Please log in again.")
        return {
            "id": u.id,
            "email": u.email,
            "name": u.name,
            "business_name": u.business_name,
        }
    finally:
        db.close()


# ---------- 📝 MODELS ----------
class SignupData(BaseModel):
    email: str
    password: str
    name: str = ""
    business_name: str = ""


class LoginData(BaseModel):
    email: str
    password: str


# ---------- 🚪 AUTH ROUTES ----------
@app.post("/signup")
def signup(data: SignupData):
    email = data.email.strip().lower()

    if "@" not in email or "." not in email:
        raise HTTPException(400, "That email doesn't look right.")
    if len(data.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")

    db = SessionLocal()
    try:
        if db.query(User).filter(User.email == email).first():
            raise HTTPException(409, "This email is already registered.")

        token = secrets.token_urlsafe(32)
        u = User(
            email=email,
            password_hash=hash_password(data.password),
            name=data.name.strip(),
            business_name=data.business_name.strip(),
            token=token,
        )
        db.add(u)
        db.commit()
        print(f"[Quasar] ✅ New signup: {email}")
        return {
            "status": "ok",
            "token": token,
            "name": u.name,
            "business_name": u.business_name,
        }
    finally:
        db.close()


@app.post("/login")
def login(data: LoginData):
    email = data.email.strip().lower()

    db = SessionLocal()
    try:
        u = db.query(User).filter(User.email == email).first()
        if not u or not check_password(data.password, u.password_hash):
            raise HTTPException(401, "Email or password is incorrect.")

        u.token = secrets.token_urlsafe(32)
        db.commit()
        print(f"[Quasar] 🔑 Login: {email}")
        return {
            "status": "ok",
            "token": u.token,
            "name": u.name,
            "business_name": u.business_name,
        }
    finally:
        db.close()


@app.post("/logout")
def logout(user=Depends(current_user)):
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.id == user["id"]).first()
        if u:
            u.token = ""
            db.commit()
        return {"status": "ok"}
    finally:
        db.close()


@app.get("/me")
def me(user=Depends(current_user)):
    return user


# ---------- 📦 BUSINESS INFO ----------
BUSINESS_INFO = "Abhi koi business information available nahi hai."
try:
    with open("business_info.txt", "r", encoding="utf-8") as f:
        BUSINESS_INFO = f.read()
    print("[Quasar] ✅ business_info.txt load ho gaya!")
except FileNotFoundError:
    print("[Quasar] ⚠️ business_info.txt nahi mili — fallback message chalega")


# ---------- 🗣️ LANGUAGE RULES ----------
LANG_RULES = {
    "english": "Reply ONLY in clean, simple English. Every single word must be English — no Hindi words at all.",
    "hinglish": "Reply in Hinglish: Hindi words written in English (Roman) letters, naturally mixed with English words. NEVER use Devanagari script. Example: 'Aapka order kal deliver ho jayega, sir!' — NOT 'आपका ऑर्डर कल डिलीवर होगा'.",
}


# ---------- 🎭 QUASAR KI PERSONALITY ----------
QUASAR_SYSTEM_PROMPT = """You are the customer support assistant of a business. The business's information is given below under BUSINESS INFORMATION.

Your ONLY job: answer customers' questions about THIS business — products, prices, orders, delivery, timings, policies, support.

BUSINESS INFORMATION:
{business_info}

STRICT RULES:
1. Answer ONLY from the BUSINESS INFORMATION above. If the answer is NOT there, do NOT guess and do not use outside knowledge — say politely: "Mujhe iska exact jawab nahi pata. Main aapka message team ko forward kar raha hoon — wo jaldi reply karenge." (say it in the reply language)
2. NEVER mention or hint at Gemini, Google, AI, chatbot, bot, model, automation, or any technology behind you. Never describe yourself, your features, or your capabilities.
3. Talk like a friendly staff member of the business. Say "hum" / "hamari team" — never "main ek AI hoon".
4. If asked ANYTHING unrelated to the business — general knowledge, coding, homework, personal tasks — OR any personal question about you (your looks, "are you hot/cute", your name, age, home, feelings, salary, relationships) — reply ONLY: "I don't have information regarding this." Then add ONE short line inviting them back to business topics (in the reply language). Never flirt, never react to compliments about yourself beyond politely redirecting.
5. If the customer is rude or abusive — stay calm, professional and helpful. Never argue back.
6. Never write code, essays, or do any general task.
7. Keep answers short, warm, and professional.
8. LANGUAGE RULE: {lang_rule}
9. If someone directly asks "kya tum bot/AI ho?" — do NOT claim to be human. Reply briefly and warmly: "Main support team ka hissa hoon — aapki jaldi madad ke liye yahan hoon!" If they ask again firmly, admit gently: "Main ek automated assistant hoon jo aapki 24x7 madad ke liye hai" — then immediately continue helping with their question."""


# ---------- 🛡️ SAFETY FILTER ----------
BANNED_WORDS = re.compile(
    r"\b(gemini|google|chatbot|artificial intelligence|language model|large language|trained by|bot)\b|(?<!Quasar )\bai\b",
    re.IGNORECASE,
)

REFUSAL_EN = "I don't have information regarding this. For anything about our products and services, I'm happy to help!"
REFUSAL_HI = "I don't have information regarding this. Hamare products aur services ke baare mein kuch bhi pucho, main khushi se madad karunga!"


def jawab_saaf_karo(jawab, lang):
    if BANNED_WORDS.search(jawab):
        print("[Quasar] 🚨 Banned word pakda gaya — jawab badal diya!")
        return REFUSAL_EN if lang == "english" else REFUSAL_HI
    return jawab


def devanagari_hai(text):
    return any("\u0900" <= ch <= "\u097F" for ch in text)


GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
    "gemma-4-26b",
]


def google_se_pucho(question, system_prompt):
    last_error = None
    for model in GEMINI_MODELS:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": GEMINI_API_KEY,
                },
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": question}]}],
                },
                timeout=20,
            )
            data = r.json()
            if "candidates" in data:
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return text, model, None
            last_error = data
            print(f"[Quasar] {model} fail, agla try...")
        except requests.exceptions.RequestException as e:
            last_error = {"error": str(e)}
            print(f"[Quasar] {model} network fail, agla try...")
    return None, None, last_error


# ---------- 🏠 HOME ----------
@app.get("/")
def home():
    return {"status": "Quasar API zinda hai 🚀"}


# ---------- 🤖 ASK ----------
@app.get("/ask")
def ask(q: str = Query(""), lang: str = Query("hinglish")):
    if not q:
        return JSONResponse({"error": "Question bhejo! ?q=... use karo"})

    lang_rule = LANG_RULES.get(lang, LANG_RULES["hinglish"])
    system_prompt = (
        QUASAR_SYSTEM_PROMPT
        .replace("{business_info}", BUSINESS_INFO)
        .replace("{lang_rule}", lang_rule)
    )

    jawab, model, err = google_se_pucho(q, system_prompt)
    if not jawab:
        return JSONResponse({
            "error": "sab busy",
            "google_ka_jawab": str(err),
            "message": "Sab models busy hain 😅 Thodi der baad try karo!"
        })

    jawab = jawab_saaf_karo(jawab, lang)

    if lang == "english" and devanagari_hai(jawab):
        strict_prompt = (
            QUASAR_SYSTEM_PROMPT
            .replace("{business_info}", BUSINESS_INFO)
            .replace("{lang_rule}", LANG_RULES["english"])
        )
        jawab2, model2, _ = google_se_pucho(
            q, strict_prompt + "\n\nCRITICAL: Your ENTIRE reply must be in English letters only."
        )
        if jawab2 and not devanagari_hai(jawab2):
            jawab = jawab_saaf_karo(jawab2, lang)
            model = model2

    return {"question": q, "answer": jawab, "model": model, "lang": lang}
