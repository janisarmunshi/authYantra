import asyncio
import logging
from passlib.context import CryptContext
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from uuid import UUID
from models import RefreshToken, User, Organization, UserOrganization
from typing import Optional, Tuple, List

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


LAST_OWNER_ERROR = (
    "Cannot remove the last owner of this organization; transfer ownership first"
)


class UserService:

    @staticmethod
    def hash_password(password: str) -> str:
        return pwd_context.hash(password)

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        return pwd_context.verify(plain_password, hashed_password)

    @staticmethod
    async def ahash_password(password: str) -> str:
        """Hash off the event loop: bcrypt takes a few hundred ms and would stall every other request."""
        return await asyncio.to_thread(pwd_context.hash, password)

    @staticmethod
    async def averify_password(plain_password: str, hashed_password: str) -> bool:
        return await asyncio.to_thread(pwd_context.verify, plain_password, hashed_password)

    _stand_in_hash: Optional[str] = None

    @staticmethod
    async def acheck_against_nothing(plain_password: str) -> None:
        """Spend the same time as a real password check when there is no account, so how long a sign-in
        takes does not tell whether an email has an account."""
        if UserService._stand_in_hash is None:
            UserService._stand_in_hash = await UserService.ahash_password("no account has this password")
        await UserService.averify_password(plain_password, UserService._stand_in_hash)

    @staticmethod
    async def lock_user(db: AsyncSession, user_id: UUID) -> None:
        """Hold the user's row until this transaction ends. A token refresh and a password change both take
        it first, so a refresh can never slip a new token in while a password change ends every session."""
        await db.execute(select(User.id).where(User.id == user_id).with_for_update())

    @staticmethod
    async def register_user(
        db: AsyncSession,
        email: str,
        password: str,
        username: Optional[str] = None,
        organization_id: Optional[UUID] = None,
    ) -> Tuple[Optional[User], Optional[str]]:
        """Register a new user.

        organization_id is kept for internal/backward-compatible callers. The
        public registration endpoint remains invite-based for org membership.
        """
        try:
            existing = await db.execute(select(User).where(User.email == email))
            if existing.scalar_one_or_none():
                return None, "Email already registered"

            if username:
                taken = await db.execute(select(User).where(User.username == username))
                if taken.scalar_one_or_none():
                    return None, "Username already taken"

            new_user = User(
                email=email,
                username=username,
                organization_id=organization_id,
                password_hash=await UserService.ahash_password(password),
                is_active=True,
            )
            db.add(new_user)
            await db.flush()
            if organization_id:
                db.add(UserOrganization(
                    user_id=new_user.id,
                    org_id=organization_id,
                    role="member",
                    is_default=True,
                ))
            await db.commit()
            await db.refresh(new_user)
            return new_user, None

        except IntegrityError:
            await db.rollback()
            return None, "Email already registered"
        except Exception as e:
            await db.rollback()
            logging.getLogger(__name__).exception("request failed")
            return None, "Could not create the account. Try again."

    @staticmethod
    async def authenticate_user(
        db: AsyncSession,
        email: str,
        password: str,
        organization_id: Optional[UUID] = None,
    ) -> Tuple[Optional[User], Optional[str]]:
        """Authenticate by email+password only (org-agnostic)."""
        try:
            query = select(User).where(User.email == email, User.is_active == True)
            if organization_id:
                query = query.where(User.organization_id == organization_id)
            result = await db.execute(query)
            user = result.scalar_one_or_none()
            if not user:
                await UserService.acheck_against_nothing(password)
                return None, "Invalid email or password"
            if not user.password_hash:
                return None, "This account uses SSO authentication only"
            if not await UserService.averify_password(password, user.password_hash):
                return None, "Invalid email or password"
            return user, None
        except Exception as e:
            await db.rollback()
            logging.getLogger(__name__).exception("request failed")
            return None, "Could not sign in. Try again."

    @staticmethod
    async def get_user_memberships(db: AsyncSession, user_id: UUID) -> List[UserOrganization]:
        """Return all org memberships for a user, with org loaded."""
        result = await db.execute(
            select(UserOrganization)
            .options(selectinload(UserOrganization.organization))
            .where(UserOrganization.user_id == user_id)
        )
        return list(result.scalars().all())

    @staticmethod
    async def add_user_to_org(
        db: AsyncSession,
        user_id: UUID,
        org_id: UUID,
        role: str = "member",
        set_default: bool = False,
        invited_by: Optional[UUID] = None,
        invited_at=None,
    ) -> Tuple[Optional[UserOrganization], Optional[str]]:
        """Add user to org. If set_default, also update user.organization_id."""
        try:
            existing = await db.execute(
                select(UserOrganization).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.org_id == org_id,
                )
            )
            if existing.scalar_one_or_none():
                return None, "User is already a member of this organization"

            if set_default:
                existing_defaults = await db.execute(
                    select(UserOrganization).where(
                        UserOrganization.user_id == user_id,
                        UserOrganization.is_default == True,
                    )
                )
                for m in existing_defaults.scalars().all():
                    m.is_default = False

            membership = UserOrganization(
                user_id=user_id,
                org_id=org_id,
                role=role,
                is_default=set_default,
                invited_by=invited_by,
                invited_at=invited_at,
            )
            db.add(membership)

            if set_default:
                user_result = await db.execute(select(User).where(User.id == user_id))
                user = user_result.scalar_one_or_none()
                if user:
                    user.organization_id = org_id

            await db.commit()
            await db.refresh(membership)
            return membership, None
        except Exception as e:
            await db.rollback()
            logging.getLogger(__name__).exception("request failed")
            return None, "Could not add user to org. Try again."

    @staticmethod
    async def set_default_org(db: AsyncSession, user_id: UUID, org_id: UUID) -> Tuple[bool, Optional[str]]:
        """Set a user's default org (must already be a member)."""
        try:
            membership_result = await db.execute(
                select(UserOrganization).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.org_id == org_id,
                )
            )
            membership = membership_result.scalar_one_or_none()
            if not membership:
                return False, "User is not a member of this organization"

            # Clear old default
            old_defaults = await db.execute(
                select(UserOrganization).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.is_default == True,
                )
            )
            for m in old_defaults.scalars().all():
                m.is_default = False

            membership.is_default = True

            user_result = await db.execute(select(User).where(User.id == user_id))
            user = user_result.scalar_one_or_none()
            if user:
                user.organization_id = org_id

            await db.commit()
            return True, None
        except Exception as e:
            await db.rollback()
            logging.getLogger(__name__).exception("request failed")
            return False, "Could not set default org. Try again."

    @staticmethod
    async def is_last_active_owner(db: AsyncSession, membership: UserOrganization) -> bool:
        """True if ``membership`` is the only active owner of a tenant org (R34/R35)."""
        if membership.role != "owner" or not membership.is_active:
            return False
        from services.tenant_service import TenantService  # local: avoid cycles
        if not await TenantService.is_tenant_org(db, membership.org_id):
            return False
        other_owner = (await db.execute(
            select(UserOrganization.user_id).where(
                UserOrganization.org_id == membership.org_id,
                UserOrganization.user_id != membership.user_id,
                UserOrganization.role == "owner",
                UserOrganization.is_active == True,  # noqa: E712
            ).limit(1)
        )).first()
        return other_owner is None

    @staticmethod
    async def deactivate_membership(
        db: AsyncSession, user_id: UUID, org_id: UUID
    ) -> Tuple[bool, Optional[str]]:
        """Lock a member out of an org without deleting anything; restore with is_active=True."""
        membership = (await db.execute(select(UserOrganization).where(
            UserOrganization.user_id == user_id, UserOrganization.org_id == org_id,
        ))).scalar_one_or_none()
        if not membership:
            return False, "User is not a member of this organization"
        if await UserService.is_last_active_owner(db, membership):
            return False, LAST_OWNER_ERROR
        membership.is_active = False
        if membership.is_default:
            membership.is_default = False
            nxt = (await db.execute(select(UserOrganization).where(
                UserOrganization.user_id == user_id,
                UserOrganization.org_id != org_id,
                UserOrganization.is_active == True,  # noqa: E712
            ))).scalars().first()
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
            if nxt is not None:
                nxt.is_default = True
            if user is not None:
                user.organization_id = nxt.org_id if nxt is not None else None
        await db.commit()
        return True, None

    @staticmethod
    async def remove_user_from_org(
        db: AsyncSession, user_id: UUID, org_id: UUID, delete_user: bool = False
    ) -> Tuple[bool, Optional[str]]:
        """Remove a user from an org. If delete_user=True, deletes the user record entirely.
        If the org has no members left after removal, the org is also deleted."""
        try:
            from models import Organization
            membership_result = await db.execute(
                select(UserOrganization).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.org_id == org_id,
                )
            )
            membership = membership_result.scalar_one_or_none()
            if not membership:
                return False, "User is not a member of this organization"

            # A tenant org (linked to an app with a role catalog) must keep an
            # active owner; otherwise it is orphaned in the app (R34).
            if await UserService.is_last_active_owner(db, membership):
                return False, LAST_OWNER_ERROR

            was_default = membership.is_default
            await db.delete(membership)
            await db.flush()

            if delete_user:
                user_result = await db.execute(select(User).where(User.id == user_id))
                user = user_result.scalar_one_or_none()
                if user:
                    await db.delete(user)
            elif was_default:
                next_result = await db.execute(
                    select(UserOrganization).where(UserOrganization.user_id == user_id)
                )
                next_membership = next_result.scalars().first()
                user_result = await db.execute(select(User).where(User.id == user_id))
                user = user_result.scalar_one_or_none()
                if user:
                    if next_membership:
                        next_membership.is_default = True
                        user.organization_id = next_membership.org_id
                    else:
                        user.organization_id = None

            # If org is now empty, delete it too
            remaining = await db.execute(
                select(UserOrganization).where(UserOrganization.org_id == org_id)
            )
            if not remaining.scalars().first():
                org_result = await db.execute(select(Organization).where(Organization.id == org_id))
                org = org_result.scalar_one_or_none()
                if org:
                    await db.delete(org)

            await db.commit()
            return True, None
        except Exception as e:
            await db.rollback()
            logging.getLogger(__name__).exception("request failed")
            return False, "Could not remove user from org. Try again."

    @staticmethod
    async def get_user_by_id(
        db: AsyncSession,
        user_id: UUID,
        organization_id: Optional[UUID] = None,
    ) -> Optional[User]:
        """Get user by ID. If organization_id provided, validates membership."""
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            return None
        if organization_id and user.organization_id != organization_id:
            # Check membership table as fallback
            m = await db.execute(
                select(UserOrganization).where(
                    UserOrganization.user_id == user_id,
                    UserOrganization.org_id == organization_id,
                )
            )
            if not m.scalar_one_or_none():
                return None
        return user

    @staticmethod
    async def get_user_by_email(db: AsyncSession, email: str) -> Optional[User]:
        result = await db.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_user_roles(db: AsyncSession, user_id: UUID) -> list:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            return []
        await db.refresh(user, ["roles"])
        return [role.name for role in user.roles]

    @staticmethod
    async def update_password(
        db: AsyncSession, user_id: UUID, new_password: str
    ) -> Tuple[bool, Optional[str]]:
        try:
            await UserService.lock_user(db, user_id)
            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            if not user:
                return False, "User not found"
            user.password_hash = await UserService.ahash_password(new_password)
            from services.token_issuance import sessions_end_now
            user.sessions_ended_at = sessions_end_now()
            # whoever proved they own the account with a reset link can sign in straight away
            user.is_locked = False
            user.locked_until = None
            user.failed_login_attempts = 0
            # a new password ends every session (console and apps): whoever had the old one is signed out
            live = (await db.execute(select(RefreshToken).where(
                RefreshToken.user_id == user_id, RefreshToken.is_revoked == False))).scalars().all()  # noqa: E712
            for token in live:
                token.is_revoked = True
            await db.commit()
            return True, None
        except Exception:
            await db.rollback()
            logging.getLogger(__name__).exception("password update failed")
            return False, "The password could not be changed. Try again."
