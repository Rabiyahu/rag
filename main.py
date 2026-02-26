"""
FastAPI Auth Project
====================
Features:
  ✅ Email/Password Signup & Login
  ✅ Google OAuth2
  ✅ GitHub OAuth2
  ✅ JWT Access Tokens (short-lived, 15 min)
  ✅ JWT Refresh Tokens (long-lived, 7 days, stored in DB)
  ✅ Token Refresh endpoint
  ✅ Logout (revoke refresh token)
  ✅ Logout all devices
  ✅ Change password (revokes all sessions)
  ✅ PostgreSQL + SQLAlchemy ORM
  ✅ Admin endpoints
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database import engine, Base
import auth
import oauth
import users
import chatbot          # add at top




@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Create all DB tables if they don't exist
    Base.metadata.create_all(bind=engine, checkfirst=True)
    print("✅ Database tables created/verified")
    yield
    # Shutdown
    print("👋 Shutting down...")


app = FastAPI(
    title="FastAPI Auth with OAuth",
    description="""
## Authentication API with JWT + OAuth2

### Token Strategy
| Token | Lifetime | Storage | Purpose |
|-------|----------|---------|---------|
| **Access Token** | 15 minutes | JS Memory/Session | Authenticate API calls |
| **Refresh Token** | 7 days | HttpOnly Cookie / DB | Get new access tokens |

### Auth Flows
1. **Email/Password**: `POST /auth/signup` or `POST /auth/login`
2. **Google OAuth**: `GET /auth/google/login` → redirect flow
3. **GitHub OAuth**: `GET /auth/github/login` → redirect flow
4. **Token Refresh**: `POST /auth/refresh` (when access token expires)
5. **Logout**: `POST /auth/logout` (revoke refresh token)

### Why Two Tokens?
- **Access Token**: Short-lived so a stolen token expires quickly (low risk)
- **Refresh Token**: Long-lived but stored in DB, can be revoked on logout
""",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(chatbot.router)   # add with other routers
app.include_router(auth.router)
app.include_router(oauth.router)
app.include_router(users.router)


@app.get("/", tags=["Root"])
def root():
    return {
        "message": "FastAPI Auth API",
        "docs": "/docs",
        "redoc": "/redoc",
        "token_info": "/auth/token-info",
    }


@app.get("/health", tags=["Root"])
def health():
    return {"status": "healthy"}