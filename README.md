# trading-bot

A news-driven crypto trading agent for Coinbase.

Every cycle (default: every 30 minutes) it:

1. **Checks open trades** (every 2 minutes) and sells on take-profit, stop-loss, or when the holding time is up.
2. **Watches every liquid coin on Coinbase** (all coins with at least £25k of trading a day against your currency; stablecoins and wrapped tokens skipped), and **reads crypto news** from RSS feeds (CoinDesk, Cointelegraph, Decrypt by default) and scores each coin from -1 (bad news) to +1 (good news). Newer headlines count more.
3. **Reads the chart** (RSI on hourly prices): it looks at coins that just dipped even without news (as long as the news isn't bad), never buys a coin whose price just spiked, and sells winners into strength (when RSI spikes, or with a trailing stop once a trade is up 2%).
4. **Runs 5,000 Monte Carlo scenarios** for every coin that passes steps 2–3. It replays the coin's real hourly price moves from the last 90 days (for a dip: the real 24 hours that followed past dips on that coin), adds a small, configurable tilt for good news, and trades each scenario exactly as the bot would (take-profit, stop-loss, trailing stop, time limit, fees on both sides).
5. **Picks the most profitable trade that is also likely**: it must clear a minimum chance of profit (default 55%), a minimum expected return after fees (0.3%), and a limit on how bad the worst 5% of scenarios are. The highest expected return wins.
6. **Trades fully automatically** by default, day and night. If you want, turn on `approval.ask_during_day` (or the switch in the app) and it asks you first between 08:00 and 22:00 UK time (BST/GMT handled), in the phone app, on Telegram, or in the terminal. No answer within 10 minutes means no trade.
7. **Enforces hard risk limits**: total budget, size per trade, max open trades, a daily loss stop, and a cooldown per coin. The trade size is capped so that even a stop-loss with slippage stays within today's loss limit.

Everything it decides is logged to `state/journal-<mode>.jsonl` (headlines, simulation numbers, approvals, fills).

## Safety

- **Paper mode is the default**: real Coinbase prices, fake money. Nothing is bought.
- **Live mode needs two switches**: `mode: live` in `config.yaml` **and** `TRADEBOT_LIVE_CONFIRMED=yes` in the environment.
- **API keys come only from environment variables** (or a git-ignored `.env` file). Never commit them and never paste them into a chat. Create the Coinbase key with **View and Trade permissions only, never Transfer**, so a leaked key can't withdraw funds.
- `python -m tradebot halt` stops new trades immediately (open trades are still managed). `resume` undoes it.
- Stops are managed by the bot, not placed on the exchange. If the bot is offline, open trades are unprotected until it restarts.

The news score and the "news tilt" in the simulation are simple models, not proof of an edge. Run it in paper mode for a few weeks and look at the journal before using real money.

## 1-week paper trading test (runs by itself on GitHub)

The workflow `.github/workflows/paper-test.yml` runs the bot every 15 minutes for 7 days with **£200 of fake money**, real Coinbase prices and real news, fully automatic. Nothing to install or host.

- **See the results:** repo → **Actions** → **Paper trading test** → newest run → **Summary**.
- It switches itself off after 7 days and keeps the final results as a download on that run.
- **Start a fresh test:** Actions → Paper trading test → **Run workflow** → tick *Start a new test*.
- Settings for the test are in `papertest.yaml`.

## Try it in your browser (nothing to download)

Open **[codespaces.new/selcukenes777-droid/trading-bot](https://codespaces.new/selcukenes777-droid/trading-bot?quickstart=1)** while signed in to GitHub. It sets itself up and opens the app in paper mode. See [docs/BROWSER.md](docs/BROWSER.md). It's good for trying the bot, but it stops when idle, so it isn't for 24/7 use.

## Run it on your own computer

See **[docs/LOCAL.md](docs/LOCAL.md)**: install Python, then double-click `start.bat` (Windows) or `start.command` (Mac). It sets everything up, starts in paper mode and opens the app in your browser.

## Run it in the cloud 24/7

See **[docs/DEPLOY.md](docs/DEPLOY.md)**: a step-by-step guide for a £5-a-month DigitalOcean server in London, with automatic restarts and HTTPS for the phone app.

## Setup on your own computer

```bash
git clone https://github.com/selcukenes777-droid/trading-bot.git
cd trading-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml   # edit budget, limits, hours
cp .env.example .env                 # fill in on your own machine only
```

### Telegram approvals (recommended)

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token into `TELEGRAM_BOT_TOKEN` in `.env`.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id` into `TELEGRAM_CHAT_ID`.
3. Keep `approval.method: telegram` in `config.yaml`.

For terminal approvals set `approval.method: console` (only useful while you're watching the terminal).

### Coinbase API key (live mode only)

Create a key at the Coinbase Developer Platform (portal.cdp.coinbase.com → API keys) with **View + Trade** permissions only, and restrict it to your server's IP. From the downloaded `cdp_api_key.json`, put `name` in `COINBASE_API_KEY` and `privateKey` in `COINBASE_API_SECRET`, exactly as written in the file (one line, `\n` included).

## Phone app

```bash
python -m tradebot app      # runs the bot AND the app on http://127.0.0.1:8080
```

Set `TRADEBOT_APP_TOKEN` in `.env` to a long password first (`python3 -c "import secrets; print(secrets.token_urlsafe(24))"`).

The app shows today's and all-time profit, open trades (with a **Sell now** button), closed trades, the latest news scores and 5,000-scenario results, and lets you **pause/resume** the bot and change budget, limits and daytime hours. If you've turned on daytime approvals, trades waiting for your OK appear at the top with **Approve / Reject** buttons, and with **notifications turned on** (one tap in the app) your phone gets a push notification that opens straight to the trade. No app store and no third-party service needed: it uses standard Web Push. On iPhone, add the app to your home screen first. If Telegram is also set up, you get asked in both places and the first answer wins.

To use it on your phone, open it in the phone's browser and choose **Add to Home Screen**; it then opens like a normal app.

- Bot on your own computer: install [Tailscale](https://tailscale.com) on the computer and phone, run `python -m tradebot app --host 0.0.0.0`, and open `http://<computer's tailscale name>:8080` on the phone. Don't open the port to the whole internet.
- Bot on a cloud server: put it behind HTTPS (e.g. Caddy as a reverse proxy, or Tailscale) and keep the password long.

Switching between paper and real money is deliberately **not** possible from the app; it can only be done in `config.yaml` on the machine. Settings changed in the app are saved in `state/settings.json` and override `config.yaml`.

## Usage

```bash
python -m tradebot scan     # show news scores + 5,000-scenario results; never trades
python -m tradebot once     # one cycle
python -m tradebot run      # run forever
python -m tradebot status   # open trades and today's P/L
python -m tradebot halt     # stop opening trades
python -m tradebot resume
```

## Config

All settings are in `config.yaml` (see `config.example.yaml` for every option with comments). The main ones to set:

| Setting | Default | Meaning |
|---|---|---|
| `mode` | `paper` | `paper` or `live` |
| `quote_currency` | `GBP` | trade `BTC-GBP` etc. |
| `risk.budget` | 100 | most money in trades at once |
| `risk.max_position` | 25 | per trade |
| `risk.max_daily_loss` | 10 | no new trades once today's loss reaches this |
| `approval.ask_during_day` | false | true = ask you before each trade during the day |
| `approval.day_start` / `day_end` | 08:00 / 22:00 | UK hours when it asks you (if turned on) |
| `simulation.scenarios` | 5000 | Monte Carlo scenarios per trade |
| `simulation.take_profit_pct` / `stop_loss_pct` | 4 / 2.5 | exits |

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Layout

| File | What it does |
|---|---|
| `tradebot/news.py` | fetch and parse RSS/Atom feeds |
| `tradebot/sentiment.py` | score headlines per coin |
| `tradebot/market.py` | public Coinbase prices and hourly candles |
| `tradebot/montecarlo.py` | 5,000-scenario simulation |
| `tradebot/risk.py` | positions, P/L, risk limits |
| `tradebot/approval.py` | daytime window, Telegram / console approval |
| `tradebot/broker.py` | paper broker and Coinbase Advanced Trade broker |
| `tradebot/agent.py` | the cycle that ties it together |
| `tradebot/app.py`, `tradebot/web/` | phone app (API + installable web page) |
| `tradebot/push.py` | push notifications to your phone (Web Push) |
