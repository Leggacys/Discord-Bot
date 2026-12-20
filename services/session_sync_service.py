import discord
from discord.ext import tasks

from database.repositories.game_session_repository import (
    ensure_user,
    start_session,
    sync_open_sessions,
)
from services.steam_live import add_live_game


def get_games(
    member: discord.Member,
) -> set[str]:
    return {
        activity.name
        for activity in member.activities
        if activity.type
        == discord.ActivityType.playing
        and activity.name
    }


def get_live_games(
    member: discord.Member,
) -> set[str]:
    """Games shown by Discord or, for linked accounts, by Steam."""
    return add_live_game(member.id, get_games(member))


class SessionSyncPoller:
    """
    Keep open sessions in step with what Discord and Steam show.

    Progress is saved every minute, so a session that ends while the bot
    is down can be closed at the last time it was seen. Games already
    running when the bot starts are picked up too.
    """

    def __init__(self, bot: discord.Client):
        self.bot = bot

    def start(self) -> None:
        self.poll.start()

    @tasks.loop(minutes=1)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            self.sync()
        except Exception as exc:
            print(
                f"Session sync failed: {exc!r}",
                flush=True,
            )

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    def sync(self) -> None:
        members = {}
        playing = {}

        for guild in self.bot.guilds:
            for member in guild.members:
                if member.bot:
                    continue

                games = get_live_games(member)

                if games:
                    members[member.id] = member
                    playing.setdefault(
                        member.id,
                        set(),
                    ).update(games)

        for user_id, game_name in sync_open_sessions(playing):
            member = members[user_id]

            ensure_user(
                discord_user_id=user_id,
                username=member.name,
                display_name=member.display_name,
            )

            start_session(
                discord_user_id=user_id,
                game_name=game_name,
            )
