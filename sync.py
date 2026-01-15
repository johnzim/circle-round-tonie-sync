#!/usr/bin/env python3
"""
Circle Round to Creative Tonie Sync

Downloads new episodes from the Circle Round ad-free RSS feed
and uploads them to a Creative Tonie, auto-removing oldest
episodes when approaching the 90-minute limit.
"""
import os
import sys
import json
import argparse
import tempfile
import logging
from pathlib import Path
import feedparser
import requests
from dotenv import load_dotenv
from tonie_api.api import TonieAPI

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
log = logging.getLogger(__name__)

STATE_FILE = Path(__file__).parent / 'state.json'
MAX_DURATION_SECONDS = int(os.getenv('MAX_DURATION_MINUTES', 90)) * 60


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {'uploaded_guids': []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


def get_tonie_api():
    email = os.getenv('TONIE_EMAIL')
    password = os.getenv('TONIE_PASSWORD')
    if not email or not password:
        log.error("TONIE_EMAIL and TONIE_PASSWORD must be set in .env")
        sys.exit(1)
    return TonieAPI(email, password)


def list_tonies():
    """List all households and Creative Tonies to help find IDs."""
    api = get_tonie_api()
    print("\n=== Your Tonies Setup ===\n")
    print("Households:")
    for h in api.get_households():
        print(f"  ID: {h.id}")
        print(f"  Name: {h.name}")
        print()
    print("Creative Tonies:")
    for t in api.get_all_creative_tonies():
        total_secs = sum(c.seconds for c in t.chapters) if t.chapters else 0
        print(f"  ID: {t.id}")
        print(f"  Name: {t.name}")
        print(f"  Household ID: {t.householdId}")
        print(f"  Duration: {int(total_secs // 60)}m {int(total_secs % 60)}s")
        print(f"  Chapters: {len(t.chapters) if t.chapters else 0}")
        print()


def fetch_episodes():
    """Fetch episodes from RSS feed, sorted by pub date (newest first)."""
    feed_url = os.getenv('RSS_FEED_URL')
    if not feed_url:
        log.error("RSS_FEED_URL must be set in .env")
        sys.exit(1)
    log.info(f"Fetching feed: {feed_url[:50]}...")
    feed = feedparser.parse(feed_url)
    episodes = []
    for entry in feed.entries:
        if not entry.get('enclosures'):
            continue
        duration = int(entry.get('itunes_duration', 0))
        if duration == 0:
            continue
        episodes.append({
            'guid': entry.get('id', entry.get('guid')),
            'title': entry.get('title', 'Unknown'),
            'url': entry.enclosures[0].href,
            'duration_seconds': duration,
            'pub_date': entry.get('published', ''),
        })
    episodes.sort(key=lambda x: x['pub_date'], reverse=True)
    return episodes


def download_episode(url, title):
    """Download episode to temp file, return path."""
    log.info(f"Downloading: {title}")
    response = requests.get(url, stream=True, timeout=300)
    response.raise_for_status()
    fd, path = tempfile.mkstemp(suffix='.mp3')
    with os.fdopen(fd, 'wb') as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)
    log.info(f"Downloaded to: {path}")
    return path


def get_creative_tonie(api):
    """Get the configured Creative Tonie."""
    creative_id = os.getenv('TONIE_CREATIVE_ID')
    if not creative_id:
        log.error("TONIE_CREATIVE_ID must be set in .env")
        log.error("Run 'uv run sync.py --list-tonies' to find your IDs")
        sys.exit(1)
    for t in api.get_all_creative_tonies():
        if t.id == creative_id:
            return t
    log.error(f"Creative Tonie {creative_id} not found")
    sys.exit(1)


def calculate_current_duration(tonie):
    """Calculate total duration of chapters on the Tonie."""
    if not tonie.chapters:
        return 0
    return sum(c.seconds for c in tonie.chapters)


def sync_episodes(dry_run=False, force=False):
    """
    Main sync logic.

    Strategy: Keep the Tonie filled with the newest episodes that fit in 90 min.
    - First run: Fill Tonie with newest episodes until full
    - Future runs: If new episodes exist, clear and refill with newest 90 min
    """
    state = load_state()
    if force:
        log.info("Force flag set - clearing state")
        state = {'uploaded_guids': [], 'newest_guid': None}
        save_state(state)
    episodes = fetch_episodes()
    log.info(f"Found {len(episodes)} episodes in feed")
    if not episodes:
        log.info("No episodes in feed")
        return
    newest_in_feed = episodes[0]['guid']
    newest_seen = state.get('newest_guid')
    if newest_seen == newest_in_feed:
        log.info("No new episodes since last sync")
        return
    log.info(f"New content available, syncing...")
    episodes_to_upload = []
    total_duration = 0
    for ep in episodes:
        if total_duration + ep['duration_seconds'] <= MAX_DURATION_SECONDS:
            episodes_to_upload.append(ep)
            total_duration += ep['duration_seconds']
        else:
            break
    log.info(f"Will upload {len(episodes_to_upload)} episodes ({int(total_duration // 60)}m total)")
    if dry_run:
        for ep in episodes_to_upload:
            mins = ep['duration_seconds'] // 60
            log.info(f"  Would upload: {ep['title']} ({mins}m)")
        return
    api = get_tonie_api()
    tonie = get_creative_tonie(api)
    if tonie.chapters:
        log.info(f"Clearing existing {len(tonie.chapters)} chapters from Tonie")
        api.clear_all_chapter_of_tonie(tonie)
        tonie = get_creative_tonie(api)
    state['uploaded_guids'] = []
    current_duration = 0
    for ep in episodes_to_upload:
        temp_path = None
        try:
            temp_path = download_episode(ep['url'], ep['title'])
            log.info(f"Uploading: {ep['title']}")
            api.upload_file_to_tonie(tonie, temp_path, ep['title'])
            state['uploaded_guids'].append(ep['guid'])
            current_duration += ep['duration_seconds']
            log.info(f"Uploaded successfully. Total duration now: {int(current_duration // 60)}m")
            tonie = get_creative_tonie(api)
        except Exception as e:
            log.error(f"Failed to upload {ep['title']}: {e}")
            break
        finally:
            if temp_path and os.path.exists(temp_path):
                os.remove(temp_path)
    state['newest_guid'] = newest_in_feed
    save_state(state)
    log.info(f"Sync complete. {len(state['uploaded_guids'])} episodes on Tonie.")


def clear_tonie():
    """Remove all chapters from the Creative Tonie."""
    api = get_tonie_api()
    tonie = get_creative_tonie(api)
    log.info(f"Clearing all chapters from {tonie.name}")
    api.clear_all_chapter_of_tonie(tonie)
    state = load_state()
    state['uploaded_guids'] = []
    save_state(state)
    log.info("Cleared!")


def main():
    parser = argparse.ArgumentParser(
        description='Sync Circle Round episodes to Creative Tonie'
    )
    parser.add_argument(
        '--list-tonies', action='store_true',
        help='List all households and Creative Tonies'
    )
    parser.add_argument(
        '--dry-run', action='store_true',
        help='Show what would be uploaded without doing it'
    )
    parser.add_argument(
        '--clear', action='store_true',
        help='Remove all chapters from the Creative Tonie'
    )
    parser.add_argument(
        '--force', action='store_true',
        help='Force re-upload of all episodes'
    )
    args = parser.parse_args()
    if args.list_tonies:
        list_tonies()
    elif args.clear:
        clear_tonie()
    else:
        sync_episodes(dry_run=args.dry_run, force=args.force)


if __name__ == '__main__':
    main()
