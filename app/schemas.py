from pydantic import BaseModel, EmailStr, ConfigDict
from datetime import datetime
from typing import Optional, List


# ---------------- USER & AUTH ----------------
class UserCreate(BaseModel):
    username: Optional[str] = None
    email: EmailStr
    password: str
    phone_number: Optional[str] = None


class UserOut(BaseModel):
    id: int
    username: Optional[str] = None
    email: EmailStr
    phone_number: Optional[str] = None
    is_online: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    id: Optional[str] = None


# ---------------- CHAT ROOMS & GROUPS ----------------
class ChatRoomCreate(BaseModel):
    name: Optional[str] = None  # 1-on-1 chat ke liye None, group ke liye naam
    is_group: bool = False
    member_ids: List[int] = []  # Jin users ko add karna hai unki IDs


class ChatRoomOut(BaseModel):
    id: int
    name: Optional[str] = None
    is_group: bool
    created_by: Optional[int] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------- MESSAGES ----------------
class MessageCreate(BaseModel):
    content: str
    message_type: str = "text"  # 'text', 'image', 'voice', 'gen_ui'


class MessageOut(BaseModel):
    id: int
    room_id: int
    sender_id: Optional[int] = None
    sender_type: str  # 'user' ya 'agent'
    agent_name: Optional[str] = None
    content: str
    message_type: str
    created_at: datetime
    sender: Optional[UserOut] = None

    model_config = ConfigDict(from_attributes=True)


# ---------------- WHATSAPP-STYLE STATUS ----------------
class StatusCreate(BaseModel):
    content: Optional[str] = None
    media_url: Optional[str] = None


class StatusOut(BaseModel):
    id: int
    user_id: int
    content: Optional[str] = None
    media_url: Optional[str] = None
    created_at: datetime
    expires_at: datetime
    owner: UserOut

    model_config = ConfigDict(from_attributes=True)


# ---------------- RAG DOCUMENTS ----------------
class DocumentOut(BaseModel):
    id: int
    room_id: Optional[int] = None
    uploaded_by: int
    file_name: str
    file_path: str
    is_approved_for_shadow: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
