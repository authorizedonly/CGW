# CGW — CryptoGammaWall Discord Bot

Automated bot that retrieves BTC and ETH Gamma Exposure data from CryptoGamma, captures the dashboard, and publishes the latest updates to Discord.

## Features

- BTC & ETH Gamma Exposure
- Automated dashboard screenshots
- Discord Webhook integration
- Automatic deletion of previous updates
- GitHub Actions automation
- No local machine required

## How It Works

```text
CryptoGamma
     ↓
   bot.py
     ↓
Dashboard Screenshot
     ↓
Discord Webhook
     ↓
Discord Channel

Each run:

Deletes the previous BTC and ETH messages.
Retrieves the latest CryptoGamma data.
Captures the BTC and ETH dashboards.
Sends both updates to Discord.
Saves the latest Discord message IDs.
Project Structure
CGW/
├── .github/
│   └── workflows/
│       └── gamma.yml
├── bot.py
├── requirements.txt
├── last_messages.json
└── README.md
Requirements
Python 3.12+
CryptoGamma API Token
Discord Webhook
GitHub Actions
Environment Variables

Configure these as GitHub Actions Secrets:

CRYPTOGAMMA_API_TOKEN
DISCORD_WEBHOOK_URL

Never commit API tokens or webhook URLs to the repository.

Schedule

The bot is configured to update twice daily:

Time (WIB)	Update
08:05	BTC + ETH
20:05	BTC + ETH

The workflow can also be triggered manually through GitHub Actions.

Data Source

CryptoGamma

CGW only retrieves and distributes the available CryptoGamma data. It does not execute trades.

License

For personal research and automation purposes.
