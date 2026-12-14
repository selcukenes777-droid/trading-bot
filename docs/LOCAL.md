# Run the bot on your own computer

This is the easiest way to start. The bot runs while your computer is on, and you use the app in your browser. You can move it to the cloud later with [DEPLOY.md](DEPLOY.md).

It starts in **paper mode**: real Coinbase prices, fake money. **You don't need a Coinbase API key for paper mode.**

---

## Step 1: Install Python (one time)

**Windows**
1. Go to [python.org/downloads](https://www.python.org/downloads/) and click the yellow **Download Python** button.
2. Run the installer. **Tick "Add python.exe to PATH"** at the bottom of the first screen, then click **Install Now**.

**Mac**
1. Go to [python.org/downloads](https://www.python.org/downloads/) and download the macOS installer.
2. Open it and click through the steps.

## Step 2: Download the bot

1. Open [github.com/selcukenes777-droid/trading-bot](https://github.com/selcukenes777-droid/trading-bot).
2. Click the green **Code** button → **Download ZIP**.
3. Unzip it: on Windows, right-click → *Extract All*; on a Mac, double-click it. Move the folder somewhere easy to find, like *Documents*.

(If you use git: `git clone https://github.com/selcukenes777-droid/trading-bot.git`)

## Step 3: Start it

**Windows:** in the folder, double-click **`start.bat`**.
If Windows shows "Windows protected your PC", click **More info → Run anyway**.

**Mac:** in the folder, right-click **`start.command`** → **Open** → **Open**. You only need right-click the first time; after that a double-click works.
If that doesn't work, open the *Terminal* app, type `cd ` (with a space), drag the bot folder into the window, press Enter, then run `python3 start.py`.

The first start takes a minute or two while it installs what it needs. Then:
- a black window shows the app's address and your **password**. Save the password in your password manager.
- your browser opens the app, already logged in.

**Keep the black window open.** Closing it stops the bot.

## Step 4: Use it

- The app is at **http://127.0.0.1:8080** while the bot is running.
- It's **fully automatic**: it buys and sells on its own, day and night, within your limits.
- If you'd rather approve trades yourself during the day, open **Settings** and turn on *Ask me before trading during the day*. Trades then wait for you to tap **Approve** or **Reject**, and if you don't answer within 10 minutes there's no trade.
- At night it trades on its own. In the app's **Settings**, you can turn off *Trade on its own at night*.
- Settings also lets you change the budget, the daily loss limit and the hours.

**Your computer must stay on and awake** for the bot to work:
- **Windows:** Settings → System → Power → set *Sleep* to **Never** while plugged in.
- **Mac:** System Settings → Battery (or Energy) → turn on *Prevent automatic sleeping when the display is off*.

If the computer sleeps or shuts down, the bot stops, including watching the stop-losses on open trades. Start it again with Step 3.

## Using the app on your phone (optional)

By default, the app only works on the computer itself. That's the safest setup. To reach it from your phone:

1. Install **Tailscale** (free) on the computer and the phone from [tailscale.com/download](https://tailscale.com/download), and sign in with the same account on both.
2. Stop the bot. Start it again from a terminal in the bot folder with `python3 start.py --phone` (on Windows: `py start.py --phone`).
3. On the phone, open `http://<your computer's Tailscale name>:8080` and log in with the password.

Don't open port 8080 on your home router to the internet.

## Later: real money from your computer

Do this only after a few weeks of paper trading:

1. Make a **new** API key at [portal.cdp.coinbase.com](https://portal.cdp.coinbase.com) with **View + Trade** only, **no Transfer**.
2. For the IP allowlist, add your home IP address. You can see it at [whatismyip.com](https://www.whatismyip.com). Home IPs sometimes change. If the bot starts showing Coinbase "unauthorized" errors, update the allowlist.
3. Open the `.env` file in the bot folder with Notepad (Windows) or TextEdit (Mac). Fill in `COINBASE_API_KEY` and `COINBASE_API_SECRET` from the downloaded key file, as described in [DEPLOY.md step 5b](DEPLOY.md#5b-put-the-key-on-the-server), and set `TRADEBOT_LIVE_CONFIRMED=yes`.
4. Open `config.yaml` the same way, change `mode: paper` to `mode: live`, and set your `risk:` limits.
5. Restart the bot.

Never paste the key into a chat, email or message, including with Claude.

## Files the bot creates in its folder

| File | What it is |
|---|---|
| `.env` | your secrets (app password, Coinbase key). Never share it. |
| `config.yaml` | your settings |
| `state/` | open trades, trade history, settings changed in the app |
| `.venv/` | the bot's own Python setup. Delete it if something breaks, and it's rebuilt on the next start. |
