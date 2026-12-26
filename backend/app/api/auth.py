"""Authentication API endpoints with Plex OAuth."""

import asyncio
import time
import hashlib
import secrets

from datetime import datetime, timedelta, timezone
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
import jwt
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.encryption import encrypt_value
from app.core.artwork import public_avatar_url
from app.models.database import get_db
from app.models.entities import User, InstanceSettings, RevokedSession
from app.models.schemas import PlexPinResponse, TokenResponse, UserResponse, PasswordLogin, AccountUpdate, AuthModeUpdate
from app.core.instance import instance_settings
from app.core.local_auth import hash_password, verify_password, DUMMY_HASH

router = APIRouter()
settings = get_settings()
security = HTTPBearer(auto_error=False)
_login_windows: dict[str, tuple[float, int]] = {}


async def limit_password_attempts(request: Request):
    """Bound unknown-account hashing too; account lockouts also persist in DB."""
    now = time.monotonic()
    for key, (started, _) in list(_login_windows.items()):
        if now - started >= 60:
            del _login_windows[key]
    key = request.client.host if request.client else "unknown"
    started, count = _login_windows.get(key, (now, 0))
    if count >= 20 or (key not in _login_windows and len(_login_windows) >= 2048):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in a minute.", headers={"Retry-After": "60"})
    _login_windows[key] = (started, count + 1)

# Plex API endpoints
PLEX_PINS_URL = "https://plex.tv/api/v2/pins"
PLEX_USER_URL = "https://plex.tv/api/v2/user"


def get_plex_headers() -> dict:
    """Get standard Plex API headers."""
    return {
        "Accept": "application/json",
        "X-Plex-Client-Identifier": settings.plex_client_identifier,
        "X-Plex-Product": settings.plex_product,
        "X-Plex-Version": settings.plex_version,
        "X-Plex-Platform": settings.plex_platform,
        "X-Plex-Device-Name": settings.plex_device_name,
    }


def create_access_token(user_id: int, auth_version: int = 0, method: str = "plex") -> str:
    """Create JWT access token."""
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    to_encode = {"jti": secrets.token_hex(16), "sub": str(user_id), "exp": expire, "ver": auth_version, "method": method}
    return jwt.encode(to_encode, settings.secret_key, algorithm=settings.algorithm)


def reject_plex_user(plex_user_id: str) -> None:
    """Reject an account while preserving its verified Plex ID for operators."""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "This Plex account is not approved for this TrackHound instance. "
            f"Ask the administrator to allow Plex account ID {plex_user_id}."
        ),
    )


def require_configured_plex_user(plex_user_id: str) -> bool:
    """Apply a configured allowlist, returning false when bootstrap policy applies."""
    allowed_ids = settings.allowed_plex_user_ids_set
    if not allowed_ids:
        return False
    if plex_user_id not in allowed_ids:
        reject_plex_user(plex_user_id)
    return True


async def require_session_plex_user(plex_user_id: str, db: AsyncSession) -> None:
    """Authorize a JWT session against the allowlist or sole bootstrap owner."""
    if require_configured_plex_user(plex_user_id):
        return
    user_count = await db.scalar(select(func.count(User.id)).where(User.plex_user_id.is_not(None)))
    if user_count != 1:
        reject_plex_user(plex_user_id)


async def lock_bootstrap_transaction(db: AsyncSession) -> None:
    """Serialize empty-allowlist ownership decisions on supported databases."""
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        if not db.in_transaction():
            await db.connection(execution_options={"sqlite_transaction_mode": "IMMEDIATE"})
    elif dialect == "postgresql":
        await db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="First-user bootstrap is unavailable for this database backend.",
        )


async def require_login_plex_user(plex_user_id: str, db: AsyncSession) -> None:
    """Authorize login and serialize first-user ownership when no list is set."""
    if require_configured_plex_user(plex_user_id):
        return
    await lock_bootstrap_transaction(db)
    existing_ids = (await db.scalars(select(User.plex_user_id).where(User.plex_user_id.is_not(None)))).all()
    if existing_ids and existing_ids != [plex_user_id]:
        reject_plex_user(plex_user_id)


def _session_digest(token: str) -> str:
    # Hash the verified signing input, independent of signature padding.
    return hashlib.sha256(token.rsplit(".", 1)[0].encode()).hexdigest()


async def get_authenticated_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Dependency to get current authenticated user."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise credentials_exception

    try:
        payload = jwt.decode(
            credentials.credentials, settings.secret_key, algorithms=[settings.algorithm],
            options={"require": ["sub", "exp"]},
        )
        user_id: str = payload.get("sub")
        if not isinstance(user_id, str) or type(payload["exp"]) is not int:
            raise credentials_exception
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
        raise credentials_exception

    try:
        uid = int(user_id)
        if not 0 < uid <= 2**63 - 1:
            raise credentials_exception
    except (ValueError, TypeError):
        raise credentials_exception
    result = await db.execute(select(User).where(User.id == uid))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    digest = _session_digest(credentials.credentials)
    if await db.get(RevokedSession, digest):
        raise credentials_exception
    if payload.get("ver", 0) != user.auth_version:
        raise credentials_exception
    method = payload.get("method", "plex")
    if method == "plex":
        if not user.plex_user_id:
            raise credentials_exception
        await require_session_plex_user(user.plex_user_id, db)
    elif method != "password" or not user.password_hash:
        raise credentials_exception
    # A standalone queue admission can outlive a read snapshot or a session
    # while hashing a large backup. Keep verified facts only, never the token.
    db.info["queue_auth"] = (user.id, user.auth_version, method, digest, payload.get("exp"))
    return user


async def get_session_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    config = await instance_settings(db)
    if config and not config.auth_required:
        owner = await db.get(User, config.owner_user_id)
        if owner:
            db.info["queue_auth"] = (owner.id, owner.auth_version, None, None, None)
            return owner
        raise HTTPException(status_code=503, detail="Shared library account is unavailable.")
    # Missing configuration fails closed; startup creates the default once.
    return await get_authenticated_user(credentials, db)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    user = await get_session_user(credentials, db)
    config = await instance_settings(db)
    if (config is None or config.auth_required) and user.must_change_password:
        raise HTTPException(status_code=403, detail="Change the initial password in Account before using TrackHound.")
    return user


async def recheck_queue_auth(db, user_id):
    proof = db.info.get("queue_auth")
    if proof is None:  # Internal callers have no HTTP session.
        return
    uid, version, method, digest, expires = proof
    login = method is not None
    config = await db.get(InstanceSettings, 1, populate_existing=True)
    user = await db.get(User, user_id, populate_existing=True)
    if (not user or uid != user_id or version != user.auth_version
            or login != (config is None or config.auth_required)
            or (not login and config.owner_user_id != user_id)
            or (login and (user.must_change_password or type(expires) is not int or expires <= time.time()
                           or await db.get(RevokedSession, digest, populate_existing=True)))
            or (method == "password" and not user.password_hash)
            or (method == "plex" and not user.plex_user_id)):
        raise HTTPException(401, "Account access changed. Sign in again before queuing work.")
    if method == "plex":
        await require_session_plex_user(user.plex_user_id, db)


@router.get("/config")
async def get_auth_config(db: Annotated[AsyncSession, Depends(get_db)]):
    config = await instance_settings(db)
    return {"mode": "none" if config and not config.auth_required else "login"}


@router.put("/config", dependencies=[Depends(limit_password_attempts)])
async def set_auth_config(request: AuthModeUpdate,
                          current_user: Annotated[User, Depends(get_current_user)],
                          db: Annotated[AsyncSession, Depends(get_db)]):
    config = await instance_settings(db)
    if not config or current_user.id != config.owner_user_id:
        raise HTTPException(status_code=403, detail="Only the instance owner can change authentication.")
    required = request.mode == "login"
    if required == config.auth_required:
        return {"mode": request.mode}
    password_hash = None
    if required:
        if not request.username or not request.password:
            raise HTTPException(status_code=400, detail="Set a username and password before requiring login.")
        password_hash = await asyncio.to_thread(hash_password, request.password)
    owner_id, previous, version = current_user.id, config.auth_required, current_user.auth_version
    await db.rollback()
    from sqlalchemy.exc import IntegrityError
    try:
        changed = await db.execute(update(InstanceSettings).where(
            InstanceSettings.id == 1, InstanceSettings.auth_required == previous
        ).values(auth_required=required))
        if changed.rowcount != 1:
            raise HTTPException(status_code=409, detail="Authentication mode changed. Reload Settings and try again.")
        values = {"auth_version": User.auth_version + 1}
        if required:
            values.update(username=request.username.lower(), password_hash=password_hash,
                          must_change_password=False, failed_login_attempts=0, locked_until=None)
        owner_change = await db.execute(update(User).where(User.id == owner_id, User.auth_version == version).values(**values))
        if owner_change.rowcount != 1:
            raise HTTPException(status_code=409, detail="Account changed. Reload Settings and try again.")
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="That username is already in use.")
    return {"mode": request.mode}


@router.get("/plex/login", response_model=PlexPinResponse)
async def initiate_plex_login():
    """
    Initiate Plex OAuth flow.
    Returns a PIN and auth URL for the user to authorize.
    """
    async with httpx.AsyncClient() as client:
        response = await client.post(
            PLEX_PINS_URL,
            headers=get_plex_headers(),
            data={"strong": "true"},
        )

        if response.status_code != 201:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to create Plex PIN",
            )

        pin_data = response.json()
        pin_id = pin_data.get("id")
        pin_code = pin_data.get("code")

        if not pin_id or not pin_code:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unexpected response from Plex API",
            )

        # Build the auth URL
        auth_url = (
            f"https://app.plex.tv/auth#?"
            f"clientID={settings.plex_client_identifier}&"
            f"code={pin_code}&"
            f"context[device][product]={settings.plex_product}&"
            f"context[device][version]={settings.plex_version}&"
            f"context[device][platform]={settings.plex_platform}&"
            f"context[device][device]={settings.plex_device_name}"
        )

        return PlexPinResponse(
            pin_id=pin_id,
            pin_code=pin_code,
            auth_url=auth_url,
        )


@router.post("/plex/callback", response_model=TokenResponse)
async def complete_plex_login(
    pin_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    return await _complete_plex_login(pin_id, db)


async def _complete_plex_login(pin_id, db, link_user=None):
    """
    Complete Plex OAuth flow.
    Check if PIN has been authorized and create/update user.
    """
    async with httpx.AsyncClient() as client:
        # Check PIN status
        response = await client.get(
            f"{PLEX_PINS_URL}/{pin_id}",
            headers=get_plex_headers(),
        )

        if response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired PIN",
            )

        pin_data = response.json()
        auth_token = pin_data.get("authToken")

        if not auth_token or not auth_token.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PIN not yet authorized. Please complete authorization in browser.",
            )

        # Get user info from Plex
        user_response = await client.get(
            PLEX_USER_URL,
            headers={**get_plex_headers(), "X-Plex-Token": auth_token},
        )

        if user_response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to get user info from Plex",
            )

        plex_user = user_response.json()
        plex_user_id = str(plex_user.get("id", ""))
        if not plex_user_id:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to get user ID from Plex",
            )
        await require_login_plex_user(plex_user_id, db)
        plex_username = plex_user.get("username", plex_user.get("title", "Unknown"))
        plex_email = plex_user.get("email")
        plex_thumb = public_avatar_url(plex_user.get("thumb"))

        # Find or create user
        result = await db.execute(
            select(User).where(User.plex_user_id == plex_user_id)
        )
        user = result.scalar_one_or_none()

        if link_user:
            if user and user.id != link_user.id:
                raise HTTPException(status_code=409, detail="This Plex account already belongs to another TrackHound account.")
            if link_user.plex_user_id and link_user.plex_user_id != plex_user_id:
                raise HTTPException(status_code=409, detail="This account is already linked to a different Plex account.")
            user = link_user
            user.plex_user_id = plex_user_id

        if user:
            # Update existing user
            user.plex_username = plex_username
            user.plex_email = plex_email
            user.plex_token = encrypt_value(auth_token)
            user.plex_thumb_url = plex_thumb
            user.last_login = datetime.now(timezone.utc).replace(tzinfo=None)
        else:
            # Create new user
            user = User(
                plex_user_id=plex_user_id,
                plex_username=plex_username,
                plex_email=plex_email,
                plex_token=encrypt_value(auth_token),
                plex_thumb_url=plex_thumb,
            )
            db.add(user)

        await db.flush()

        # Create JWT token
        access_token = create_access_token(user.id, user.auth_version)

        return TokenResponse(access_token=access_token)


@router.post("/plex/link", response_model=TokenResponse)
async def link_plex(pin_id: int,
                    current_user: Annotated[User, Depends(get_current_user)],
                    db: Annotated[AsyncSession, Depends(get_db)]):
    return await _complete_plex_login(pin_id, db, current_user)


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: Annotated[User, Depends(get_session_user)],
):
    """Get current authenticated user info."""
    return current_user


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(limit_password_attempts)])
async def password_login(request: PasswordLogin, db: Annotated[AsyncSession, Depends(get_db)]):
    # Serialize counters across workers; commit failed attempts before raising.
    await lock_bootstrap_transaction(db)
    user = await db.scalar(select(User).where(User.username == request.username.strip().lower()))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    valid = await asyncio.to_thread(verify_password, request.password,
                                    user.password_hash if user and user.password_hash else DUMMY_HASH)
    if user and user.locked_until and user.locked_until > now:
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again in 15 minutes.",
                            headers={"Retry-After": "900"})
    if not user or not user.password_hash or not valid:
        if user:
            if user.locked_until:
                user.failed_login_attempts = 0
                user.locked_until = None
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
            await db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = now
    await db.commit()
    return TokenResponse(access_token=create_access_token(user.id, user.auth_version, "password"))


@router.put("/account", response_model=TokenResponse, dependencies=[Depends(limit_password_attempts)])
async def update_account(request: AccountUpdate,
                         current_user: Annotated[User, Depends(get_session_user)],
                         db: Annotated[AsyncSession, Depends(get_db)]):
    config = await instance_settings(db)
    password_required = config is None or config.auth_required
    if password_required and current_user.password_hash and not await asyncio.to_thread(
            verify_password, request.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if (current_user.must_change_password or not current_user.password_hash) and not request.new_password:
        raise HTTPException(status_code=400, detail="Choose a new password of at least 12 characters.")
    if request.new_password and current_user.password_hash and await asyncio.to_thread(
            verify_password, request.new_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Choose a different password.")
    duplicate = await db.scalar(select(User.id).where(User.username == request.username, User.id != current_user.id))
    if duplicate:
        raise HTTPException(status_code=409, detail="That username is already in use.")
    user_id, version = current_user.id, current_user.auth_version
    password_hash = (await asyncio.to_thread(hash_password, request.new_password)
                     if request.new_password else current_user.password_hash)
    # Release the read snapshot, then change credentials only if this session's
    # version still matches. Concurrent rotations must not resurrect old tokens.
    await db.rollback()
    from sqlalchemy.exc import IntegrityError
    try:
        result = await db.execute(update(User).where(User.id == user_id, User.auth_version == version).values(
            username=request.username, password_hash=password_hash, must_change_password=False,
            auth_version=version + 1, failed_login_attempts=0, locked_until=None))
        if result.rowcount != 1:
            raise HTTPException(status_code=401, detail="Account changed. Sign in again.")
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="That username is already in use.")
    return TokenResponse(access_token=create_access_token(user_id, version + 1, "password"))


@router.post("/logout")
async def logout(
    user: Annotated[User, Depends(get_authenticated_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Revoke only this signed session, including pre-upgrade tokens."""
    # Reuse the exact signed session verified by get_authenticated_user.
    _, _, _, digest, expires = db.info["queue_auth"]
    await db.execute(delete(RevokedSession).where(RevokedSession.expires < int(time.time())))
    await db.execute(text("INSERT INTO revoked_sessions (digest, expires) VALUES (:digest, :expires) "
                          "ON CONFLICT (digest) DO NOTHING"),
                     {"digest": digest, "expires": expires})
    await db.commit()
    return {"message": "Successfully logged out"}
