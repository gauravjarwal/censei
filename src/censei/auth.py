"""Accounts and logins. Passwords and tokens are only stored as hashes."""

import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from pwdlib import PasswordHash
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from censei.db.models import AuthToken, User

TOKEN_LIFE = timedelta(days=14)

_passwords = PasswordHash.recommended()
# Checked when there is no such user, so that a login takes as long either way.
_NOBODY = _passwords.hash(secrets.token_hex())


class EmailTakenError(Exception):
    pass


class WrongLoginError(Exception):
    """Never says whether the email or the password was wrong."""


async def register(db: AsyncSession, email: str, password: str) -> User:
    hashed = await asyncio.to_thread(_passwords.hash, password)
    added: User | None = await db.scalar(
        insert(User)
        .values(email=email.lower(), password_hash=hashed)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User)
    )
    if added is None:
        raise EmailTakenError
    return added


async def login(db: AsyncSession, email: str, password: str) -> str:
    """A new token. It is shown once: we only keep its hash."""
    user = await db.scalar(select(User).where(User.email == email.lower()))
    known = user.password_hash if user else _NOBODY
    matches = await asyncio.to_thread(_passwords.verify, password, known)
    if user is None or not matches:
        raise WrongLoginError
    return await issue_token(db, user)


async def set_demo(db: AsyncSession, email: str, password: str | None) -> None:
    """Opens the shared demo account, or closes it: also for people who are already signed in."""
    if password is not None:
        hashed = await asyncio.to_thread(_passwords.hash, password)
        await db.execute(
            insert(User)
            .values(email=email.lower(), password_hash=hashed)
            .on_conflict_do_update(index_elements=[User.email], set_={"password_hash": hashed})
        )
        return
    user = await db.scalar(select(User).where(User.email == email.lower()))
    if user:
        user.password_hash = await asyncio.to_thread(_passwords.hash, secrets.token_urlsafe(32))
        await db.execute(
            update(AuthToken)
            .where(AuthToken.user_id == user.id, AuthToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )


async def demo_login(db: AsyncSession, email: str) -> str | None:
    """A token for the shared demo account, which is open to everyone. None if there isn't one."""
    user = await db.scalar(select(User).where(User.email == email.lower()))
    return await issue_token(db, user) if user else None


async def issue_token(db: AsyncSession, user: User) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + TOKEN_LIFE
    db.add(AuthToken(user_id=user.id, token_hash=_hash(token), expires_at=expires))
    return token


async def user_for(db: AsyncSession, token: str) -> User | None:
    found: User | None = await db.scalar(
        select(User)
        .join(AuthToken, AuthToken.user_id == User.id)
        .where(
            AuthToken.token_hash == _hash(token),
            AuthToken.revoked_at.is_(None),
            AuthToken.expires_at > datetime.now(UTC),
        )
    )
    return found


async def logout(db: AsyncSession, token: str) -> None:
    await db.execute(
        update(AuthToken)
        .where(AuthToken.token_hash == _hash(token))
        .values(revoked_at=datetime.now(UTC))
    )


def _hash(token: str) -> str:
    # A fast hash is enough here: unlike a password, a 256-bit random token can't be guessed.
    return hashlib.sha256(token.encode()).hexdigest()
