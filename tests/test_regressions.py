"""Run with: python -m unittest discover -s tests -t ."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

# Set before project imports: tests must never use the real database or API.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["OPENAI_API_KEY"] = "test"

import httpx

from commands.overall_gaming import gaming_stats, top
from commands.overall_gaming.intervals import build_play_intervals
from commands.overall_gaming.today import build_summary
from commands.steam import steam_link
from database import models  # noqa: F401
from database.database import Base, engine
from database.repositories.game_session_repository import ensure_user
from database.repositories.steam_repository import (
    get_users_with_steam_id,
    set_user_steam_id,
)
from services import pubg_service

START = datetime(2026, 1, 5, tzinfo=timezone.utc)
END = START + timedelta(days=1)


def at(hours):
    return START + timedelta(hours=hours)


def row(start, end, source="discord", game="PUBG", user=1):
    return SimpleNamespace(
        discord_user_id=user,
        game_name=game,
        started_at=at(start),
        ended_at=None if end is None else at(end),
        source=source,
    )


def hours(rows, now=END):
    return sum(
        (item["end"] - item["start"]).total_seconds()
        for item in build_play_intervals(rows, START, END, now)
    ) / 3600


def fake_interaction(user_id=1):
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id, name="u", display_name="u"),
        guild=None,
        response=AsyncMock(),
        followup=AsyncMock(),
    )


class IntervalTests(unittest.TestCase):
    def test_same_time_from_both_sources_counts_once(self):
        rows = [row(1, 2), row(1, 1.5, "steam"), row(1.5, 2, "steam")]
        self.assertEqual(hours(rows), 1)

    def test_partial_overlap_counts_union(self):
        self.assertEqual(hours([row(1, 2), row(1.5, 2.5, "steam")]), 1.5)

    def test_steam_only_time_is_kept(self):
        self.assertEqual(hours([row(1, 2), row(5, 6, "steam")]), 2)

    def test_other_games_and_users_are_not_merged(self):
        rows = [row(1, 2), row(1, 2, game="Dota 2"), row(1, 2, user=2)]
        self.assertEqual(hours(rows), 3)

    def test_trademark_signs_do_not_split_a_game(self):
        rows = [row(1, 2, "steam", "Apex Legends™"), row(1, 2, game="Apex Legends")]
        result = build_play_intervals(rows, START, END, END)
        self.assertEqual([i["game_name"] for i in result], ["Apex Legends"])

    def test_open_session_runs_until_now(self):
        self.assertEqual(hours([row(1, None)], now=at(3)), 2)

    def test_summary_excludes_time_before_period(self):
        _, total = build_summary([row(-2, 1 / 60)], START, END)
        self.assertEqual(total, 60)


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_stats_counts_overlap_once(self):
        # Fixed clock: the result must not depend on when the test runs.
        interaction = fake_interaction()
        clock = Mock(wraps=datetime)
        clock.now.return_value = at(12)
        with (
            patch.object(gaming_stats, "datetime", clock),
            patch.object(
                gaming_stats,
                "get_sessions_between",
                return_value=[row(1, 2), row(1, 2, "steam")],
            ),
        ):
            await gaming_stats.handle_stats(interaction, "today")
        embed = interaction.followup.send.call_args.kwargs["embed"]
        self.assertIn("**1h 0m played**", embed.description)

    async def test_top_counts_overlap_once(self):
        interaction = fake_interaction()
        clock = Mock(wraps=datetime)
        clock.now.return_value = at(12)
        with (
            patch.object(top, "datetime", clock),
            patch.object(
                top,
                "get_all_sessions_between",
                return_value=[row(1, 2), row(1, 2, "steam")],
            ),
            patch.object(top, "create_roast", AsyncMock(return_value="roast")),
        ):
            await top.handle_top(interaction, "today")
        embed = interaction.followup.send.call_args.kwargs["embed"]
        self.assertIn("1h 0m", embed.description)


class SteamLinkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        Base.metadata.create_all(engine)
        self.addCleanup(Base.metadata.drop_all, engine)

    async def link(self, user_id):
        interaction = fake_interaction(user_id)
        with patch.object(
            steam_link, "resolve_steam_id", AsyncMock(return_value="123")
        ):
            await steam_link.SteamCommands.steamlink.callback(
                None, interaction, "123"
            )
        return interaction.followup.send.call_args.args[0]

    async def test_account_linked_to_someone_else(self):
        ensure_user(1, "a", "a")
        set_user_steam_id(1, "123")
        self.assertIn("already linked", await self.link(2))
        owners = [u["discord_user_id"] for u in get_users_with_steam_id()]
        self.assertEqual(owners, [1])

    async def test_relinking_own_account_works(self):
        self.assertIn("Steam account linked", await self.link(1))
        self.assertIn("Steam account linked", await self.link(1))


class PubgPollerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.poller = pubg_service.PubgMatchPoller(
            SimpleNamespace(),
            pubg_service.PubgConfig("k", "steam", None, 5),
        )
        self.accounts = [
            SimpleNamespace(pubg_account_id=i, username=i, created_at=START)
            for i in ("a", "b")
        ]

    async def test_timeout_does_not_stop_other_accounts(self):
        lookup = AsyncMock(side_effect=[httpx.ConnectTimeout("t"), []])
        self.poller.client = SimpleNamespace(get_recent_match_ids=lookup)
        with patch.object(
            pubg_service, "get_active_accounts", return_value=self.accounts
        ):
            await self.poller.poll()
        self.assertEqual(lookup.await_count, 2)

    async def test_failed_match_does_not_block_the_next(self):
        self.poller.client = SimpleNamespace(
            get_recent_match_ids=AsyncMock(return_value=["m1", "m2"]),
            get_match=AsyncMock(side_effect=[httpx.ReadTimeout("t"), {"x": 1}]),
        )
        self.poller.process_match = AsyncMock()
        with patch.object(
            pubg_service, "has_player_match_stat", return_value=False
        ):
            await self.poller.poll_account(self.accounts[0])
        self.assertEqual(
            self.poller.process_match.await_args.kwargs["match_id"], "m2"
        )

    async def test_database_error_does_not_escape(self):
        with patch.object(
            pubg_service, "get_active_accounts", side_effect=RuntimeError("db")
        ):
            await self.poller.poll()


if __name__ == "__main__":
    unittest.main()
