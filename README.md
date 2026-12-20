# Reaction Role Bot

The bot posts a menu message in one of your channels. When someone reacts with an emoji, they get
the matching role. When they remove the reaction, the role is taken away. You choose which emoji
gives which role in `config.toml`.

Setup takes about 10 minutes.

---

## 1. Create the bot on Discord

1. Go to <https://discord.com/developers/applications> and click **New Application**. Give it a name,
   for example "Role Bot".
2. Open the **Bot** tab and click **Reset Token**, then **Copy**. Treat the token like a password,
   because anyone who has it can control your bot.
3. In Terminal, from this folder, run `cp .env.example .env` to create your token file, then
   `open -e .env` to edit it (it's hidden in Finder). Paste your token after `DISCORD_TOKEN=`, with no
   spaces or quotes, and save. `.env` is ignored by git, so the token never gets committed.
   You don't need to turn on any of the "Privileged Gateway Intents" switches.

## 2. Invite the bot to your server

1. In the Developer Portal, open **OAuth2** and copy the **Client ID**.
2. Open this link after replacing `YOUR_CLIENT_ID` with your ID:
   ```
   https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=268520512&scope=bot+applications.commands
   ```
3. Pick your server and click **Authorize**.

The link gives the bot these permissions: Manage Roles, View Channels, Send Messages, Embed Links,
Add Reactions and Read Message History.

## 3. Create the roles in your server

1. Go to **Server Settings → Roles** and create one role for each emoji in your menu. The current
   `config.toml` uses one role, named **WoWForever**.
2. **Important:** in the same role list, drag the bot's role (it has the same name as your bot)
   **above** every role it should hand out. Discord doesn't let a bot give out a role that is ranked
   higher than its own. This is the most common reason a reaction-role bot "doesn't work".

## 4. Choose your emoji and roles

Edit `config.toml`. Each `[[roles]]` block pairs one emoji with one role:

```toml
[[roles]]
emoji = "🎮"
role = "Gamer"            # the role's exact name (or its ID)
label = "Gaming channels" # optional text shown in the menu
```

To use one of your server's custom emoji, type `\:emojiname:` in Discord and send it. Discord will
show something like `<:emojiname:112233445566778899>`. Put that whole thing in `emoji = "..."`.

## 5. Install and start the bot

In Terminal, from this folder:

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt
```

```bash
caffeinate -i .venv/bin/python bot.py
```

`caffeinate -i` keeps your Mac from going to sleep on its own for as long as the bot runs. Without
it, your Mac's normal sleep settings apply. When you see `Logged in as ...` and
`Slash commands ready in <your server>`, the bot is online. Keep that Terminal window open, because
closing it stops the bot. To stop the bot, press Ctrl+C in that window. Next time, you only need the
last command.

## 6. Post the menu

In Discord, go to the channel where you want the menu (for example `#roles`) and type:

- **`/rolemenu post`** posts the menu in that channel and adds the emoji reactions. Only you see the
  reply, which also lists any setup problems (a missing role, the bot's role ranked too low, and so
  on). If you post again, the new menu replaces the old one, and the old one stops giving roles.
- **`/rolemenu refresh`** reloads `config.toml` and updates the existing menu in place. Use it after
  you add, remove or rename roles, so members keep their existing reactions.

Only members with the Manage Roles permission can see these commands.

---

## Making channels visible only to a role

Do this for each channel you want to lock:

1. Right-click the channel → **Edit Channel → Permissions**.
2. Turn on **Private Channel**, or set **View Channel** to ❌ for `@everyone`.
3. Click **Add members or roles**, pick the role (for example **Gamer**), and set **View Channel** to ✅.

If you lock a whole category this way, every channel inside it that is synced to the category
follows the same rules.

## Keeping the bot online

The bot is online only while `bot.py` is running. If your Mac sleeps or the Terminal window closes,
the bot goes offline. When it comes back, either because you restarted it or because your Mac woke
up, it hands out roles for any reactions added while it was offline. It does **not** take roles away
for reactions removed during that time.

Starting the bot with `caffeinate -i` (step 5) stops your Mac from sleeping on its own. Closing the
lid still puts most MacBooks to sleep, unless an external monitor is connected, so leave the lid open
and keep it plugged in.

To keep it online all the time, run the same files on an always-on machine, such as a Raspberry Pi
or a small cloud server.

## Troubleshooting

| What you see | Fix |
| --- | --- |
| `/rolemenu` doesn't show up | Restart the bot. Make sure you invited it with the link from step 2, which includes `applications.commands`. Press Ctrl+R in Discord to reload. |
| Reacting does nothing | Check the Terminal window for a warning. Usually the bot's role is ranked below the role it is trying to give (see step 3). |
| "Discord rejected the token" | In the Developer Portal, go to **Bot → Reset Token** and paste the new token into `.env`. |
| "Problem in config.toml" | The message names the problem. A common cause is a missing quote around an emoji or role name. |

## Files

- `bot.py` is the bot itself.
- `config.toml` sets which emoji gives which role.
- `requirements.txt` lists the Python packages the bot needs. It also needs Python 3.11 or newer.
- `.env` holds your bot token. Keep it private and never share or upload it. It isn't in this repo.
- `.env.example` lists the variable names that `.env` needs.
- `state.json` records which message is the menu (server, channel and message IDs). The bot rewrites it
  each time you run `/rolemenu post`, so commit it again after posting a new menu.
