# Run the bot in the cloud, 24/7

This guide puts the bot on a small server in London that runs all day and night. You don't need to know Linux: you copy and paste a few commands into a browser window.

**What you get**
- The bot and the phone app running 24/7. They restart on their own if they crash or the server reboots.
- The app at its own `https://` web address, with a password.
- A fixed server IP address you can lock your Coinbase key to.

**Cost:** a DigitalOcean "Basic" server with 1 GB of memory costs **$6 a month** (plus VAT in the UK). Its public IPv4 address is included, and it stays the same for as long as the server exists.

**Time:** about 20 minutes.

---

## Step 1: Create the server

1. Sign up at [digitalocean.com](https://www.digitalocean.com) and turn on **two-factor authentication** (top right → *My Account* → *Security*).
2. Click **Create → Droplets**.
3. Choose:
   - **Region:** London
   - **Image:** Ubuntu 24.04 (LTS)
   - **Size:** Basic → Regular → **$6/mo (1 GB / 1 CPU)**
   - **Authentication:** *Password*. Pick a long password and keep it in your password manager. (SSH keys are safer if you know how to use them.)
   - **Hostname:** `trading-bot`
4. Click **Create Droplet** and wait about a minute.
5. Write down the server's **IPv4 address**, for example `167.99.12.34`. This is the IP you'll put on your Coinbase key later.

## Step 2: Install the bot

1. In DigitalOcean, click the droplet, then **Access → Launch Droplet Console**. A black terminal window opens in your browser, already logged in.
2. Paste this and press Enter:

   ```bash
   git clone https://github.com/selcukenes777-droid/trading-bot.git /opt/trading-bot
   cd /opt/trading-bot
   bash deploy/setup.sh
   ```

3. Wait a few minutes. At the end it prints a box like this:

   ```
    App:       https://167-99-12-34.sslip.io
    Password:  aB3...xyz
    Server IP to allowlist on your Coinbase key:  167.99.12.34
   ```

   Save the password in your password manager.

The setup script also:
- installs Docker,
- turns on a firewall so only the web app and SSH can be reached,
- turns on automatic security updates,
- creates `/opt/trading-bot/.env` for your secrets, readable only by the server's admin account,
- starts in **paper mode** (fake money).

## Step 3: Open the app on your phone

1. On your phone, open the `https://…sslip.io` address from Step 2. The first visit can take up to a minute while the free HTTPS certificate is created.
2. Enter the password.
3. Install it:
   - **iPhone:** in Safari, tap Share → **Add to Home Screen**.
   - **Android:** in Chrome, tap ⋮ → **Install app** (or *Add to Home screen*).

It now opens like a normal app.

4. **Turn on notifications:** open the app from your home screen and tap **Turn on notifications**, then **Allow**. The bot trades on its own, and your phone gets a notification every time it buys or sells. If you turn on *Ask me before trading during the day* in Settings, you also get a notification when a trade needs your OK. Tap it, and the app opens on the trade with **Approve** and **Reject** buttons.
   - **iPhone:** notifications only work after you add the app to your home screen and open it from there (iOS 16.4 or newer).
   - **Android:** works straight from Chrome too.
   - You can turn them on for several devices (phone and laptop). Settings → Notifications has **Send a test**.

## Step 4: Let it paper-trade first

Leave it in paper mode for at least 2 weeks. Watch **Trades** and **Scans** in the app. Only switch to real money if the results look good after fees.

---

## Step 5: Switch to real money (only when you're ready)

### 5a. Make a fresh Coinbase API key

Your earlier key was shared in a chat, so **delete it** in the Coinbase Developer Platform and make a new one. Never paste a key into any chat, email or message, including with Claude.

1. Go to [portal.cdp.coinbase.com](https://portal.cdp.coinbase.com) → **API keys** → **Create API key**.
2. Permissions: tick **View** and **Trade** only. **Do not tick Transfer.**
3. Under **API restrictions → IP allowlist**, add your server's IPv4 address from Step 1 (e.g. `167.99.12.34`). The key then only works from your server, so a stolen copy is useless anywhere else.
4. Create it and **download** the key file (`cdp_api_key.json`). Open it on your computer with a text editor. It contains two values you need: `name` and `privateKey`.

### 5b. Put the key on the server

In the droplet console:

```bash
nano /opt/trading-bot/.env
```

This opens a simple editor. Use the arrow keys to move around and fill in these lines, copying the values from `cdp_api_key.json` **without the surrounding quotes**:

```
COINBASE_API_KEY=organizations/…/apiKeys/…
COINBASE_API_SECRET=-----BEGIN EC PRIVATE KEY-----\nMHc…\n-----END EC PRIVATE KEY-----\n
TRADEBOT_LIVE_CONFIRMED=yes
```

Copy `privateKey` exactly as it appears in the file, on one line with the `\n` characters. Save with **Ctrl+O**, press Enter, then exit with **Ctrl+X**.

Then delete `cdp_api_key.json` from your computer's Downloads folder, or move it into your password manager.

### 5c. Set your limits and turn on live mode

```bash
nano /opt/trading-bot/config.yaml
```

- Change `mode: paper` to `mode: live`.
- Check `quote_currency` (`GBP` if your Coinbase account holds pounds).
- Set the `risk:` numbers: `budget`, `max_position` and `max_daily_loss`. You can change these later in the app too.

Save (Ctrl+O, Enter, Ctrl+X) and restart:

```bash
cd /opt/trading-bot && docker compose up -d
```

The app's badge now says **REAL MONEY** and shows your Coinbase balances.

**To go back to fake money:** set `mode: paper` again and run the same restart command.

---

## Everyday commands

Run these in the droplet console after `cd /opt/trading-bot`:

| What | Command |
|---|---|
| See what the bot is doing | `docker compose logs -f bot` (Ctrl+C to stop watching) |
| Restart | `docker compose restart` |
| Stop everything | `docker compose down` |
| Start again | `docker compose up -d` |
| Install updates | `git pull && docker compose up -d --build` |
| Show the app password again | `grep TRADEBOT_APP_TOKEN .env` |

Pause or resume trading, and sell a position right away, from the app.

## If something goes wrong

- **The app doesn't load:** run `docker compose ps`. Both `bot` and `caddy` should say *running*. Check `docker compose logs caddy` for HTTPS errors.
- **"Too many wrong passwords":** wait 15 minutes, or run `docker compose restart bot`.
- **Coinbase errors like 401/unauthorized:** check that the server's IP is on the key's allowlist and that the two lines in `.env` match the key file exactly. Then run `docker compose up -d`.
- **Lost phone, or you think the app password leaked:** generate a new password with `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`, put it in `TRADEBOT_APP_TOKEN` in `.env`, and run `docker compose up -d`.
- **You think the Coinbase key leaked:** delete it in the Coinbase Developer Platform right away, then make a new one (Step 5a).

## How it's set up (for the curious)

- `Dockerfile`: the bot image. It runs as a normal user, not as root.
- `docker-compose.yml`: two containers. **bot** runs the trading loop and the app. **caddy** gets a free HTTPS certificate and forwards to the bot. Only Caddy is reachable from the internet.
- `sslip.io` gives you a free web address that points at your server's IP, so you don't need to buy a domain. If you own a domain, point it at the server and change `DOMAIN=` in `.env`.
- Bot data (open positions, journal, settings changed in the app) lives in a Docker volume called `bot_state`. It survives restarts and updates.
