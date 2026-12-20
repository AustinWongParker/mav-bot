"""Reaction-role bot for a personal Discord server.

An admin runs /rolemenu post to put a role menu in a channel. Members react
with an emoji to get the matching role and remove the reaction to drop it.
Which emoji gives which role is set in config.toml.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import certifi

# Python from python.org on macOS has no trusted certificates of its own, so
# connecting to Discord fails with CERTIFICATE_VERIFY_FAILED. Point it at
# certifi's bundle. This must happen before discord (and aiohttp) is imported.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import discord  # noqa: E402
from discord import app_commands  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

# This bot never joins voice channels, so skip the "voice will NOT be supported" warnings.
discord.VoiceClient.warn_nacl = False
discord.VoiceClient.warn_dave = False

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.toml"
STATE_PATH = BASE_DIR / "state.json"  # remembers which message is the menu

log = logging.getLogger("rolebot")


# --------------------------------------------------------------------- config


class ConfigError(Exception):
    pass


def emoji_key(emoji: str | discord.PartialEmoji | discord.Emoji) -> str:
    """Key that matches a reaction to a config entry.

    Custom emoji match by ID, so renaming one doesn't break the menu.
    Regular emoji match by character, ignoring the invisible variation
    selector some keyboards add (so ❤️ and ❤ count as the same).
    """
    if isinstance(emoji, str):
        emoji = discord.PartialEmoji.from_str(emoji.strip())
    if emoji.id:
        return str(emoji.id)
    return (emoji.name or "").replace("️", "")


@dataclass
class RoleEntry:
    emoji: discord.PartialEmoji
    role: str  # role name or role ID
    label: str = ""

    @property
    def key(self) -> str:
        return emoji_key(self.emoji)


@dataclass
class Config:
    title: str
    description: str
    color: int
    entries: list[RoleEntry]

    def entry_for(self, emoji) -> RoleEntry | None:
        key = emoji_key(emoji)
        return next((e for e in self.entries if e.key == key), None)


def load_config() -> Config:
    try:
        with CONFIG_PATH.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"{CONFIG_PATH.name} wasn't found next to bot.py") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{CONFIG_PATH.name} has a typo: {e}") from None

    entries: list[RoleEntry] = []
    seen: set[str] = set()
    for n, item in enumerate(data.get("roles", []), start=1):
        emoji, role = item.get("emoji"), item.get("role")
        if not emoji or not role:
            raise ConfigError(f'[[roles]] block #{n} needs both an "emoji" and a "role"')
        entry = RoleEntry(
            emoji=discord.PartialEmoji.from_str(str(emoji).strip()),
            role=str(role).strip(),
            label=str(item.get("label", "")).strip(),
        )
        if entry.key in seen:
            raise ConfigError(f"{emoji} is used for more than one role")
        seen.add(entry.key)
        entries.append(entry)
    if not entries:
        raise ConfigError("add at least one [[roles]] block")

    raw_color = str(data.get("color", "#5865F2"))
    try:
        color = int(raw_color.lstrip("#"), 16)
    except ValueError:
        raise ConfigError(f'color "{raw_color}" should look like "#5865F2"') from None

    return Config(
        title=str(data.get("title", "Pick your roles")),
        description=str(data.get("description", "")),
        color=color,
        entries=entries,
    )


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- menu helpers


def find_role(guild: discord.Guild, ref: str) -> discord.Role | None:
    """Look a role up by ID (all digits) or by name (case doesn't matter)."""
    if ref.isdigit():
        return guild.get_role(int(ref))
    return discord.utils.find(lambda r: r.name.casefold() == ref.casefold(), guild.roles)


def role_problems(config: Config, me: discord.Member) -> list[str]:
    """Plain-English list of anything that would stop roles being handed out."""
    problems = []
    if not me.guild_permissions.manage_roles:
        problems.append(
            "I don't have the **Manage Roles** permission. Turn it on for my role "
            "in Server Settings → Roles."
        )
    for entry in config.entries:
        role = find_role(me.guild, entry.role)
        if role is None:
            problems.append(
                f"{entry.emoji} There's no role called **{entry.role}**. Create it in "
                "Server Settings → Roles (the name must match config.toml)."
            )
        elif role.managed or role.is_default():
            problems.append(f"{entry.emoji} {role.mention} is managed by Discord, so I can't hand it out.")
        elif role >= me.top_role:
            problems.append(
                f"{entry.emoji} {role.mention} is above my role. In Server Settings → Roles, "
                f"drag **{me.top_role.name}** higher than it."
            )
    return problems


def build_embed(config: Config, guild: discord.Guild) -> discord.Embed:
    lines = []
    for entry in config.entries:
        role = find_role(guild, entry.role)
        role_text = role.mention if role else f"**{entry.role}**"
        line = f"{entry.emoji}  {role_text}"
        if entry.label:
            line += f" — {entry.label}"
        lines.append(line)
    description = "\n\n".join(p for p in (config.description, "\n".join(lines)) if p)
    return discord.Embed(title=config.title, description=description, color=config.color)


async def sync_reactions(message: discord.Message, config: Config) -> list[str]:
    """Make the bot's own reactions on the menu match config.toml."""
    problems = []
    wanted = {e.key for e in config.entries}
    present = set()
    for reaction in message.reactions:
        if not reaction.me:
            continue
        key = emoji_key(reaction.emoji)
        if key in wanted:
            present.add(key)
        else:  # emoji was taken out of config.toml
            await message.remove_reaction(reaction.emoji, message.guild.me)
    for entry in config.entries:
        if entry.key in present:
            continue
        try:
            await message.add_reaction(entry.emoji)
        except discord.HTTPException:
            problems.append(
                f"I couldn't react with `{entry.emoji}`. A custom emoji has to be from a "
                "server I'm in, written like `<:name:112233445566778899>`."
            )
    return problems


def report(headline: str, problems: list[str]) -> str:
    text = headline
    if problems:
        text += "\n\n⚠️ Fix these so the menu works:\n" + "\n".join(f"• {p}" for p in problems)
    return text[:2000]  # Discord's message length limit


# ------------------------------------------------------------------------ bot


class RoleBot(discord.Client):
    def __init__(self, config: Config):
        # Default intents already include reaction events; no privileged intents needed.
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.tree.add_command(rolemenu)
        self.tree.on_error = self.on_command_error
        self.config = config
        self.state = load_state()
        self._started = False

    # ---- startup

    async def on_ready(self):
        log.info("Logged in as %s", self.user)
        if not self.guilds:
            log.warning("I'm not in any server yet. Invite me with the link from README.md.")
        if not self._started:  # on_ready also fires after reconnects
            self._started = True
            for guild in self.guilds:
                await self.sync_commands(guild)
        # Runs on every fresh connection, including after the computer wakes
        # from sleep, to hand out roles for reactions added while offline.
        await self.catch_up()

    async def on_guild_join(self, guild: discord.Guild):
        await self.sync_commands(guild)

    async def sync_commands(self, guild: discord.Guild):
        # Registering per server makes /rolemenu appear right away.
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        log.info("Slash commands ready in %s", guild.name)

    async def catch_up(self):
        """Hand out roles for reactions added while the bot was offline."""
        menu = await self.fetch_menu()
        if menu is None or menu.guild is None:
            return
        log.info("Checking the role menu for reactions added while I was offline")
        members: dict[int, discord.Member | None] = {}
        for reaction in menu.reactions:
            entry = self.config.entry_for(reaction.emoji)
            role = find_role(menu.guild, entry.role) if entry else None
            if role is None:
                continue
            async for user in reaction.users():
                if user.bot:
                    continue
                if user.id not in members:
                    members[user.id] = await self.get_member(menu.guild, user.id)
                if members[user.id]:
                    await self.set_role(members[user.id], role, give=True)

    # ---- reactions

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        target = await self.reaction_target(payload)
        if target:
            await self.set_role(*target, give=True)

    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        target = await self.reaction_target(payload)
        if target:
            await self.set_role(*target, give=False)

    async def reaction_target(self, payload) -> tuple[discord.Member, discord.Role] | None:
        """Who reacted and which role that emoji maps to, or None to ignore it."""
        if payload.guild_id is None or payload.message_id != self.state.get("message_id"):
            return None
        if payload.user_id == self.user.id:
            return None
        entry = self.config.entry_for(payload.emoji)
        guild = self.get_guild(payload.guild_id)
        if entry is None or guild is None:
            return None
        role = find_role(guild, entry.role)
        if role is None:
            log.warning("No role called %r in %s. Create it or fix config.toml.", entry.role, guild.name)
            return None
        member = payload.member or await self.get_member(guild, payload.user_id)
        if member is None or member.bot:
            return None
        return member, role

    async def set_role(self, member: discord.Member, role: discord.Role, *, give: bool):
        try:
            if give and role not in member.roles:
                await member.add_roles(role, reason="Reaction role menu")
                log.info("Gave %s to %s", role.name, member)
            elif not give and role in member.roles:
                await member.remove_roles(role, reason="Reaction role menu")
                log.info("Took %s from %s", role.name, member)
        except discord.Forbidden:
            log.warning(
                "Not allowed to change %s for %s. Give the bot Manage Roles and drag its role above %s.",
                role.name, member, role.name,
            )
        except discord.HTTPException as e:
            log.warning("Discord error changing %s for %s: %s", role.name, member, e)

    # ---- lookups

    @staticmethod
    async def get_member(guild: discord.Guild, user_id: int) -> discord.Member | None:
        member = guild.get_member(user_id)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(user_id)
        except discord.NotFound:  # they left the server
            return None

    async def fetch_menu(self) -> discord.Message | None:
        channel_id, message_id = self.state.get("channel_id"), self.state.get("message_id")
        if not (channel_id and message_id):
            return None
        try:
            channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
            return await channel.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden):
            return None

    async def on_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.error("Command failed", exc_info=error)
        text = f"❌ Something went wrong: {error}"
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)


# ------------------------------------------------------------- slash commands

rolemenu = app_commands.Group(
    name="rolemenu",
    description="Set up the reaction-role menu",
    guild_only=True,
    # Only people who can manage roles see these commands.
    default_permissions=discord.Permissions(manage_roles=True),
)


@rolemenu.command(name="post", description="Post the role menu in this channel (replaces any older menu)")
async def post_menu(interaction: discord.Interaction):
    bot: RoleBot = interaction.client
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        bot.config = load_config()
    except ConfigError as e:
        await interaction.followup.send(f"❌ Problem in config.toml: {e}", ephemeral=True)
        return

    guild = interaction.guild
    try:
        message = await interaction.channel.send(embed=build_embed(bot.config, guild))
    except discord.Forbidden:
        await interaction.followup.send(
            "❌ I can't post here. In this channel's permissions, let my role **View Channel**, "
            "**Send Messages**, **Embed Links**, **Add Reactions** and **Read Message History**.",
            ephemeral=True,
        )
        return

    old_menu = await bot.fetch_menu()
    bot.state = {"guild_id": guild.id, "channel_id": message.channel.id, "message_id": message.id}
    save_state(bot.state)

    problems = await sync_reactions(message, bot.config)
    problems += role_problems(bot.config, await guild.fetch_member(bot.user.id))
    headline = "✅ Role menu posted."
    if old_menu and old_menu.id != message.id:
        headline += f" The old menu ({old_menu.jump_url}) no longer gives roles, so you can delete it."
    await interaction.followup.send(report(headline, problems), ephemeral=True)


@rolemenu.command(name="refresh", description="Reload config.toml and update the existing menu")
async def refresh_menu(interaction: discord.Interaction):
    bot: RoleBot = interaction.client
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        bot.config = load_config()
    except ConfigError as e:
        await interaction.followup.send(f"❌ Problem in config.toml: {e}", ephemeral=True)
        return

    menu = await bot.fetch_menu()
    if menu is None or menu.guild is None or menu.guild.id != interaction.guild_id:
        await interaction.followup.send(
            "There's no role menu in this server yet (or it was deleted). Use `/rolemenu post` first.",
            ephemeral=True,
        )
        return

    await menu.edit(embed=build_embed(bot.config, interaction.guild))
    problems = await sync_reactions(menu, bot.config)
    problems += role_problems(bot.config, await interaction.guild.fetch_member(bot.user.id))
    await interaction.followup.send(report(f"✅ Menu updated: {menu.jump_url}", problems), ephemeral=True)


# ----------------------------------------------------------------------- main


def main():
    load_dotenv(BASE_DIR / ".env")
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token.startswith("paste"):
        sys.exit("No bot token found. Paste your bot token into the .env file (see README.md, step 1).")
    try:
        config = load_config()
    except ConfigError as e:
        sys.exit(f"Problem in config.toml: {e}")

    discord.utils.setup_logging(root=True)
    try:
        RoleBot(config).run(token, log_handler=None)
    except discord.LoginFailure:
        sys.exit(
            "Discord rejected the token. In the Developer Portal, go to Bot → Reset Token "
            "and paste the new one into .env."
        )


if __name__ == "__main__":
    main()
