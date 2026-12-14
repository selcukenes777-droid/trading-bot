# Run the bot in your browser (nothing to download)

[GitHub Codespaces](https://github.com/features/codespaces) gives you a free computer in the cloud that opens in a browser tab. The bot sets itself up there and runs in **paper mode** (real Coinbase prices and real news, fake money).

## Start it

1. Sign in to GitHub.
2. Open **https://codespaces.new/selcukenes777-droid/trading-bot?quickstart=1** and click **Create codespace** (or **Resume** if you made one before).
3. Wait 2–3 minutes while it sets up. A terminal at the bottom then shows the app's **password**.
4. The app opens in a new tab. If it doesn't, click the **PORTS** tab at the bottom and then the globe icon next to port 8080. Paste the password.

The app's address only works for you while you're signed in to GitHub.

## Good to know

- **It's free up to a limit:** a free GitHub account gets 120 core hours a month, which is about 60 hours of running this. See [GitHub's billing page](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces).
- **It's for trying the bot, not for 24/7 trading.** A codespace stops when you close the tab or leave it idle (30 minutes by default). When it stops, the bot stops too. For 24/7 use, see [DEPLOY.md](DEPLOY.md).
- Notifications work here too: tap **Turn on notifications** in the app (on a computer's browser; on a phone, use the cloud setup).
- **Don't put real-money Coinbase keys in a codespace.** Use paper mode here.
- To stop it yourself: github.com → your profile picture → **Your codespaces** → **⋯** → **Stop codespace**. Delete it there when you're done.
