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

from commands.overall_gaming import top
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
        self.assertIn("carnețel", self.send.await_args.args[0])
        self.assertEqual(repo.get_recent_roasts([1]), [])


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
            kind="top", task="t", facts=["f"], user_ids=list(user_ids),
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
        self.assertIn("Nea Sandu", sent["instructions"])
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
                kind="top", task="t", facts=[], user_ids=[1],
                level="normal", fallback="fallback",
            )
        self.assertEqual(text, "joke")

    def test_migration_matches_the_models(self):
        path = (
            Path(__file__).parent.parent
            / "migrations/versions/8d1f6a2c7b30_add_roast_memory.py"
        )
        spec = importlib.util.spec_from_file_location("migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)

        names = {"roast_settings", "roast_logs"}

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
