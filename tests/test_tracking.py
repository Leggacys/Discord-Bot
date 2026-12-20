import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

# Set before project imports: tests must never use the real database or API.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["OPENAI_API_KEY"] = "test"
os.environ["BOT_TIMEZONE"] = "Europe/Bucharest"

import discord

from commands.overall_gaming.gaming_stats import (
    add_session_to_days,
    calculate_late_night_seconds,
)
from database import models
from database.database import Base, SessionLocal, engine
from database.repositories import game_session_repository as repo
from database.repositories.steam_repository import (
    get_tracking_playtime,
    set_user_steam_id,
    upsert_tracking_state,
)
from events import session_roast
from services import limit_service, roast_service, steam_service
from services.periods import get_period, split_by_local_hour
from services.session_sync_service import SessionSyncPoller

UTC = timezone.utc
NOW = datetime(2026, 1, 5, 18, tzinfo=UTC)


def ago(**kwargs):
    return NOW - timedelta(**kwargs)


class DatabaseTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        Base.metadata.create_all(engine)
        self.addCleanup(Base.metadata.drop_all, engine)
        repo.ensure_user(1, "a", "a")

    def add(self, started_at, saved=None, ended_at=None, game="PUBG"):
        with SessionLocal() as session:
            session.add(
                models.GameSession(
                    discord_user_id=1,
                    game_name=game,
                    started_at=started_at,
                    ended_at=ended_at,
                    duration_seconds=saved,
                )
            )
            session.commit()

    def rows(self):
        with SessionLocal() as session:
            return [
                (
                    repo.as_utc(r.started_at),
                    r.ended_at and repo.as_utc(r.ended_at),
                    r.duration_seconds,
                )
                for r in session.query(models.GameSession).order_by(
                    models.GameSession.id
                )
            ]


class SessionSyncTests(DatabaseTest):
    def test_progress_is_saved_while_playing(self):
        self.add(ago(hours=1), saved=3540)
        self.assertEqual(repo.sync_open_sessions({1: {"PUBG"}}, NOW), [])
        self.assertEqual(self.rows(), [(ago(hours=1), None, 3600)])

    def test_stopped_while_bot_was_down_ends_at_last_seen(self):
        self.add(ago(hours=5), saved=3600)
        repo.sync_open_sessions({}, NOW)
        self.assertEqual(self.rows(), [(ago(hours=5), ago(hours=4), 3600)])

    def test_recent_stop_is_left_for_the_normal_event(self):
        self.add(ago(hours=1), saved=3540)
        repo.sync_open_sessions({}, NOW)
        self.assertIsNone(self.rows()[0][1])

    def test_long_downtime_is_not_counted_when_still_playing(self):
        self.add(ago(hours=5), saved=3600)
        missing = repo.sync_open_sessions({1: {"PUBG"}}, NOW)
        self.assertEqual(missing, [(1, "PUBG")])
        self.assertEqual(self.rows()[0][1], ago(hours=4))

    def test_old_version_sessions(self):
        self.add(ago(hours=3))
        self.add(ago(days=20))
        self.assertEqual(repo.sync_open_sessions({1: {"PUBG"}}, NOW), [])
        recent, orphan = self.rows()
        self.assertEqual(recent, (ago(hours=3), None, 3 * 3600))
        self.assertEqual(orphan, (ago(days=20), ago(days=20), 0))

    def test_game_already_running_at_startup_is_tracked(self):
        activity = NS(type=discord.ActivityType.playing, name="Dota 2")
        member = NS(
            id=2, bot=False, name="b", display_name="b", activities=[activity]
        )
        poller = SessionSyncPoller(NS(guilds=[NS(members=[member])] * 2))
        poller.sync()
        poller.sync()
        self.assertEqual(len(self.rows()), 1)

    def test_stop_session_returns_duration(self):
        repo.start_session(1, "PUBG")
        self.assertEqual(self.rows()[0][2], 0)
        self.assertEqual(repo.stop_session(1, "PUBG"), 0)
        self.assertIsNone(repo.stop_session(1, "PUBG"))


class SteamTests(DatabaseTest):
    def block(self, minutes):
        clock = Mock(wraps=datetime)
        clock.now.return_value = NOW
        with patch.object(repo, "datetime", clock):
            repo.create_steam_session(
                discord_user_id=1,
                game_name="PUBG",
                duration_seconds=minutes * 60,
            )
        return self.rows()[-1][:2]

    def test_late_report_is_moved_onto_the_discord_session(self):
        self.add(ago(minutes=90), 3600, ago(minutes=30))
        self.assertEqual(self.block(60), (ago(minutes=90), ago(minutes=30)))

    def test_steam_only_play_after_discord_is_kept(self):
        self.add(ago(minutes=90), 3600, ago(minutes=30))
        self.assertEqual(self.block(5), (ago(minutes=5), NOW))

    async def poll(self, new_playtime):
        upsert_tracking_state(
            discord_user_id=1,
            steam_app_id=7,
            game_name="X",
            playtime_minutes=100,
        )
        game = {"app_id": 7, "game_name": "X", "playtime_forever": new_playtime}
        poller = steam_service.SteamPlaytimePoller(
            None, steam_service.SteamConfig("k")
        )
        with (
            patch.object(
                steam_service,
                "get_users_with_steam_id",
                return_value=[
                    {"discord_user_id": 1, "username": "a", "steam_id": "9"}
                ],
            ),
            patch.object(
                steam_service,
                "get_recently_played_games",
                AsyncMock(return_value=[game]),
            ),
        ):
            await poller.poll()
        return [r[2] for r in self.rows()]

    async def test_increase_over_30_minutes_is_recorded(self):
        self.assertEqual(await self.poll(190), [90 * 60])

    async def test_absurd_increase_is_ignored(self):
        self.assertEqual(await self.poll(100 + 13 * 60), [])

    def test_baselines_reset_only_when_account_changes(self):
        set_user_steam_id(1, "111")
        upsert_tracking_state(
            discord_user_id=1, steam_app_id=7, game_name="X", playtime_minutes=5
        )
        set_user_steam_id(1, "111")
        self.assertEqual(get_tracking_playtime(1, 7), 5)
        set_user_steam_id(1, "222")
        self.assertIsNone(get_tracking_playtime(1, 7))


class PeriodTests(unittest.TestCase):
    def test_today_starts_at_local_midnight(self):
        late = datetime(2026, 1, 5, 22, 30, tzinfo=UTC)  # 00:30 on the 6th
        start, end, _ = get_period("today", late)
        self.assertEqual(start, datetime(2026, 1, 5, 22, tzinfo=UTC))
        self.assertEqual(end - start, timedelta(days=1))

    def test_daylight_saving_day_has_23_hours(self):
        start, end, _ = get_period("today", datetime(2026, 3, 29, 12, tzinfo=UTC))
        self.assertEqual(end - start, timedelta(hours=23))
        self.assertEqual(
            sum(s for _, s in split_by_local_hour(start, end)), 23 * 3600
        )

    def test_week_and_december(self):
        start, _, _ = get_period("week", NOW)
        self.assertEqual(start, datetime(2026, 1, 4, 22, tzinfo=UTC))
        _, end, _ = get_period("month", datetime(2026, 12, 20, tzinfo=UTC))
        self.assertEqual(end, datetime(2026, 12, 31, 22, tzinfo=UTC))

    def test_stats_buckets_use_local_time(self):
        # 23:00 to 01:00 in Romania.
        start = datetime(2026, 1, 5, 21, tzinfo=UTC)
        end = start + timedelta(hours=2)
        days = {d: 0 for d in (start.date(), end.date() + timedelta(days=1))}
        add_session_to_days(days, start, end)
        self.assertEqual(list(days.values()), [3600, 3600])
        self.assertEqual(calculate_late_night_seconds(start, end), 7200)


class RoastTests(unittest.IsolatedAsyncioTestCase):
    def test_prompt_names_the_period(self):
        for period, label in roast_service.PERIOD_LABELS.items():
            with patch.object(roast_service, "client") as client:
                client.responses.create.return_value.output_text = "x"
                roast_service.generate_roast(
                    username="a", total_seconds=3600, top_game="X", period=period
                )
                prompt = client.responses.create.call_args.kwargs["input"]
            self.assertIn(f"Gaming {label}: 1.0 ore", prompt)

    async def test_fallback_and_sessions_queued_during_a_roast(self):
        channel = NS(send=AsyncMock())
        bot = NS(get_channel=lambda _: channel)

        async def queue(name):
            await session_roast.queue_finished_session(
                bot, username=name, game_name="X", duration_seconds=60, channel_id=1
            )

        async def send(text):
            sent.append(text)
            if len(sent) == 1:
                await queue("second")

        sent = []
        channel.send = send
        with (
            patch.object(session_roast, "BATCH_SECONDS", 0),
            patch.object(
                session_roast,
                "generate_group_session_roast",
                side_effect=RuntimeError("openai"),
            ),
        ):
            await queue("first")
            await session_roast.batch_task
        self.assertEqual(len(sent), 2)
        self.assertIn("first", sent[0])
        self.assertIn("second", sent[1])


class LimitTests(unittest.IsolatedAsyncioTestCase):
    def make(self, history=(), forbidden=False):
        async def messages(**_):
            for item in history:
                yield item

        error = discord.Forbidden(Mock(status=403, reason="x"), "x")
        self.send = AsyncMock(side_effect=error if forbidden else None)
        channel = NS(history=messages, send=self.send)
        user = NS(dm_channel=channel)
        return limit_service.DailyLimitPoller(
            NS(user=NS(id=99), get_user=lambda _: user)
        )

    async def check(self, poller, played_minutes, times=1):
        start = NOW - timedelta(minutes=played_minutes)
        row = NS(
            discord_user_id=1, game_name="X", started_at=start,
            ended_at=NOW, source="discord",
        )
        clock = Mock(wraps=datetime)
        clock.now.return_value = NOW
        with (
            patch.object(limit_service, "datetime", clock),
            patch.object(
                limit_service, "get_sessions_between", return_value=[row]
            ),
        ):
            for _ in range(times):
                await poller.check_user(1, 120)

    async def test_warns_once(self):
        await self.check(self.make(), 125, times=3)
        self.send.assert_awaited_once()
        self.assertIn("2h 0m", self.send.await_args.args[0])

    async def test_under_limit_is_silent(self):
        await self.check(self.make(), 119)
        self.send.assert_not_awaited()

    async def test_no_repeat_after_restart(self):
        poller = self.make()
        await self.check(poller, 125)
        sent = NS(author=NS(id=99), content=self.send.await_args.args[0])
        await self.check(self.make([sent]), 130)
        self.send.assert_not_awaited()

    async def test_closed_dms_do_not_retry(self):
        await self.check(self.make(forbidden=True), 125, times=3)
        self.send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
