"""
Quasar AI — API
Auth + Business Management + Agent + Webhooks
"""

import base64
import hashlib
import hmac
import os
import re
import uuid

import requests
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from agent import handle_incoming
from database import SessionLocal, engine, get_db
from models import (
    Base, Business, ChannelConnection, Contact, Conversation,
    Knowledge, Message, User,
)

SECRET = os.getenv("SECRET_KEY", "quasar-dev-secret-change-me")

app = FastAPI(title="Quasar AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# STARTUP
# ============================================================
@app.on_event("startup")
def startup():
    if engine is not None:
        Base.metadata.create_all(bind=engine)
        print("[Quasar] Database tables ready")
    else:
        print("[Quasar] DATABASE_URL missing — DB features band")
    if os.path.exists("business_info.txt"):
        print("[Quasar] business_info.txt mil gaya")


# ============================================================
# AUTH HELPERS
# ============================================================
def hash_password(password: str) -> str:
    return hashlib.sha256((password + SECRET).encode()).hexdigest()


def make_token(user_id: int) -> str:
    sig = hmac.new(
        SECRET.encode(), str(user_id).encode(), hashlib.sha256
    ).hexdigest()[:32]
    return base64.urlsafe_b64encode(f"{user_id}:{sig}".encode()).decode()


def read_token(token: str):
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        uid, sig = raw.split(":")
        expected = hmac.new(
            SECRET.encode(), uid.encode(), hashlib.sha256
        ).hexdigest()[:32]
        if hmac.compare_digest(sig, expected):
            return int(uid)
    except Exception:
        return None
    return None


def current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Token missing")
    uid = read_token(authorization[7:].strip())
    if uid is None:
        raise HTTPException(401, "Invalid token")
    user = db.query(User).filter(User.id == uid).first()
    if not user:
        raise HTTPException(401, "User not found")
    return user


def my_business(db: Session, user: User) -> Business:
    biz = db.query(Business).filter(Business.owner_id == user.id).first()
    if not biz:
        raise HTTPException(404, "Business not found")
    return biz


def slugify(value: str) -> str:
    value = (value or "").lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")[:60] or "business"


# ============================================================
# SCHEMAS
# ============================================================
class SignupIn(BaseModel):
    email: EmailStr
    password: str
    name: str
    business_name: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class BusinessIn(BaseModel):
    name: str | None = None
    category: str | None = None
    timings: str | None = None
    address: str | None = None
    phone: str | None = None
    delivery_info: str | None = None
    policies: str | None = None
    extra_info: str | None = None


class AgentModeIn(BaseModel):
    agent_mode: str | None = None          # all | business_only | paused
    auto_reply_enabled: bool | None = None


class LanguageIn(BaseModel):
    ui_language: str                       # english | hinglish


class KnowledgeIn(BaseModel):
    question: str
    answer: str


class ContactIn(BaseModel):
    channel: str
    contact_ref: str
    display_name: str | None = None
    label: str = "personal"
    note: str | None = None


# ============================================================
# HEALTH
# ============================================================
@app.get("/")
def root():
    return {"status": "Quasar API zinda hai"}


# ============================================================
# AUTH
# ============================================================
@app.post("/signup")
def signup(data: SignupIn, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email.lower()).first():
        raise HTTPException(400, "This email is already registered.")

    user = User(
        email=data.email.lower(),
        password_hash=hash_password(data.password),
        name=data.name,
        business_name=data.business_name,
        ui_language="hinglish",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    base = slugify(data.business_name)
    slug, n = base, 2
    while db.query(Business).filter(Business.slug == slug).first():
        slug = f"{base}-{n}"
        n += 1

    db.add(Business(owner_id=user.id, name=data.business_name, slug=slug))
    db.commit()

    return {
        "status": "ok",
        "token": make_token(user.id),
        "name": user.name,
        "business_name": user.business_name,
        "slug": slug,
    }


@app.post("/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email.lower()).first()
    if not user or user.password_hash != hash_password(data.password):
        raise HTTPException(401, "Email or password galat hai")

    biz = db.query(Business).filter(Business.owner_id == user.id).first()
    return {
        "status": "ok",
        "token": make_token(user.id),
        "name": user.name,
        "business_name": user.business_name,
        "slug": biz.slug if biz else None,
    }


@app.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_id == user.id).first()
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "business_name": user.business_name,
        "ui_language": user.ui_language,
        "slug": biz.slug if biz else None,
    }


@app.put("/me/language")
def set_language(
    data: LanguageIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if data.ui_language not in ("english", "hinglish"):
        raise HTTPException(400, "ui_language must be english or hinglish")
    user.ui_language = data.ui_language
    db.commit()
    return {"status": "ok", "ui_language": user.ui_language}


# ============================================================
# BUSINESS
# ============================================================
@app.get("/business")
def get_business(
    user: User = Depends(current_user), db: Session = Depends(get_db)
):
    biz = my_business(db, user)
    return {
        "id": biz.id,
        "name": biz.name,
        "slug": biz.slug,
        "category": biz.category,
        "timings": biz.timings,
        "address": biz.address,
        "phone": biz.phone,
        "delivery_info": biz.delivery_info,
        "policies": biz.policies,
        "extra_info": biz.extra_info,
        "agent_mode": biz.agent_mode,
        "auto_reply_enabled": biz.auto_reply_enabled,
    }


@app.put("/business")
def update_business(
    data: BusinessIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(biz, field, value)
    db.commit()
    return {"status": "ok"}


@app.put("/business/agent-mode")
def set_agent_mode(
    data: AgentModeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    if data.agent_mode:
        if data.agent_mode not in ("all", "business_only", "paused"):
            raise HTTPException(400, "agent_mode invalid")
        biz.agent_mode = data.agent_mode
    if data.auto_reply_enabled is not None:
        biz.auto_reply_enabled = data.auto_reply_enabled
    db.commit()
    return {
        "status": "ok",
        "agent_mode": biz.agent_mode,
        "auto_reply_enabled": biz.auto_reply_enabled,
    }


# ============================================================
# KNOWLEDGE (FAQ)
# ============================================================
@app.get("/business/knowledge")
def list_knowledge(
    user: User = Depends(current_user), db: Session = Depends(get_db)
):
    biz = my_business(db, user)
    rows = db.query(Knowledge).filter(Knowledge.business_id == biz.id).all()
    return [
        {"id": k.id, "question": k.question, "answer": k.answer} for k in rows
    ]


@app.post("/business/knowledge")
def add_knowledge(
    data: KnowledgeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    k = Knowledge(business_id=biz.id, question=data.question, answer=data.answer)
    db.add(k)
        db.commit()
    return {"status": "ok", "id": k.id}


@app.delete("/business/knowledge/{kid}")
def delete_knowledge(
    kid: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    k = db.query(Knowledge).filter(
        Knowledge.id == kid, Knowledge.business_id == biz.id   # ISOLATION
    ).first()
    if not k:
        raise HTTPException(404, "FAQ not found")
    db.delete(k)
    db.commit()
    return {"status": "ok"}


# ============================================================
# CONTACTS — personal list
# ============================================================
@app.get("/business/contacts")
def list_contacts(
    user: User = Depends(current_user), db: Session = Depends(get_db)
):
    biz = my_business(db, user)
    rows = db.query(Contact).filter(Contact.business_id == biz.id).all()
    return [
        {
            "id": c.id,
            "channel": c.channel,
            "contact_ref": c.contact_ref,
            "display_name": c.display_name,
            "label": c.label,
            "note": c.note,
        }
        for c in rows
    ]


@app.post("/business/contacts")
def add_contact(
    data: ContactIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    if data.label not in ("customer", "personal"):
        raise HTTPException(400, "label must be customer or personal")

    existing = db.query(Contact).filter(
        Contact.business_id == biz.id,
        Contact.channel == data.channel,
        Contact.contact_ref == data.contact_ref,
    ).first()

    if existing:
        existing.label = data.label
        existing.display_name = data.display_name or existing.display_name
        existing.note = data.note or existing.note
        db.commit()
        return {"status": "ok", "id": existing.id, "updated": True}

    c = Contact(
        business_id=biz.id,
        channel=data.channel,
        contact_ref=data.contact_ref,
        display_name=data.display_name,
        label=data.label,
        note=data.note,
    )
    db.add(c)
    db.commit()
    return {"status": "ok", "id": c.id, "updated": False}


@app.delete("/business/contacts/{cid}")
def delete_contact(
    cid: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    c = db.query(Contact).filter(
        Contact.id == cid, Contact.business_id == biz.id   # ISOLATION
    ).first()
    if not c:
        raise HTTPException(404, "Contact not found")
    db.delete(c)
    db.commit()
    return {"status": "ok"}


# ============================================================
# CHANNELS — connect / disconnect
# ============================================================
class ChannelIn(BaseModel):
    channel: str          # telegram | whatsapp | instagram | facebook
    external_id: str      # bot_id / phone_number_id / page_id
    display_name: str | None = None
    access_token: str | None = None


@app.get("/business/channels")
def list_channels(
    user: User = Depends(current_user), db: Session = Depends(get_db)
):
    biz = my_business(db, user)
    rows = db.query(ChannelConnection).filter(
        ChannelConnection.business_id == biz.id
    ).all()
    return [
        {
            "id": c.id,
            "channel": c.channel,
            "external_id": c.external_id,
            "display_name": c.display_name,
            "is_active": c.is_active,
            "connected_at": c.connected_at,
        }
        for c in rows
    ]


@app.post("/business/channels")
def connect_channel(
    data: ChannelIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)

    if data.channel not in ("telegram", "whatsapp", "instagram", "facebook"):
        raise HTTPException(400, "channel invalid")

    # ek account sirf ek business se jud sakta hai
    taken = db.query(ChannelConnection).filter(
        ChannelConnection.channel == data.channel,
        ChannelConnection.external_id == data.external_id,
    ).first()
    if taken and taken.business_id != biz.id:
        raise HTTPException(400, "Ye account pehle se kisi aur business se juda hai")

    if taken:
        taken.access_token = data.access_token or taken.access_token
        taken.display_name = data.display_name or taken.display_name
        taken.is_active = True
        db.commit()
        return {"status": "ok", "id": taken.id, "updated": True}

    c = ChannelConnection(
        business_id=biz.id,
        channel=data.channel,
        external_id=data.external_id,
        display_name=data.display_name,
        access_token=data.access_token,
    )
    db.add(c)
    db.commit()
    return {"status": "ok", "id": c.id, "updated": False}


@app.delete("/business/channels/{cid}")
def disconnect_channel(
    cid: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)
    c = db.query(ChannelConnection).filter(
        ChannelConnection.id == cid,
        ChannelConnection.business_id == biz.id,      # ISOLATION
    ).first()
    if not c:
        raise HTTPException(404, "Channel not found")
    db.delete(c)
    db.commit()
    return {"status": "ok"}


# ============================================================
# INBOX — agent ne kya kaha, kya chhoda
# ============================================================
@app.get("/inbox")
def inbox(
    limit: int = 30,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    biz = my_business(db, user)

    convs = (
        db.query(Conversation)
        .filter(Conversation.business_id == biz.id)      # ISOLATION
        .order_by(Conversation.last_active_at.desc())
        .limit(limit)
        .all()
    )

    out = []
    for conv in convs:
        last = (
            db.query(Message)
            .filter(Message.conversation_id == conv.id)
            .order_by(Message.id.desc())
            .first()
        )
        contact = db.query(Contact).filter(
            Contact.business_id == biz.id,
            Contact.channel == conv.channel,
            Contact.contact_ref == conv.customer_ref,
        ).first()

        out.append({
            "conversation_id": conv.id,
            "channel": conv.channel,
            "customer_ref": conv.customer_ref,
            "customer_name": contact.display_name if contact else None,
            "label": contact.label if contact else "customer",
            "agent_replied": conv.agent_replied,
            "last_message": last.text if last else None,
            "last_role": last.role if last else None,
            "last_at": conv.last_active_at,
        })

    return out


# ============================================================
# WEBHOOK — TELEGRAM
# ============================================================
TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"


def send_telegram(token: str, chat_id, text: str) -> bool:
    try:
        r = requests.post(
            TELEGRAM_API.format(token=token),
            json={"chat_id": chat_id, "text": text},
            timeout=15,
        )
        if r.status_code != 200:
            print(f"[Telegram] send failed {r.status_code}: {r.text[:200]}")
            return False
        return True
    except Exception as e:
        print(f"[Telegram] error: {e}")
        return False


@app.post("/webhook/telegram/{slug}")
async def telegram_webhook(
    slug: str,
    payload: dict,
    db: Session = Depends(get_db),
):
    # 1. business dhundo (slug se)
    biz = db.query(Business).filter(
        Business.slug == slug, Business.is_active == True
    ).first()
    if not biz:
        return {"ok": True}   # chup-chaap ignore

    # 2. us business ka telegram connection
    conn = db.query(ChannelConnection).filter(
        ChannelConnection.business_id == biz.id,
        ChannelConnection.channel == "telegram",
        ChannelConnection.is_active == True,
    ).first()
    if not conn or not conn.access_token:
        return {"ok": True}

    # 3. message nikalo
    msg = payload.get("message") or payload.get("edited_message")
    if not msg:
        return {"ok": True}

    chat_id = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return {"ok": True}

    # commands skip
    if text.startswith("/"):
        return {"ok": True}

    frm = msg.get("from", {})
    name = " ".join(
        filter(None, [frm.get("first_name"), frm.get("last_name")])
    ).strip() or frm.get("username")

    # 4. agent
    reply = handle_incoming(
        db=db,
        business=biz,
        channel="telegram",
        contact_ref=str(chat_id),
        text=text,
        display_name=name,
    )

    # 5. reply bhejo (agar chup nahi rehna hai)
    if reply:
        send_telegram(conn.access_token, chat_id, reply)

    return {"ok": True}


@app.get("/webhook/telegram/{slug}")
def telegram_webhook_health(slug: str):
    """Browser se check karne ke liye"""
    return {"status": "webhook ready", "slug": slug}
