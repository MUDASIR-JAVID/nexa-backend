from sqlalchemy import or_
import os
import uuid
import shutil
from typing import Optional
from fastapi import UploadFile, File, HTTPException, status
from .. import models, schemas, utils, oauth2
from fastapi import Body, FastAPI, Response, status, HTTPException, Depends, APIRouter
from sqlalchemy.orm import Session
from ..database import get_db
from typing import List

router = APIRouter(prefix="/users", tags=["User"])


@router.post("/", status_code=status.HTTP_201_CREATED, response_model=schemas.UserOut)
def create_user(user: schemas.UserCreate, db: Session = Depends(get_db)):

    # Hash the password - user.password
    hashed_password = utils.hash(user.password)
    user.password = hashed_password

    new_user = models.User(**user.dict())

    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user


@router.get("/search")
def search_users(
    q: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    users = (
        db.query(models.User)
        .filter(
            models.User.id != current_user.id,
            or_(
                models.User.username.ilike(f"%{q}%"),
                models.User.email.ilike(f"%{q}%"),
            ),
        )
        .limit(20)
        .all()
    )
    return [
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "is_online": u.is_online,
        }
        for u in users
    ]


# 1. Apni Profile Dekhna
@router.get("/me")
def get_my_profile(
    current_user: models.User = Depends(oauth2.get_current_user),
):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "email": current_user.email,
        "bio": current_user.bio,
        "profile_pic_url": current_user.profile_pic_url,
        "is_online": current_user.is_online,
        "shadow_enabled": current_user.shadow_enabled,
    }


# 2. Username aur Bio Update Karna
@router.patch("/me")
def update_my_profile(
    username: Optional[str] = None,
    bio: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if username is not None and username.strip():
        current_user.username = username.strip()
    if bio is not None:
        current_user.bio = bio.strip()

    db.commit()
    db.refresh(current_user)
    return {
        "id": current_user.id,
        "username": current_user.username,
        "bio": current_user.bio,
        "message": "Profile update ho gayi hai.",
    }


# 3. Profile Picture (Avatar) Upload Karna
@router.post("/me/avatar")
def upload_profile_picture(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    allowed_types = ["image/jpeg", "image/png", "image/webp"]
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sirf JPG, PNG, ya WEBP images allowed hain.",
        )

    avatar_dir = os.path.join("uploaded_files", "avatars")
    os.makedirs(avatar_dir, exist_ok=True)

    ext = os.path.splitext(file.filename)[1] or ".jpg"
    unique_name = f"user_{current_user.id}_{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(avatar_dir, unique_name)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    current_user.profile_pic_url = f"/media/avatars/{unique_name}"
    db.commit()
    db.refresh(current_user)

    return {
        "profile_pic_url": current_user.profile_pic_url,
        "message": "Profile picture upload ho gayi hai.",
    }


# 4. Password Change Karna
@router.patch("/me/password")
def change_password(
    old_password: str,
    new_password: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    if not utils.verify(old_password, current_user.password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Purana password ghalat hai.",
        )

    if len(new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Naya password kam az kam 6 characters ka hona chahiye.",
        )

    current_user.password = utils.hash(new_password)
    db.commit()
    return {"message": "Password successfully change ho gaya hai."}


@router.get("/{id}", response_model=schemas.UserOut)
def get_user(id: int, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.id == id).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"post with id: {id} does not exist",
        )
    return user


@router.patch("/shadow-toggle")
def toggle_shadow_proxy(
    enabled: bool,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(oauth2.get_current_user),
):
    current_user.shadow_enabled = enabled
    db.commit()
    db.refresh(current_user)
    return {
        "user_id": current_user.id,
        "username": current_user.username,
        "shadow_enabled": current_user.shadow_enabled,
        "message": f"Shadow Proxy {'ON' if enabled else 'OFF'} ho gaya hai.",
    }
