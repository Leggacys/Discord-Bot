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
| `/gaming limit set`, `show`, `remove` | Daily limit, with a DM when you reach it |
| `/steamlink` | Link a Steam account |
| `/pubg add_player`, `players`, `stats`, `leaderboard` | PUBG tracking |

## Tests

```powershell
python -m unittest discover -s tests -t .
```
