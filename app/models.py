from datetime import datetime, timedelta, timezone
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Text, DateTime
from sqlalchemy.sql.expression import text
from sqlalchemy.sql.sqltypes import TIMESTAMP
from sqlalchemy.orm import relationship
from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, nullable=False)
    username = Column(String, unique=True, nullable=True)
    email = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)
    phone_number = Column(String, nullable=True)
    is_online = Column(Boolean, server_default="FALSE", nullable=False)
    last_seen = Column(TIMESTAMP(timezone=True), nullable=True)
    shadow_enabled = Column(Boolean, server_default="FALSE", nullable=False)
    bio = Column(String, nullable=True, server_default="Hey there! I am using Nexa.")
    profile_pic_url = Column(String, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


class ChatRoom(Base):
    __tablename__ = "chat_rooms"

    id = Column(Integer, primary_key=True, nullable=False)
    name = Column(String, nullable=True)  # 1-on-1 chat ke liye NULL, group ke liye naam
    is_group = Column(Boolean, server_default="FALSE", nullable=False)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


class RoomMember(Base):
    __tablename__ = "room_members"

    room_id = Column(
        Integer, ForeignKey("chat_rooms.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role = Column(
        String, server_default="member", nullable=False
    )  # 'admin' ya 'member'
    joined_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, nullable=False)
    room_id = Column(
        Integer, ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False
    )
    sender_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    sender_type = Column(
        String, server_default="user", nullable=False
    )  # 'user' ya 'agent'
    agent_name = Column(
        String, nullable=True
    )  # e.g., '@Researcher', '@Developer', '@Shadow'
    content = Column(Text, nullable=False)
    message_type = Column(
        String, server_default="text", nullable=False
    )  # 'text', 'image', 'voice', 'gen_ui'
    reply_to_id = Column(
        Integer, nullable=True
    )  # Kisi message ko quote/reply karne ke liye
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )

    sender = relationship("User")


class Status(Base):
    __tablename__ = "statuses"

    id = Column(Integer, primary_key=True, nullable=False)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    content = Column(Text, nullable=True)
    media_url = Column(String, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )
    expires_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc) + timedelta(hours=24),
    )

    owner = relationship("User")


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, nullable=False)
    room_id = Column(
        Integer, ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=True
    )
    uploaded_by = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    file_name = Column(String, nullable=False)
    file_path = Column(String, nullable=False)
    is_approved_for_shadow = Column(Boolean, server_default="FALSE", nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


class PendingDelivery(Base):
    __tablename__ = "pending_deliveries"

    message_id = Column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class StatusView(Base):
    __tablename__ = "status_views"

    id = Column(Integer, primary_key=True, index=True)
    status_id = Column(
        Integer, ForeignKey("statuses.id", ondelete="CASCADE"), nullable=False
    )
    viewer_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewed_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )
