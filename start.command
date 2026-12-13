#!/bin/bash
# Mac: double-click this file to start the bot.
cd "$(dirname "$0")"
python3 start.py
echo
read -n 1 -s -r -p "Bot stopped. Press any key to close this window."
