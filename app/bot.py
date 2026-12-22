import asyncio
import logging

import httpx
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.admin_bot import router as admin_router
from app.backend_client import get_from_backend, post_to_backend
from app.config import get_settings
from app.database import initialize_database
from app.target_intelligence import TargetInputError, TargetType, normalize_target

router = Router()
logger = logging.getLogger(__name__)

MENU = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="❤️ Send Love", callback_data="menu:love")],
        [InlineKeyboardButton(text="🔎 Check Victim", callback_data="menu:check")],
        [InlineKeyboardButton(text="👤 My Account", callback_data="menu:account")],
        [InlineKeyboardButton(text="🎧 Support", callback_data="menu:support")],
    ]
)
ACCOUNT_MENU = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="💳 Payments", callback_data="account:payments")],
        [InlineKeyboardButton(text="Back to Main Menu", callback_data="menu:home")],
    ]
)
LOVE_MENU = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="Channel Ban", callback_data="op:CHANNEL_BAN")],
        [InlineKeyboardButton(text="Group Ban", callback_data="op:GROUP_BAN")],
        [InlineKeyboardButton(text="Target Ban", callback_data="op:TARGET_BAN")],
        [InlineKeyboardButton(text="Back to Main Menu", callback_data="menu:home")],
    ]
)


class TargetFlow(StatesGroup):
    waiting_for_target = State()


class PaymentFlow(StatesGroup):
    waiting_for_reference = State()


def force_join_keyboard(link: str) -> InlineKeyboardMarkup:
    buttons = []
    if link:
        buttons.append([InlineKeyboardButton(text="Join Channel", url=link)])
    buttons.append([InlineKeyboardButton(text="Verify Membership", callback_data="force:verify")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


OPERATION_TYPES = {
    "CHANNEL_BAN": (TargetType.CHANNEL, "Enter the Telegram channel username or link."),
    "GROUP_BAN": (TargetType.GROUP, "Enter the Telegram group username or link."),
    "TARGET_BAN": (TargetType.USER, "Enter the Telegram username or numeric ID."),
    "CHECK_VICTIM": (TargetType.USER, "ENTER TELEGRAM USERNAME OR ID."),
}


async def register(message: Message) -> None:
    if message.from_user is None:
        return
    await post_to_backend(
        "/api/v1/users/upsert",
        {
            "telegram_user_id": message.from_user.id,
            "username": message.from_user.username,
            "first_name": message.from_user.first_name,
            "language_code": message.from_user.language_code,
        },
    )


@router.message(CommandStart())
async def start(message: Message, state: FSMContext) -> None:
    await state.clear()
    try:
        await register(message)
        if message.from_user is None:
            return
        membership = await post_to_backend(
            "/api/v1/membership/verify",
            {"telegram_user_id": message.from_user.id},
        )
    except httpx.HTTPError:
        logger.exception("Could not register Telegram user")
        await message.answer("OWL BOT is temporarily unavailable. Please try /start again.")
        return
    if not membership.get("is_member", True):
        await message.answer(
            "Join the required channel, then verify your membership to continue.",
            reply_markup=force_join_keyboard(membership.get("join_link", "")),
        )
        return
    await message.answer(
        "WELCOME TO OWL BOT 🦉\n\n"
        "Your Telegram investigation and moderation assistant.\n\n"
        "Your Telegram identity is verified through this bot. Target checks are read-only; "
        "enforcement is not available in this version.\n\n"
        "Choose an option:",
        reply_markup=MENU,
    )


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Use /menu to open the main menu, /account to view your bot identity, "
        "/support for support details, or /cancel to stop an active request."
    )


@router.message(Command("menu"))
async def menu_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("MAIN MENU:", reply_markup=MENU)


@router.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Request cancelled.", reply_markup=MENU)


@router.message(Command("account"))
async def account_command(message: Message) -> None:
    await show_account(message, reply_markup=ACCOUNT_MENU)


@router.message(Command("support"))
async def support_command(message: Message) -> None:
    await show_support(message)


@router.message(Command("pay"))
async def payment_command(message: Message, state: FSMContext) -> None:
    await start_payment(message, state)


async def show_account(
    message: Message,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if message.from_user is None:
        return
    identity = f"@{message.from_user.username}" if message.from_user.username else "not set"
    await message.answer(
        "MY ACCOUNT\n\n"
        f"Telegram identity: {identity}\n"
        f"Telegram ID: {message.from_user.id}\n"
        "Identity status: Verified through this bot\n"
        "Additional linked accounts: Not supported\n\n"
        "Separate Telegram Login/OIDC account linking is not configured.",
        reply_markup=reply_markup,
    )


async def show_support(message: Message) -> None:
    contact = get_settings().support_contact
    if contact:
        await message.answer(f"Support: {contact}")
    else:
        await message.answer("Support contact is not configured yet.")


@router.callback_query(F.data == "menu:home")
async def home_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.answer("MAIN MENU:", reply_markup=MENU)
    await callback.answer()


@router.callback_query(F.data == "menu:love")
async def love_callback(callback: CallbackQuery) -> None:
    if not await ensure_membership(callback):
        return
    if callback.message:
        await callback.message.answer("Choose an operation:", reply_markup=LOVE_MENU)
    await callback.answer()


@router.callback_query(F.data == "menu:account")
async def account_callback(callback: CallbackQuery) -> None:
    if callback.message and callback.from_user:
        identity = f"@{callback.from_user.username}" if callback.from_user.username else "not set"
        await callback.message.answer(
            "MY ACCOUNT\n\n"
            f"Telegram identity: {identity}\n"
            f"Telegram ID: {callback.from_user.id}\n"
            "Identity status: Verified through this bot\n"
            "Additional linked accounts: Not supported\n\n"
            "Separate Telegram Login/OIDC account linking is not configured.",
            reply_markup=ACCOUNT_MENU,
        )
    await callback.answer()


@router.callback_query(F.data == "menu:support")
async def support_callback(callback: CallbackQuery) -> None:
    if callback.message:
        contact = get_settings().support_contact
        text = f"Support: {contact}" if contact else "Support contact is not configured yet."
        await callback.message.answer(text)
    await callback.answer()


@router.callback_query(F.data == "menu:check")
async def check_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if not await ensure_membership(callback):
        return
    await begin_target_flow(callback, state, "CHECK_VICTIM")


@router.callback_query(F.data == "account:payments")
async def payment_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if isinstance(callback.message, Message):
        await start_payment(callback.message, state, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "force:verify")
async def verify_membership_callback(callback: CallbackQuery) -> None:
    try:
        result = await post_to_backend(
            "/api/v1/membership/verify",
            {"telegram_user_id": callback.from_user.id},
        )
    except httpx.HTTPStatusError as exc:
        detail = "Membership check failed."
        try:
            body = exc.response.json()
            if isinstance(body, dict) and isinstance(body.get("detail"), str):
                detail = body["detail"]
        except ValueError:
            pass
        await callback.answer(detail, show_alert=True)
        return
    except httpx.RequestError:
        logger.exception("Membership service is unavailable")
        await callback.answer("Membership service is unavailable.", show_alert=True)
        return
    if result.get("is_member"):
        if callback.message:
            await callback.message.answer("Membership verified.", reply_markup=MENU)
        await callback.answer("Verified")
    else:
        if callback.message:
            await callback.message.answer(
                "Membership was not confirmed. Join the channel and try again.",
                reply_markup=force_join_keyboard(result.get("join_link", "")),
            )
        await callback.answer("Not a member yet", show_alert=True)


@router.callback_query(F.data.startswith("op:"))
async def operation_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if not await ensure_membership(callback):
        return
    operation = callback.data.removeprefix("op:")
    if operation not in OPERATION_TYPES:
        await callback.answer("Unknown operation.", show_alert=True)
        return
    await begin_target_flow(callback, state, operation)


async def ensure_membership(callback: CallbackQuery) -> bool:
    try:
        result = await post_to_backend(
            "/api/v1/membership/verify",
            {"telegram_user_id": callback.from_user.id},
        )
    except httpx.HTTPError:
        logger.exception("Could not verify force-join membership")
        await callback.answer("Membership could not be verified.", show_alert=True)
        return False
    if result.get("is_member", True):
        return True
    if callback.message:
        await callback.message.answer(
            "Join the required channel, then verify your membership.",
            reply_markup=force_join_keyboard(result.get("join_link", "")),
        )
    await callback.answer("Membership required", show_alert=True)
    return False


async def start_payment(
    message: Message,
    state: FSMContext,
    telegram_user_id: int | None = None,
) -> None:
    user_id = telegram_user_id or (message.from_user.id if message.from_user else None)
    if user_id is None:
        return
    try:
        config = await get_from_backend("/api/v1/bot-config")
        membership = await post_to_backend(
            "/api/v1/membership/verify",
            {"telegram_user_id": user_id},
        )
    except httpx.HTTPError:
        logger.exception("Could not load payment settings")
        await message.answer("Payment information is temporarily unavailable.")
        return
    if not membership.get("is_member", True):
        await message.answer(
            "Join the required channel before using payments.",
            reply_markup=force_join_keyboard(membership.get("join_link", "")),
        )
        return
    instructions = config.get("payment_instructions", "") if isinstance(config, dict) else ""
    if not instructions:
        await message.answer("Payments are not configured. Contact support for assistance.")
        return
    await state.set_state(PaymentFlow.waiting_for_reference)
    await message.answer(
        f"Manual payment instructions:\n\n{instructions}\n\n"
        "After paying independently, send your transaction reference. "
        "Submissions remain pending until an administrator verifies them."
    )


@router.message(PaymentFlow.waiting_for_reference)
async def receive_payment_reference(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.text is None:
        await message.answer("Send the transaction reference as text, or /cancel.")
        return
    reference = message.text.strip()
    if len(reference) < 3 or len(reference) > 256:
        await message.answer("Transaction reference must be 3 to 256 characters.")
        return
    try:
        result = await post_to_backend(
            "/api/v1/payments",
            {
                "telegram_user_id": message.from_user.id,
                "transaction_reference": reference,
            },
        )
    except httpx.HTTPStatusError as exc:
        detail = "Payment submission was not saved."
        try:
            body = exc.response.json()
            if isinstance(body, dict) and isinstance(body.get("detail"), str):
                detail = body["detail"]
        except ValueError:
            pass
        await message.answer(detail)
        return
    except httpx.RequestError:
        logger.exception("Payment backend unavailable")
        await message.answer("Payment submission could not be saved. Try again later.")
        return
    await state.clear()
    await message.answer(
        f"Payment reference saved.\nSubmission ID: {result['payment_id']}\n"
        f"Status: {result['status']}\nAn administrator must verify it manually."
    )


async def begin_target_flow(
    callback: CallbackQuery, state: FSMContext, operation: str
) -> None:
    target_type, prompt = OPERATION_TYPES[operation]
    await state.set_state(TargetFlow.waiting_for_target)
    await state.update_data(operation=operation, target_type=target_type.value)
    if callback.message:
        await callback.message.answer(prompt)
    await callback.answer()


@router.message(TargetFlow.waiting_for_target)
async def receive_target(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.text is None:
        await message.answer("Send a username, public link, or supported numeric ID.")
        return

    data = await state.get_data()
    operation = data["operation"]
    target_type = TargetType(data["target_type"])
    try:
        normalize_target(message.text, target_type)
    except TargetInputError as exc:
        await message.answer(f"Invalid target: {exc}")
        return

    await state.clear()
    progress = await message.answer("Target received.")
    await progress.edit_text("Target received.\nValidating target... Done.")
    try:
        result = await post_to_backend(
            "/api/v1/target-checks",
            {
                "telegram_user_id": message.from_user.id,
                "target": message.text,
                "operation": operation,
            },
        )
    except httpx.HTTPStatusError as exc:
        detail = "The request could not be completed."
        try:
            response_body = exc.response.json()
            if isinstance(response_body, dict) and isinstance(response_body.get("detail"), str):
                detail = response_body["detail"]
        except ValueError:
            pass
        logger.warning("Backend rejected target request: HTTP %s", exc.response.status_code)
        await progress.edit_text(f"Request not completed: {detail}")
        return
    except httpx.RequestError:
        logger.exception("OWL BOT backend is unavailable")
        await progress.edit_text(
            "OWL BOT could not reach its backend. No action was performed; please try again later."
        )
        return

    status = result["status"]
    details = result["details"]
    duplicate = result["duplicate"]
    await progress.edit_text(
        "Target received.\nValidating target... Done.\n"
        "Checking available Telegram information... Done.\n"
        "Checking target accessibility... Done.\n"
        f"Organizing available evidence... {result['evidence_count']} attachments.\n"
        "Checking for duplicate cases... "
        + ("Existing case found." if duplicate else "Done.")
        + "\nPreparing operation summary... Done.\nProcessing complete."
    )

    if operation == "CHECK_VICTIM":
        await message.answer(format_check_result(result["target"], status, details))
    else:
        outcome = (
            "An open case already exists for this target and operation."
            if duplicate
            else "Case saved. No external complaint or moderation action was attempted."
        )
        await message.answer(
            f"OWL BOT 🦉\n\n{outcome}\n\n"
            f"Case ID: {result['case_ref']}\nTarget: {result['target']}\n"
            f"Requested operation: {operation.replace('_', ' ').title()}\n"
            f"Check status: {status}"
        )


def format_check_result(target: str, status: str, details: dict) -> str:
    lines = [f"Target: {target}", f"Result: {status.replace('_', ' ').title()}"]
    if details.get("title"):
        lines.append(f"Name: {details['title']}")
    if details.get("username"):
        lines.append(f"Username: @{details['username']}")
    if details.get("first_name"):
        lines.append(f"First name: {details['first_name']}")
    if details.get("description"):
        lines.append(f"Description: {details['description']}")
    if details.get("member_count") is not None:
        lines.append(f"Available member count: {details['member_count']}")
    if details.get("message"):
        lines.append(details["message"])
    lines.append("This availability check is not a finding of wrongdoing.")
    return "\n".join(lines)


async def run_bot() -> None:
    bot = Bot(
        get_settings().bot_token.get_secret_value(),
        default=DefaultBotProperties(),
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    dispatcher.include_router(admin_router)
    try:
        await dispatcher.start_polling(bot)
    except TelegramAPIError:
        logger.exception("Telegram polling stopped after an API error")
        raise
    finally:
        await bot.session.close()


async def main() -> None:
    logging.basicConfig(level=get_settings().log_level.upper())
    await initialize_database()
    await run_bot()


if __name__ == "__main__":
    asyncio.run(main())
