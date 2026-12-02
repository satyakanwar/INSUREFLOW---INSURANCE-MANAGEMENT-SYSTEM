"""Auth use cases. Routes stay thin; all rules live here."""

import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from insureflow_common.db import utcnow
from insureflow_common.errors import AppError, ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from insureflow_common.events import record_event
from insureflow_common.security import CUSTOMER, STAFF_ROLES, SUPER_ADMIN, Principal

from .config import Settings
from .crypto import KeyManager, hash_password, new_opaque_token, sha256_hex, validate_password_policy, verify_password
from .db import OutboxEvent
from .models import OneTimeToken, RefreshToken, User, UserRole

PRODUCER = "auth-service"
PORTAL_FOR_TYPE = {"customer": "client", "staff": "admin"}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


class AuthService:
    def __init__(self, session: Session, settings: Settings, keys: KeyManager) -> None:
        self.s, self.settings, self.keys = session, settings, keys

    # ---------- helpers ----------
    def _event(self, event_type: str, payload: dict[str, Any], actor: Principal | None = None) -> None:
        record_event(self.s, OutboxEvent, producer=PRODUCER, event_type=event_type, payload=payload, actor=actor)

    def _get_by_email(self, email: str) -> User | None:
        return self.s.scalar(select(User).where(User.email == email.lower()))

    def get_user(self, user_id: uuid.UUID) -> User:
        user = self.s.get(User, user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    def _one_time(self, user: User, purpose: str, hours: int) -> str:
        raw, digest = new_opaque_token()
        self.s.add(OneTimeToken(user_id=user.id, purpose=purpose, token_hash=digest, expires_at=utcnow() + timedelta(hours=hours)))
        return raw

    def _consume_one_time(self, raw: str, purpose: str) -> User:
        ott = self.s.scalar(select(OneTimeToken).where(OneTimeToken.token_hash == sha256_hex(raw), OneTimeToken.purpose == purpose))
        if ott is None or ott.used_at is not None or (_aware(ott.expires_at) or utcnow()) < utcnow():
            raise AppError("This link is invalid or has expired", code="INVALID_OR_EXPIRED_TOKEN", status_code=400)
        ott.used_at = utcnow()
        return self.get_user(ott.user_id)

    def access_token_for(self, user: User) -> str:
        return self.keys.issue(
            str(user.id), user.role_names, user.user_type, self.settings.access_token_ttl_seconds, user.email, user.full_name
        )

    def _new_refresh(self, user: User, portal: str, family_id: uuid.UUID | None = None) -> tuple[str, RefreshToken]:
        raw, digest = new_opaque_token()
        rt = RefreshToken(
            user_id=user.id,
            family_id=family_id or uuid.uuid4(),
            token_hash=digest,
            portal=portal,
            expires_at=utcnow() + timedelta(days=self.settings.refresh_token_ttl_days),
        )
        self.s.add(rt)
        self.s.flush()
        return raw, rt

    def _revoke_all(self, user_id: uuid.UUID) -> None:
        for rt in self.s.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))):
            rt.revoked_at = utcnow()

    # ---------- registration & verification ----------
    def register_customer(self, email: str, password: str, full_name: str, phone: str | None) -> User:
        validate_password_policy(password)
        if self._get_by_email(email):
            raise ConflictError("An account with this email already exists", code="EMAIL_TAKEN")
        user = User(
            email=email.lower(), password_hash=hash_password(password), full_name=full_name.strip(), phone=phone, user_type="customer"
        )
        user.roles = [UserRole(role=CUSTOMER)]
        self.s.add(user)
        self.s.flush()
        raw = self._one_time(user, "verify_email", hours=48)
        self._event("CustomerRegistered", {"user_id": user.id, "email": user.email, "full_name": user.full_name, "phone": user.phone})
        self._event(
            "EmailVerificationRequested",
            {
                "user_id": user.id,
                "email": user.email,
                "full_name": user.full_name,
                "verification_url": f"{self.settings.client_portal_url}/verify-email?token={raw}",
            },
        )
        return user

    def verify_email(self, raw: str) -> User:
        user = self._consume_one_time(raw, "verify_email")
        user.email_verified = True
        return user

    # ---------- login / refresh / logout ----------
    def login(self, email: str, password: str, user_type: str, otp: str | None) -> tuple[User, str, str, bool]:
        user = self._get_by_email(email)
        ok = verify_password(user.password_hash if user else None, password)
        now = utcnow()
        if user is None or user.user_type != user_type:
            self._event("UserLoginFailed", {"user_id": None, "email": email.lower(), "reason": "unknown_account", "portal": user_type})
            raise UnauthorizedError("Invalid email or password", code="INVALID_CREDENTIALS")
        if user.locked_until and (_aware(user.locked_until) or now) > now:
            raise AppError(
                "Account temporarily locked after repeated failed logins. Try again later.", code="ACCOUNT_LOCKED", status_code=423
            )
        if not ok:
            user.failed_login_count += 1
            if user.failed_login_count >= self.settings.max_failed_logins:
                user.locked_until = now + timedelta(minutes=self.settings.lockout_minutes)
                user.failed_login_count = 0
            self._event("UserLoginFailed", {"user_id": user.id, "email": user.email, "reason": "bad_password", "portal": user_type})
            raise UnauthorizedError("Invalid email or password", code="INVALID_CREDENTIALS")
        if not user.is_active:
            raise ForbiddenError("This account is deactivated", code="ACCOUNT_INACTIVE")
        if user_type == "customer" and self.settings.require_email_verification and not user.email_verified:
            raise ForbiddenError("Please verify your email address first", code="EMAIL_NOT_VERIFIED")
        if user.mfa_enabled:
            if not otp:
                raise UnauthorizedError("Enter the 6-digit code from your authenticator app", code="MFA_REQUIRED")
            if not pyotp.TOTP(user.mfa_secret or "").verify(otp, valid_window=1):
                raise UnauthorizedError("Invalid authentication code", code="INVALID_MFA_CODE")
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        raw, _ = self._new_refresh(user, PORTAL_FOR_TYPE[user_type])
        self._event("UserLoggedIn", {"user_id": user.id, "email": user.email, "portal": PORTAL_FOR_TYPE[user_type]})
        mfa_setup_required = user_type == "staff" and self.settings.staff_mfa_required and not user.mfa_enabled
        return user, self.access_token_for(user), raw, mfa_setup_required

    def refresh(self, raw: str | None, portal: str) -> tuple[User, str, str]:
        if not raw:
            raise UnauthorizedError("Session expired. Please log in again.", code="NO_REFRESH_TOKEN")
        rt = self.s.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)))
        if rt is None or rt.portal != portal:
            raise UnauthorizedError("Session expired. Please log in again.", code="INVALID_REFRESH_TOKEN")
        if rt.revoked_at is not None:
            # Reuse of a rotated token: assume theft, revoke the whole family.
            for t in self.s.scalars(select(RefreshToken).where(RefreshToken.family_id == rt.family_id)):
                t.revoked_at = t.revoked_at or utcnow()
            self.s.commit()
            raise UnauthorizedError("Session expired. Please log in again.", code="REFRESH_TOKEN_REUSED")
        if (_aware(rt.expires_at) or utcnow()) < utcnow():
            raise UnauthorizedError("Session expired. Please log in again.", code="REFRESH_TOKEN_EXPIRED")
        user = self.get_user(rt.user_id)
        if not user.is_active:
            raise ForbiddenError("This account is deactivated", code="ACCOUNT_INACTIVE")
        new_raw, new_rt = self._new_refresh(user, portal, rt.family_id)
        rt.revoked_at = utcnow()
        rt.replaced_by_id = new_rt.id
        return user, self.access_token_for(user), new_raw

    def logout(self, raw: str | None) -> None:
        if not raw:
            return
        rt = self.s.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)))
        if rt is not None:
            for t in self.s.scalars(select(RefreshToken).where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_(None))):
                t.revoked_at = utcnow()

    # ---------- passwords ----------
    def forgot_password(self, email: str) -> None:
        user = self._get_by_email(email)
        if user is None or not user.is_active:
            return  # never reveal whether an account exists
        raw = self._one_time(user, "reset_password", hours=1)
        base = self.settings.client_portal_url if user.user_type == "customer" else self.settings.admin_portal_url
        self._event(
            "PasswordResetRequested",
            {"user_id": user.id, "email": user.email, "full_name": user.full_name, "reset_url": f"{base}/reset-password?token={raw}"},
        )

    def reset_password(self, raw: str, new_password: str) -> None:
        validate_password_policy(new_password)
        user = self._consume_one_time(raw, "reset_password")
        user.password_hash = hash_password(new_password)
        user.locked_until = None
        user.failed_login_count = 0
        self._revoke_all(user.id)
        self._event("PasswordChanged", {"user_id": user.id, "via": "reset"})

    def change_password(self, user_id: uuid.UUID, current: str, new: str) -> None:
        user = self.get_user(user_id)
        if not verify_password(user.password_hash, current):
            raise AppError("Current password is incorrect", code="INVALID_CREDENTIALS", status_code=400)
        validate_password_policy(new)
        user.password_hash = hash_password(new)
        self._revoke_all(user.id)
        self._event("PasswordChanged", {"user_id": user.id, "via": "change"})

    # ---------- MFA ----------
    def mfa_setup(self, user_id: uuid.UUID) -> tuple[str, str]:
        user = self.get_user(user_id)
        if user.user_type != "staff":
            raise ForbiddenError("MFA enrolment is available for staff accounts")
        user.mfa_secret = pyotp.random_base32()
        user.mfa_enabled = False
        return user.mfa_secret, pyotp.TOTP(user.mfa_secret).provisioning_uri(name=user.email, issuer_name="InsureFlow Admin")

    def mfa_enable(self, user_id: uuid.UUID, otp: str) -> None:
        user = self.get_user(user_id)
        if not user.mfa_secret or not pyotp.TOTP(user.mfa_secret).verify(otp, valid_window=1):
            raise AppError("Invalid authentication code", code="INVALID_MFA_CODE", status_code=400)
        user.mfa_enabled = True

    # ---------- service tokens ----------
    def service_token(self, client_id: str, client_secret: str) -> str:
        expected = self.settings.service_client_map.get(client_id)
        if not expected or not hmac.compare_digest(expected.encode(), client_secret.encode()):
            raise UnauthorizedError("Invalid client credentials", code="INVALID_CLIENT")
        return self.keys.issue(client_id, ["SERVICE"], "service", self.settings.service_token_ttl_seconds)

    # ---------- user administration ----------
    def list_users(
        self, q: str | None, user_type: str | None, role: str | None, active: bool | None, page: int, size: int
    ) -> tuple[list[User], int]:
        stmt = select(User)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like)))
        if user_type:
            stmt = stmt.where(User.user_type == user_type)
        if role:
            stmt = stmt.where(User.roles.any(UserRole.role == role))
        if active is not None:
            stmt = stmt.where(User.is_active == active)
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        users = list(self.s.scalars(stmt.order_by(User.created_at.desc()).offset((page - 1) * size).limit(size)))
        return users, total

    @staticmethod
    def _check_staff_roles(roles: list[str]) -> list[str]:
        clean = sorted(set(roles))
        bad = [r for r in clean if r not in STAFF_ROLES]
        if bad:
            raise AppError(f"Invalid staff roles: {', '.join(bad)}", code="INVALID_ROLE", status_code=422)
        return clean

    def create_staff(self, actor: Principal, email: str, full_name: str, phone: str | None, roles: list[str], temp_password: str) -> User:
        roles = self._check_staff_roles(roles)
        validate_password_policy(temp_password)
        if self._get_by_email(email):
            raise ConflictError("An account with this email already exists", code="EMAIL_TAKEN")
        user = User(
            email=email.lower(),
            password_hash=hash_password(temp_password),
            full_name=full_name,
            phone=phone,
            user_type="staff",
            email_verified=True,
        )
        user.roles = [UserRole(role=r) for r in roles]
        self.s.add(user)
        self.s.flush()
        self._event(
            "StaffUserCreated",
            {"user_id": user.id, "email": user.email, "full_name": user.full_name, "phone": user.phone, "roles": roles},
            actor,
        )
        return user

    def set_roles(self, actor: Principal, user_id: uuid.UUID, roles: list[str]) -> User:
        user = self.get_user(user_id)
        if user.user_type != "staff":
            raise AppError("Roles can only be changed for staff accounts", code="NOT_STAFF", status_code=422)
        roles = self._check_staff_roles(roles)
        if user.id == actor.user_id and SUPER_ADMIN not in roles:
            raise AppError("You cannot remove your own SUPER_ADMIN role", code="SELF_DEMOTION", status_code=422)
        before = user.role_names
        user.roles = [UserRole(role=r) for r in roles]
        self._revoke_all(user.id)
        self._event("UserRolesChanged", {"user_id": user.id, "before": before, "after": roles}, actor)
        return user

    def set_active(self, actor: Principal, user_id: uuid.UUID, active: bool) -> User:
        user = self.get_user(user_id)
        if user.id == actor.user_id:
            raise AppError("You cannot change your own account status", code="SELF_STATUS_CHANGE", status_code=422)
        required = "customers:manage" if user.user_type == "customer" else "users:manage"
        if not actor.has(required):
            raise ForbiddenError("You do not have permission for this action")
        if user.is_active == active:
            return user
        user.is_active = active
        if not active:
            self._revoke_all(user.id)
        self._event("UserActivated" if active else "UserDeactivated", {"user_id": user.id, "user_type": user.user_type}, actor)
        return user

    def stats(self) -> dict[str, int]:
        def count(*conds: Any) -> int:
            return self.s.scalar(select(func.count()).select_from(User).where(*conds)) or 0

        return {
            "customers": count(User.user_type == "customer"),
            "activeCustomers": count(User.user_type == "customer", User.is_active.is_(True)),
            "staff": count(User.user_type == "staff"),
        }
