# Discord Gaming Tracker

A Discord bot that tracks playtime from Discord presence and Steam, follows
PUBG matches, and roasts people in Romanian.

## Setup

1. Install Python 3.13 and Docker.
2. Copy `.env.example` to `.env` and fill it in.
3. In the Discord developer portal, enable the Server Members, Presence and
   Message Content intents.
4. Run `.\dev.ps1`. It installs dependencies, starts PostgreSQL, runs the
   migrations and starts the bot.

## Commands

| Command | Purpose |
| --- | --- |
| `/gaming playing` | Game Discord currently detects |
| `/gaming today`, `/gaming week` | Your playtime |
| `/gaming stats` | Detailed statistics |
| `/gaming top` | Leaderboard and roast |
| `/gaming strikes` | How often each person was the weekly degenerate |
| `/gaming limit set`, `show`, `remove` | Daily limit, with a DM when you reach it |
| `/roast off`, `/roast level` | Turn roasts off or set how hard they are |
| `/roast fact add`, `list`, `remove` | True things Vasile may use about someone |
| `/steamlink` | Link a Steam account |
| `/pubg add_player`, `players`, `stats`, `leaderboard` | PUBG tracking |

## Roasts

Vasile, the barman tired of his regulars, comments after 1, 2 and 4 hours of play in
a day, when a session ends, and in a recap of the previous day at 10:00. He
remembers recent jokes so he does not repeat them.

Every Monday at 12:00, last week's top player gets the role
"Degeneratul săptămânii" and one strike. The bot creates the role by itself,
but it needs the **Manage Roles** permission.

A fact that starts with `Scop:` is what the person wants from life. It is used
in most jokes about them.

`/roast level` Shame is for people who want to play less: he calls them out on
the first game of the day and after every hour, always using their own facts.

Run `alembic upgrade head` when updating. Without it, milestone roasts and the
recap stay off, and `/roast` cannot save settings.

## Tests

```powershell
python -m unittest discover -s tests -t .
```
