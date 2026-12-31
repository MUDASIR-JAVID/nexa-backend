from ..agents.shadow import run_shadow_proxy
import json
import asyncio
from typing import Dict, List
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from sqlalchemy.orm import Session
from datetime import datetime, timezone
from fastapi import Query
from .. import oauth2

import os
import shutil
import uuid
from fastapi import (
    APIRouter,
    WebSocket,
    WebSocketDisconnect,
    Depends,
    UploadFile,
    File,
    Form,
)

from ..agents.swarm import run_nexa_swarm

from .. import models
from ..database import get_db

router = APIRouter(tags=["Real-Time Chat (WebSockets)"])


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[int, List[WebSocket]] = {}

    async def connect(self, room_id: int, websocket: WebSocket):
        await websocket.accept()
        if room_id not in self.active_connections:
            self.active_connections[room_id] = []
        self.active_connections[room_id].append(websocket)

    def disconnect(self, room_id: int, websocket: WebSocket):
        if room_id in self.active_connections:
            if websocket in self.active_connections[room_id]:
                self.active_connections[room_id].remove(websocket)
            if not self.active_connections[room_id]:
                del self.active_connections[room_id]

    async def broadcast(self, room_id: int, message: dict):
        if room_id in self.active_connections:
            dead_connections = []
            for connection in self.active_connections[room_id]:
                try:
                    await connection.send_json(message)
                except Exception:
                    dead_connections.append(connection)

            # Dead connections ko list se hata do
            for dead in dead_connections:
                self.disconnect(room_id, dead)


manager = ConnectionManager()


@router.websocket("/ws/{room_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    room_id: int,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    # 0. JWT Token verify karo
    current_user = oauth2.get_user_from_ws_token(token, db)
    if not current_user:
        await websocket.close(code=1008, reason="Invalid or expired token")
        return

    # Room membership check karo
    is_member = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not is_member:
        await websocket.close(code=1008, reason="Aap is room ke member nahi hain")
        return

    user_id = current_user.id
    await manager.connect(room_id, websocket)

    # 1. User ko online mark karo
    current_user.is_online = True
    db.commit()

    # 2. Offline Pending Messages deliver karo (Store-and-Forward)
    pending_messages = (
        db.query(models.Message)
        .join(
            models.PendingDelivery,
            models.Message.id == models.PendingDelivery.message_id,
        )
        .filter(
            models.Message.room_id == room_id, models.PendingDelivery.user_id == user_id
        )
        .order_by(models.Message.created_at.asc())
        .all()
    )
    for msg in pending_messages:
        await websocket.send_json(
            {
                "type": "message",
                "id": msg.id,
                "room_id": msg.room_id,
                "sender_id": msg.sender_id,
                "sender_type": msg.sender_type,
                "agent_name": msg.agent_name,
                "content": msg.content,
                "message_type": msg.message_type,
                "created_at": msg.created_at.isoformat(),
            }
        )

    try:
        while True:
            raw_data = await websocket.receive_text()

            # JSON parse karo (agar plain text ho to normal message treat karo)
            try:
                incoming = json.loads(raw_data)
            except json.JSONDecodeError:
                incoming = {"type": "message", "content": raw_data}

            # --- CASE A: DELIVERY ACKNOWLEDGMENT (ACK) ---
            if incoming.get("type") == "ack":
                msg_id = incoming.get("message_id")
                if msg_id:
                    # Is user ki pending delivery delete karo
                    db.query(models.PendingDelivery).filter(
                        models.PendingDelivery.message_id == msg_id,
                        models.PendingDelivery.user_id == user_id,
                    ).delete()
                    db.commit()

                    # Check karo kya kisi aur member ko abhi deliver hona baqi hai?
                    remaining = (
                        db.query(models.PendingDelivery)
                        .filter(models.PendingDelivery.message_id == msg_id)
                        .count()
                    )

                    # Agar sab ko deliver ho gaya, to Cloud DB se message DELETE kar do!
                    if remaining == 0:
                        db.query(models.Message).filter(
                            models.Message.id == msg_id
                        ).delete()
                        db.commit()
                continue

            # --- CASE A2: TYPING INDICATOR ---
            if incoming.get("type") == "typing":
                await manager.broadcast(
                    room_id,
                    {
                        "type": "typing",
                        "room_id": room_id,
                        "user_id": user_id,
                        "is_typing": incoming.get("is_typing", True),
                    },
                )
                continue

            # --- CASE A3: READ RECEIPT (BLUE TICKS) ---
            if incoming.get("type") == "read":
                await manager.broadcast(
                    room_id,
                    {
                        "type": "read",
                        "room_id": room_id,
                        "message_id": incoming.get("message_id"),
                        "read_by": user_id,
                    },
                )
                continue

            # --- CASE A4: DELETE FOR EVERYONE ---
            if incoming.get("type") == "delete":
                msg_id = incoming.get("message_id")
                if msg_id:
                    # Agar message abhi Cloud DB mein pending hai to delete kar do
                    db.query(models.PendingDelivery).filter(
                        models.PendingDelivery.message_id == msg_id
                    ).delete()
                    db.query(models.Message).filter(
                        models.Message.id == msg_id,
                        models.Message.sender_id
                        == user_id,  # Sirf apna message delete kar sake
                    ).delete()
                    db.commit()

                # Sab online members ko batao ke yeh message delete kar dein
                await manager.broadcast(
                    room_id,
                    {
                        "type": "delete",
                        "room_id": room_id,
                        "message_id": msg_id,
                        "deleted_by": user_id,
                    },
                )
                continue

            # --- CASE A5: EMOJI REACTION ---
            if incoming.get("type") == "reaction":
                await manager.broadcast(
                    room_id,
                    {
                        "type": "reaction",
                        "room_id": room_id,
                        "message_id": incoming.get("message_id"),
                        "user_id": user_id,
                        "emoji": incoming.get("emoji"),  # e.g., "👍", "❤️", "😂"
                    },
                )
                continue

            # --- CASE B: NAYA MESSAGE ---
            content = incoming.get("content", "")
            new_message = models.Message(
                room_id=room_id,
                sender_id=user_id,
                sender_type="user",
                content=content,
                message_type=incoming.get("message_type", "text"),
                reply_to_id=incoming.get("reply_to_id"),
            )
            db.add(new_message)
            db.commit()
            db.refresh(new_message)

            # Room ke baaki sab members ke liye PendingDelivery create karo
            other_members = (
                db.query(models.RoomMember)
                .filter(
                    models.RoomMember.room_id == room_id,
                    models.RoomMember.user_id != user_id,
                )
                .all()
            )
            for member in other_members:
                db.add(
                    models.PendingDelivery(
                        message_id=new_message.id, user_id=member.user_id
                    )
                )
            db.commit()

            # Real-time broadcast karo
            payload = {
                "type": "message",
                "id": new_message.id,
                "room_id": room_id,
                "sender_id": user_id,
                "sender_type": "user",
                "content": new_message.content,
                "message_type": new_message.message_type,
                "created_at": new_message.created_at.isoformat(),
                "reply_to_id": new_message.reply_to_id,
            }
            await manager.broadcast(room_id, payload)

            # Real Multi-Agent Swarm Trigger
            # Real Multi-Agent Swarm Trigger (WhatsApp Store-and-Forward ke saath)
            if "@" in content:
                try:
                    ai_result = await asyncio.to_thread(
                        run_nexa_swarm, room_id, content
                    )

                    # 1. AI Reply ko temporary Cloud DB mein save karo
                    ai_message = models.Message(
                        room_id=room_id,
                        sender_id=None,
                        sender_type="agent",
                        agent_name=ai_result["agent_name"],
                        content=ai_result["response"],
                        message_type="text",
                    )
                    db.add(ai_message)
                    db.commit()
                    db.refresh(ai_message)

                    # 2. Room ke SAARE members ke liye PendingDelivery banao
                    all_members = (
                        db.query(models.RoomMember)
                        .filter(models.RoomMember.room_id == room_id)
                        .all()
                    )
                    for member in all_members:
                        db.add(
                            models.PendingDelivery(
                                message_id=ai_message.id, user_id=member.user_id
                            )
                        )
                    db.commit()

                    # 3. Broadcast karo (id ke saath taake frontend ACK bhej sake)
                    ai_reply = {
                        "type": "message",
                        "id": ai_message.id,
                        "room_id": room_id,
                        "sender_id": None,
                        "sender_type": "agent",
                        "agent_name": ai_message.agent_name,
                        "content": ai_message.content,
                        "message_type": "text",
                        "created_at": ai_message.created_at.isoformat(),
                    }
                except Exception as e:
                    ai_reply = {
                        "type": "message",
                        "room_id": room_id,
                        "sender_id": None,
                        "sender_type": "agent",
                        "agent_name": "@SystemError",
                        "content": f"AI Error: {str(e)}",
                        "message_type": "text",
                    }

                await manager.broadcast(room_id, ai_reply)
                # --- SHADOW PROXY AUTO-TRIGGER (Jab Swarm @mention na ho) ---
            else:
                # Room ke wo members dhoondo jo OFFLINE hain aur jin ka Shadow ON hai
                offline_shadow_users = (
                    db.query(models.User)
                    .join(
                        models.RoomMember, models.User.id == models.RoomMember.user_id
                    )
                    .filter(
                        models.RoomMember.room_id == room_id,
                        models.User.id != user_id,
                        models.User.is_online == False,
                        models.User.shadow_enabled == True,
                    )
                    .all()
                )

                for target_user in offline_shadow_users:
                    try:
                        shadow_text = await asyncio.to_thread(
                            run_shadow_proxy,
                            room_id,
                            target_user.username or f"User {target_user.id}",
                            content,
                        )

                        # 1. Temporary Cloud DB mein save karo (Store-and-Forward)
                        shadow_msg = models.Message(
                            room_id=room_id,
                            sender_id=None,
                            sender_type="shadow",
                            agent_name=f"Shadow ({target_user.username})",
                            content=shadow_text,
                            message_type="text",
                        )
                        db.add(shadow_msg)
                        db.commit()
                        db.refresh(shadow_msg)

                        # 2. Room ke saare members ke liye PendingDelivery banao
                        all_members = (
                            db.query(models.RoomMember)
                            .filter(models.RoomMember.room_id == room_id)
                            .all()
                        )
                        for member in all_members:
                            db.add(
                                models.PendingDelivery(
                                    message_id=shadow_msg.id,
                                    user_id=member.user_id,
                                )
                            )
                        db.commit()

                        # 3. Broadcast karo
                        await manager.broadcast(
                            room_id,
                            {
                                "type": "message",
                                "id": shadow_msg.id,
                                "room_id": room_id,
                                "sender_id": None,
                                "sender_type": "shadow",
                                "agent_name": shadow_msg.agent_name,
                                "content": shadow_msg.content,
                                "message_type": "text",
                                "created_at": shadow_msg.created_at.isoformat(),
                            },
                        )
                    except Exception as e:
                        print(f"Shadow Proxy Error for user {target_user.id}: {e}")

                if websocket not in manager.active_connections.get(room_id, []):
                    break

    except (WebSocketDisconnect, RuntimeError):
        manager.disconnect(room_id, websocket)
        if current_user:
            current_user.is_online = False
            current_user.last_seen = datetime.now(timezone.utc)
            db.commit()


# Chat Media Sharing Endpoint Add

CHAT_MEDIA_DIR = "uploaded_files/chat_media"
os.makedirs(CHAT_MEDIA_DIR, exist_ok=True)


@router.post("/chat/media/upload")
async def upload_chat_media(
    room_id: int = Form(...),
    file: UploadFile = File(...),
):
    # Unique filename banao taake overwrite na ho
    ext = os.path.splitext(file.filename)[1]
    unique_name = f"room_{room_id}_{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(CHAT_MEDIA_DIR, unique_name)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    return {
        "file_url": f"/media/chat_media/{unique_name}",
        "file_name": file.filename,
        "content_type": file.content_type,
    }
