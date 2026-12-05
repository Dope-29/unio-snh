"""Database-backed account registration and bearer sessions."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/auth", tags=["authentication"])
SESSION_DAYS = 30


class SignUp(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=256)
    repeat_password: str = Field(min_length=8, max_length=256)


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


def normalize_gmail(raw: str) -> str:
    try:
        email = validate_email(raw.strip(), check_deliverability=True).normalized.lower()
    except EmailNotValidError as exc:
        raise HTTPException(422, "Enter a valid Gmail address with a deliverable domain") from exc
    if not email.endswith("@gmail.com"):
        raise HTTPException(422, "Use a Gmail address ending in @gmail.com")
    return email


def validate_password(password: str) -> None:
    if len(password) < 8 or not re.search(r"[A-Z]", password) or not re.search(r"\d", password) or not re.search(r"[^A-Za-z0-9]", password):
        raise HTTPException(422, "Password must be at least 8 characters and include a capital letter, a number, and a special symbol")


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt = salt or secrets.token_bytes(16)
    return salt, hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


async def make_session(conn, user_id):
    token = secrets.token_urlsafe(36)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    await conn.execute("insert into auth_sessions(token_hash,user_id,expires_at) values($1,$2,$3)", hashlib.sha256(token.encode()).digest(), user_id, expires)
    return token, expires


@router.post("/signup")
async def signup(body: SignUp):
    if body.password != body.repeat_password:
        raise HTTPException(422, "Passwords do not match")
    validate_password(body.password)
    email = normalize_gmail(body.email)
    from app.main import app
    salt, digest = hash_password(body.password)
    async with app.state.db.acquire() as conn:
        async with conn.transaction():
            try:
                user = await conn.fetchrow("insert into users(first_name,last_name,email,password_salt,password_hash) values($1,$2,$3,$4,$5) returning id,first_name,last_name,email", body.first_name.strip(), body.last_name.strip(), email, salt, digest)
            except Exception as exc:
                if getattr(exc, "sqlstate", None) == "23505":
                    raise HTTPException(409, "An account with this Gmail address already exists. Log in instead.") from exc
                raise
            token, expires = await make_session(conn, user["id"])
    return {"token": token, "expires_at": expires, "user": dict(user)}


@router.post("/login")
async def login(body: Login):
    email = normalize_gmail(body.email)
    from app.main import app
    async with app.state.db.acquire() as conn:
        user = await conn.fetchrow("select id,first_name,last_name,email,password_salt,password_hash from users where email=$1", email)
        if not user:
            raise HTTPException(401, "Email or password is incorrect. Check your details, or sign up to create an account.")
        _, candidate = hash_password(body.password, bytes(user["password_salt"]))
        if not hmac.compare_digest(candidate, bytes(user["password_hash"])):
            raise HTTPException(401, "Email or password is incorrect. Check your details, or sign up to create an account.")
        token, expires = await make_session(conn, user["id"])
    return {"token": token, "expires_at": expires, "user": {k: user[k] for k in ("id", "first_name", "last_name", "email")}}


async def require_user(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Please log in to use the workspace")
    digest = hashlib.sha256(authorization[7:].encode()).digest()
    from app.main import app
    async with app.state.db.acquire() as conn:
        user = await conn.fetchrow("select u.id,u.first_name,u.last_name,u.email from auth_sessions s join users u on u.id=s.user_id where s.token_hash=$1 and s.expires_at>now()", digest)
    if not user:
        raise HTTPException(401, "Your session expired. Please log in again.")
    return user


@router.get("/me")
async def me(user=Depends(require_user)):
    return {k: user[k] for k in ("id", "first_name", "last_name", "email")}


@router.post("/logout")
async def logout(authorization: str | None = Header(default=None)):
    if authorization and authorization.startswith("Bearer "):
        from app.main import app
        digest = hashlib.sha256(authorization[7:].encode()).digest()
        async with app.state.db.acquire() as conn:
            await conn.execute("delete from auth_sessions where token_hash=$1", digest)
    return {"ok": True}
