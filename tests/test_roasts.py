import importlib.util
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

# Set before project imports: tests must never use the real database or API.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["OPENAI_API_KEY"] = "test"
os.environ["BOT_TIMEZONE"] = "Europe/Bucharest"

import discord
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from commands.overall_gaming import strikes, top
from commands.roast.commands import RoastCommand
from database import models
from database.database import Base, SessionLocal, engine
from database.repositories import roast_repository as repo
from database.repositories.game_session_repository import ensure_user
from database.repositories.user_repository import set_daily_gaming_limit
from events import everyone_roast, session_roast
from services import (
    milestone_service,
    recap_service,
    roast_facts,
    roast_service,
    roaster,
    session_sync_service,
    steam_live,
    steam_service,
    weekly_service,
)

UTC = timezone.utc
NOW = datetime(2026, 1, 5, 18, tzinfo=UTC)  # 20:00 in Romania


class Member:
    bot = False

    def __init__(self, user_id, game="PUBG"):
        self.id = user_id
        self.name = self.display_name = f"user{user_id}"
        self.mention = f"<@{user_id}>"
        self.activities = (
            [NS(type=discord.ActivityType.playing, name=game)] if game else []
        )


class RoastTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        Base.metadata.create_all(engine)
        self.addCleanup(Base.metadata.drop_all, engine)
        self.write = Mock(side_effect=lambda **kwargs: f"joke {self.write.call_count}")
        patcher = patch.object(roaster, "write_roast", self.write)
        patcher.start()
        self.addCleanup(patcher.stop)

    def play(self, user_id, minutes, end=NOW, game="PUBG"):
        ensure_user(user_id, f"user{user_id}", None)
        with SessionLocal() as session:
            session.add(
                models.GameSession(
                    discord_user_id=user_id,
                    game_name=game,
                    started_at=end - timedelta(minutes=minutes),
                    ended_at=end,
                    duration_seconds=minutes * 60,
                )
            )
            session.commit()

    def bot(self, *members):
        guild = NS(
            members=members,
            get_member={m.id: m for m in members}.get,
        )
        self.send = AsyncMock()
        channel = NS(guild=guild, send=self.send)
        return NS(get_channel=lambda _: channel)

    async def run_check(self, module, poller, now=NOW):
        clock = Mock(wraps=datetime)
        clock.now.return_value = now

        # SQLite drops timezones, PostgreSQL does not.
        def aware(function):
            def wrapper(*args):
                rows = function(*args)
                for row in rows:
                    row.started_at = row.started_at.replace(tzinfo=UTC)
                    row.ended_at = row.ended_at.replace(tzinfo=UTC)
                return rows
            return wrapper

        with (
            patch.object(module, "datetime", clock),
            patch.object(
                roast_facts,
                "get_sessions_between",
                aware(roast_facts.get_sessions_between),
            ),
            patch.object(
                recap_service,
                "get_all_sessions_between",
                aware(recap_service.get_all_sessions_between),
            ),
        ):
            await poller.check()

    def pinged(self, call=-1):
        # Merged with the bot-wide default, as discord.py does when sending.
        allowed = discord.AllowedMentions.none().merge(
            self.send.await_args_list[call].kwargs["allowed_mentions"]
        )
        sent = allowed.to_dict()
        self.assertEqual(sent["parse"], [])
        return sent["users"]

    def facts(self, call=-1):
        return "\n".join(self.write.call_args_list[call].kwargs["facts"])


class MilestoneTests(RoastTest):
    def poller(self, *members):
        return milestone_service.MilestonePoller(self.bot(*members), 1)

    async def check(self, poller):
        await self.run_check(milestone_service, poller)

    async def test_one_hour_is_announced_once_even_after_restart(self):
        self.play(1, 61)
        member = Member(1)
        poller = self.poller(member)
        await self.check(poller)
        await self.check(poller)
        self.send.assert_awaited_once()
        self.assertIn("<@1>", self.send.await_args.args[0])
        self.assertEqual(self.pinged(), [1])
        self.assertIn("1h 1m", self.send.await_args.args[0])

        await self.check(self.poller(member))
        self.send.assert_not_awaited()

    async def test_only_the_highest_milestone_is_sent(self):
        self.play(1, 300)
        await self.check(self.poller(Member(1)))
        self.send.assert_awaited_once()
        self.assertIn("4h", self.write.call_args.kwargs["task"])

    async def test_silent_cases(self):
        self.play(1, 59)
        self.play(2, 90)
        self.play(3, 90)
        repo.set_roast_level(2, "off")
        # Under an hour, opted out, and no longer playing.
        await self.check(self.poller(Member(1), Member(2), Member(3, None)))
        self.send.assert_not_awaited()

    async def test_friends_share_a_message_at_the_softest_level(self):
        self.play(1, 61)
        self.play(2, 55)
        self.play(3, 61, game="Dota 2")
        repo.set_roast_level(1, "brutal")
        repo.set_roast_level(2, "soft")
        poller = self.poller(Member(1), Member(2), Member(3, "Dota 2"))
        await self.check(poller)
        self.assertEqual(self.send.await_count, 2)
        first = self.send.await_args_list[0].args[0]
        self.assertIn("<@1>", first)
        self.assertIn("<@2>", first)
        self.assertEqual(self.pinged(0), [1, 2])
        self.assertEqual(self.write.call_args_list[0].kwargs["level"], "soft")

        self.play(2, 10, end=NOW - timedelta(hours=3))
        await self.check(poller)
        self.assertEqual(self.send.await_count, 2)

    async def test_openai_failure_sends_fallback(self):
        self.play(1, 61)
        self.write.side_effect = RuntimeError("openai")
        await self.check(self.poller(Member(1)))
        self.assertIn("caiet", self.send.await_args.args[0])
        self.assertEqual(repo.get_recent_roasts([1]), [])


class ShameTests(RoastTest):
    def setUp(self):
        super().setUp()
        repo.set_roast_level(1, "shame")
        self.member = Member(1)
        self.guild_bot = self.bot(self.member)
        self.poller = milestone_service.MilestonePoller(self.guild_bot, 1)

    async def check(self, game="PUBG"):
        self.member.activities = Member(1, game).activities
        await self.run_check(milestone_service, self.poller)

    async def test_first_game_of_the_day_is_called_out_once(self):
        await self.check(None)
        await self.check()
        self.send.assert_awaited_once()
        self.assertIn("<@1>", self.send.await_args.args[0])
        self.assertEqual(self.pinged(), [1])
        self.assertIn("Joc deschis acum: PUBG", self.facts())
        self.assertIn("săptămâna asta", self.facts())

        await self.check(None)
        await self.check()
        self.send.assert_awaited_once()

    async def test_restart_while_playing_is_not_a_new_game(self):
        await self.check()
        self.send.assert_not_awaited()

    async def test_every_hour_is_announced(self):
        for hours in (1, 2, 3, 5):
            with SessionLocal() as session:
                session.query(models.GameSession).delete()
                session.commit()
            self.play(1, hours * 60 + 1)
            await self.check()
            await self.check()
        self.assertEqual(self.send.await_count, 4)
        self.assertIn("5h", self.write.call_args.kwargs["task"])
        self.assertEqual(self.write.call_args.kwargs["level"], "shame")

    async def test_other_levels_are_not_called_out_on_start(self):
        repo.set_roast_level(1, "brutal")
        await self.check(None)
        await self.check()
        self.send.assert_not_awaited()

    def test_personal_facts_are_always_used(self):
        recent = [("personal", "x")] * 3
        for _ in range(30):
            name, _ = roaster.pick_angle(set(), recent, True, "shame")
            self.assertEqual(name, "personal")

    def test_shame_never_spreads_to_a_group(self):
        self.assertEqual(roaster.softest_level(["shame", "normal"]), "normal")


class SteamLiveTests(RoastTest):
    def setUp(self):
        super().setUp()
        self.addCleanup(steam_live.reset)
        steam_live.enable()
        self.member = Member(1, None)
        self.poller = milestone_service.MilestonePoller(
            self.bot(self.member), 1
        )

    async def check(self):
        await self.run_check(milestone_service, self.poller)

    def age(self, minutes):
        steam_live._updated_at -= timedelta(minutes=minutes)

    async def test_milestone_for_a_game_only_steam_shows(self):
        self.play(1, 61)
        steam_live.set_playing({})
        await self.check()
        self.send.assert_not_awaited()
        steam_live.set_playing({1: "PUBG"})
        await self.check()
        self.send.assert_awaited_once()
        self.assertIn("CHIAR ACUM", self.write.call_args.kwargs["task"])

    async def test_shame_start_waits_for_the_first_steam_answer(self):
        repo.set_roast_level(1, "shame")
        await self.check()
        steam_live.set_playing({1: "PUBG"})
        await self.check()
        self.send.assert_not_awaited()
        steam_live.set_playing({})
        await self.check()
        steam_live.set_playing({1: "PUBG"})
        await self.check()
        self.send.assert_awaited_once()
        self.assertIn("Joc deschis acum: PUBG", self.facts())

    async def test_new_playtime_block_counts_when_status_is_hidden(self):
        repo.set_roast_level(1, "shame")
        self.play(1, 61)
        steam_live.set_playing({})
        await self.check()
        steam_live.add_block(1, "PUBG")
        await self.check()
        # One milestone, and no claim that the game was just opened.
        self.send.assert_awaited_once()
        self.assertIn("tocmai a terminat", self.write.call_args.kwargs["task"])
        steam_live._blocks[1] = (
            "PUBG", datetime.now(UTC) - timedelta(minutes=7)
        )
        self.assertEqual(steam_live.get_block_games(1), set())

    def test_same_game_is_not_added_twice_and_old_answers_expire(self):
        steam_live.set_playing({1: "Counter-Strike 2"})
        self.assertEqual(steam_live.add_live_game(1, {"counter-strike 2"}),
                         {"counter-strike 2"})
        self.assertEqual(steam_live.add_live_game(1, {"X"}),
                         {"X", "Counter-Strike 2"})
        self.age(6)
        self.assertEqual(steam_live.add_live_game(1, set()), set())
        self.assertFalse(steam_live.is_ready())

    def test_live_steam_game_gets_a_session(self):
        steam_live.set_playing({1: "PUBG"})
        client = NS(guilds=[NS(members=[self.member])])
        session_sync_service.SessionSyncPoller(client).sync()
        with SessionLocal() as session:
            row, = session.query(models.GameSession).all()
            self.assertEqual((row.discord_user_id, row.game_name), (1, "PUBG"))
            self.assertIsNone(row.ended_at)

    async def test_poller_survives_failures_and_maps_users(self):
        poller = steam_service.SteamLivePoller(
            None, steam_service.SteamConfig("k")
        )
        users = [{"discord_user_id": 1, "username": "a", "steam_id": "9"}]
        current = AsyncMock(side_effect=[{"9": "PUBG"}, RuntimeError("x")])
        with (
            patch.object(steam_service, "get_users_with_steam_id", return_value=users),
            patch.object(steam_service, "get_current_games", current),
        ):
            await poller.poll.coro(poller)
            await poller.poll.coro(poller)
        self.assertEqual(steam_live.add_live_game(1, set()), {"PUBG"})


class RecapTests(RoastTest):
    MORNING = datetime(2026, 1, 6, 8, 5, tzinfo=UTC)  # 10:05 in Romania

    async def check(self, poller, now=MORNING):
        await self.run_check(recap_service, poller, now)

    async def test_recap(self):
        # 23:00 to 03:00 local belongs to yesterday.
        self.play(1, 240, end=datetime(2026, 1, 6, 1, tzinfo=UTC))
        self.play(2, 20)
        self.play(3, 120)
        repo.set_roast_level(3, "off")
        members = [Member(1, None), Member(2, None), Member(3, None)]

        poller = recap_service.RecapPoller(self.bot(*members), 1)
        await self.check(poller, self.MORNING - timedelta(hours=1))
        self.send.assert_not_awaited()

        await self.check(poller)
        await self.check(poller)
        self.send.assert_awaited_once()
        embed = self.send.await_args.kwargs["embed"]
        self.assertEqual([f.name for f in embed.fields], ["user1 — 4h 0m"])
        self.assertEqual(self.send.await_args.args[0], "<@1>")
        self.assertEqual(self.pinged(), [1])
        self.assertIn("Calcul gata făcut", self.facts())
        self.assertIn("miezul nopții", self.facts())

        restarted = recap_service.RecapPoller(self.bot(*members), 1)
        await self.check(restarted)
        self.send.assert_not_awaited()

    async def test_full_recap_fits_in_an_embed(self):
        self.write.side_effect = lambda **_: "x" * roast_service.MAX_ROAST_LENGTH
        members = []
        for user_id in range(1, 21):
            self.play(user_id, 60 + user_id)
            member = Member(user_id, None)
            member.display_name = "n" * 32
            members.append(member)
        await self.check(recap_service.RecapPoller(self.bot(*members), 1))
        embed = self.send.await_args.kwargs["embed"]
        self.assertEqual(len(embed.fields), 6)
        self.assertLessEqual(len(embed), 6000)
        self.assertTrue(all(len(f.value) <= 1024 for f in embed.fields))


class WeeklyTests(RoastTest):
    MONDAY = datetime(2026, 1, 12, 10, 5, tzinfo=UTC)  # 12:05 in Romania

    def setUp(self):
        super().setUp()
        self.members = {}
        for user_id in (1, 2, 3):
            member = Member(user_id, None)
            member.display_avatar = NS(url="https://example.com/a.png")
            member.roles = []
            member.add_roles = AsyncMock(
                side_effect=lambda role, m=member: (
                    m.roles.append(role), role.members.append(m)
                )
            )
            member.remove_roles = AsyncMock(
                side_effect=lambda role, m=member: (
                    m.roles.remove(role), role.members.remove(m)
                )
            )
            self.members[user_id] = member
        self.permissions = NS(manage_roles=True)
        self.guild = NS(
            roles=[], get_member=self.members.get,
            me=NS(guild_permissions=self.permissions),
        )
        self.guild.create_role = AsyncMock(side_effect=self.create_role)
        self.send = AsyncMock()
        channel = NS(guild=self.guild, send=self.send)
        self.client = NS(get_channel=lambda _: channel)

    def create_role(self, name, **_):
        role = NS(name=name, members=[])
        self.guild.roles.append(role)
        return role

    async def check(self, now=MONDAY, poller=None):
        fetch = weekly_service.get_all_sessions_between

        def aware(*args):
            rows = fetch(*args)
            for row in rows:
                row.started_at = row.started_at.replace(tzinfo=UTC)
                row.ended_at = row.ended_at.replace(tzinfo=UTC)
            return rows

        clock = Mock(wraps=datetime)
        clock.now.return_value = now
        poller = poller or weekly_service.WeeklyPoller(self.client, 1)
        with (
            patch.object(weekly_service, "datetime", clock),
            patch.object(weekly_service, "get_all_sessions_between", aware),
        ):
            await poller.check()
        return poller

    def holders(self):
        return [m.id for role in self.guild.roles for m in role.members]

    async def test_role_moves_and_strikes_add_up(self):
        week = timedelta(days=7)
        self.play(1, 120, end=self.MONDAY - timedelta(days=3))
        self.play(2, 60, end=self.MONDAY - timedelta(days=3))
        # This week does not count yet.
        self.play(2, 300, end=self.MONDAY)

        await self.check(self.MONDAY - timedelta(minutes=10))
        self.send.assert_not_awaited()

        poller = await self.check()
        await self.check(poller=poller)
        await self.check()
        self.send.assert_awaited_once()
        self.assertEqual(self.holders(), [1])
        self.assertEqual(self.pinged(), [1])
        self.assertEqual(self.send.await_args.args[0], "<@1>")
        self.assertIn(
            "Strike 1", self.send.await_args.kwargs["embed"].description
        )

        # The same poller keeps running into the next weeks.
        await self.check(self.MONDAY + week, poller)
        self.assertEqual(self.holders(), [2])
        self.play(1, 60, end=self.MONDAY + week + timedelta(days=1))
        await self.check(self.MONDAY + 2 * week, poller)
        self.assertEqual(self.holders(), [1])
        self.assertEqual(repo.count_strikes(), {1: 2, 2: 1})
        self.assertIn("2 ori", self.facts())
        self.guild.create_role.assert_awaited_once()

        interaction = NS(response=AsyncMock())
        await strikes.handle_strikes(interaction)
        embed = interaction.response.send_message.await_args.kwargs["embed"]
        self.assertEqual(
            embed.description.split("\n"),
            ["👑 <@1> · **2** ❌❌", "▫️ <@2> · **1** ❌"],
        )

    async def test_opted_out_player_is_skipped(self):
        self.play(1, 120, end=self.MONDAY - timedelta(days=3))
        self.play(2, 60, end=self.MONDAY - timedelta(days=3))
        repo.set_roast_level(1, "off")
        poller = await self.check()
        self.assertEqual(self.holders(), [2])

        repo.set_roast_level(2, "off")
        await self.check(poller=poller)
        self.assertEqual(self.holders(), [])

    async def test_role_is_given_once_permission_is_granted(self):
        self.play(1, 60, end=self.MONDAY - timedelta(days=3))
        self.permissions.manage_roles = False
        poller = await self.check()
        embed = self.send.await_args.kwargs["embed"]
        self.assertIn("Manage Roles", embed.footer.text)
        self.assertEqual(self.holders(), [])

        self.permissions.manage_roles = True
        await self.check(self.MONDAY + timedelta(days=4), poller)
        self.assertEqual(self.holders(), [1])
        self.send.assert_awaited_once()

    async def test_role_above_the_bot_is_reported(self):
        self.play(1, 60, end=self.MONDAY - timedelta(days=3))
        self.members[1].add_roles.side_effect = discord.Forbidden(
            NS(status=403, reason="x"), "x"
        )
        await self.check()
        embed = self.send.await_args.kwargs["embed"]
        self.assertIn("deasupra", embed.footer.text)

    async def test_late_start_and_empty_week_do_nothing(self):
        self.play(1, 60, end=self.MONDAY - timedelta(days=3))
        await self.check(self.MONDAY + timedelta(days=2))
        await self.check(self.MONDAY + timedelta(days=21))
        self.send.assert_not_awaited()
        self.assertEqual(repo.count_strikes(), {})


class FactTests(RoastTest):
    def test_goal_maths_and_romanian_counting(self):
        self.assertEqual(roast_facts.time_to_goal(5500, 4), "4 ani")
        self.assertEqual(roast_facts.time_to_goal(5500, 0.5), "30 de ani")
        self.assertEqual(roast_facts.time_to_goal(30, 1.5), "20 de zile")
        self.assertEqual(roast_facts.time_to_goal(30, 24), "o zi")
        self.assertEqual(roast_facts.ro_count(101, "x", "zile"), "101 zile")
        self.assertEqual(roast_facts.ro_count(119, "x", "zile"), "119 zile")

    async def test_facts_unlock_matching_angles(self):
        for days in range(4):
            self.play(1, 61, end=NOW - timedelta(days=days))
        set_daily_gaming_limit(discord_user_id=1, minutes=30)
        poller = milestone_service.MilestonePoller(self.bot(Member(1)), 1)
        with patch.object(roaster, "pick_angle", wraps=roaster.pick_angle) as pick:
            await self.run_check(milestone_service, poller)
        self.assertEqual(
            pick.call_args.args[0], {"compare", "streak", "limit"}
        )
        self.assertIn("Zile la rând cu gaming: 4 zile", self.facts())


class RoasterTests(RoastTest):
    async def make(self, user_ids=(1,)):
        return await roaster.create_roast(
            kind="top", task="t", facts=["f"], players={i: f"user{i}" for i in user_ids},
            level="normal", fallback="fallback",
        )

    async def test_recent_jokes_are_passed_on_and_angles_vary(self):
        for _ in range(12):
            await self.make()
        previous = self.write.call_args.kwargs["previous"]
        self.assertEqual(previous[0], "joke 11")
        self.assertEqual(len(previous), 6)
        angles = [angle for angle, _ in repo.get_recent_roasts([1], 12)]
        regular = [a for a in angles if a != "compliment"]
        for first, second in zip(regular, regular[1:]):
            self.assertNotEqual(first, second)

    async def test_group_joke_is_remembered_once(self):
        await self.make((1, 2))
        self.assertEqual(len(repo.get_recent_roasts([1, 2])), 1)

    def test_prompt_contains_everything(self):
        with patch.object(roast_service, "client") as client:
            client.responses.create.return_value.output_text = " ok "
            text = roast_service.write_roast(
                task="TASK", facts=["FACT"], level="soft",
                angle="ANGLE", previous=["OLD"],
            )
            sent = client.responses.create.call_args.kwargs
            client.responses.create.return_value.output_text = " "
            with self.assertRaises(ValueError):
                roast_service.write_roast(
                    task="t", facts=[], level="soft", angle="a", previous=[]
                )
        self.assertEqual(text, "ok")
        self.assertIn("Vasile Barmanul", sent["instructions"])
        for part in ("TASK", "- FACT", "Blând", "ANGLE", "- OLD"):
            self.assertIn(part, sent["input"])


class TagTests(RoastTest):
    async def test_session_roast_tags_each_player_once(self):
        sessions = [
            {
                "user_id": user_id, "username": "a", "game_name": "X",
                "duration_seconds": 60, "channel_id": 1,
            }
            for user_id in (1, 1, 2)
        ]
        await session_roast._send_roast(self.bot(), sessions)
        self.assertIn("<@1> <@2>", self.send.await_args.args[0])
        self.assertEqual(self.pinged(), [1, 2])

    async def test_everyone_roast_tags_the_author(self):
        message = NS(
            author=NS(id=77, bot=False, display_name="a"),
            channel=NS(id=everyone_roast.WATCH_CHANNEL_ID),
            content="@everyone hi", reply=AsyncMock(),
        )
        self.addCleanup(everyone_roast.cooldowns.clear)
        with patch.object(everyone_roast.time, "monotonic", return_value=1e6):
            await everyone_roast.EveryoneRoastListener(None).on_message(message)
        self.assertTrue(message.reply.await_args.kwargs["mention_author"])

    async def test_everyone_roast_uses_playtime(self):
        self.play(1, 90, game="Dota 2")
        self.play(1, 120, end=NOW - timedelta(minutes=600))
        message = NS(
            author=NS(id=1, bot=False, display_name="a"),
            channel=NS(id=everyone_roast.WATCH_CHANNEL_ID),
            content="@everyone hai la Dota", reply=AsyncMock(),
        )
        self.addCleanup(everyone_roast.cooldowns.clear)
        listener = everyone_roast.EveryoneRoastListener(None)
        with patch.object(everyone_roast.time, "monotonic", return_value=1e6):
            await self.run_check(
                everyone_roast, NS(check=lambda: listener.on_message(message))
            )
        self.assertIn("Timp jucat: 3h 30m", self.facts())
        self.assertIn("săptămâna asta: 3h 30m", self.facts())
        self.assertIn("hai la Dota", self.facts())

        # Playtime cannot be read, the joke is still sent.
        everyone_roast.cooldowns.clear()
        with (
            patch.object(everyone_roast.time, "monotonic", return_value=1e6),
            patch.object(
                everyone_roast, "build_player_facts", side_effect=RuntimeError
            ),
        ):
            await listener.on_message(message)
        self.assertEqual(message.reply.await_count, 2)
        self.assertIn("Nume: a", self.facts())

    async def test_top_tags_the_winner(self):
        now = datetime.now(UTC)
        row = NS(
            discord_user_id=9, game_name="X", source="discord",
            started_at=now - timedelta(minutes=5), ended_at=now,
        )
        interaction = NS(guild=None, response=AsyncMock(), followup=AsyncMock())
        with patch.object(top, "get_all_sessions_between", return_value=[row]):
            await top.handle_top(interaction, "month")
        self.send = interaction.followup.send
        self.assertEqual(self.send.await_args.args[0], "<@9>")
        self.assertEqual(self.pinged(), [9])


class TopCardTests(RoastTest):
    async def test_card(self):
        now = datetime.now(UTC)
        rows = [
            NS(
                discord_user_id=user_id, game_name=game, source="discord",
                started_at=now - timedelta(minutes=start),
                ended_at=now - timedelta(minutes=end),
            )
            for user_id, game, start, end in [
                (1, "Dota 2", 60, 15), (1, "PUBG", 15, 0),
                (2, "PUBG", 30, 0), (3, "X", 1, 0), (4, "Y", 1, 0),
            ]
        ]
        members = {i: Member(i) for i in (1, 2, 3)}
        for member in members.values():
            member.display_avatar = NS(url="https://example.com/a.png")
        interaction = NS(
            guild=NS(get_member=members.get),
            response=AsyncMock(), followup=AsyncMock(),
        )
        self.write.side_effect = lambda **_: "Ai 1.5 ore, nu? Șterge jocul. Gata!"
        start = now - timedelta(hours=2)
        with (
            patch.object(top, "get_all_sessions_between", return_value=rows),
            patch.object(
                top, "get_period",
                return_value=(start, now + timedelta(minutes=1), "This Month"),
            ),
        ):
            await top.handle_top(interaction, "month")
        embed = interaction.followup.send.await_args.kwargs["embed"]
        entries = embed.description.split("\n\n")
        self.assertEqual(len(entries), 4)
        self.assertEqual(
            entries[0], f"🥇 **user1** · 1h 0m\n`{'█' * 12}` Dota 2"
        )
        self.assertIn(f"`{'█' * 6}{'░' * 6}` PUBG", entries[1])
        self.assertIn(f"`█{'░' * 11}`", entries[2])
        self.assertIn("`4.` **<@4>**", entries[3])
        field, verdict = embed.fields
        self.assertTrue(field.name.endswith("Month: user1"))
        self.assertEqual(field.value, "75% Dota 2")
        self.assertEqual(
            verdict.value, "Ai 1.5 ore, nu?\n\nȘterge jocul.\n\nGata!"
        )
        self.assertEqual(embed.thumbnail.url, "https://example.com/a.png")
        self.assertIn("Total grup: 1h 32m", embed.footer.text)


class FactCommandTests(RoastTest):
    def interaction(self, user_id):
        return NS(
            user=NS(id=user_id, display_name=f"user{user_id}"),
            response=AsyncMock(),
        )

    async def call(self, command, user_id, *args):
        interaction = self.interaction(user_id)
        await command.callback(None, interaction, *args)
        sent = interaction.response.send_message.await_args
        self.assertTrue(sent.kwargs["ephemeral"])
        embed = sent.kwargs.get("embed")
        return embed.description if embed else sent.args[0]

    async def test_add_list_and_remove(self):
        target = Member(2)
        reply = await self.call(RoastCommand.fact_add, 1, target, "moare  primul")
        self.assertIn("moare primul", reply)
        await self.call(RoastCommand.fact_add, 3, target, "always late")

        # Others see only what they added, the target sees everything.
        self.assertNotIn("late", await self.call(RoastCommand.fact_list, 1, target))
        own = await self.call(RoastCommand.fact_list, 2)
        self.assertIn("moare primul", own)
        self.assertIn("always late", own)

        first, second = [f.id for f in repo.list_roast_facts(2)]
        self.assertIn("❌", await self.call(RoastCommand.fact_remove, 1, second))
        self.assertIn("✅", await self.call(RoastCommand.fact_remove, 1, first))
        self.assertIn("✅", await self.call(RoastCommand.fact_remove, 2, second))
        self.assertEqual(repo.list_roast_facts(2), [])

    async def test_add_is_refused(self):
        repo.set_roast_level(2, "off")
        self.assertIn("❌", await self.call(RoastCommand.fact_add, 1, Member(2), "abc"))
        for number in range(repo.MAX_FACTS + 1):
            reply = await self.call(
                RoastCommand.fact_add, 1, Member(3), f"fact {number}"
            )
        self.assertIn("❌", reply)
        self.assertEqual(len(repo.list_roast_facts(3)), repo.MAX_FACTS)


class PersonalRoastTests(RoastTest):
    async def make(self, players):
        await roaster.create_roast(
            kind="top", task="t", facts=["f"], players=players,
            level="normal", fallback="x",
        )
        return self.write.call_args.kwargs

    def add(self, user_id, *facts):
        for fact in facts:
            repo.add_roast_fact(user_id=user_id, added_by=9, fact=fact)

    async def test_personal_angle_is_used_but_not_twice_in_a_row(self):
        self.add(1, "A", "B", "C")
        with patch.object(roaster, "PERSONAL_CHANCE", 1):
            first = await self.make({1: "Ana"})
            second = await self.make({1: "Ana"})
        self.assertEqual(first["angle"], roaster.PERSONAL)
        self.assertEqual(len(first["facts"]), 3)
        self.assertIn("despre Ana", first["facts"][1])
        self.assertNotEqual(second["angle"], roaster.PERSONAL)

    async def test_group_gets_one_fact_each(self):
        self.add(1, "A", "B")
        self.add(2, "C", "D")
        facts = (await self.make({1: "Ana", 2: "Dan", 3: "Ion"}))["facts"]
        self.assertEqual(len(facts), 3)

    async def test_life_goal_is_always_used(self):
        self.add(1, "A", "B", "Scop: să aibă o firmă", "C")
        for _ in range(10):
            facts = (await self.make({1: "Ana"}))["facts"]
            self.assertEqual(len(facts), 3)
            self.assertEqual(
                facts[1], "Scopul în viață al lui Ana: să aibă o firmă"
            )
        self.add(2, "scop: x")
        self.assertEqual(len((await self.make({1: "A", 2: "B"}))["facts"]), 3)

    async def test_recap_uses_the_life_goal(self):
        self.add(1, "Scop: să aibă o firmă")
        for user_id in (1, 2):
            self.play(user_id, 100)
        poller = recap_service.RecapPoller(
            self.bot(Member(1, None), Member(2, None)), 1
        )
        await self.run_check(recap_service, poller, RecapTests.MORNING)
        for call in self.write.call_args_list:
            facts = "\n".join(call.kwargs["facts"])
            has_goal = "să aibă o firmă" in facts
            self.assertNotEqual(has_goal, "Calcul gata făcut" in facts)
            self.assertEqual(has_goal, "scopului" in call.kwargs["task"])
            self.assertNotIn("medic", facts)

    async def test_without_facts_nothing_changes(self):
        with patch.object(roaster, "PERSONAL_CHANCE", 1):
            sent = await self.make({1: "Ana"})
        self.assertEqual(sent["facts"], ["f"])
        self.assertNotEqual(sent["angle"], roaster.PERSONAL)


class SettingTests(RoastTest):
    async def test_commands_save_the_level(self):
        interaction = NS(user=NS(id=5), response=AsyncMock())
        await RoastCommand.off.callback(None, interaction)
        self.assertEqual(repo.get_roast_levels([5, 6]), {5: "off", 6: "normal"})
        await RoastCommand.level.callback(
            None, interaction, NS(name="Brutal", value="brutal")
        )
        self.assertEqual(repo.get_roast_levels([5]), {5: "brutal"})

    async def test_opted_out_users_are_left_alone(self):
        repo.set_roast_level(1, "off")
        session = {
            "user_id": 1, "username": "a", "game_name": "X",
            "duration_seconds": 60, "channel_id": 1,
        }
        await session_roast._send_roast(self.bot(), [session])
        self.send.assert_not_awaited()

        message = NS(
            author=NS(id=1, bot=False, display_name="a"),
            channel=NS(id=everyone_roast.WATCH_CHANNEL_ID),
            content="@everyone hi", reply=AsyncMock(),
        )
        listener = everyone_roast.EveryoneRoastListener(None)
        await listener.on_message(message)
        message.reply.assert_not_awaited()

        now = datetime.now(UTC)
        row = NS(
            discord_user_id=1, game_name="X", source="discord",
            started_at=now - timedelta(minutes=5), ended_at=now,
        )
        interaction = NS(guild=None, response=AsyncMock(), followup=AsyncMock())
        with patch.object(top, "get_all_sessions_between", return_value=[row]):
            await top.handle_top(interaction, "month")
        interaction.followup.send.assert_awaited_once()
        self.assertEqual(interaction.followup.send.await_args.args, ())
        self.write.assert_not_called()


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_roasts_work_before_the_migration(self):
        self.assertFalse(repo.roast_tables_exist())
        self.assertEqual(repo.get_roast_levels([1]), {1: "normal"})
        with patch.object(roaster, "write_roast", return_value="joke"):
            text = await roaster.create_roast(
                kind="top", task="t", facts=[], players={1: "a"},
                level="normal", fallback="fallback",
            )
        self.assertEqual(text, "joke")

    def test_migrations_match_the_models(self):
        for file_name, names in (
            ("8d1f6a2c7b30_add_roast_memory.py", {"roast_settings", "roast_logs"}),
            ("a3c5e7f91b24_add_roast_facts.py", {"roast_facts"}),
        ):
            with self.subTest(file_name):
                self.check_migration(file_name, names)

    def check_migration(self, file_name, names):
        path = Path(__file__).parent.parent / "migrations/versions" / file_name
        spec = importlib.util.spec_from_file_location("migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)

        def only_roasts(item, name, kind, reflected, compare_to):
            table = item if kind == "table" else item.table
            return table.name in names

        database = create_engine("sqlite://")
        self.addCleanup(database.dispose)
        with database.begin() as connection:
            context = MigrationContext.configure(
                connection, opts={"include_object": only_roasts}
            )
            with Operations.context(context):
                migration.upgrade()
                self.assertEqual(
                    compare_metadata(context, Base.metadata), []
                )
                migration.downgrade()


if __name__ == "__main__":
    unittest.main()
