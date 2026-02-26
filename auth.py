"""
Authentication Router
=====================
Handles: Signup, Login, Token Refresh, Logout, Password Change
"""
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.orm import Session

from database import get_db
from security import (
    verify_password, get_password_hash,
    create_access_token, create_refresh_token,
    decode_refresh_token, get_token_expiry_info,
)
from config import settings
from user import User, RefreshToken, AuthProvider
from schemas import (
    UserSignup, UserLogin, RefreshTokenRequest, TokenResponse,
    AccessTokenResponse, UserResponse, MessageResponse,
    PasswordChange, TokenInfoResponse,
)
from dependencies import get_current_user

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _create_token_pair(user: User, db: Session, request: Request) -> TokenResponse:
    """Create access + refresh token pair and store refresh token in DB."""
    
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    db_refresh_token = RefreshToken(
        user_id=user.id,
        token=refresh_token,
        expires_at=expires_at,
        device_info=request.headers.get("user-agent", "unknown")[:500],
        ip_address=request.client.host if request.client else None,
    )
    db.add(db_refresh_token)
    
    user.last_login = datetime.now(timezone.utc)
    db.commit()
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        user=UserResponse.model_validate(user),
    )


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def signup(user_data: UserSignup, request: Request, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == user_data.email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered.")
    
    if db.query(User).filter(User.username == user_data.username).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already taken.")
    
    new_user = User(
        email=user_data.email,
        username=user_data.username,
        full_name=user_data.full_name,
        hashed_password=get_password_hash(user_data.password),
        auth_provider=AuthProvider.LOCAL,
        is_verified=False,
    )
    db.add(new_user)
    db.flush()  # Get ID without commit
    
    return _create_token_pair(new_user, db, request)


@router.post("/login", response_model=TokenResponse)
def login(credentials: UserLogin, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == credentials.email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    
    if user.auth_provider != AuthProvider.LOCAL:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"This email is registered via {user.auth_provider}. Use OAuth login.")
    
    if not verify_password(credentials.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account deactivated.")
    
    return _create_token_pair(user, db, request)


@router.post("/refresh", response_model=AccessTokenResponse)
def refresh_access_token(token_data: RefreshTokenRequest, db: Session = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token. Please login again."
    )
    
    payload = decode_refresh_token(token_data.refresh_token)
    if not payload:
        raise credentials_exception
    
    user_id = payload.get("sub")
    if not user_id:
        raise credentials_exception
    
    db_token = db.query(RefreshToken).filter(
        RefreshToken.token == token_data.refresh_token,
        RefreshToken.user_id == int(user_id),
        RefreshToken.is_revoked == False
    ).first()
    
    if not db_token:
        raise credentials_exception
    
    # FIX: Ensure timezone-aware datetime comparison
    expires_at = db_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at < datetime.now(timezone.utc):
        db_token.is_revoked = True
        db_token.revoked_at = datetime.now(timezone.utc)
        db.commit()
        raise credentials_exception
    
    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user or not user.is_active:
        raise credentials_exception
    
    new_access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    
    return AccessTokenResponse(
        access_token=new_access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    )


@router.post("/logout", response_model=MessageResponse)
def logout(token_data: RefreshTokenRequest, db: Session = Depends(get_db),
           current_user: User = Depends(get_current_user)):
    db_token = db.query(RefreshToken).filter(
        RefreshToken.token == token_data.refresh_token,
        RefreshToken.user_id == current_user.id,
        RefreshToken.is_revoked == False
    ).first()
    
    if db_token:
        db_token.is_revoked = True
        db_token.revoked_at = datetime.now(timezone.utc)
        db.commit()
    
    return MessageResponse(message="Logged out successfully.",
                           detail="Refresh token revoked. Access token expires shortly.")


@router.post("/logout-all", response_model=MessageResponse)
def logout_all_devices(db: Session = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    revoked_count = db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id,
        RefreshToken.is_revoked == False
    ).update({"is_revoked": True, "revoked_at": datetime.now(timezone.utc)})
    db.commit()
    
    return MessageResponse(
        message=f"Logged out from {revoked_count} device(s).",
        detail="All refresh tokens revoked. Login required on all devices."
    )


@router.get("/me", response_model=UserResponse)
def get_current_user_profile(current_user: User = Depends(get_current_user)):
    return current_user


@router.put("/change-password", response_model=MessageResponse)
def change_password(data: PasswordChange, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    if current_user.auth_provider != AuthProvider.LOCAL:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cannot change password for OAuth accounts.")
    
    if not verify_password(data.current_password, current_user.hashed_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Current password is incorrect.")
    
    current_user.hashed_password = get_password_hash(data.new_password)
    
    db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id
    ).update({"is_revoked": True, "revoked_at": datetime.now(timezone.utc)})
    db.commit()
    
    return MessageResponse(
        message="Password changed successfully.",
        detail="All sessions terminated. Login again."
    )


@router.get("/token-info", response_model=TokenInfoResponse)
def token_info():
    return get_token_expiry_info()


@router.get("/active-sessions")
def get_active_sessions(db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    tokens = db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id,
        RefreshToken.is_revoked == False,
        RefreshToken.expires_at > datetime.now(timezone.utc)
    ).all()
    
    return {
        "active_sessions": [
            {
                "id": t.id,
                "device_info": t.device_info,
                "ip_address": t.ip_address,
                "created_at": t.created_at,
                "expires_at": t.expires_at,
            }
            for t in tokens
        ],
        "total": len(tokens),
    }