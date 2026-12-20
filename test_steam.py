"""Manual check: python test_steam.py <SteamID64>"""
import asyncio
import sys

from services.steam_service import (
    get_recently_played_games,
)


async def main(steam_id: str):
    games = await get_recently_played_games(steam_id)

    if not games:
        print("No games returned.")
        return

    for game in games:
        print(
            game["game_name"],
            "-",
            game["playtime_forever"],
            "minutes total",
        )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)

    asyncio.run(main(sys.argv[1]))
