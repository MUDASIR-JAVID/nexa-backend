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


@router.post("/dm/{target_user_id}")
def get_or_create_dm(
    target_user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if target_user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aap khud ko DM nahi kar sakte.",
        )

    target_user = db.query(models.User).filter(models.User.id == target_user_id).first()
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user nahi mila.",
        )

    # 1. Check karo kya dono ke darmiyan pehle se koi DM room hai
    my_dm_rooms = (
        db.query(models.ChatRoom)
        .join(models.RoomMember, models.ChatRoom.id == models.RoomMember.room_id)
        .filter(
            models.ChatRoom.is_group == False,
            models.RoomMember.user_id == current_user.id,
        )
        .all()
    )

    for room in my_dm_rooms:
        member_ids = [
            m.user_id
            for m in db.query(models.RoomMember)
            .filter(models.RoomMember.room_id == room.id)
            .all()
        ]
        if len(member_ids) == 2 and target_user_id in member_ids:
            return {
                "room_id": room.id,
                "name": room.name,
                "is_group": False,
                "already_exists": True,
                "message": "Existing DM room mil gayi.",
            }

    # 2. Agar nahi hai to nayi 1-on-1 DM room banao
    new_room = models.ChatRoom(
        name=f"DM_{min(current_user.id, target_user_id)}_{max(current_user.id, target_user_id)}",
        is_group=False,
    )
    db.add(new_room)
    db.commit()
    db.refresh(new_room)

    db.add_all(
        [
            models.RoomMember(room_id=new_room.id, user_id=current_user.id),
            models.RoomMember(room_id=new_room.id, user_id=target_user_id),
        ]
    )
    db.commit()

    return {
        "room_id": new_room.id,
        "name": new_room.name,
        "is_group": False,
        "already_exists": False,
        "message": "Nayi DM room create ho gayi.",
    }


# 1. Group ke saare members ki list dekhna
@router.get("/{room_id}/members")
def get_room_members(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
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
            detail="Aap is room ke member nahi hain.",
        )

    members = (
        db.query(models.User)
        .join(models.RoomMember, models.User.id == models.RoomMember.user_id)
        .filter(models.RoomMember.room_id == room_id)
        .all()
    )
    return [
        {
            "id": m.id,
            "username": m.username,
            "email": m.email,
            "is_online": m.is_online,
        }
        for m in members
    ]


# 2. Group mein naya member add karna
@router.post("/{room_id}/members/{target_user_id}")
def add_member_to_group(
    room_id: int,
    target_user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    room = db.query(models.ChatRoom).filter(models.ChatRoom.id == room_id).first()
    if not room or not room.is_group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group nahi mila (ya yeh 1-on-1 DM hai).",
        )

    # Check karo ke request bhejne wala khud group ka member hai
    requester = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not requester:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sirf group members naye logon ko add kar sakte hain.",
        )

    # Check karo target user exist karta hai
    target_user = db.query(models.User).filter(models.User.id == target_user_id).first()
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User nahi mila.",
        )

    # Check karo kahin pehle se member to nahi
    already_member = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == target_user_id,
        )
        .first()
    )
    if already_member:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Yeh user pehle se group mein hai.",
        )

    db.add(models.RoomMember(room_id=room_id, user_id=target_user_id))
    db.commit()
    return {"message": f"{target_user.username} ko group mein add kar diya gaya."}


# 3. Group se kisi member ko remove karna
@router.delete("/{room_id}/members/{target_user_id}")
def remove_member_from_group(
    room_id: int,
    target_user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    room = db.query(models.ChatRoom).filter(models.ChatRoom.id == room_id).first()
    if not room or not room.is_group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group nahi mila.",
        )

    requester = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not requester:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Aap is group ke member nahi hain.",
        )

    target_membership = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == target_user_id,
        )
        .first()
    )
    if not target_membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Yeh user is group ka member nahi hai.",
        )

    db.delete(target_membership)
    db.commit()
    return {"message": f"User {target_user_id} ko group se remove kar diya gaya."}


# 4. Khud group leave karna
@router.post("/{room_id}/leave")
def leave_group(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    room = db.query(models.ChatRoom).filter(models.ChatRoom.id == room_id).first()
    if not room or not room.is_group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group nahi mila.",
        )

    membership = (
        db.query(models.RoomMember)
        .filter(
            models.RoomMember.room_id == room_id,
            models.RoomMember.user_id == current_user.id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aap pehle se is group ke member nahi hain.",
        )

    db.delete(membership)
    db.commit()
    return {"message": "Aap ne group leave kar diya hai."}


# 5. Group ka naam update karna
@router.patch("/{room_id}")
def update_group_name(
    room_id: int,
    new_name: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    room = db.query(models.ChatRoom).filter(models.ChatRoom.id == room_id).first()
    if not room or not room.is_group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group nahi mila.",
        )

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
            detail="Sirf group members naam change kar sakte hain.",
        )

    room.name = new_name
    db.commit()
    db.refresh(room)
    return {
        "room_id": room.id,
        "name": room.name,
        "message": "Group ka naam update ho gaya hai.",
    }
