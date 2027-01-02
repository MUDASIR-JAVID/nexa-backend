import asyncio
import json
import os
import re
import traceback
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..agents.secret_guard import scan_message_for_secrets
from ..agents.shadow import run_shadow_proxy
from ..agents.swarm import run_nexa_swarm
from ..database import get_db
from ..ml.intent_router import route_message
from ..services.media_ingestion import (
    ALLOWED_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    process_uploaded_media,
)
from ..agents.recap import run_recap_agent

router = APIRouter(tags=["Real-Time Chat (WebSockets)"])


def _safe_int(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _clean_ws_token(raw_token: str) -> str:
    token = (raw_token or "").strip().strip('"').strip("'")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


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
        connections = list(self.active_connections.get(room_id, []))
        if not connections:
            return

        dead_connections = []
        for connection in connections:
            try:
                await connection.send_json(message)
            except Exception as e:
                print(f"[WS BROADCAST ERROR] room={room_id}: {e}")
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
    # 0. JWT Token saaf karke verify karo
    clean_token = _clean_ws_token(token)
    try:
        current_user = oauth2.get_user_from_ws_token(clean_token, db)
    except Exception as e:
        db.rollback()
        print(f"[WS REJECT] Token check error for room={room_id}: {e}")
        await websocket.close(code=1008, reason="Token verification failed")
        return

    if not current_user:
        print(f"[WS REJECT] Invalid/expired token for room={room_id}")
        await websocket.close(code=1008, reason="Invalid or expired token")
        return

    # Room membership check karo
    try:
        is_member = (
            db.query(models.RoomMember)
            .filter(
                models.RoomMember.room_id == room_id,
                models.RoomMember.user_id == current_user.id,
            )
            .first()
        )
    except SQLAlchemyError as e:
        db.rollback()
        print(f"[WS REJECT] Membership check DB error for room={room_id}: {e}")
        await websocket.close(code=1011, reason="Database error")
        return

    if not is_member:
        print(
            f"[WS REJECT] User id={current_user.id} room={room_id} ka member nahi hai"
        )
        await websocket.close(code=1008, reason="Aap is room ke member nahi hain")
        return

    user_id = current_user.id
    await manager.connect(room_id, websocket)
    print(f"[WS CONNECT] user_id={user_id} room_id={room_id}")

    try:
        # 1. User ko online mark karo
        try:
            current_user.is_online = True
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            print(f"[WS DB ERROR] online status update failed: {e}")

        # 2. Offline Pending Messages deliver karo (Store-and-Forward)
        try:
            pending_messages = (
                db.query(models.Message)
                .join(
                    models.PendingDelivery,
                    models.Message.id == models.PendingDelivery.message_id,
                )
                .filter(
                    models.Message.room_id == room_id,
                    models.PendingDelivery.user_id == user_id,
                )
                .order_by(models.Message.created_at.asc())
                .all()
            )
        except SQLAlchemyError as e:
            db.rollback()
            print(f"[WS DB ERROR] pending messages fetch failed: {e}")
            pending_messages = []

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
                    "created_at": (
                        msg.created_at.isoformat()
                        if msg.created_at
                        else datetime.now(timezone.utc).isoformat()
                    ),
                }
            )

        while True:
            raw_data = await websocket.receive_text()

            # JSON parse karo (agar plain text ya non-dict JSON ho to normal message treat karo)
            try:
                incoming = json.loads(raw_data)
                if not isinstance(incoming, dict):
                    incoming = {"type": "message", "content": str(incoming)}
            except json.JSONDecodeError:
                incoming = {"type": "message", "content": raw_data}

            # --- CASE A: DELIVERY ACKNOWLEDGMENT (ACK) ---
            if incoming.get("type") == "ack":
                msg_id = _safe_int(incoming.get("message_id"))
                if msg_id is not None:
                    try:
                        # Is user ki pending delivery delete karo
                        db.query(models.PendingDelivery).filter(
                            models.PendingDelivery.message_id == msg_id,
                            models.PendingDelivery.user_id == user_id,
                        ).delete()
                        db.flush()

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
                    except SQLAlchemyError as e:
                        db.rollback()
                        print(f"[WS DB ERROR] ack failed for msg_id={msg_id}: {e}")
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
                msg_id = _safe_int(incoming.get("message_id"))
                if msg_id is None:
                    await websocket.send_json(
                        {
                            "type": "error",
                            "room_id": room_id,
                            "content": "Valid message_id required hai delete ke liye.",
                        }
                    )
                    continue

                try:
                    target_msg = (
                        db.query(models.Message)
                        .filter(models.Message.id == msg_id)
                        .first()
                    )

                    if target_msg is not None:
                        if (
                            target_msg.room_id != room_id
                            or target_msg.sender_id != user_id
                        ):
                            print(
                                f"[WS DELETE BLOCKED] user_id={user_id} room_id={room_id} "
                                f"msg_id={msg_id} owner={target_msg.sender_id} "
                                f"msg_room={target_msg.room_id}"
                            )
                            await websocket.send_json(
                                {
                                    "type": "error",
                                    "room_id": room_id,
                                    "message_id": msg_id,
                                    "content": "Aap sirf apna bheja hua message hi delete kar sakte hain.",
                                }
                            )
                            continue

                        # Pending deliveries pehle hatao, flush karo, phir message delete karo
                        db.query(models.PendingDelivery).filter(
                            models.PendingDelivery.message_id == msg_id
                        ).delete()
                        db.flush()
                        db.delete(target_msg)
                        db.commit()
                except SQLAlchemyError as e:
                    db.rollback()
                    print(f"[WS DB ERROR] delete failed for msg_id={msg_id}: {e}")
                    await websocket.send_json(
                        {
                            "type": "error",
                            "room_id": room_id,
                            "message_id": msg_id,
                            "content": "Message delete karte waqt DB error aaya.",
                        }
                    )
                    continue

                # Sab online members ko batao ke yeh message delete kar dein
                # Note: Agar message ACK ho kar Cloud DB se pehle hi remove ho chuka ho,
                # to Flutter client local SQLite se hatane se pehle sender_id == deleted_by check kare.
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
                        "emoji": incoming.get("emoji"),
                    },
                )
                continue

            # --- CASE B: NAYA MESSAGE ---
            raw_content = incoming.get("content")
            content = (
                raw_content if isinstance(raw_content, str) else str(raw_content or "")
            )
            message_type = incoming.get("message_type") or "text"

            # --- PRIVACY & SECRET GUARD HOOK ---
            if (
                message_type == "text"
                and content.strip()
                and incoming.get("allow_sensitive") is not True
            ):
                guard = scan_message_for_secrets(content)
                if guard["has_secrets"]:
                    labels = ", ".join(guard["labels"])
                    print(
                        f"[SecretGuard] Blocked user_id={user_id} "
                        f"room_id={room_id} types=[{labels}]"
                    )
                    await websocket.send_json(
                        {
                            "type": "secret_warning",
                            "room_id": room_id,
                            "agent_name": "@SecretGuard",
                            "detected_types": guard["labels"],
                            "masked_preview": guard["masked_preview"],
                            "content": (
                                f"Sensitive info detect hui hai ({labels}). "
                                "Message send hone se rok diya gaya hai. "
                                "Agar waqai bhejna ho to confirm karein."
                            ),
                        }
                    )
                    continue

            reply_to_id = _safe_int(incoming.get("reply_to_id"))
            if reply_to_id is not None:
                try:
                    exists = (
                        db.query(models.Message.id)
                        .filter(models.Message.id == reply_to_id)
                        .first()
                    )
                    if not exists:
                        reply_to_id = None
                except SQLAlchemyError:
                    db.rollback()
                    reply_to_id = None

            try:
                new_message = models.Message(
                    room_id=room_id,
                    sender_id=user_id,
                    sender_type="user",
                    content=content,
                    message_type=message_type,
                    reply_to_id=reply_to_id,
                )
                db.add(new_message)
                db.flush()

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
                db.refresh(new_message)
            except SQLAlchemyError as e:
                db.rollback()
                print(f"[WS DB ERROR] message save failed in room={room_id}: {e}")
                await websocket.send_json(
                    {
                        "type": "error",
                        "room_id": room_id,
                        "content": "Message save karte waqt DB error aaya, connection active hai.",
                    }
                )
                continue

            # Real-time broadcast karo
            payload = {
                "type": "message",
                "id": new_message.id,
                "room_id": room_id,
                "sender_id": user_id,
                "sender_type": "user",
                "content": new_message.content,
                "message_type": new_message.message_type,
                "created_at": (
                    new_message.created_at.isoformat()
                    if new_message.created_at
                    else datetime.now(timezone.utc).isoformat()
                ),
                "reply_to_id": new_message.reply_to_id,
            }
            await manager.broadcast(room_id, payload)

            # --- ML INTENT ROUTER + @RECAP + MULTI-AGENT SWARM TRIGGER ---
            route = {
                "agent": None,
                "agent_name": None,
                "confidence": 0.0,
                "source": "skipped",
            }
            has_manual_mention = False
            is_recap_mention = False

            if new_message.message_type == "text" and content.strip():
                is_recap_mention = bool(
                    re.search(r"(?:^|\s)@recap\b", content, flags=re.IGNORECASE)
                )
                if is_recap_mention:
                    route = {
                        "agent": "recap",
                        "agent_name": "Recap",
                        "confidence": 1.0,
                        "source": "mention",
                    }
                    print(f"[RecapTrigger] room={room_id} msg='{content}'")
                else:
                    try:
                        route = await asyncio.to_thread(route_message, content)
                    except Exception as e:
                        print(f"[IntentRouter ERROR] {e}")

                    has_manual_mention = bool(
                        re.search(r"(?:^|\s)@[A-Za-z_]\w*", content)
                    )
                    print(
                        f"[IntentRouter] msg='{content}' -> agent={route['agent']} "
                        f"conf={route['confidence']} source={route['source']}"
                    )

            should_trigger_swarm = (
                is_recap_mention or bool(route["agent"]) or has_manual_mention
            )

            if should_trigger_swarm:
                try:
                    if is_recap_mention:
                        raw_ws_messages = incoming.get("messages")
                        ws_client_messages = (
                            raw_ws_messages
                            if isinstance(raw_ws_messages, list)
                            else None
                        )
                        raw_ws_sender = incoming.get("target_sender")
                        ws_target_sender = (
                            raw_ws_sender.strip()
                            if isinstance(raw_ws_sender, str) and raw_ws_sender.strip()
                            else None
                        )
                        raw_ws_limit = _safe_int(incoming.get("limit"))
                        ws_limit = (
                            max(1, min(raw_ws_limit, 100))
                            if raw_ws_limit is not None
                            else 40
                        )
                        ws_include_rag = incoming.get("include_rag_context", True)
                        if not isinstance(ws_include_rag, bool):
                            ws_include_rag = True

                        ai_result = await asyncio.to_thread(
                            run_recap_agent,
                            room_id=room_id,
                            query_text=content,
                            client_messages=ws_client_messages,
                            target_sender=ws_target_sender,
                            limit=ws_limit,
                            include_rag_context=ws_include_rag,
                        )
                    else:
                        # Agar ML ne route kiya ho (manual @mention na ho) to @Agent tag prepend karo
                        if route["agent"] and route["source"] == "ml":
                            swarm_input = f"@{route['agent_name']} {content}"
                        else:
                            swarm_input = content

                        ai_result = await asyncio.to_thread(
                            run_nexa_swarm, room_id, swarm_input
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
                    db.flush()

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
                    db.refresh(ai_message)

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
                        "created_at": (
                            ai_message.created_at.isoformat()
                            if ai_message.created_at
                            else datetime.now(timezone.utc).isoformat()
                        ),
                        "route_source": route["source"],
                        "route_confidence": route["confidence"],
                    }
                    if is_recap_mention:
                        ai_reply["recap_meta"] = {
                            "messages_analyzed": ai_result.get("messages_analyzed", 0),
                            "target_sender": ai_result.get("target_sender"),
                            "source": ai_result.get("source"),
                            "available_senders": ai_result.get("available_senders", []),
                        }
                except Exception as e:
                    db.rollback()
                    err_label = "Recap" if is_recap_mention else "Swarm"
                    print(f"[{err_label} ERROR] room={room_id}: {e}")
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

            # --- SHADOW PROXY AUTO-TRIGGER (Jab AI agent trigger na ho) ---
            else:
                try:
                    offline_shadow_users = (
                        db.query(models.User)
                        .join(
                            models.RoomMember,
                            models.User.id == models.RoomMember.user_id,
                        )
                        .filter(
                            models.RoomMember.room_id == room_id,
                            models.User.id != user_id,
                            models.User.is_online == False,
                            models.User.shadow_enabled == True,
                        )
                        .all()
                    )
                except SQLAlchemyError as e:
                    db.rollback()
                    print(f"[WS DB ERROR] shadow user lookup failed: {e}")
                    offline_shadow_users = []

                for target_user in offline_shadow_users:
                    try:
                        target_label = target_user.username or f"User {target_user.id}"
                        shadow_text = await asyncio.to_thread(
                            run_shadow_proxy,
                            room_id,
                            target_label,
                            content,
                        )

                        # 1. Temporary Cloud DB mein save karo (Store-and-Forward)
                        shadow_msg = models.Message(
                            room_id=room_id,
                            sender_id=None,
                            sender_type="shadow",
                            agent_name=f"Shadow ({target_label})",
                            content=shadow_text,
                            message_type="text",
                        )
                        db.add(shadow_msg)
                        db.flush()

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
                        db.refresh(shadow_msg)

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
                                "created_at": (
                                    shadow_msg.created_at.isoformat()
                                    if shadow_msg.created_at
                                    else datetime.now(timezone.utc).isoformat()
                                ),
                            },
                        )
                    except Exception as e:
                        db.rollback()
                        print(f"Shadow Proxy Error for user {target_user.id}: {e}")

    except (WebSocketDisconnect, RuntimeError):
        print(f"[WS DISCONNECT] user_id={user_id} room_id={room_id}")
    except Exception as e:
        print(f"[WS ERROR] user_id={user_id} room_id={room_id}: {e}")
        traceback.print_exc()
    finally:
        manager.disconnect(room_id, websocket)
        try:
            db.rollback()
            db.query(models.User).filter(models.User.id == user_id).update(
                {
                    "is_online": False,
                    "last_seen": datetime.now(timezone.utc),
                }
            )
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"[WS CLEANUP ERROR] user_id={user_id}: {e}")


# Chat Media Sharing Endpoint (Secured + Background Ingestion Agent)

CHAT_MEDIA_DIR = "uploaded_files/chat_media"
os.makedirs(CHAT_MEDIA_DIR, exist_ok=True)


@router.post("/chat/media/upload", status_code=status.HTTP_201_CREATED)
async def upload_chat_media(
    background_tasks: BackgroundTasks,
    room_id: int = Form(...),
    is_approved_for_shadow: bool = Form(False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    # 1. Room membership verify karo
    is_member = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Aap is room ke member nahi hain",
        )

    # 2. Safe filename + extension whitelist check
    safe_original_name = (
        os.path.basename((file.filename or "").replace("\\", "/")).strip() or "upload"
    )
    ext = os.path.splitext(safe_original_name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"File type '{ext or 'unknown'}' allowed nahi hai. "
                f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            ),
        )

    # 3. Unique filename + streaming write with 15 MB size cap
    unique_stem = f"room_{room_id}_{uuid.uuid4().hex}"
    unique_name = f"{unique_stem}{ext}"
    file_path = os.path.join(CHAT_MEDIA_DIR, unique_name)

    total_bytes = 0
    chunk_size = 1024 * 1024  # 1 MB
    try:
        with open(file_path, "wb") as buffer:
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"File size limit "
                            f"({MAX_UPLOAD_BYTES // (1024 * 1024)} MB) exceed ho gayi."
                        ),
                    )
                buffer.write(chunk)

        if total_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Khali (0 byte) file upload nahi ho sakti.",
            )
    except HTTPException:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise
    except Exception as e:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"File save error: {e}",
        )
    finally:
        await file.close()

    file_url = f"/media/chat_media/{unique_name}"

    # 4. Background Ingestion Agent ko queue karo (HTTP response wait nahi karega)
    background_tasks.add_task(
        process_uploaded_media,
        room_id=room_id,
        user_id=current_user.id,
        file_path=file_path,
        original_name=safe_original_name,
        file_url=file_url,
        unique_stem=unique_stem,
        is_approved_for_shadow=is_approved_for_shadow,
        broadcast_fn=manager.broadcast,
    )

    return {
        "file_url": file_url,
        "file_name": safe_original_name,
        "content_type": file.content_type,
        "size_bytes": total_bytes,
        "ingestion_status": "queued",
    }


# --- Chat & Sender Recap Endpoint (Hybrid: DB Pending + Client History) ---


class RecapMessageInput(BaseModel):
    id: Optional[int] = None
    sender: Optional[str] = None
    sender_name: Optional[str] = None
    sender_id: Optional[int] = None
    sender_type: Optional[str] = "user"
    agent_name: Optional[str] = None
    content: str
    created_at: Optional[str] = None


class RecapRequest(BaseModel):
    room_id: int
    query: str = "@Recap"
    target_sender: Optional[str] = None
    limit: int = Field(default=40, ge=1, le=100)
    include_rag_context: bool = True
    messages: Optional[List[RecapMessageInput]] = None


@router.post("/chat/recap")
async def generate_chat_recap(
    payload: RecapRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )

    is_member = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == payload.room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Aap is room ke member nahi hain",
        )

    client_msgs = (
        [m.model_dump() for m in payload.messages] if payload.messages else None
    )
    result = await asyncio.to_thread(
        run_recap_agent,
        payload.room_id,
        payload.query,
        client_msgs,
        payload.target_sender,
        payload.limit,
        payload.include_rag_context,
    )
    return result
