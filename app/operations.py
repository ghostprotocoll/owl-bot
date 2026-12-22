from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, ModerationCase, Target, TargetCheck, User, utc_now
from app.target_intelligence import NormalizedTarget, TargetType


class UserRestrictedError(Exception):
    pass


class UserRateLimitedError(Exception):
    pass


async def authorize_target_check(session: AsyncSession, telegram_user_id: int) -> None:
    user = await session.get(User, telegram_user_id)
    if user is None:
        raise UserRestrictedError("Start the bot with /start before submitting a target.")
    if user.is_restricted:
        raise UserRestrictedError("This account cannot submit target checks.")
    recent_checks = await session.scalar(
        select(func.count(TargetCheck.id)).where(
            TargetCheck.requested_by == telegram_user_id,
            TargetCheck.checked_at >= utc_now() - timedelta(minutes=1),
        )
    )
    if recent_checks is not None and recent_checks >= 10:
        raise UserRateLimitedError("Rate limit reached. Try again in a minute.")


async def upsert_user(
    session: AsyncSession,
    telegram_user_id: int,
    username: str | None,
    first_name: str,
    language_code: str | None,
) -> User:
    user = await session.get(User, telegram_user_id)
    now = utc_now()
    if user is None:
        user = User(
            telegram_user_id=telegram_user_id,
            username=username,
            first_name=first_name,
            language_code=language_code,
            registered_at=now,
            last_activity_at=now,
        )
        session.add(user)
    else:
        user.username = username
        user.first_name = first_name
        user.language_code = language_code
        user.last_activity_at = now
    await session.flush()
    return user


async def inspect_target(
    bot: Bot,
    target: NormalizedTarget,
    resolve_visible_users: bool = False,
) -> tuple[str, dict]:
    if target.target_type is TargetType.USER and not resolve_visible_users:
        return "UNVERIFIED", {
            "message": (
                "Telegram Bot API cannot search for arbitrary users by username or numeric ID."
            )
        }

    try:
        chat = await bot.get_chat(target.username or target.key)
        details = {
            "title": chat.title,
            "username": chat.username,
            "chat_type": chat.type,
            "description": chat.description,
            "first_name": getattr(chat, "first_name", None),
            "public_accessible": True,
            "checked_at": utc_now().isoformat(),
        }
        if target.target_type is TargetType.USER:
            if chat.type == "private":
                details["public_accessible"] = False
                return "IDENTITY_RESOLVED", details
            if target.numeric_id is not None:
                return "UNABLE_TO_VERIFY", {
                    **details,
                    "message": "The identifier resolved to a chat, not a private user identity.",
                }
            if chat.type in {"channel", "group", "supergroup"}:
                pass
            else:
                return "UNABLE_TO_VERIFY", {
                    **details,
                    "message": "Telegram returned an unsupported target type.",
                }
        expected_types = {
            TargetType.CHANNEL: {"channel"},
            TargetType.GROUP: {"group", "supergroup"},
        }
        if (
            target.target_type is not TargetType.USER
            and chat.type not in expected_types[target.target_type]
        ):
            return "UNABLE_TO_VERIFY", {
                **details,
                "message": f"Target type mismatch: expected {target.target_type.value.lower()}.",
            }
        try:
            details["member_count"] = await bot.get_chat_member_count(chat.id)
        except TelegramAPIError:
            details["member_count"] = None
        return "PUBLICLY_ACCESSIBLE", details
    except TelegramForbiddenError:
        return "INACCESSIBLE", {
            "message": "Telegram denied access to this chat.",
            "checked_at": utc_now().isoformat(),
        }
    except TelegramBadRequest:
        return "UNABLE_TO_VERIFY", {
            "message": (
                "Telegram could not resolve this target; it may be invalid, private, "
                "or inaccessible."
            ),
            "checked_at": utc_now().isoformat(),
        }
    except TelegramAPIError:
        return "UNABLE_TO_VERIFY", {
            "message": "Telegram API request failed; no enforcement action was attempted.",
            "checked_at": utc_now().isoformat(),
        }


async def record_check(
    session: AsyncSession,
    telegram_user_id: int,
    target: NormalizedTarget,
    status: str,
    details: dict,
) -> Target:
    db_target = await session.scalar(
        select(Target)
        .where(
            Target.normalized_key == target.key,
            Target.target_type == target.target_type.value,
        )
        .with_for_update()
    )
    if db_target is None:
        db_target = Target(
            normalized_key=target.key,
            target_type=target.target_type.value,
            username=target.username,
        )
        session.add(db_target)
        await session.flush()

    session.add(
        TargetCheck(
            target_id=db_target.id,
            requested_by=telegram_user_id,
            status=status,
            result=details,
        )
    )
    return db_target


async def create_or_get_case(
    session: AsyncSession,
    telegram_user_id: int,
    target: Target,
    operation: str,
) -> tuple[ModerationCase, bool]:
    existing = await session.scalar(
        select(ModerationCase)
        .where(
            ModerationCase.target_id == target.id,
            ModerationCase.operation == operation,
            ModerationCase.status.in_(("PENDING", "IN_PROGRESS")),
        )
        .order_by(ModerationCase.id)
        .with_for_update()
    )
    if existing is not None:
        return existing, True

    case = ModerationCase(
        case_ref=None,
        target_id=target.id,
        user_id=telegram_user_id,
        operation=operation,
        status="PENDING",
    )
    session.add(case)
    await session.flush()
    case.case_ref = f"OWL-{case.id:06d}"
    session.add(
        AuditLog(
            actor_user_id=telegram_user_id,
            event_type="CASE_CREATED",
            details=f"{case.case_ref} {operation} {target.normalized_key}",
        )
    )
    await session.flush()
    return case, False
