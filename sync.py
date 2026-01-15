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
from tonie_api import TonieAPI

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
    return {'uploaded_guids': [], 'chapters': []}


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
    api.households_update()
    print("\n=== Your Tonies Setup ===\n")
    for hid, household in api.households.items():
        print(f"Household: {hid}")
        household.creativetonies_update()
        for tid, tonie in household.creativetonies.items():
            print(f"  Creative Tonie: {tid}")
            print(f"    Name: {tonie.name}")
            total_secs = sum(c.seconds for c in tonie.chapters) if tonie.chapters else 0
            print(f"    Current duration: {total_secs // 60}m {total_secs % 60}s")
            print(f"    Chapters: {len(tonie.chapters) if tonie.chapters else 0}")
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
    suffix = '.mp3'
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, 'wb') as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)
    log.info(f"Downloaded to: {path}")
    return path


def get_creative_tonie(api):
    """Get the configured Creative Tonie."""
    household_id = os.getenv('TONIE_HOUSEHOLD_ID')
    creative_id = os.getenv('TONIE_CREATIVE_ID')
    if not household_id or not creative_id:
        log.error("TONIE_HOUSEHOLD_ID and TONIE_CREATIVE_ID must be set in .env")
        log.error("Run 'python sync.py --list-tonies' to find your IDs")
        sys.exit(1)
    api.households_update()
    if household_id not in api.households:
        log.error(f"Household {household_id} not found")
        sys.exit(1)
    household = api.households[household_id]
    household.creativetonies_update()
    if creative_id not in household.creativetonies:
        log.error(f"Creative Tonie {creative_id} not found")
        sys.exit(1)
    return household.creativetonies[creative_id]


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
    log.info(f"Current Tonie duration: {current_duration // 60}m {current_duration % 60}s")
    for ep in new_episodes:
        needed_space = ep['duration_seconds']
        available = MAX_DURATION_SECONDS - current_duration
        while available < needed_space and tonie.chapters:
            oldest = tonie.chapters[0]
            log.info(f"Removing oldest chapter to make space: {oldest.title}")
            tonie.remove_all_chapters()
            tonie = get_creative_tonie(api)
            current_duration = calculate_current_duration(tonie)
            available = MAX_DURATION_SECONDS - current_duration
            state['uploaded_guids'] = [
                g for g in state['uploaded_guids']
                if g != oldest.title
            ]
        if available < needed_space:
            log.warning(f"Cannot fit episode {ep['title']} ({needed_space}s), skipping")
            continue
        temp_path = None
        try:
            temp_path = download_episode(ep['url'], ep['title'])
            log.info(f"Uploading: {ep['title']}")
            tonie.upload(temp_path, ep['title'])
            state['uploaded_guids'].append(ep['guid'])
            current_duration += ep['duration_seconds']
            save_state(state)
            log.info(f"Uploaded successfully. Total duration now: {current_duration // 60}m")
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
    tonie.remove_all_chapters()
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
