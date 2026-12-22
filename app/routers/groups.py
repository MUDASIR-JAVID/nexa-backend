from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .. import models, schemas, oauth2
from ..database import get_db

router = APIRouter(prefix="/rooms", tags=["Chat Rooms & Groups"])


# 1. Naya Chat Room ya Group banana
@router.post(
    "/", status_code=status.HTTP_201_CREATED, response_model=schemas.ChatRoomOut
)
def create_room(
    room_data: schemas.ChatRoomCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if room_data.is_group and not room_data.name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Group chat ke liye 'name' dena zaroori hai.",
        )

    new_room = models.ChatRoom(
        name=room_data.name, is_group=room_data.is_group, created_by=current_user.id
    )
    db.add(new_room)
    db.commit()
    db.refresh(new_room)

    # Creator ko admin bana kar add karo
    creator_member = models.RoomMember(
        room_id=new_room.id, user_id=current_user.id, role="admin"
    )
    db.add(creator_member)

    # Baaki members ko add karo (duplicate avoid karte hue)
    unique_member_ids = set(room_data.member_ids) - {current_user.id}
    for member_id in unique_member_ids:
        user_exists = db.query(models.User).filter(models.User.id == member_id).first()
        if user_exists:
            db.add(
                models.RoomMember(room_id=new_room.id, user_id=member_id, role="member")
            )

    db.commit()
    return new_room


# 2. Apne saare Chat Rooms / Groups dekhna
@router.get("/", response_model=List[schemas.ChatRoomOut])
def get_my_rooms(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    rooms = (
        db.query(models.ChatRoom)
        .join(models.RoomMember, models.ChatRoom.id == models.RoomMember.room_id)
        .filter(models.RoomMember.user_id == current_user.id)
        .order_by(models.ChatRoom.created_at.desc())
        .all()
    )
    return rooms


# 3. Kisi Room ki purani Chat History (Messages) fetch karna
@router.get("/{room_id}/messages", response_model=List[schemas.MessageOut])
def get_room_messages(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    # Check karo ke user is room ka member hai ya nahi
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
            detail="Tum is chat room ke member nahi ho.",
        )

    messages = (
        db.query(models.Message)
        .filter(models.Message.room_id == room_id)
        .order_by(models.Message.created_at.asc())
        .all()
    )
    return messages
