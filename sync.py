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
    """Main sync logic."""
    state = load_state()
    if force:
        log.info("Force flag set - clearing upload history")
        state['uploaded_guids'] = []
        save_state(state)
    episodes = fetch_episodes()
    log.info(f"Found {len(episodes)} episodes in feed")
    new_episodes = [
        ep for ep in episodes
        if ep['guid'] not in state['uploaded_guids']
    ]
    if not new_episodes:
        log.info("No new episodes to upload")
        return
    log.info(f"Found {len(new_episodes)} new episodes")
    if dry_run:
        for ep in new_episodes[:5]:
            mins = ep['duration_seconds'] // 60
            log.info(f"  Would upload: {ep['title']} ({mins}m)")
        return
    api = get_tonie_api()
    tonie = get_creative_tonie(api)
    current_duration = calculate_current_duration(tonie)
    log.info(f"Current Tonie duration: {int(current_duration // 60)}m {int(current_duration % 60)}s")
    for ep in new_episodes:
        needed_space = ep['duration_seconds']
        available = MAX_DURATION_SECONDS - current_duration
        while available < needed_space and tonie.chapters:
            log.info(f"Need to clear Tonie to make space (need {needed_space}s, have {available}s available)")
            api.clear_all_chapter_of_tonie(tonie)
            tonie = get_creative_tonie(api)
            current_duration = 0
            available = MAX_DURATION_SECONDS
            state['uploaded_guids'] = []
            save_state(state)
        if available < needed_space:
            log.warning(f"Cannot fit episode {ep['title']} ({needed_space}s), skipping")
            continue
        temp_path = None
        try:
            temp_path = download_episode(ep['url'], ep['title'])
            log.info(f"Uploading: {ep['title']}")
            api.upload_file_to_tonie(tonie, temp_path, ep['title'])
            state['uploaded_guids'].append(ep['guid'])
            current_duration += ep['duration_seconds']
            save_state(state)
            log.info(f"Uploaded successfully. Total duration now: {int(current_duration // 60)}m")
            tonie = get_creative_tonie(api)
        except Exception as e:
            log.error(f"Failed to upload {ep['title']}: {e}")
        finally:
            if temp_path and os.path.exists(temp_path):
                os.remove(temp_path)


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
