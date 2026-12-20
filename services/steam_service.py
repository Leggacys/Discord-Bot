import os
from dataclasses import dataclass
from urllib.parse import urlparse

import aiohttp
from discord.ext import tasks
from dotenv import load_dotenv

from database.repositories.game_session_repository import (
    create_steam_session,
)
from database.repositories.steam_repository import (
    get_tracking_playtime,
    get_users_with_steam_id,
    upsert_tracking_state,
)

from services import steam_live

load_dotenv()

BASE_URL = "https://api.steampowered.com"

# Larger jumps are counter corrections, not one stretch of play.
MAX_DELTA_MINUTES = 12 * 60


@dataclass
class SteamConfig:
    api_key: str


def get_steam_config() -> SteamConfig | None:
    api_key = os.getenv("STEAM_API_KEY")

    if not api_key:
        return None

    return SteamConfig(
        api_key=api_key,
    )


async def get_recently_played_games(
    steam_id: str,
    config: SteamConfig | None = None,
) -> list[dict]:
    if config is None:
        config = get_steam_config()

    if config is None:
        raise RuntimeError(
            "STEAM_API_KEY is missing"
        )

    url = (
        f"{BASE_URL}/"
        "IPlayerService/"
        "GetRecentlyPlayedGames/v0001/"
    )

    params = {
        "key": config.api_key,
        "steamid": steam_id,
        "format": "json",
    }

    timeout = aiohttp.ClientTimeout(
        total=10,
    )

    async with aiohttp.ClientSession(
        timeout=timeout,
    ) as session:
        async with session.get(
            url,
            params=params,
        ) as response:
            response.raise_for_status()

            data = await response.json()

    games = (
        data
        .get("response", {})
        .get("games", [])
    )

    return [
        {
            "app_id": game["appid"],
            "game_name": game.get(
                "name",
                f"App {game['appid']}",
            ),
            "playtime_forever": game.get(
                "playtime_forever",
                0,
            ),
            "playtime_2weeks": game.get(
                "playtime_2weeks",
                0,
            ),
        }
        for game in games
    ]


async def get_current_games(
    steam_ids: list[str],
    config: SteamConfig,
) -> dict[str, str]:
    """Return the game every given Steam user is in right now, if any."""
    current = {}

    timeout = aiohttp.ClientTimeout(
        total=10,
    )

    async with aiohttp.ClientSession(
        timeout=timeout,
    ) as session:
        # Steam accepts up to 100 ids per request.
        for first in range(0, len(steam_ids), 100):
            async with session.get(
                f"{BASE_URL}/ISteamUser/GetPlayerSummaries/v0002/",
                params={
                    "key": config.api_key,
                    "steamids": ",".join(steam_ids[first:first + 100]),
                },
            ) as response:
                response.raise_for_status()

                data = await response.json()

            for player in data.get("response", {}).get("players", []):
                if player.get("gameextrainfo"):
                    current[player["steamid"]] = player["gameextrainfo"]

    return current


async def resolve_vanity_url(
    vanity_name: str,
    config: SteamConfig | None = None,
) -> str | None:
    if config is None:
        config = get_steam_config()

    if config is None:
        raise RuntimeError(
            "STEAM_API_KEY is missing"
        )

    url = (
        f"{BASE_URL}/"
        "ISteamUser/"
        "ResolveVanityURL/v0001/"
    )

    params = {
        "key": config.api_key,
        "vanityurl": vanity_name,
    }

    timeout = aiohttp.ClientTimeout(
        total=10,
    )

    async with aiohttp.ClientSession(
        timeout=timeout,
    ) as session:
        async with session.get(
            url,
            params=params,
        ) as response:
            response.raise_for_status()

            payload = await response.json()

    result = payload.get(
        "response",
        {},
    )

    if result.get("success") != 1:
        return None

    return result.get("steamid")


async def resolve_steam_id(
    value: str,
) -> str | None:
    value = value.strip()

    # Direct SteamID64
    if value.isdigit() and len(value) == 17:
        return value

    # Steam profile URL
    if "steamcommunity.com" in value:
        parsed = urlparse(value)

        parts = [
            part
            for part in parsed.path.split("/")
            if part
        ]

        if len(parts) >= 2:
            profile_type = parts[0]
            profile_value = parts[1]

            # Example:
            # steamcommunity.com/profiles/76561198...
            if (
                profile_type == "profiles"
                and profile_value.isdigit()
            ):
                return profile_value

            # Example:
            # steamcommunity.com/id/twistar/
            if profile_type == "id":
                return await resolve_vanity_url(
                    profile_value,
                )

    # Plain vanity name, e.g. "twistar"
    return await resolve_vanity_url(
        value,
    )


class SteamLivePoller:
    """Keep steam_live up to date with what linked users play now."""

    def __init__(self, bot, config: SteamConfig):
        self.bot = bot
        self.config = config
        self.failing = False

    def start(self) -> None:
        steam_live.enable()
        self.poll.start()

    @tasks.loop(minutes=1)
    async def poll(self) -> None:
        # An exception escaping this method stops the loop permanently.
        try:
            await self.check()
            self.failing = False
        except Exception as exc:
            # The message can contain the request URL with the API key.
            if not self.failing:
                print(
                    f"Steam live status failed: {type(exc).__name__}",
                    flush=True,
                )
            self.failing = True

    @poll.before_loop
    async def before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def check(self) -> None:
        users = {
            user["steam_id"]: user
            for user in get_users_with_steam_id()
        }
        games = (
            await get_current_games(list(users), self.config)
            if users
            else {}
        )

        steam_live.set_playing(
            {
                users[steam_id]["discord_user_id"]: game
                for steam_id, game in games.items()
                if steam_id in users
            }
        )


class SteamPlaytimePoller:
    def __init__(
        self,
        bot,
        config: SteamConfig,
    ):
        self.bot = bot
        self.config = config

    def start(self):
        if not self.poll.is_running():
            self.poll.start()

    def stop(self):
        if self.poll.is_running():
            self.poll.cancel()

    @tasks.loop(
    minutes=5,
    )
    async def poll(self):
        # An exception escaping this method stops the loop permanently.
        try:
            await self.check()
        except Exception as exc:
            print(
                f"Steam playtime check failed: {type(exc).__name__}",
                flush=True,
            )

    async def check(self):
        print(
            "Checking Steam playtime...",
            flush=True,
        )

        users = get_users_with_steam_id()

        if not users:
            print(
                "No Steam-linked users.",
                flush=True,
            )
            return

        for user in users:
            discord_user_id = user[
                "discord_user_id"
            ]

            username = user[
                "username"
            ]

            steam_id = user[
                "steam_id"
            ]

            try:
                games = await get_recently_played_games(
                    steam_id=steam_id,
                    config=self.config,
                )

            except Exception as exc:
                print(
                    f"Steam API failed for "
                    f"{username}: {exc}",
                    flush=True,
                )
                continue

            print(
                f"Steam returned {len(games)} games "
                f"for {username}.",
                flush=True,
            )

            for game in games:
                app_id = game[
                    "app_id"
                ]

                game_name = game[
                    "game_name"
                ]

                current_playtime = game[
                    "playtime_forever"
                ]

                previous_playtime = (
                    get_tracking_playtime(
                        discord_user_id=discord_user_id,
                        steam_app_id=app_id,
                    )
                )

                # First poll:
                # establish baseline only
                if previous_playtime is None:
                    upsert_tracking_state(
                        discord_user_id=discord_user_id,
                        steam_app_id=app_id,
                        game_name=game_name,
                        playtime_minutes=current_playtime,
                    )

                    print(
                        f"Steam baseline created: "
                        f"{username} / "
                        f"{game_name} = "
                        f"{current_playtime}m",
                        flush=True,
                    )

                    continue

                delta_minutes = (
                    current_playtime
                    - previous_playtime
                )

                # Always update baseline
                upsert_tracking_state(
                    discord_user_id=discord_user_id,
                    steam_app_id=app_id,
                    game_name=game_name,
                    playtime_minutes=current_playtime,
                )

                if delta_minutes <= 0:
                    continue

                if delta_minutes > MAX_DELTA_MINUTES:
                    print(
                        f"Suspicious Steam delta ignored: "
                        f"{username} / "
                        f"{game_name} / "
                        f"+{delta_minutes}m",
                        flush=True,
                    )
                    continue

                duration_seconds = (
                    delta_minutes * 60
                )

                create_steam_session(
                    discord_user_id=discord_user_id,
                    game_name=game_name,
                    duration_seconds=duration_seconds,
                )
                steam_live.add_block(discord_user_id, game_name)

                print(
                    f"Steam tracked: "
                    f"{username} played "
                    f"{game_name} for "
                    f"{delta_minutes}m",
                    flush=True,
                )


    @poll.before_loop
    async def before_poll(self):
        await self.bot.wait_until_ready()