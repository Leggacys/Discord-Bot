import asyncio

from discord.ext import commands

from commands.overall_gaming.today import format_duration
from database.repositories.roast_repository import get_roast_levels
from services.roaster import create_roast, ping_only, softest_level


BATCH_SECONDS = 120

pending_sessions = []
batch_task: asyncio.Task | None = None


async def queue_finished_session(
    bot: commands.Bot,
    *,
    user_id: int,
    username: str,
    game_name: str,
    duration_seconds: int,
    channel_id: int,
):
    global batch_task

    pending_sessions.append(
        {
            "user_id": user_id,
            "username": username,
            "game_name": game_name,
            "duration_seconds": duration_seconds,
            "channel_id": channel_id,
        }
    )

    if batch_task is None or batch_task.done():
        batch_task = asyncio.create_task(
            _flush_batch(bot)
        )


async def _flush_batch(
    bot: commands.Bot,
):
    global pending_sessions

    # Sessions can finish while a roast is being generated.
    while pending_sessions:
        await asyncio.sleep(
            BATCH_SECONDS
        )

        sessions = pending_sessions
        pending_sessions = []

        try:
            await _send_roast(
                bot,
                sessions,
            )
        except Exception as exc:
            print(
                f"Failed to send session roast: {exc!r}",
                flush=True,
            )


async def _send_roast(
    bot: commands.Bot,
    sessions: list[dict],
):
    channel_id = sessions[0][
        "channel_id"
    ]

    channel = bot.get_channel(
        channel_id
    )

    if channel is None:
        print(
            f"Session roast channel not found: {channel_id}",
            flush=True,
        )
        return

    levels = get_roast_levels(
        {session["user_id"] for session in sessions}
    )

    sessions = [
        session
        for session in sessions
        if levels[session["user_id"]] != "off"
    ]

    if not sessions:
        return

    user_ids = list(
        dict.fromkeys(
            session["user_id"]
            for session in sessions
        )
    )

    names = ", ".join(
        dict.fromkeys(
            session["username"]
            for session in sessions
        )
    )

    roast = await create_roast(
        kind="session",
        task=(
            "Sesiunile din date tocmai s-au TERMINAT. Comentează sfârșitul "
            "turei în maximum 3 propoziții. Dacă sunt mai mulți oameni, "
            "adresează-te grupului."
        ),
        facts=[
            f"{session['username']}: {session['game_name']}, "
            f"{format_duration(session['duration_seconds'])}"
            for session in sessions
        ],
        players={
            session["user_id"]: session["username"]
            for session in sessions
        },
        level=softest_level(
            levels[user_id] for user_id in user_ids
        ),
        fallback=(
            f"{names}: gata tura. "
            "Soarele încă există, puteți verifica."
        ),
    )

    mentions = " ".join(
        f"<@{user_id}>" for user_id in user_ids
    )

    await channel.send(
        f"## 💀 Gaming shift finished\n{mentions}\n\n{roast}",
        allowed_mentions=ping_only(user_ids),
    )
