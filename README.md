# Circle Round → Creative Tonie Sync

Automatically downloads Circle Round podcast episodes and uploads them to a Creative Tonie.

## Setup

1. **Install dependencies**
   ```bash
   uv sync
   ```

2. **Configure credentials**

   Edit `.env` and add your Tonies login (same email/password as the Tonies app):
   ```
   TONIE_EMAIL=your@email.com
   TONIE_PASSWORD=your_password
   ```

3. **Find your Tonie IDs**
   ```bash
   uv run sync.py --list-tonies
   ```

   Copy the Household ID and Creative Tonie ID into `.env`:
   ```
   TONIE_HOUSEHOLD_ID=xxxxx
   TONIE_CREATIVE_ID=xxxxx
   ```

## Usage

```bash
# Sync new episodes (auto-removes oldest when hitting 90min limit)
uv run sync.py

# Preview what would be uploaded
uv run sync.py --dry-run

# Clear all episodes from the Tonie
uv run sync.py --clear

# Force re-sync (ignores upload history)
uv run sync.py --force

# List your Tonies and current content
uv run sync.py --list-tonies
```

## Cron Setup (3x daily)

Run every 8 hours (6am, 2pm, 10pm):

```bash
crontab -e
```

Add:
```
0 6,14,22 * * * cd /Users/jls/CodeBunk/tonies && uv run sync.py >> /tmp/tonie-sync.log 2>&1
```

## How It Works

1. Fetches latest episodes from your ad-free Circle Round RSS feed
2. Skips episodes already uploaded (tracked in `state.json`)
3. If the 90-minute limit would be exceeded, removes oldest episodes first
4. Downloads and uploads new episodes to your Creative Tonie
5. The Tonie will auto-sync next time it's placed on the Toniebox
