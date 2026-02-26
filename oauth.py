"""
OAuth2 Router
=============
Implements OAuth2 "Authorization Code Flow" for:
  - Google OAuth
  - GitHub OAuth

OAuth Flow:
  1. User clicks "Login with Google"
  2. Frontend redirects to GET /auth/google/login
  3. We redirect to Google's OAuth page
  4. User authorizes → Google redirects to /auth/google/callback?code=xxx
  5. We exchange code for Google access token
  6. We fetch user info from Google
  7. Create/find user in our DB
  8. Return OUR access + refresh tokens (same as regular login)
"""
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
import httpx
from sqlalchemy.orm import Session

from database import get_db
from config import settings
from security import create_access_token, create_refresh_token
from user import User, AuthProvider
from schemas import TokenResponse, UserResponse

router = APIRouter(prefix="/auth", tags=["OAuth"])

# ─── Google OAuth ─────────────────────────────────────────────────────────────

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


@router.get("/google/login")
def google_login():
    """
    Step 1: Redirect user to Google's OAuth consent page.
    """
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured. Set GOOGLE_CLIENT_ID in .env",
        )
    
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",  # Get refresh token from Google too
        "prompt": "select_account",
    }
    
    query_string = "&".join(f"{k}={v}" for k, v in params.items())
    return RedirectResponse(url=f"{GOOGLE_AUTH_URL}?{query_string}")


@router.get("/google/callback")
async def google_callback(code: str, db: Session = Depends(get_db)):
    """
    Step 2: Handle Google's callback with authorization code.
    Exchange code → Google token → user info → our JWT tokens.
    """
    async with httpx.AsyncClient() as client:
        # Exchange authorization code for Google access token
        token_response = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
            },
        )
        
        if token_response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange code with Google.",
            )
        
        google_tokens = token_response.json()
        google_access_token = google_tokens.get("access_token")
        
        # Fetch user info from Google
        userinfo_response = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {google_access_token}"},
        )
        
        if userinfo_response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to fetch user info from Google.",
            )
        
        google_user = userinfo_response.json()
    
    return _handle_oauth_user(
        db=db,
        provider=AuthProvider.GOOGLE,
        oauth_id=google_user["id"],
        email=google_user["email"],
        full_name=google_user.get("name"),
        avatar_url=google_user.get("picture"),
    )


# ─── GitHub OAuth ─────────────────────────────────────────────────────────────

GITHUB_AUTH_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USERINFO_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"


@router.get("/github/login")
def github_login():
    """Step 1: Redirect to GitHub OAuth page."""
    if not settings.GITHUB_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub OAuth is not configured. Set GITHUB_CLIENT_ID in .env",
        )
    
    params = {
        "client_id": settings.GITHUB_CLIENT_ID,
        "redirect_uri": settings.GITHUB_REDIRECT_URI,
        "scope": "user:email",
    }
    
    query_string = "&".join(f"{k}={v}" for k, v in params.items())
    return RedirectResponse(url=f"{GITHUB_AUTH_URL}?{query_string}")


@router.get("/github/callback")
async def github_callback(code: str, db: Session = Depends(get_db)):
    """Step 2: Handle GitHub callback → exchange code → user info → our JWT tokens."""
    async with httpx.AsyncClient() as client:
        # Exchange code for GitHub access token
        token_response = await client.post(
            GITHUB_TOKEN_URL,
            data={
                "client_id": settings.GITHUB_CLIENT_ID,
                "client_secret": settings.GITHUB_CLIENT_SECRET,
                "code": code,
                "redirect_uri": settings.GITHUB_REDIRECT_URI,
            },
            headers={"Accept": "application/json"},
        )
        
        if token_response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange code with GitHub.",
            )
        
        github_tokens = token_response.json()
        github_access_token = github_tokens.get("access_token")
        
        headers = {
            "Authorization": f"Bearer {github_access_token}",
            "Accept": "application/vnd.github.v3+json",
        }
        
        # Fetch GitHub user profile
        user_response = await client.get(GITHUB_USERINFO_URL, headers=headers)
        github_user = user_response.json()
        
        # GitHub may not return email publicly - fetch from emails endpoint
        email = github_user.get("email")
        if not email:
            emails_response = await client.get(GITHUB_EMAILS_URL, headers=headers)
            emails = emails_response.json()
            # Get primary verified email
            primary = next((e for e in emails if e.get("primary") and e.get("verified")), None)
            email = primary["email"] if primary else None
        
        if not email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not retrieve email from GitHub. Please make your email public.",
            )
    
    return _handle_oauth_user(
        db=db,
        provider=AuthProvider.GITHUB,
        oauth_id=str(github_user["id"]),
        email=email,
        full_name=github_user.get("name"),
        avatar_url=github_user.get("avatar_url"),
        username=github_user.get("login"),
    )


# ─── Shared OAuth User Handler ────────────────────────────────────────────────

def _handle_oauth_user(
    db: Session,
    provider: AuthProvider,
    oauth_id: str,
    email: str,
    full_name: str | None = None,
    avatar_url: str | None = None,
    username: str | None = None,
) -> TokenResponse:
    """
    Find or create user from OAuth provider, then issue our JWT tokens.
    
    Logic:
    - If user exists with this oauth_id → login
    - If user exists with email (different provider) → link accounts (or error)
    - If new user → create account
    """
    # Check if user exists with this OAuth provider ID
    user = db.query(User).filter(
        User.oauth_id == oauth_id,
        User.auth_provider == provider,
    ).first()
    
    if not user:
        # Check if email already registered with different provider
        existing_user = db.query(User).filter(User.email == email).first()
        
        if existing_user:
            if existing_user.auth_provider != provider:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Email already registered via {existing_user.auth_provider}. "
                           f"Please login with {existing_user.auth_provider}.",
                )
            # Same email, same provider - update oauth_id
            existing_user.oauth_id = oauth_id
            user = existing_user
        else:
            # Create new OAuth user
            # Handle username conflicts
            base_username = username or email.split("@")[0]
            final_username = base_username
            counter = 1
            while db.query(User).filter(User.username == final_username).first():
                final_username = f"{base_username}{counter}"
                counter += 1
            
            user = User(
                email=email,
                username=final_username,
                full_name=full_name,
                auth_provider=provider,
                oauth_id=oauth_id,
                avatar_url=avatar_url,
                is_verified=True,  # OAuth emails are pre-verified
                hashed_password=None,  # No password for OAuth users
            )
            db.add(user)
    else:
        # Update avatar (may change on provider side)
        user.avatar_url = avatar_url
    
    # Update last login
    user.last_login = datetime.now(timezone.utc)
    db.flush()
    
    # Create our application's JWT tokens
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    
    db.commit()
    db.refresh(user)
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        user=UserResponse.model_validate(user),
    )
