import os
import re
import json
import base64
import binascii
import discord
import aiohttp
from aiohttp import web
from discord.ext import commands, tasks
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# =====================================================================
# CONFIG
# =====================================================================
load_dotenv()  # Reads the .env file (only works on your PC; on Northflank you set env vars there instead)
TOKEN = os.getenv("DISCORD_TOKEN")
# Channel names. Emojis, "│" and "-" are ignored when comparing, so renaming "⏳-aplications-queue"
# to "⏳│aplications-queue" (or similar) won't break anything. Only the words matter.
CHANNEL_NAME = "🏷️│nicknames"  # Channel where the nickname button message will be sent
QUEUE_CHANNEL_NAME = "⏳│aplications-queue"  # Channel where the queue commands work
STATS_CHANNEL_NAME = "📝│stats"  # Channel where the stats panel lives
LEMBOT_API = os.getenv("LEMBOT_API")  # Base URL of the external stats API
LEMBOT_KEY = os.getenv("LEMBOT_KEY")  # Secret key for the external stats API
WEB_API_KEY = os.getenv("WEB_API_KEY")  # Secret shared with the guild website (you invent it)
API_PORT = int(os.getenv("API_PORT", "8080"))  # Port where the bot's small API listens
TIMEZONE = ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Madrid"))  # Used for boss times and daily snapshots

# Files on the persistent volume (/data survives restarts and redeploys)
QUEUE_FILE = "/data/queue.json"            # ["name1", "name2", ...]
PANEL_FILE = "/data/panel.json"            # Which message is the live stats panel
SETTINGS_FILE = "/data/settings.json"      # Welcome text, boss times, where the boss/4v4 panels are
POWER_HISTORY_FILE = "/data/power_history.json"  # One power value per member per day
JOINS_FILE = "/data/joins.json"            # Recent people who joined the server
MOD_LOG_FILE = "/data/mod_log.json"        # Recent mutes / unmutes
TOURNAMENT_FILE = "/data/tournament.json"  # 4v4 signups and the last generated teams
BOSS_FILE = "/data/boss.json"              # Who is signed up to which boss slot
BOSS_SENT_FILE = "/data/boss_sent.json"    # Which reminders were already sent (so they're never sent twice)
GUIDES_FILE = "/data/guides.json"          # Guides shown on the website
GUIDE_IMAGES_DIR = "/data/guide_images"    # Images attached to those guides
HALL_FILE = "/data/hall_of_fame.json"      # 4v4 champions and special awards
FORMER_FILE = "/data/former_members.json"  # People who left the guild: hidden everywhere (officers can restore them)

OFFICER_ROLE_NAME = "Officer"  # People with this role (or admins) see the officers' tabs on the website

DEFAULT_SETTINGS = {
    "welcome_message": "Welcome {user}! Click the button to set your nickname:",
    "boss": {
        "slots": [
            {"id": "1", "time": "14:00"},
            {"id": "2", "time": "19:00"},
            {"id": "3", "time": "22:00"},
        ],
        "reminder_minutes": 15,
    },
    "boss_panel": None,        # {"channel_id": ..., "message_id": ...}
    "tournament_panel": None,  # {"channel_id": ..., "message_id": ...}
}

MAX_TIMEOUT = timedelta(days=28)  # Discord doesn't allow longer timeouts
TEAM_SIZE = 4
# =====================================================================


# =====================================================================
# SMALL HELPERS (files, dates, numbers)
# =====================================================================

def load_json(path, default):
    """Reads a JSON file. If it doesn't exist yet, returns a copy of 'default'."""
    if not os.path.exists(path):
        return json.loads(json.dumps(default))
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_queue():
    return load_json(QUEUE_FILE, [])


def save_queue(queue_list):
    save_json(QUEUE_FILE, queue_list)


def load_settings():
    settings = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
    # Fill in any key that's missing (e.g. settings saved by an older version of the bot)
    for key, value in DEFAULT_SETTINGS.items():
        settings.setdefault(key, json.loads(json.dumps(value)))
    return settings


def save_settings(settings):
    save_json(SETTINGS_FILE, settings)


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat() if dt else None


def parse_duration(time_str):
    unit = time_str[-1]
    amount = int(time_str[:-1])

    if unit == "s":
        return timedelta(seconds=amount)
    elif unit == "m":
        return timedelta(minutes=amount)
    elif unit == "h":
        return timedelta(hours=amount)
    elif unit == "d":
        return timedelta(days=amount)
    else:
        raise ValueError("Invalid time format")


def parse_power(value):
    """Turns what Lembot stores ("1.2m", "850k", "1.234.567", 950000...) into a number, or None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower().replace(" ", "")
    multiplier = 1
    for suffix, mult in (("b", 1e9), ("m", 1e6), ("k", 1e3)):
        if text.endswith(suffix):
            multiplier = mult
            text = text[:-1]
            break
    if text.count(".") > 1 or text.count(",") > 1:  # "1.234.567" style thousands separators
        text = text.replace(".", "").replace(",", "")
    text = text.replace(",", ".")
    try:
        return float(text) * multiplier
    except ValueError:
        return None


def fmt_power(value):
    if value is None:
        return "?"
    if value >= 1e6:
        return f"{value / 1e6:.2f}M"
    if value >= 1e3:
        return f"{value / 1e3:.1f}K"
    return str(int(value))


def field(data, key, inner):
    """Lembot returns things like {"power": {"value": "1.2m"}}; this safely gets data[key][inner]."""
    part = data.get(key) if data else None
    return part.get(inner) if part else None


def channel_key(name):
    """Keeps only letters and numbers: "⏳│aplications-queue" -> "aplicationsqueue"."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


def is_channel(channel, wanted_name):
    return channel_key(channel.name) == channel_key(wanted_name)


def find_channel(guild, wanted_name):
    for channel in guild.text_channels:
        if is_channel(channel, wanted_name):
            return channel
    return None


def is_officer_member(member):
    """Admins and people with the Officer role."""
    if member.guild_permissions.administrator:
        return True
    return any(role.name == OFFICER_ROLE_NAME for role in member.roles)


def is_mod(ctx):
    return is_officer_member(ctx.author)


def find_member_by_name(guild, name):
    """Looks for a guild member whose display name or username matches 'name' (case-insensitive)."""
    name_lower = name.lower()
    for member in guild.members:
        if member.display_name.lower() == name_lower or member.name.lower() == name_lower:
            return member
    return None


def main_guild():
    """The bot lives in one server; this returns it (or None if the bot isn't connected yet)."""
    return bot.guilds[0] if bot.guilds else None


def add_mod_log(action, member, by, minutes=None, reason=None):
    log = load_json(MOD_LOG_FILE, [])
    log.insert(0, {
        "action": action,
        "user_id": str(member.id),
        "user_name": member.display_name,
        "by": by,
        "minutes": minutes,
        "reason": reason,
        "at": iso(now_utc()),
    })
    save_json(MOD_LOG_FILE, log[:100])


# =====================================================================
# LEMBOT (stats: name, power, class, level)
# =====================================================================

async def lembot_request(method, path, json_body=None):
    """Sends a request to Lembot's API and returns the parsed JSON response.
    Raises RuntimeError with a human-readable message if Lembot returns an error."""
    url = f"{LEMBOT_API}{path}"
    headers = {"Authorization": f"Bearer {LEMBOT_KEY}"}

    async with aiohttp.ClientSession() as session:
        async with session.request(method, url, headers=headers, json=json_body) as resp:
            try:
                data = await resp.json()
            except Exception:
                data = {}

            if resp.status >= 400:
                message = data.get("message", f"HTTP {resp.status}")
                raise RuntimeError(message)

            return data


async def lembot_get_members():
    """Lembot's members, minus anyone who left the guild (marked as former, or no longer in the Discord server).
    Lembot itself can't delete people, so we hide them here, in one place, for the whole bot and website."""
    data = await lembot_request("GET", "/v1/members")
    members = data.get("members", [])
    former = load_json(FORMER_FILE, {})
    guild = main_guild()
    trust_server_list = member_list_ready(guild)
    return [m for m in members
            if str(m["userId"]) not in former
            and (not trust_server_list or guild.get_member(int(m["userId"])) is not None)]


# =====================================================================
# PEOPLE WHO LEFT THE GUILD
# =====================================================================

def member_list_ready(guild):
    """True when the bot has the full member list. Until then, "not found" could just mean "not loaded yet",
    so nobody is treated as gone (this avoids wiping everyone right after a restart)."""
    return guild is not None and guild.chunked and len(guild.members) >= 5


def purge_member_data(user_id):
    """Deletes someone from every file the bot keeps: boss slot, 4v4 (sign-up, teams, invites), power history.
    The applications queue and the Hall of fame are kept (the queue uses in-game names; the Hall is history).
    Returns the list of places they were removed from."""
    user_id = str(user_id)
    removed = []

    boss = load_json(BOSS_FILE, {})
    if boss.pop(user_id, None) is not None:
        save_json(BOSS_FILE, boss)
        removed.append("boss")

    data = load_tournament()
    involved = (any(s["id"] == user_id for s in data["signups"])
                or any(user_id in t["members"] or user_id in t["invites"] for t in data["custom_teams"])
                or any(user_id in team for team in data["teams"]) or user_id in data["reserves"])
    if involved:
        remove_from_tournament(data, user_id)
        save_json(TOURNAMENT_FILE, data)
        removed.append("4v4")

    history = load_json(POWER_HISTORY_FILE, {})
    if history.pop(user_id, None) is not None:
        save_json(POWER_HISTORY_FILE, history)
        removed.append("power history")

    return removed


def mark_former(user_id, name, reason, by):
    former = load_json(FORMER_FILE, {})
    former[str(user_id)] = {"name": name, "reason": reason, "by": by, "at": iso(now_utc())}
    save_json(FORMER_FILE, former)
    return purge_member_data(user_id)


async def refresh_all_panels():
    await refresh_boss_panel()
    await refresh_tournament_panel()
    await update_panel_message(bot)


def gone_user_ids(guild):
    """Everyone the bot still has data about who left the server or was marked as a former member."""
    former = set(load_json(FORMER_FILE, {}))
    tracked = set(load_json(BOSS_FILE, {})) | set(load_json(POWER_HISTORY_FILE, {}))
    t = load_tournament()
    tracked |= {s["id"] for s in t["signups"]} | {uid for team in t["teams"] for uid in team} | set(t["reserves"])
    tracked |= {uid for team in t["custom_teams"] for uid in team["members"] + team["invites"]}
    gone = {uid for uid in tracked if uid in former}
    if member_list_ready(guild):
        gone |= {uid for uid in tracked if guild.get_member(int(uid)) is None}
    return gone, tracked


async def cleanup_gone_members(reason):
    """Removes from the bot's files everyone who isn't in the server anymore. Returns (count, skipped_text)."""
    guild = main_guild()
    if not member_list_ready(guild):
        return 0, "the member list isn't loaded yet, try again in a minute"
    gone, tracked = gone_user_ids(guild)
    # Safety net: if more than half of everyone would disappear, something is wrong (Discord hiccup) -> do nothing
    if tracked and len(gone) > len(tracked) / 2 and len(gone) > 5:
        print(f"⚠️ Cleanup skipped: it would remove {len(gone)} of {len(tracked)} people, that looks wrong.")
        return 0, f"it would remove {len(gone)} of {len(tracked)} people, which looks like an error"
    for uid in gone:
        purge_member_data(uid)
    if gone:
        print(f"🧹 Cleanup ({reason}): removed data of {len(gone)} people who left.")
        await refresh_all_panels()
    return len(gone), None


async def lembot_by_user():
    """Returns ({discord_id: lembot_member}, error_text_or_None)."""
    try:
        members = await lembot_get_members()
    except Exception as e:  # Lembot down, wrong URL, etc.: the website still works, just without stats
        return {}, str(e)
    return {str(m["userId"]): m for m in members}, None


def build_stats_embed(members):
    embed = discord.Embed(title="📝 Guild Stats", color=discord.Color.blurple())

    if not members:
        embed.description = "Click a button below to update your own stats.\n\nNo stats yet — be the first to add yours!"
        return embed

    sorted_members = sorted(members, key=lambda m: parse_power(field(m, "power", "value")) or 0, reverse=True)

    lines = []
    for m in sorted_members:
        display_name = field(m, "gameName", "value") or m.get("name", "Unknown")
        power = field(m, "power", "value") or "-"
        char_class = field(m, "class", "name") or "-"
        level = field(m, "level", "value") or "-"
        lines.append(f"**{display_name}** (<@{m['userId']}>) — Power: {power} | Class: {char_class} | Level: {level}")

    full_text = "\n".join(lines)
    if len(full_text) > 4000:
        full_text = full_text[:4000] + "\n… (list truncated)"

    embed.description = "Click a button below to update your own stats.\n\n" + full_text
    return embed


def record_power_snapshot(members):
    """Saves today's power for every member (one point per day; a later update the same day replaces it)."""
    history = load_json(POWER_HISTORY_FILE, {})
    today = datetime.now(TIMEZONE).date().isoformat()

    for m in members:
        power = parse_power(field(m, "power", "value"))
        if power is None:
            continue
        user_id = str(m["userId"])
        entry = history.setdefault(user_id, {"name": "", "points": []})
        entry["name"] = field(m, "gameName", "value") or m.get("name") or entry["name"]
        points = entry["points"]
        if points and points[-1][0] == today:
            points[-1][1] = power
        else:
            points.append([today, power])
        entry["points"] = points[-365:]  # keep one year

    save_json(POWER_HISTORY_FILE, history)


async def update_panel_message(client):
    """Refreshes the stats panel with fresh Lembot data (and records today's power history)."""
    try:
        members = await lembot_get_members()
    except RuntimeError as e:
        print(f"⚠️ Couldn't refresh panel, Lembot error: {e}")
        return

    record_power_snapshot(members)

    info = load_json(PANEL_FILE, None)
    if info is None:
        return
    channel = client.get_channel(info["channel_id"])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(info["message_id"])
        await message.edit(embed=build_stats_embed(members))
    except discord.NotFound:
        pass  # The panel message was deleted; !setuppanel needs to be run again


# =====================================================================
# BOSS (3 fixed daily slots + automatic reminders)
# =====================================================================

def boss_slots():
    return load_settings()["boss"]["slots"]


def next_slot_start(time_text):
    """The next moment (today or tomorrow) when a slot like "19:00" starts, in the bot's timezone."""
    hour, minute = [int(x) for x in time_text.split(":")]
    now = datetime.now(TIMEZONE)
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    return start


def build_boss_embed():
    signups = load_json(BOSS_FILE, {})
    settings = load_settings()["boss"]
    embed = discord.Embed(
        title="🐉 Guild Boss — pick your time",
        description=(
            "Click the time you'll join. You can only be in one slot; click another to change.\n"
            f"I'll ping you **{settings['reminder_minutes']} minutes** before it starts.\n"
            "Times are shown in your own time zone."
        ),
        color=discord.Color.gold(),
    )
    for i, slot in enumerate(settings["slots"], start=1):
        people = [f"<@{uid}>" for uid, sid in signups.items() if sid == slot["id"]]
        start = next_slot_start(slot["time"])
        value = ", ".join(people) if people else "Nobody yet"
        if len(value) > 1000:
            value = value[:1000] + "…"
        embed.add_field(
            name=f"Slot {i} — <t:{int(start.timestamp())}:t> ({len(people)})",
            value=value,
            inline=False,
        )
    return embed


class BossView(discord.ui.View):
    """Buttons are built from the current slot times. custom_ids stay the same so they survive restarts."""

    def __init__(self):
        super().__init__(timeout=None)
        for i, slot in enumerate(boss_slots(), start=1):
            button = discord.ui.Button(
                label=f"Slot {i} · {slot['time']}",
                style=discord.ButtonStyle.primary,
                custom_id=f"boss_slot_{slot['id']}",
            )
            button.callback = self.make_join_callback(slot)
            self.add_item(button)

        leave = discord.ui.Button(label="Leave", style=discord.ButtonStyle.secondary, custom_id="boss_leave")
        leave.callback = self.leave
        self.add_item(leave)

    def make_join_callback(self, slot):
        async def callback(interaction: discord.Interaction):
            signups = load_json(BOSS_FILE, {})
            signups[str(interaction.user.id)] = slot["id"]
            save_json(BOSS_FILE, signups)
            # Look the time up again: officers may have changed it from the website since the button was made
            current = next((s for s in boss_slots() if s["id"] == slot["id"]), slot)
            start = next_slot_start(current["time"])
            await interaction.response.send_message(
                f"✅ You're in the <t:{int(start.timestamp())}:t> boss slot. I'll remind you before it starts.",
                ephemeral=True,
            )
            await refresh_boss_panel()
        return callback

    async def leave(self, interaction: discord.Interaction):
        signups = load_json(BOSS_FILE, {})
        removed = signups.pop(str(interaction.user.id), None)
        save_json(BOSS_FILE, signups)
        text = "You've left the boss schedule." if removed else "You weren't signed up."
        await interaction.response.send_message(text, ephemeral=True)
        await refresh_boss_panel()


async def refresh_boss_panel():
    info = load_settings().get("boss_panel")
    if not info:
        return
    channel = bot.get_channel(info["channel_id"])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(info["message_id"])
        await message.edit(embed=build_boss_embed(), view=BossView())
    except discord.NotFound:
        pass


@tasks.loop(minutes=1)
async def boss_reminder_loop():
    settings = load_settings()
    panel = settings.get("boss_panel")
    if not panel:
        return
    channel = bot.get_channel(panel["channel_id"])
    if channel is None:
        return

    signups = load_json(BOSS_FILE, {})
    sent = load_json(BOSS_SENT_FILE, [])
    now = datetime.now(TIMEZONE)
    minutes_before = settings["boss"]["reminder_minutes"]

    for slot in settings["boss"]["slots"]:
        hour, minute = [int(x) for x in slot["time"].split(":")]
        today_start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        for start in (today_start, today_start + timedelta(days=1)):  # handles slots right after midnight
            remind_at = start - timedelta(minutes=minutes_before)
            key = f"{slot['id']}@{start.isoformat()}"
            if remind_at <= now < remind_at + timedelta(minutes=5) and key not in sent:
                people = [f"<@{uid}>" for uid, sid in signups.items() if sid == slot["id"]]
                if people:
                    try:
                        await channel.send(
                            f"⏰ **Guild boss starts <t:{int(start.timestamp())}:R>!** " + " ".join(people)
                        )
                    except discord.HTTPException as e:
                        print(f"⚠️ Couldn't send boss reminder: {e}")
                sent.append(key)

    save_json(BOSS_SENT_FILE, sent[-50:])


@boss_reminder_loop.before_loop
async def before_boss_loop():
    await bot.wait_until_ready()


# =====================================================================
# 4v4 TOURNAMENT (signups + balanced teams)
# =====================================================================

EMPTY_TOURNAMENT = {"signups": [], "custom_teams": [], "teams": [], "team_names": [], "reserves": []}


def load_tournament():
    data = load_json(TOURNAMENT_FILE, EMPTY_TOURNAMENT)
    for key, value in EMPTY_TOURNAMENT.items():  # files saved by older versions miss some keys
        data.setdefault(key, list(value))
    return data


def custom_team_of(data, user_id):
    """The player-made team this person is in (or None)."""
    return next((t for t in data["custom_teams"] if user_id in t["members"]), None)


def remove_from_tournament(data, user_id):
    """Takes someone out of the event completely: sign-up, player-made team and pending invites."""
    data["signups"] = [s for s in data["signups"] if s["id"] != user_id]
    for team in data["custom_teams"]:
        team["invites"] = [uid for uid in team["invites"] if uid != user_id]
    leave_custom_team(data, user_id)
    data["teams"] = [[uid for uid in team if uid != user_id] for team in data["teams"]]
    data["reserves"] = [uid for uid in data["reserves"] if uid != user_id]


def leave_custom_team(data, user_id):
    team = custom_team_of(data, user_id)
    if team is None:
        return
    team["members"].remove(user_id)
    if not team["members"]:
        data["custom_teams"].remove(team)          # last one out closes the team
    elif team["captain"] == user_id:
        team["captain"] = team["members"][0]       # captaincy passes to the next member


def build_tournament_embed():
    data = load_tournament()
    embed = discord.Embed(
        title="⚔️ 4v4 Tournament — sign up",
        description=(
            "Click **Join** to enter.\n"
            "Want to play with friends? **Create a team and invite them on the guild hall website.** "
            "Everyone else is put into balanced teams by power."
        ),
        color=discord.Color.red(),
    )
    people = [f"<@{s['id']}>" for s in data["signups"]]
    value = ", ".join(people) if people else "Nobody yet"
    if len(value) > 1000:
        value = value[:1000] + "…"
    embed.add_field(name=f"Signed up ({len(people)})", value=value, inline=False)
    if data["custom_teams"]:
        lines = [f"**{t['name']}** ({len(t['members'])}/{TEAM_SIZE}): " + ", ".join(f"<@{uid}>" for uid in t["members"])
                 for t in data["custom_teams"]]
        text = "\n".join(lines)
        embed.add_field(name="Teams forming", value=text[:1000] + ("…" if len(text) > 1000 else ""), inline=False)
    return embed


class TournamentView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success, custom_id="tournament_join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_tournament()
        user_id = str(interaction.user.id)
        if any(s["id"] == user_id for s in data["signups"]):
            await interaction.response.send_message("You're already signed up.", ephemeral=True)
            return
        data["signups"].append({"id": user_id, "at": iso(now_utc())})
        save_json(TOURNAMENT_FILE, data)
        await interaction.response.send_message("✅ You're in! Make sure your power is up to date in the stats panel.", ephemeral=True)
        await refresh_tournament_panel()

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary, custom_id="tournament_leave")
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        data = load_tournament()
        before = len(data["signups"])
        remove_from_tournament(data, str(interaction.user.id))
        save_json(TOURNAMENT_FILE, data)
        text = "You've left the tournament." if len(data["signups"]) < before else "You weren't signed up."
        await interaction.response.send_message(text, ephemeral=True)
        await refresh_tournament_panel()


async def refresh_tournament_panel():
    info = load_settings().get("tournament_panel")
    if not info:
        return
    channel = bot.get_channel(info["channel_id"])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(info["message_id"])
        await message.edit(embed=build_tournament_embed(), view=TournamentView())
    except discord.NotFound:
        pass


def balance_teams(players, seeds=(), team_size=TEAM_SIZE):
    """Makes teams with total power as equal as possible.
    players: free players (not in a player-made team), in signup order: {"id", "power"}.
    seeds:   unfinished player-made teams; they stay together and get completed with free players.
    Returns (teams, reserves), or (None, None) if there aren't enough free players to complete the seeds.
    The latest free sign-ups that don't fit in a full team become reserves."""
    seeds = [list(team) for team in seeds]
    seeded = sum(len(team) for team in seeds)
    team_count = (len(players) + seeded) // team_size
    if team_count < len(seeds):
        return None, None

    free_needed = team_count * team_size - seeded
    playing = players[:free_needed]
    reserves = players[free_needed:]

    # Unknown power counts as the average of the known ones, so it doesn't break the balance
    everyone = playing + [p for team in seeds for p in team]
    known = [p["power"] for p in everyone if p["power"] is not None]
    fallback = sum(known) / len(known) if known else 0
    power = lambda p: p["power"] if p["power"] is not None else fallback
    total = lambda team: sum(power(p) for p in team)
    locked = {p["id"] for team in seeds for p in team}  # player-made teams never get split

    # Step 1: strongest first, each one goes to the weakest team that still has room
    teams = seeds + [[] for _ in range(team_count - len(seeds))]
    for p in sorted(playing, key=power, reverse=True):
        open_teams = [t for t in teams if len(t) < team_size]
        min(open_teams, key=total).append(p)
    if len(teams) < 2:
        return teams, reserves

    # Step 2: swap free players between teams while it reduces the gap
    def spread():
        totals = [total(t) for t in teams]
        return max(totals) - min(totals)

    for _ in range(300):
        best = spread()
        improved = False
        for i in range(len(teams)):
            for j in range(i + 1, len(teams)):
                for a in range(team_size):
                    for b in range(team_size):
                        if teams[i][a]["id"] in locked or teams[j][b]["id"] in locked:
                            continue
                        teams[i][a], teams[j][b] = teams[j][b], teams[i][a]
                        if spread() < best - 1e-9:
                            improved = True
                            break
                        teams[i][a], teams[j][b] = teams[j][b], teams[i][a]  # undo
                    if improved:
                        break
                if improved:
                    break
            if improved:
                break
        if not improved:
            break

    return teams, reserves


# =====================================================================
# DISCORD UI: nicknames and stats panel (as before)
# =====================================================================

class NicknameModal(discord.ui.Modal, title="Set your nickname"):
    nickname = discord.ui.TextInput(
        label="What should we call you?",
        placeholder="Type your name or nickname here",
        max_length=32,
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            await interaction.user.edit(nick=self.nickname.value)
            await interaction.response.send_message(
                f"Done! You're now known as **{self.nickname.value}** 🎉",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I couldn't change your nickname. My role might be below "
                "yours in the server's role list, or you might be the "
                "server owner (no bot can change the owner's nickname, "
                "that's a Discord limitation).",
                ephemeral=True,
            )


class NicknameView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=900)  # The button stops working after 15 minutes (900 seconds)
        self.message = None

    @discord.ui.button(label="Set my nickname", style=discord.ButtonStyle.primary, custom_id="nickname_button")
    async def button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(NicknameModal())

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class StatNameModal(discord.ui.Modal, title="Update your name"):
    value = discord.ui.TextInput(label="In-game name (must match your Discord name)", max_length=32)

    async def on_submit(self, interaction: discord.Interaction):
        member = find_member_by_name(interaction.guild, self.value.value)
        if member is None:
            await interaction.response.send_message(
                "That name doesn't match any member of this server. "
                "Please enter your exact Discord username or server nickname.",
                ephemeral=True,
            )
            return

        try:
            result = await lembot_request(
                "PUT",
                f"/v1/members/{interaction.user.id}/game-name",
                {"name": member.display_name, "setBy": str(interaction.user.id)},
            )
        except RuntimeError as e:
            await interaction.response.send_message(f"⚠️ Lembot rejected this: {e}", ephemeral=True)
            return

        await update_panel_message(interaction.client)
        await interaction.response.send_message(f"✅ Name updated to **{result['saved']['name']}**.", ephemeral=True)


class StatPowerModal(discord.ui.Modal, title="Update your power"):
    value = discord.ui.TextInput(label="Power (e.g. 1.2m, 850k, or a plain number)", max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            result = await lembot_request(
                "PUT",
                f"/v1/members/{interaction.user.id}/power",
                {"value": self.value.value, "setBy": str(interaction.user.id)},
            )
        except RuntimeError as e:
            await interaction.response.send_message(f"⚠️ Lembot rejected this: {e}", ephemeral=True)
            return

        await update_panel_message(interaction.client)
        await interaction.response.send_message(f"✅ Power updated to **{result['saved']['value']}**.", ephemeral=True)


class StatClassModal(discord.ui.Modal, title="Update your class"):
    value = discord.ui.TextInput(label="Class", max_length=32)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            result = await lembot_request(
                "PUT",
                f"/v1/members/{interaction.user.id}/class",
                {"class": self.value.value, "setBy": str(interaction.user.id)},
            )
        except RuntimeError as e:
            await interaction.response.send_message(f"⚠️ Lembot rejected this: {e}", ephemeral=True)
            return

        await update_panel_message(interaction.client)
        await interaction.response.send_message(f"✅ Class updated to **{result['saved']['class']}**.", ephemeral=True)


class StatLevelModal(discord.ui.Modal, title="Update your level"):
    value = discord.ui.TextInput(label="Level (a whole number)", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            result = await lembot_request(
                "PUT",
                f"/v1/members/{interaction.user.id}/level",
                {"value": self.value.value, "setBy": str(interaction.user.id)},
            )
        except RuntimeError as e:
            await interaction.response.send_message(f"⚠️ Lembot rejected this: {e}", ephemeral=True)
            return

        await update_panel_message(interaction.client)
        await interaction.response.send_message(f"✅ Level updated to **{result['saved']['value']}**.", ephemeral=True)


class StatsPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)  # This panel must never expire

    @discord.ui.button(label="Name", style=discord.ButtonStyle.secondary, custom_id="stats_name_button")
    async def name_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatNameModal())

    @discord.ui.button(label="Power", style=discord.ButtonStyle.primary, custom_id="stats_power_button")
    async def power_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatPowerModal())

    @discord.ui.button(label="Class", style=discord.ButtonStyle.primary, custom_id="stats_class_button")
    async def class_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatClassModal())

    @discord.ui.button(label="Level", style=discord.ButtonStyle.primary, custom_id="stats_level_button")
    async def level_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatLevelModal())


# =====================================================================
# DAILY POWER SNAPSHOT (so the power chart has a point every day)
# =====================================================================

@tasks.loop(hours=6)
async def power_snapshot_loop():
    try:
        members = await lembot_get_members()
    except RuntimeError as e:
        print(f"⚠️ Power snapshot skipped, Lembot error: {e}")
    else:
        record_power_snapshot(members)
    await cleanup_gone_members("automatic")  # catches anyone who left while the bot was offline


@power_snapshot_loop.before_loop
async def before_power_loop():
    await bot.wait_until_ready()


# =====================================================================
# WEB API (used by the guild website)
# Every request must carry the header "Authorization: Bearer <WEB_API_KEY>".
# =====================================================================

def json_error(message, status):
    return web.json_response({"message": message}, status=status)


async def read_body(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def get_member(guild, user_id):
    try:
        return guild.get_member(int(user_id))
    except (TypeError, ValueError):
        return None


@web.middleware
async def require_api_key(request, handler):
    if request.headers.get("Authorization") != f"Bearer {WEB_API_KEY}":
        return json_error("Unauthorized", 401)
    if main_guild() is None:
        return json_error("The bot is still starting, try again in a few seconds.", 503)
    # Who is using the website. The website sets these from the person's Discord login;
    # the browser can't fake them because only the website knows WEB_API_KEY.
    request["user_id"] = request.headers.get("X-User-Id", "")
    request["is_officer"] = request.headers.get("X-User-Role") == "officer"
    return await handler(request)


def officer_only(handler):
    """Wraps an API route so only officers can use it."""
    async def wrapped(request):
        if not request["is_officer"]:
            return json_error("Only officers can do that.", 403)
        return await handler(request)
    return wrapped


# ---- Queue ----

def find_queue_channel():
    guild = main_guild()
    return find_channel(guild, QUEUE_CHANNEL_NAME) if guild else None


async def api_get_queue(request):
    return web.json_response({"queue": load_queue()})


async def api_add_to_queue(request):
    name = str((await read_body(request)).get("name", "")).strip()
    if not name:
        return json_error("Please enter a name.", 400)
    queue = load_queue()
    if name in queue:
        return json_error(f"{name} is already in the queue.", 409)
    queue.append(name)
    save_queue(queue)
    return web.json_response({"queue": queue})


async def api_accept(request):
    name = str((await read_body(request)).get("name", "")).strip()
    queue = load_queue()
    if name not in queue:
        return json_error(f"{name} is no longer in the queue.", 404)
    queue.remove(name)
    save_queue(queue)

    channel = find_queue_channel()
    if channel is not None:
        try:
            await channel.send(f"✅ **{name}** has been accepted into the guild! Welcome! 🎉")
        except discord.HTTPException as e:
            print(f"⚠️ Accepted {name} but couldn't announce it: {e}")
    return web.json_response({"queue": queue})


async def api_reject(request):
    name = str((await read_body(request)).get("name", "")).strip()
    queue = load_queue()
    if name not in queue:
        return json_error(f"{name} is no longer in the queue.", 404)
    queue.remove(name)
    save_queue(queue)
    return web.json_response({"queue": queue})


# ---- Members (Discord + Lembot together) ----

async def api_members(request):
    guild = main_guild()
    lembot, lembot_error = await lembot_by_user()
    now = now_utc()
    members = []
    former = load_json(FORMER_FILE, {})
    for member in guild.members:
        if member.bot or str(member.id) in former:
            continue
        lb = lembot.get(str(member.id))
        muted_until = member.timed_out_until if member.timed_out_until and member.timed_out_until > now else None
        members.append({
            "id": str(member.id),  # as text: JavaScript can't handle numbers this big exactly
            "username": member.name,
            "display_name": member.display_name,
            "nick": member.nick,
            "avatar": member.display_avatar.url,
            "joined_at": iso(member.joined_at),
            "game_name": field(lb, "gameName", "value"),
            "power": parse_power(field(lb, "power", "value")),
            "class": field(lb, "class", "name"),
            "level": field(lb, "level", "value"),
            "muted_until": iso(muted_until) if request["is_officer"] else None,
        })
    return web.json_response({"members": members, "lembot_error": lembot_error})


# ---- Power history ----

async def api_power_history(request):
    return web.json_response({"history": load_json(POWER_HISTORY_FILE, {})})


async def api_power_snapshot(request):
    try:
        members = await lembot_get_members()
    except RuntimeError as e:
        return json_error(f"Lembot is not responding: {e}", 502)
    record_power_snapshot(members)
    return web.json_response({"history": load_json(POWER_HISTORY_FILE, {})})


# ---- Moderation ----

async def api_mutes(request):
    guild = main_guild()
    now = now_utc()
    active = []
    for member in guild.members:
        until = member.timed_out_until
        if until and until > now:
            active.append({
                "id": str(member.id),
                "display_name": member.display_name,
                "avatar": member.display_avatar.url,
                "until": iso(until),
            })
    active.sort(key=lambda m: m["until"])
    return web.json_response({"active": active, "log": load_json(MOD_LOG_FILE, [])[:30]})


async def api_mute(request):
    body = await read_body(request)
    member = get_member(main_guild(), body.get("user_id"))
    if member is None:
        return json_error("I can't find that member.", 404)
    try:
        minutes = int(body.get("minutes", 0))
    except (TypeError, ValueError):
        minutes = 0
    if minutes <= 0 or timedelta(minutes=minutes) > MAX_TIMEOUT:
        return json_error("The duration must be between 1 minute and 28 days.", 400)
    reason = str(body.get("reason", "")).strip()[:200] or None
    try:
        await member.timeout(timedelta(minutes=minutes), reason=f"Muted from website: {reason or 'no reason'}")
    except discord.Forbidden:
        return json_error("I don't have permission to mute that person (check my role position).", 403)
    add_mod_log("mute", member, "website", minutes=minutes, reason=reason)
    return await api_mutes(request)


async def api_unmute(request):
    body = await read_body(request)
    member = get_member(main_guild(), body.get("user_id"))
    if member is None:
        return json_error("I can't find that member.", 404)
    try:
        await member.timeout(None, reason="Unmuted from website")
    except discord.Forbidden:
        return json_error("I don't have permission to unmute that person.", 403)
    add_mod_log("unmute", member, "website")
    return await api_mutes(request)


# ---- Welcome & nicknames ----

async def api_welcome(request):
    guild = main_guild()
    joins = load_json(JOINS_FILE, [])
    for j in joins:  # add live info: is the person still here, do they have a nickname?
        member = get_member(guild, j["id"])
        j["still_here"] = member is not None
        j["nick"] = member.nick if member else None
        j["display_name"] = member.display_name if member else j["name"]
    return web.json_response({
        "welcome_message": load_settings()["welcome_message"],
        "channel": CHANNEL_NAME,
        "joins": joins,
    })


async def api_set_welcome(request):
    text = str((await read_body(request)).get("welcome_message", "")).strip()
    if not text:
        return json_error("The message can't be empty.", 400)
    if len(text) > 1500:
        return json_error("The message is too long (1500 characters max).", 400)
    settings = load_settings()
    settings["welcome_message"] = text
    save_settings(settings)
    return await api_welcome(request)


async def api_set_nickname(request):
    body = await read_body(request)
    member = get_member(main_guild(), body.get("user_id"))
    if member is None:
        return json_error("I can't find that member.", 404)
    nick = str(body.get("nick", "")).strip()[:32] or None  # empty = remove nickname
    try:
        await member.edit(nick=nick)
    except discord.Forbidden:
        return json_error("I can't change their nickname (my role is below theirs, or they own the server).", 403)
    return web.json_response({"ok": True, "nick": nick})


# ---- 4v4 tournament ----

async def tournament_payload(user_id=""):
    guild = main_guild()
    data = load_tournament()
    lembot, lembot_error = await lembot_by_user()

    def describe(user_id):
        member = get_member(guild, user_id)
        lb = lembot.get(user_id)
        return {
            "id": user_id,
            "display_name": member.display_name if member else f"(left) {user_id}",
            "avatar": member.display_avatar.url if member else None,
            "power": parse_power(field(lb, "power", "value")),
            "class": field(lb, "class", "name"),
        }

    my_team = next((i for i, team in enumerate(data["teams"]) if user_id in team), None)
    mine = custom_team_of(data, user_id)
    in_a_team = {uid for t in data["custom_teams"] for uid in t["members"]}
    names = data["team_names"] + [None] * (len(data["teams"]) - len(data["team_names"]))
    return {
        "signed_up": any(s["id"] == user_id for s in data["signups"]),
        "my_team": my_team,
        "signups": [describe(s["id"]) | {"custom_team": next((t["name"] for t in data["custom_teams"] if s["id"] in t["members"]), None)}
                    for s in data["signups"]],
        "custom_teams": [{
            "id": t["id"],
            "name": t["name"],
            "captain": t["captain"],
            "members": [describe(uid) for uid in t["members"]],
            "invites": [describe(uid) for uid in t["invites"]],
        } for t in data["custom_teams"]],
        "my_custom_team": mine["id"] if mine else None,
        "i_am_captain": bool(mine and mine["captain"] == user_id),
        "my_invites": [{"team_id": t["id"], "team_name": t["name"], "captain": describe(t["captain"])["display_name"],
                        "members": len(t["members"])} for t in data["custom_teams"] if user_id in t["invites"]],
        "free_players": [s["id"] for s in data["signups"] if s["id"] not in in_a_team],
        "team_size": TEAM_SIZE,
        "team_names": names,
        "teams": [[describe(uid) for uid in team] for team in data["teams"]],
        "reserves": [describe(uid) for uid in data["reserves"]],
        "panel_ready": load_settings().get("tournament_panel") is not None,
        "lembot_error": lembot_error,
    }


async def api_tournament(request):
    return web.json_response(await tournament_payload(request["user_id"]))


async def api_tournament_add(request):
    user_id = str((await read_body(request)).get("user_id", ""))
    if get_member(main_guild(), user_id) is None:
        return json_error("I can't find that member.", 404)
    data = load_tournament()
    if not any(s["id"] == user_id for s in data["signups"]):
        data["signups"].append({"id": user_id, "at": iso(now_utc())})
        save_json(TOURNAMENT_FILE, data)
        await refresh_tournament_panel()
    return web.json_response(await tournament_payload(request["user_id"]))


async def api_tournament_remove(request):
    user_id = str((await read_body(request)).get("user_id", ""))
    data = load_tournament()
    remove_from_tournament(data, user_id)
    save_json(TOURNAMENT_FILE, data)
    await refresh_tournament_panel()
    return web.json_response(await tournament_payload(request["user_id"]))


async def api_tournament_generate(request):
    data = load_tournament()
    lembot, _ = await lembot_by_user()
    player = lambda uid: {"id": uid, "power": parse_power(field(lembot.get(uid), "power", "value"))}

    # Full player-made teams stay exactly as they are; unfinished ones get completed; everyone else is balanced
    full = [t for t in data["custom_teams"] if len(t["members"]) >= TEAM_SIZE]
    partial = [t for t in data["custom_teams"] if len(t["members"]) < TEAM_SIZE]
    in_a_team = {uid for t in data["custom_teams"] for uid in t["members"]}
    free = [player(s["id"]) for s in data["signups"] if s["id"] not in in_a_team]

    teams, reserves = balance_teams(free, seeds=[[player(uid) for uid in t["members"]] for t in partial])
    if teams is None:
        return json_error("There aren't enough free players to complete every player-made team. "
                          "Ask the captains to invite more people, or remove an unfinished team.", 400)
    teams = [[p["id"] for p in team] for team in teams]
    if len(full) + len(teams) < 2:
        return json_error(f"You need at least {TEAM_SIZE * 2} sign-ups to make 2 teams.", 400)

    data["teams"] = [list(t["members"]) for t in full] + teams
    data["team_names"] = [t["name"] for t in full] + [t["name"] for t in partial] + [None] * (len(teams) - len(partial))
    data["reserves"] = [p["id"] for p in reserves]
    save_json(TOURNAMENT_FILE, data)
    return web.json_response(await tournament_payload(request["user_id"]))


async def api_tournament_publish(request):
    payload = await tournament_payload(request["user_id"])
    if not payload["teams"]:
        return json_error("Generate the teams first.", 400)
    info = load_settings().get("tournament_panel")
    channel = bot.get_channel(info["channel_id"]) if info else None
    if channel is None:
        return json_error("I don't know where to post: use !setup4v4 in the tournament channel.", 400)

    embed = discord.Embed(title="⚔️ 4v4 Tournament — Teams", color=discord.Color.red())
    for i, team in enumerate(payload["teams"], start=1):
        total = sum(p["power"] or 0 for p in team)
        lines = [f"<@{p['id']}> — {fmt_power(p['power'])}" for p in team]
        name = payload["team_names"][i - 1] or f"Team {i}"
        embed.add_field(name=f"{name} · {fmt_power(total)}", value="\n".join(lines), inline=True)
    if payload["reserves"]:
        embed.add_field(name="Reserves", value=", ".join(f"<@{p['id']}>" for p in payload["reserves"]), inline=False)
    try:
        await channel.send(embed=embed)
    except discord.HTTPException as e:
        return json_error(f"Discord didn't let me post: {e}", 502)
    return web.json_response(payload)


async def api_tournament_reset(request):
    """New tournament: every team (player-made and final) and the reserves are cleared, sign-ups stay."""
    data = load_tournament()
    fresh = json.loads(json.dumps(EMPTY_TOURNAMENT))
    fresh["signups"] = data["signups"]
    save_json(TOURNAMENT_FILE, fresh)
    await refresh_tournament_panel()
    return web.json_response(await tournament_payload(request["user_id"]))


async def api_tournament_clear_signups(request):
    """Clears everything, sign-ups included."""
    save_json(TOURNAMENT_FILE, EMPTY_TOURNAMENT)
    await refresh_tournament_panel()
    return web.json_response(await tournament_payload(request["user_id"]))


# ---- Boss ----

def boss_payload(user_id=""):
    guild = main_guild()
    settings = load_settings()
    signups = load_json(BOSS_FILE, {})
    slots = []
    for slot in settings["boss"]["slots"]:
        people = []
        for uid, sid in signups.items():
            if sid == slot["id"]:
                member = get_member(guild, uid)
                people.append({
                    "id": uid,
                    "display_name": member.display_name if member else f"(left) {uid}",
                    "avatar": member.display_avatar.url if member else None,
                })
        slots.append({
            "id": slot["id"],
            "time": slot["time"],
            "start": iso(next_slot_start(slot["time"])),  # lets each browser show it in local time
            "people": people,
        })
    return {
        "my_slot": signups.get(user_id),
        "slots": slots,
        "reminder_minutes": settings["boss"]["reminder_minutes"],
        "timezone": str(TIMEZONE),
        "panel_ready": settings.get("boss_panel") is not None,
    }


async def api_boss(request):
    return web.json_response(boss_payload(request["user_id"]))


async def api_boss_settings(request):
    body = await read_body(request)
    times = body.get("times", [])
    if not isinstance(times, list) or len(times) != 3:
        return json_error("There must be exactly 3 time slots.", 400)
    for t in times:
        try:
            hour, minute = [int(x) for x in str(t).split(":")]
            assert 0 <= hour < 24 and 0 <= minute < 60
        except (ValueError, AssertionError):
            return json_error(f"'{t}' is not a valid time (use HH:MM).", 400)
    try:
        reminder = int(body.get("reminder_minutes", 15))
    except (TypeError, ValueError):
        reminder = -1
    if not 1 <= reminder <= 180:
        return json_error("The reminder must be between 1 and 180 minutes before.", 400)

    settings = load_settings()
    for slot, t in zip(settings["boss"]["slots"], times):
        hour, minute = [int(x) for x in str(t).split(":")]
        slot["time"] = f"{hour:02d}:{minute:02d}"
    settings["boss"]["reminder_minutes"] = reminder
    save_settings(settings)
    await refresh_boss_panel()
    return web.json_response(boss_payload(request["user_id"]))


async def api_boss_move(request):
    body = await read_body(request)
    user_id = str(body.get("user_id", ""))
    slot_id = body.get("slot_id")
    signups = load_json(BOSS_FILE, {})
    if slot_id is None or slot_id == "":
        signups.pop(user_id, None)
    else:
        if slot_id not in [s["id"] for s in boss_slots()]:
            return json_error("That time slot doesn't exist.", 400)
        if get_member(main_guild(), user_id) is None:
            return json_error("I can't find that member.", 404)
        signups[user_id] = slot_id
    save_json(BOSS_FILE, signups)
    await refresh_boss_panel()
    return web.json_response(boss_payload(request["user_id"]))


# ---- Who is logging in (used by the website right after "Log in with Discord") ----

async def api_whoami(request):
    member = get_member(main_guild(), request.query.get("user_id"))
    if member is None:
        return web.json_response({"in_guild": False})
    return web.json_response({
        "in_guild": True,
        "is_officer": is_officer_member(member),
        "display_name": member.display_name,
        "avatar": member.display_avatar.url,
    })


# ---- My profile (every member) ----

STAT_FIELDS = {
    # website field: (Lembot path, Lembot body key, key in Lembot's "saved" answer)
    "name": ("game-name", "name", "name"),
    "power": ("power", "value", "value"),
    "class": ("class", "class", "class"),
    "level": ("level", "value", "value"),
}


def power_change(points, days):
    """How much power changed in the last 'days' days, using the saved daily points."""
    if not points:
        return None
    cutoff = (datetime.now(TIMEZONE).date() - timedelta(days=days)).isoformat()
    older = [p for p in points if p[0] <= cutoff]
    if not older:
        return None
    return points[-1][1] - older[-1][1]


async def api_me(request):
    user_id = request["user_id"]
    member = get_member(main_guild(), user_id)
    if member is None:
        return json_error("You're not in the server.", 404)

    lembot, lembot_error = await lembot_by_user()
    lb = lembot.get(user_id)
    power = parse_power(field(lb, "power", "value"))
    ranked = sorted((parse_power(field(m, "power", "value")) or 0 for m in lembot.values()), reverse=True)
    rank = ranked.index(power) + 1 if power is not None and power in ranked else None
    history = load_json(POWER_HISTORY_FILE, {}).get(user_id, {"points": []})

    boss = boss_payload(user_id)
    my_slot = next((s for s in boss["slots"] if s["id"] == boss["my_slot"]), None)
    tournament = load_tournament()

    return web.json_response({
        "id": user_id,
        "display_name": member.display_name,
        "avatar": member.display_avatar.url,
        "is_officer": is_officer_member(member),
        "game_name": field(lb, "gameName", "value"),
        "power": power,
        "power_text": field(lb, "power", "value"),
        "class": field(lb, "class", "name"),
        "level": field(lb, "level", "value"),
        "rank": rank,
        "ranked_count": len([p for p in ranked if p]),
        "change_7d": power_change(history["points"], 7),
        "change_30d": power_change(history["points"], 30),
        "points": history["points"],
        "boss_slot": my_slot,
        "tournament_signed_up": any(s["id"] == user_id for s in tournament["signups"]),
        "tournament_invites": sum(1 for t in tournament["custom_teams"] if user_id in t["invites"]),
        "lembot_error": lembot_error,
    })


async def api_me_stats(request):
    body = await read_body(request)
    what = body.get("field")
    value = str(body.get("value", "")).strip()
    if what not in STAT_FIELDS:
        return json_error("Unknown field.", 400)
    if not value:
        return json_error("Please write a value.", 400)

    user_id = request["user_id"]
    if what == "name":  # same rule as the Discord button: it must be a real member's name
        match = find_member_by_name(main_guild(), value)
        if match is None:
            return json_error("That name doesn't match any member of this server.", 400)
        value = match.display_name

    path, key, saved_key = STAT_FIELDS[what]
    try:
        result = await lembot_request("PUT", f"/v1/members/{user_id}/{path}", {key: value, "setBy": user_id})
    except RuntimeError as e:
        return json_error(f"Lembot rejected this: {e}", 400)
    except Exception as e:
        return json_error(f"Lembot is not responding: {e}", 502)

    await update_panel_message(bot)  # refreshes the Discord stats panel and today's power point
    return web.json_response({"saved": result.get("saved", {}).get(saved_key, value)})


async def api_me_boss(request):
    slot_id = (await read_body(request)).get("slot_id")
    signups = load_json(BOSS_FILE, {})
    if slot_id:
        if slot_id not in [s["id"] for s in boss_slots()]:
            return json_error("That time slot doesn't exist.", 400)
        signups[request["user_id"]] = slot_id
    else:
        signups.pop(request["user_id"], None)
    save_json(BOSS_FILE, signups)
    await refresh_boss_panel()
    return web.json_response(boss_payload(request["user_id"]))


async def api_me_tournament(request):
    join = bool((await read_body(request)).get("join"))
    user_id = request["user_id"]
    data = load_tournament()
    already = any(s["id"] == user_id for s in data["signups"])
    if join and not already:
        data["signups"].append({"id": user_id, "at": iso(now_utc())})
    elif not join:
        remove_from_tournament(data, user_id)
    save_json(TOURNAMENT_FILE, data)
    await refresh_tournament_panel()
    return web.json_response(await tournament_payload(user_id))


# ---- Player-made 4v4 teams ----

async def tournament_channel():
    info = load_settings().get("tournament_panel")
    return bot.get_channel(info["channel_id"]) if info else None


async def notify_invite(team, invited_id):
    """Pings the invited player in the tournament channel (the message cleans itself up after an hour)."""
    channel = await tournament_channel()
    if channel is None:
        return
    try:
        await channel.send(
            f"📨 <@{invited_id}>, <@{team['captain']}> invited you to join **{team['name']}** for the 4v4! "
            "Accept or decline in the **4vs4** tab of the guild hall website.",
            delete_after=3600,
        )
    except discord.HTTPException as e:
        print(f"⚠️ Couldn't send the 4v4 invite ping: {e}")


async def team_action(request, action):
    """Runs a change on the tournament file and answers with the fresh 4v4 data.
    'action' gets (data, user_id, body) and returns an error text, or None if everything went fine."""
    body = await read_body(request)
    user_id = request["user_id"]
    data = load_tournament()
    error = await action(data, user_id, body)
    if error:
        return json_error(error, 400)
    save_json(TOURNAMENT_FILE, data)
    await refresh_tournament_panel()
    return web.json_response(await tournament_payload(user_id))


def is_signed_up(data, user_id):
    return any(s["id"] == user_id for s in data["signups"])


async def api_team_create(request):
    async def action(data, user_id, body):
        if not is_signed_up(data, user_id):
            return "Sign up for the tournament first."
        if custom_team_of(data, user_id):
            return "You're already in a team. Leave it first."
        member = get_member(main_guild(), user_id)
        name = str(body.get("name", "")).strip()[:32] or f"Team {member.display_name if member else 'Captain'}"
        if any(t["name"].lower() == name.lower() for t in data["custom_teams"]):
            return "There's already a team with that name."
        for t in data["custom_teams"]:  # creating your own team cancels invites you had
            t["invites"] = [uid for uid in t["invites"] if uid != user_id]
        data["custom_teams"].append({
            "id": f"{int(now_utc().timestamp() * 1000)}",
            "name": name, "captain": user_id, "members": [user_id], "invites": [], "created_at": iso(now_utc()),
        })
    return await team_action(request, action)


async def api_team_invite(request):
    invited = {}

    async def action(data, user_id, body):
        team = custom_team_of(data, user_id)
        target = str(body.get("user_id", ""))
        if team is None or team["captain"] != user_id:
            return "Only the team captain can invite players."
        if not is_signed_up(data, target):
            return "You can only invite players who are signed up for the tournament."
        if custom_team_of(data, target):
            return "That player is already in a team."
        if target in team["invites"]:
            return "You already invited that player."
        if len(team["members"]) + len(team["invites"]) >= TEAM_SIZE:
            return f"Your team is full ({TEAM_SIZE} players, counting pending invites)."
        team["invites"].append(target)
        invited["team"], invited["id"] = dict(team), target

    response = await team_action(request, action)
    if invited:
        await notify_invite(invited["team"], invited["id"])
    return response


async def api_team_cancel_invite(request):
    async def action(data, user_id, body):
        team = custom_team_of(data, user_id)
        if team is None or team["captain"] != user_id:
            return "Only the team captain can do that."
        team["invites"] = [uid for uid in team["invites"] if uid != str(body.get("user_id", ""))]
    return await team_action(request, action)


async def api_team_kick(request):
    async def action(data, user_id, body):
        team = custom_team_of(data, user_id)
        target = str(body.get("user_id", ""))
        if team is None or team["captain"] != user_id:
            return "Only the team captain can remove players."
        if target == user_id or target not in team["members"]:
            return "That player isn't in your team."
        team["members"].remove(target)
    return await team_action(request, action)


async def api_team_leave(request):
    async def action(data, user_id, body):
        if custom_team_of(data, user_id) is None:
            return "You're not in a team."
        leave_custom_team(data, user_id)
    return await team_action(request, action)


async def api_team_disband(request):
    async def action(data, user_id, body):
        team = custom_team_of(data, user_id)
        if team is None or team["captain"] != user_id:
            return "Only the team captain can disband the team."
        data["custom_teams"].remove(team)
    return await team_action(request, action)


async def api_invite_accept(request):
    async def action(data, user_id, body):
        team = next((t for t in data["custom_teams"] if t["id"] == str(body.get("team_id", ""))), None)
        if team is None or user_id not in team["invites"]:
            return "That invitation doesn't exist anymore."
        if custom_team_of(data, user_id):
            return "You're already in a team. Leave it first."
        if len(team["members"]) >= TEAM_SIZE:
            return "That team is already full."
        team["invites"].remove(user_id)
        team["members"].append(user_id)
        for t in data["custom_teams"]:  # you can only be in one team: other invites are dropped
            t["invites"] = [uid for uid in t["invites"] if uid != user_id]
    return await team_action(request, action)


async def api_invite_decline(request):
    async def action(data, user_id, body):
        team = next((t for t in data["custom_teams"] if t["id"] == str(body.get("team_id", ""))), None)
        if team is not None:
            team["invites"] = [uid for uid in team["invites"] if uid != user_id]
    return await team_action(request, action)


async def api_team_delete(request):
    """Officers: remove any player-made team."""
    async def action(data, user_id, body):
        data["custom_teams"] = [t for t in data["custom_teams"] if t["id"] != str(body.get("team_id", ""))]
    return await team_action(request, action)


async def api_team_move(request):
    """Officers: move a player into another player-made team, or out of any team (team_id empty = free)."""
    async def action(data, user_id, body):
        target = str(body.get("user_id", ""))
        team_id = str(body.get("team_id") or "")
        if not is_signed_up(data, target):
            return "That player isn't signed up."
        destination = None
        if team_id:
            destination = next((t for t in data["custom_teams"] if t["id"] == team_id), None)
            if destination is None:
                return "That team doesn't exist anymore."
            if target in destination["members"]:
                return "That player is already in that team."
            if len(destination["members"]) >= TEAM_SIZE:
                return f"That team is already full ({TEAM_SIZE} players)."
        leave_custom_team(data, target)
        for t in data["custom_teams"]:
            t["invites"] = [uid for uid in t["invites"] if uid != target]
        if destination is not None and destination in data["custom_teams"]:
            destination["members"].append(target)
            # keep the team within the limit: drop the newest pending invites if needed
            while len(destination["members"]) + len(destination["invites"]) > TEAM_SIZE and destination["invites"]:
                destination["invites"].pop()
    return await team_action(request, action)


async def api_final_move(request):
    """Officers: take a player out of a final team (to the reserves) or put them into a team that has room.
    dest: "reserves" or the number of the team (0, 1, 2...)."""
    async def action(data, user_id, body):
        target = str(body.get("user_id", ""))
        dest = body.get("dest")
        in_team = next((i for i, team in enumerate(data["teams"]) if target in team), None)
        in_reserves = target in data["reserves"]
        if in_team is None and not in_reserves:
            return "That player isn't in the final teams or the reserves."
        if dest == "reserves":
            if in_reserves:
                return "That player is already a reserve."
            data["teams"][in_team].remove(target)
            data["reserves"].append(target)
            return None
        try:
            dest = int(dest)
        except (TypeError, ValueError):
            return "Unknown destination."
        if not 0 <= dest < len(data["teams"]):
            return "That team doesn't exist."
        if dest == in_team:
            return "That player is already in that team."
        if len(data["teams"][dest]) >= TEAM_SIZE:
            return f"That team is already full ({TEAM_SIZE} players). Use Swap instead."
        if in_team is not None:
            data["teams"][in_team].remove(target)
        else:
            data["reserves"].remove(target)
        data["teams"][dest].append(target)
    return await team_action(request, action)


async def api_final_swap(request):
    """Officers: swap two players in the final teams (or a player with a reserve). Team sizes never change."""
    async def action(data, user_id, body):
        a, b = str(body.get("a", "")), str(body.get("b", ""))
        if a == b:
            return "Pick two different players."

        def locate(uid):
            for i, team in enumerate(data["teams"]):
                if uid in team:
                    return ("team", i, team.index(uid))
            if uid in data["reserves"]:
                return ("reserve", None, data["reserves"].index(uid))
            return None

        pa, pb = locate(a), locate(b)
        if pa is None or pb is None:
            return "Both players must be in the final teams or the reserves."
        if pa[0] == "reserve" and pb[0] == "reserve":
            return "Both players are reserves."
        if pa[0] == "team" and pb[0] == "team" and pa[1] == pb[1]:
            return "Both players are already in the same team."

        def put(place, uid):
            if place[0] == "team":
                data["teams"][place[1]][place[2]] = uid
            else:
                data["reserves"][place[2]] = uid

        put(pa, b)
        put(pb, a)
    return await team_action(request, action)


# ---- Former members (officers) ----

async def api_former(request):
    guild = main_guild()
    former = load_json(FORMER_FILE, {})
    gone, _ = gone_user_ids(guild)
    left_server = [uid for uid in gone if uid not in former]
    return web.json_response({
        "former": [{"id": uid, **info, "in_server": get_member(guild, uid) is not None} for uid, info in
                   sorted(former.items(), key=lambda kv: kv[1].get("at") or "", reverse=True)],
        "pending_cleanup": len(left_server),
        "list_ready": member_list_ready(guild),
    })


async def api_former_add(request):
    body = await read_body(request)
    member = get_member(main_guild(), body.get("user_id"))
    if member is None:
        return json_error("I can't find that member.", 404)
    by = get_member(main_guild(), request["user_id"])
    mark_former(member.id, member.display_name, str(body.get("reason", "")).strip()[:200] or None,
                by.display_name if by else "website")
    await refresh_all_panels()
    return await api_former(request)


async def api_former_restore(request):
    user_id = str((await read_body(request)).get("user_id", ""))
    former = load_json(FORMER_FILE, {})
    former.pop(user_id, None)
    save_json(FORMER_FILE, former)
    await update_panel_message(bot)
    return await api_former(request)


async def api_cleanup(request):
    count, skipped = await cleanup_gone_members("website")
    if skipped:
        return json_error(f"Cleanup not done: {skipped}.", 409)
    data = await api_former(request)
    return data



# ---- Guides ----

IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def public_guide(g):
    return {k: g[k] for k in ("id", "title", "category", "body", "created_at", "author")} | {"has_image": bool(g.get("image"))}


async def api_guides(request):
    guides = load_json(GUIDES_FILE, [])
    return web.json_response({"guides": [public_guide(g) for g in guides]})


async def api_guide_image(request):
    guide = next((g for g in load_json(GUIDES_FILE, []) if g["id"] == request.match_info["guide_id"]), None)
    if guide is None or not guide.get("image"):
        return json_error("No image.", 404)
    path = os.path.join(GUIDE_IMAGES_DIR, guide["image"])
    if not os.path.exists(path):
        return json_error("No image.", 404)
    ext = guide["image"].rsplit(".", 1)[-1]
    content_type = next((t for t, e in IMAGE_TYPES.items() if e == ext), "application/octet-stream")
    with open(path, "rb") as f:
        return web.Response(body=f.read(), content_type=content_type)


async def api_add_guide(request):
    body = await read_body(request)
    title = str(body.get("title", "")).strip()[:100]
    category = str(body.get("category", "")).strip()[:40] or "General"
    text = str(body.get("body", "")).strip()[:5000]
    if not title:
        return json_error("The guide needs a title.", 400)

    guide_id = f"{int(now_utc().timestamp() * 1000)}"
    image_name = None
    data_url = body.get("image")
    if data_url:
        try:
            header, encoded = str(data_url).split(",", 1)
            mime = header.split(";")[0].replace("data:", "")
            ext = IMAGE_TYPES[mime]
            raw = base64.b64decode(encoded)
        except (ValueError, KeyError, binascii.Error):
            return json_error("The image must be PNG, JPG, WEBP or GIF.", 400)
        if len(raw) > MAX_IMAGE_BYTES:
            return json_error("The image is too big (5 MB max).", 400)
        os.makedirs(GUIDE_IMAGES_DIR, exist_ok=True)
        image_name = f"{guide_id}.{ext}"
        with open(os.path.join(GUIDE_IMAGES_DIR, image_name), "wb") as f:
            f.write(raw)

    author = get_member(main_guild(), request["user_id"])
    guides = load_json(GUIDES_FILE, [])
    guides.insert(0, {
        "id": guide_id, "title": title, "category": category, "body": text, "image": image_name,
        "created_at": iso(now_utc()), "author": author.display_name if author else "Officer",
    })
    save_json(GUIDES_FILE, guides)
    return await api_guides(request)


async def api_delete_guide(request):
    guide_id = str((await read_body(request)).get("id", ""))
    guides = load_json(GUIDES_FILE, [])
    for g in guides:
        if g["id"] == guide_id and g.get("image"):
            try:
                os.remove(os.path.join(GUIDE_IMAGES_DIR, g["image"]))
            except OSError:
                pass
    save_json(GUIDES_FILE, [g for g in guides if g["id"] != guide_id])
    return await api_guides(request)


# ---- Hall of fame ----

def load_hall():
    return load_json(HALL_FILE, {"champions": [], "awards": []})


async def api_hall(request):
    guild = main_guild()
    lembot, lembot_error = await lembot_by_user()
    history = load_json(POWER_HISTORY_FILE, {})

    def person(user_id):
        member = get_member(guild, user_id)
        lb = lembot.get(user_id)
        name = field(lb, "gameName", "value") or (member.display_name if member else (history.get(user_id, {}).get("name") or "Former member"))
        return {"id": user_id, "display_name": name, "avatar": member.display_avatar.url if member else None}

    # Automatic awards, calculated from Lembot and the saved power history
    auto = []
    in_guild = {uid: m for uid, m in lembot.items() if get_member(guild, uid) is not None}
    powers = {uid: parse_power(field(m, "power", "value")) for uid, m in in_guild.items()}
    powers = {uid: p for uid, p in powers.items() if p is not None}
    if powers:
        top = max(powers, key=powers.get)
        auto.append({"key": "strongest", "title": "Strongest in the guild", "person": person(top), "value": powers[top], "kind": "power"})

    for days, key, title in ((7, "climber_week", "Top climber this week"), (30, "climber_month", "Top climber this month")):
        changes = {uid: power_change(h["points"], days) for uid, h in history.items() if get_member(guild, uid)}
        changes = {uid: c for uid, c in changes.items() if c is not None and c > 0}
        if changes:
            best = max(changes, key=changes.get)
            auto.append({"key": key, "title": title, "person": person(best), "value": changes[best], "kind": "gain"})

    growth = {}
    for uid, h in history.items():
        if not get_member(guild, uid):
            continue
        change = power_change(h["points"], 30)
        if change is not None and h["points"][-1][1] - change > 0:
            growth[uid] = change / (h["points"][-1][1] - change) * 100
    growth = {uid: g for uid, g in growth.items() if g > 0}
    if growth:
        best = max(growth, key=growth.get)
        auto.append({"key": "growth", "title": "Biggest growth this month", "person": person(best), "value": growth[best], "kind": "percent"})

    hall = load_hall()
    return web.json_response({
        "auto": auto,
        "champions": [{"date": c["date"], "team_power": c.get("team_power"), "players": [person(uid) for uid in c["players"]]}
                      for c in hall["champions"]],
        "awards": [{"id": a["id"], "title": a["title"], "note": a.get("note"), "date": a["date"], "person": person(a["user_id"])}
                   for a in hall["awards"]],
        "lembot_error": lembot_error,
    })


async def api_add_award(request):
    body = await read_body(request)
    title = str(body.get("title", "")).strip()[:80]
    user_id = str(body.get("user_id", ""))
    if not title:
        return json_error("The award needs a title.", 400)
    if get_member(main_guild(), user_id) is None:
        return json_error("I can't find that member.", 404)
    hall = load_hall()
    hall["awards"].insert(0, {
        "id": f"{int(now_utc().timestamp() * 1000)}", "title": title, "user_id": user_id,
        "note": str(body.get("note", "")).strip()[:200] or None, "date": iso(now_utc()),
    })
    save_json(HALL_FILE, hall)
    return await api_hall(request)


async def api_delete_award(request):
    award_id = str((await read_body(request)).get("id", ""))
    hall = load_hall()
    hall["awards"] = [a for a in hall["awards"] if a["id"] != award_id]
    save_json(HALL_FILE, hall)
    return await api_hall(request)


async def api_tournament_winner(request):
    """Officers mark which generated team won; it goes to the hall of fame."""
    try:
        index = int((await read_body(request)).get("team", -1))
    except (TypeError, ValueError):
        index = -1
    data = load_tournament()
    if not 0 <= index < len(data["teams"]):
        return json_error("That team doesn't exist.", 400)
    lembot, _ = await lembot_by_user()
    team = data["teams"][index]
    hall = load_hall()
    hall["champions"].insert(0, {
        "date": iso(now_utc()),
        "players": team,
        "team_power": sum(parse_power(field(lembot.get(uid), "power", "value")) or 0 for uid in team),
    })
    save_json(HALL_FILE, hall)

    info = load_settings().get("tournament_panel")
    channel = bot.get_channel(info["channel_id"]) if info else None
    if channel is not None:
        try:
            await channel.send("🏆 **4v4 champions:** " + " ".join(f"<@{uid}>" for uid in team) + " — congratulations!")
        except discord.HTTPException as e:
            print(f"⚠️ Couldn't announce the 4v4 winners: {e}")
    return web.json_response(await tournament_payload(request["user_id"]))


async def start_api(client):
    if not WEB_API_KEY:
        print("⚠️ WEB_API_KEY not set: the website API is disabled.")
        return

    app = web.Application(middlewares=[require_api_key], client_max_size=8 * 1024 * 1024)  # room for guide images
    r = app.router
    O = officer_only  # short name: routes wrapped in O(...) are for officers only

    # Everyone (members and officers)
    r.add_get("/api/whoami", api_whoami)
    r.add_get("/api/me", api_me)
    r.add_put("/api/me/stats", api_me_stats)
    r.add_post("/api/me/boss", api_me_boss)
    r.add_post("/api/me/tournament", api_me_tournament)
    r.add_post("/api/me/team/create", api_team_create)
    r.add_post("/api/me/team/invite", api_team_invite)
    r.add_post("/api/me/team/cancel-invite", api_team_cancel_invite)
    r.add_post("/api/me/team/kick", api_team_kick)
    r.add_post("/api/me/team/leave", api_team_leave)
    r.add_post("/api/me/team/disband", api_team_disband)
    r.add_post("/api/me/invite/accept", api_invite_accept)
    r.add_post("/api/me/invite/decline", api_invite_decline)
    r.add_get("/api/members", api_members)
    r.add_get("/api/power-history", api_power_history)
    r.add_get("/api/tournament", api_tournament)
    r.add_get("/api/boss", api_boss)
    r.add_get("/api/guides", api_guides)
    r.add_get("/api/guides/image/{guide_id}", api_guide_image)
    r.add_get("/api/hall-of-fame", api_hall)

    # Officers only
    r.add_get("/api/queue", O(api_get_queue))
    r.add_post("/api/queue", O(api_add_to_queue))
    r.add_post("/api/queue/accept", O(api_accept))
    r.add_post("/api/queue/reject", O(api_reject))
    r.add_post("/api/power-history/snapshot", O(api_power_snapshot))
    r.add_get("/api/mutes", O(api_mutes))
    r.add_get("/api/former", O(api_former))
    r.add_post("/api/former", O(api_former_add))
    r.add_post("/api/former/restore", O(api_former_restore))
    r.add_post("/api/cleanup", O(api_cleanup))
    r.add_post("/api/mutes", O(api_mute))
    r.add_post("/api/mutes/remove", O(api_unmute))
    r.add_get("/api/welcome", O(api_welcome))
    r.add_put("/api/welcome", O(api_set_welcome))
    r.add_post("/api/nickname", O(api_set_nickname))
    r.add_post("/api/tournament/add", O(api_tournament_add))
    r.add_post("/api/tournament/remove", O(api_tournament_remove))
    r.add_post("/api/tournament/generate", O(api_tournament_generate))
    r.add_post("/api/tournament/publish", O(api_tournament_publish))
    r.add_post("/api/tournament/reset", O(api_tournament_reset))
    r.add_post("/api/tournament/clear-signups", O(api_tournament_clear_signups))
    r.add_post("/api/tournament/winner", O(api_tournament_winner))
    r.add_post("/api/tournament/team/delete", O(api_team_delete))
    r.add_post("/api/tournament/team/move", O(api_team_move))
    r.add_post("/api/tournament/final/swap", O(api_final_swap))
    r.add_post("/api/tournament/final/move", O(api_final_move))
    r.add_put("/api/boss/settings", O(api_boss_settings))
    r.add_post("/api/boss/move", O(api_boss_move))
    r.add_post("/api/guides", O(api_add_guide))
    r.add_post("/api/guides/delete", O(api_delete_guide))
    r.add_post("/api/hall-of-fame/awards", O(api_add_award))
    r.add_post("/api/hall-of-fame/awards/delete", O(api_delete_award))

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", API_PORT)
    await site.start()
    print(f"🌐 Website API listening on port {API_PORT}")


# =====================================================================
# THE BOT
# =====================================================================

class SwordBot(commands.Bot):
    async def setup_hook(self):
        # Runs once when the bot starts: re-register permanent buttons, start the API and the timers
        self.add_view(StatsPanelView())
        self.add_view(BossView())
        self.add_view(TournamentView())
        await start_api(self)
        boss_reminder_loop.start()
        power_snapshot_loop.start()


intents = discord.Intents.default()
intents.members = True  # Needed to detect when someone joins (and to list members)
intents.message_content = True

bot = SwordBot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"✅ Bot connected as {bot.user}")
    for guild in bot.guilds:
        print(f"   In server: {guild.name} ({guild.member_count} members)")


@bot.event
async def on_member_remove(member: discord.Member):
    """Someone left (or was kicked from) the server: delete their data from the bot's files."""
    removed = purge_member_data(member.id)
    print(f"👋 {member} left the server. Removed from: {', '.join(removed) or 'nothing'}")
    if removed:
        await refresh_all_panels()


@bot.event
async def on_member_join(member: discord.Member):
    print(f"👋 on_member_join triggered for: {member} in guild: {member.guild.name}")

    joins = load_json(JOINS_FILE, [])
    joins.insert(0, {"id": str(member.id), "name": member.name, "joined_at": iso(now_utc())})
    save_json(JOINS_FILE, joins[:100])

    channel = find_channel(member.guild, CHANNEL_NAME)
    if channel is None:
        available = [c.name for c in member.guild.text_channels]
        print(f"⚠️ Couldn't find the channel '{CHANNEL_NAME}'. Available channels: {available}")
        return

    text = load_settings()["welcome_message"].replace("{user}", member.mention)
    view = NicknameView()
    try:
        view.message = await channel.send(text, view=view)
        print("✅ Message sent successfully.")
    except discord.Forbidden:
        print(f"❌ Forbidden: the bot lacks permission to send messages in '{channel.name}'.")
    except Exception as e:
        print(f"❌ Unexpected error sending message: {e}")


# ---- Queue commands ----

@bot.command()
async def addqueue(ctx, *, name):
    if not is_channel(ctx.channel, QUEUE_CHANNEL_NAME):
        return
    queue = load_queue()
    if name in queue:
        await ctx.send(f"**{name}** is already in the queue.")
        return
    queue.append(name)
    save_queue(queue)
    await ctx.send(f"✅ **{name}** has been added to the queue. Position: {len(queue)}")


@bot.command()
async def showqueue(ctx):
    if not is_channel(ctx.channel, QUEUE_CHANNEL_NAME):
        return
    queue = load_queue()
    if not queue:
        await ctx.send("The queue is currently empty.")
        return
    lines = [f"{i + 1}. {name}" for i, name in enumerate(queue)]
    await ctx.send("**Current queue:**\n" + "\n".join(lines))


@bot.command()
async def removequeue(ctx, *, name):
    if not is_channel(ctx.channel, QUEUE_CHANNEL_NAME):
        return
    queue = load_queue()
    if name not in queue:
        await ctx.send(f"**{name}** is not in the queue.")
        return
    queue.remove(name)
    save_queue(queue)
    await ctx.send(f"❌ **{name}** has been removed from the queue.")


# ---- Moderation commands ----

@bot.command()
async def mute(ctx, member: discord.Member, time_str: str):
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    try:
        duration = parse_duration(time_str)
    except (ValueError, IndexError):
        await ctx.send("Invalid time format. Use something like `10m`, `1h`, or `30s`.")
        return
    try:
        await member.timeout(duration, reason=f"Muted by {ctx.author}")
        add_mod_log("mute", member, ctx.author.display_name, minutes=int(duration.total_seconds() // 60))
        await ctx.send(f"🔇 **{member.display_name}** has been muted for {time_str}.")
    except discord.Forbidden:
        await ctx.send("I don't have permission to mute this member (check my role position).")


@bot.command()
async def unmute(ctx, member: discord.Member):
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    try:
        await member.timeout(None, reason=f"Unmuted by {ctx.author}")
        add_mod_log("unmute", member, ctx.author.display_name)
        await ctx.send(f"🔊 **{member.display_name}** has been unmuted.")
    except discord.Forbidden:
        await ctx.send("I don't have permission to unmute this member (check my role position).")


# ---- Panel setup commands ----

@bot.command()
async def setuppanel(ctx):
    if not is_channel(ctx.channel, STATS_CHANNEL_NAME):
        return
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    try:
        members = await lembot_get_members()
    except RuntimeError as e:
        await ctx.send(f"⚠️ Couldn't reach Lembot: {e}")
        return
    # Delete the previous panel so there's only ever one, and the new one sits at the bottom of the channel
    old = load_json(PANEL_FILE, None)
    if old:
        old_channel = ctx.bot.get_channel(old["channel_id"])
        if old_channel is not None:
            try:
                old_message = await old_channel.fetch_message(old["message_id"])
                await old_message.delete()
            except discord.HTTPException:
                pass  # already deleted, or no permission: just carry on

    message = await ctx.send(embed=build_stats_embed(members), view=StatsPanelView())
    save_json(PANEL_FILE, {"channel_id": message.channel.id, "message_id": message.id})
    record_power_snapshot(members)
    try:
        await ctx.message.delete()  # tidy up the "!setuppanel" message too
    except discord.HTTPException:
        pass


@bot.command()
async def setupboss(ctx):
    """Run this in the channel where the boss signup panel and reminders should go."""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    message = await ctx.send(embed=build_boss_embed(), view=BossView())
    settings = load_settings()
    settings["boss_panel"] = {"channel_id": message.channel.id, "message_id": message.id}
    save_settings(settings)
    await ctx.send("✅ Boss panel created. Reminders will be sent in this channel.", delete_after=5)


@bot.command()
async def setup4v4(ctx):
    """Run this in the channel where 4v4 signups and the final teams should go."""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    message = await ctx.send(embed=build_tournament_embed(), view=TournamentView())
    settings = load_settings()
    settings["tournament_panel"] = {"channel_id": message.channel.id, "message_id": message.id}
    save_settings(settings)
    await ctx.send("✅ 4v4 signup panel created.", delete_after=5)


# ---- Stats commands ----

@bot.command()
async def mystats(ctx):
    try:
        data = await lembot_request("GET", f"/v1/members/{ctx.author.id}")
    except RuntimeError as e:
        await ctx.send(f"⚠️ Couldn't reach Lembot: {e}")
        return

    embed = discord.Embed(title=f"{ctx.author.display_name}'s stats", color=discord.Color.green())
    embed.add_field(name="Name", value=field(data, "gameName", "value") or "-", inline=True)
    embed.add_field(name="Power", value=field(data, "power", "value") or "-", inline=True)
    embed.add_field(name="Class", value=field(data, "class", "name") or "-", inline=True)
    embed.add_field(name="Level", value=field(data, "level", "value") or "-", inline=True)
    await ctx.send(embed=embed)


async def admin_set(ctx, member, path, body, saved_key, label):
    """Shared code for !setname / !setpower / !setclass / !setlevel."""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    try:
        result = await lembot_request("PUT", f"/v1/members/{member.id}/{path}", {**body, "setBy": str(ctx.author.id)})
    except RuntimeError as e:
        await ctx.send(f"⚠️ Lembot rejected this: {e}")
        return
    await update_panel_message(ctx.bot)
    await ctx.send(f"✅ {member.mention}'s {label} set to **{result['saved'][saved_key]}**.")


@bot.command()
async def setname(ctx, member: discord.Member, *, name):
    await admin_set(ctx, member, "game-name", {"name": name}, "name", "name")


COMMAND_PREFIX_RE = re.compile(r"^!setpowers?\s*", re.IGNORECASE)
MENTION_RE = re.compile(r"^<@!?(\d+)>$")


def parse_power_line(guild, line):
    """Turns '!setpower @Someone 1.2m' (or just '@Someone 1.2m') into (member, value, error)."""
    line = COMMAND_PREFIX_RE.sub("", line.strip())
    if not line:
        return None, None, None  # empty line, skip it
    parts = line.rsplit(None, 1)
    if len(parts) < 2:
        return None, None, f"`{line}` — missing the power value"
    who, value = parts[0].strip(), parts[1].strip()
    match = MENTION_RE.match(who)
    member = guild.get_member(int(match.group(1))) if match else find_member_by_name(guild, who.lstrip("@"))
    if member is None:
        return None, None, f"`{who}` — member not found (use an @mention)"
    return member, value, None


@bot.command(aliases=["setpowers"])
async def setpower(ctx, *, text=""):
    """One person:   !setpower @Someone 1.2m
    Many at once:  one per line in the same message (with or without "!setpower" at the start of each line)."""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return

    lines = [l for l in ctx.message.content.splitlines() if l.strip()]
    if not lines or not COMMAND_PREFIX_RE.sub("", lines[0].strip()) and len(lines) == 1:
        await ctx.send("Usage: `!setpower @member 1.2m` — or several lines, one member per line, in the same message.")
        return

    updated, problems = [], []
    async with ctx.typing():
        for line in lines:
            member, value, error = parse_power_line(ctx.guild, line)
            if error:
                problems.append(error)
                continue
            if member is None:
                continue
            try:
                result = await lembot_request("PUT", f"/v1/members/{member.id}/power",
                                              {"value": value, "setBy": str(ctx.author.id)})
                updated.append(f"{member.display_name} → {result['saved']['value']}")
            except RuntimeError as e:
                problems.append(f"{member.display_name} — Lembot rejected `{value}`: {e}")
            except Exception as e:
                problems.append(f"{member.display_name} — Lembot is not responding: {e}")
        if updated:
            await update_panel_message(ctx.bot)  # refresh the stats panel once, at the end

    if len(updated) == 1 and not problems:
        await ctx.send(f"✅ Power updated: **{updated[0]}**.")
        return
    reply = f"✅ **{len(updated)} updated**"
    if updated:
        reply += ": " + ", ".join(updated)
    if problems:
        reply += f"\n⚠️ **{len(problems)} not updated:**\n" + "\n".join(f"• {p}" for p in problems)
    for start in range(0, len(reply), 1900):  # Discord messages are limited to 2000 characters
        await ctx.send(reply[start:start + 1900])


@bot.command()
async def setclass(ctx, member: discord.Member, *, value):
    await admin_set(ctx, member, "class", {"class": value}, "class", "class")


@bot.command()
async def setlevel(ctx, member: discord.Member, *, value):
    await admin_set(ctx, member, "level", {"value": value}, "value", "level")


# ---- People who left the guild ----

def resolve_person(guild, text):
    """@mention, name or raw Discord ID -> (user_id, display_name) or (None, None)."""
    text = text.strip()
    match = MENTION_RE.match(text)
    if match or text.isdigit():
        user_id = int(match.group(1) if match else text)
        member = guild.get_member(user_id)
        return str(user_id), (member.display_name if member else str(user_id))
    member = find_member_by_name(guild, text.lstrip("@"))
    return (str(member.id), member.display_name) if member else (None, None)


@bot.command(aliases=["removemembers", "leftguild"])
async def removemember(ctx, *, text=""):
    """Marks people as former members: hidden everywhere and their data deleted.
    One per line:  !removemember @Someone   (an optional reason can go after a " - ")"""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    lines = [re.sub(r"^!(removemembers?|leftguild)\s*", "", l.strip(), flags=re.IGNORECASE)
             for l in ctx.message.content.splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        await ctx.send("Usage: `!removemember @member` (one per line for several). Add ` - reason` if you want.")
        return
    done, problems = [], []
    for line in lines:
        who, _, reason = line.partition(" - ")
        user_id, name = resolve_person(ctx.guild, who)
        if user_id is None:
            problems.append(f"`{who.strip()}` — not found (use an @mention or their Discord ID)")
            continue
        mark_former(user_id, name, reason.strip() or None, ctx.author.display_name)
        done.append(name)
    if done:
        await refresh_all_panels()
    reply = f"🧹 **{len(done)} removed from the guild data**" + (": " + ", ".join(done) if done else "")
    if problems:
        reply += "\n⚠️ Not removed:\n" + "\n".join(f"• {p}" for p in problems)
    reply += "\n-# Undo with `!restoremember @member`."
    await ctx.send(reply[:1990])


@bot.command()
async def restoremember(ctx, *, text=""):
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    user_id, name = resolve_person(ctx.guild, text)
    former = load_json(FORMER_FILE, {})
    if user_id is None or user_id not in former:
        await ctx.send("That person isn't marked as a former member.")
        return
    info = former.pop(user_id)
    save_json(FORMER_FILE, former)
    await update_panel_message(ctx.bot)
    await ctx.send(f"✅ **{info.get('name') or name}** is back in the guild data. "
                   "Their stats in Lembot are visible again (their old boss slot, 4v4 sign-up and power history were deleted).")


@bot.command()
async def cleanup(ctx):
    """Deletes the data of everyone who already left the Discord server."""
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    count, skipped = await cleanup_gone_members(f"!cleanup by {ctx.author}")
    if skipped:
        await ctx.send(f"⚠️ Cleanup not done: {skipped}.")
    else:
        await ctx.send(f"🧹 Cleanup done: removed the data of **{count}** people who left the server.")


@bot.command()
async def formermembers(ctx):
    if not is_mod(ctx):
        await ctx.send("You don't have permission to use this command.")
        return
    former = load_json(FORMER_FILE, {})
    if not former:
        await ctx.send("Nobody is marked as a former member.")
        return
    lines = [f"• **{info.get('name')}** (`{uid}`)" + (f" — {info['reason']}" if info.get("reason") else "")
             for uid, info in former.items()]
    text = f"**Former members ({len(former)}):**\n" + "\n".join(lines)
    for start in range(0, len(text), 1900):
        await ctx.send(text[start:start + 1900])


# ---- Events ----

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    print(f"📩 Message received: '{message.content}' in channel: '{message.channel.name}'")
    await bot.process_commands(message)


@bot.event
async def on_command_error(ctx, error):
    print(f"❌ Command error: {error}")

    if isinstance(error, commands.MemberNotFound):
        await ctx.send("⚠️ I couldn't find that member. Make sure to @mention them properly (select them from Discord's autocomplete list).")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"⚠️ Invalid argument: {error}")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"⚠️ Missing argument: {error.param.name}")
    elif isinstance(error, commands.CommandNotFound):
        pass  # Ignore unknown commands silently
    else:
        await ctx.send(f"⚠️ Something went wrong: {error}")


if TOKEN is None:
    raise ValueError("DISCORD_TOKEN not found. Check your .env file or environment variables.")

bot.run(TOKEN)
