from sqlalchemy import Column, Integer, String, Boolean, DateTime, Enum, Text
from sqlalchemy.sql import func
import enum
from database import Base


class AuthProvider(str, enum.Enum):
    LOCAL = "local"       # Email/password signup
    GOOGLE = "google"     # Google OAuth
    GITHUB = "github"     # GitHub OAuth


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    username = Column(String(100), unique=True, index=True, nullable=True)
    full_name = Column(String(255), nullable=True)
    hashed_password = Column(String(255), nullable=True)  # Null for OAuth users
    
    # OAuth fields
    auth_provider = Column(
        Enum(AuthProvider),
        default=AuthProvider.LOCAL,
        nullable=False
    )
    oauth_id = Column(String(255), nullable=True, index=True)  # Provider's user ID
    avatar_url = Column(Text, nullable=True)
    
    # Account status
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    is_superuser = Column(Boolean, default=False)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_login = Column(DateTime(timezone=True), nullable=True)

    def __repr__(self):
        return f"<User id={self.id} email={self.email} provider={self.auth_provider}>"


class RefreshToken(Base):
    """
    Stored refresh tokens for revocation support.
    
    WHY STORE REFRESH TOKENS IN DB?
    - Access tokens are stateless (just verify signature)
    - Refresh tokens need to be revocable (logout, security breach)
    - Storing them lets us invalidate them on logout
    - Prevents refresh token reuse attacks
    """
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    token = Column(Text, unique=True, nullable=False, index=True)
    
    # Token metadata
    is_revoked = Column(Boolean, default=False)
    device_info = Column(String(500), nullable=True)  # Browser/device for tracking
    ip_address = Column(String(45), nullable=True)    # IPv4/IPv6
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    def __repr__(self):
        return f"<RefreshToken user_id={self.user_id} revoked={self.is_revoked}>"
