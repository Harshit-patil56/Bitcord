"""Related YouTube music from a seed's Mix, with an artist-search fallback."""
import asyncio
import logging
import re
from urllib.parse import parse_qs, urlparse

import yt_dlp

from .source import AudioTrack, SourceType

logger = logging.getLogger(__name__)


def video_id(url):
    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    if host == 'youtu.be':
        candidate = parsed.path.strip('/').split('/')[0]
    elif host in {'youtube.com', 'www.youtube.com', 'music.youtube.com', 'm.youtube.com'}:
        candidate = parse_qs(parsed.query).get('v', [''])[0]
    else:
        candidate = url
    return candidate if re.fullmatch(r'[0-9A-Za-z_-]{11}', candidate or '') else None


def title_key(title):
    title = re.sub(r'\b(official|music video|lyric video|lyrics|audio|visualizer|video|hd|4k)\b', '', title.lower())
    return re.sub(r'[^\w]+', '', title)


def artist_key(artist):
    if not artist:
        return None
    artist = re.sub(r'\s*-\s*Topic$', '', artist, flags=re.I)
    return re.sub(r'[^\w]+', '', artist.casefold())


class MusicRecommendations:
    def __init__(self, cookie_file=None):
        self.cookie_file = cookie_file

    async def find(self, seed, excluded, limit=3):
        if seed.source_type != SourceType.YOUTUBE:
            return []
        return await asyncio.wait_for(asyncio.to_thread(self._find, seed, excluded, limit), timeout=25)

    def _find(self, seed, excluded, limit):
        options = {
            'extract_flat': True, 'skip_download': True, 'quiet': True,
            'no_warnings': True, 'playlistend': 12, 'socket_timeout': 7,
            'retries': 0, 'extractor_retries': 0,
        }
        if self.cookie_file:
            options['cookiefile'] = str(self.cookie_file)
        seen_ids = {video_id(t.source_uri) for t in [seed, *excluded]}
        seen_titles = {title_key(t.title) for t in [seed, *excluded]}
        seed_id = video_id(seed.source_uri)
        targets = []
        if seed_id:
            targets.append(f'https://www.youtube.com/watch?v={seed_id}&list=RD{seed_id}')
        targets.append(f'ytsearch10:{seed.title} similar songs')
        results = []
        for target in targets:
            try:
                with yt_dlp.YoutubeDL(options) as extractor:
                    info = extractor.extract_info(target, download=False) or {}
                for entry in info.get('entries') or []:
                    if not entry or entry.get('is_live') or entry.get('live_status') in {'is_live', 'is_upcoming'}:
                        continue
                    identity = video_id(entry.get('webpage_url') or entry.get('url') or entry.get('id', ''))
                    title = entry.get('title') or ''
                    key = title_key(title)
                    duration = entry.get('duration')
                    if (not identity or not key or identity in seen_ids or key in seen_titles
                            or (duration is not None and not 60 <= float(duration) <= 900)
                            or entry.get('availability') not in {None, 'public', 'unlisted'}):
                        continue
                    seen_ids.add(identity)
                    seen_titles.add(key)
                    thumbnail = entry.get('thumbnail')
                    if not thumbnail and entry.get('thumbnails'):
                        thumbnail = entry['thumbnails'][-1].get('url')
                    results.append(AudioTrack(
                        title=title, artist=entry.get('artist') or entry.get('uploader'),
                        duration=float(duration) if duration else None,
                        source_type=SourceType.YOUTUBE,
                        source_uri=f'https://www.youtube.com/watch?v={identity}',
                        thumbnail_url=thumbnail, requester_name='Bitcord autoplay',
                        metadata={
                            'recommended': True,
                            'seed_title': seed.title,
                            'recommendation_rank': len(results),
                        },
                    ))
            except Exception as error:
                logger.info('Related music source unavailable (%s); trying the next source.', type(error).__name__)
        excluded_artist_counts = {}
        for track in [seed, *excluded]:
            key = artist_key(track.artist)
            if key:
                excluded_artist_counts[key] = excluded_artist_counts.get(key, 0) + 1

        selected = []
        remaining = list(results)
        while remaining and len(selected) < limit:
            track = min(
                remaining,
                key=lambda candidate: (
                    excluded_artist_counts.get(artist_key(candidate.artist), 0)
                    if artist_key(candidate.artist) else 0,
                    candidate.metadata['recommendation_rank'],
                ),
            )
            remaining.remove(track)
            selected.append(track)
            key = artist_key(track.artist)
            if key:
                excluded_artist_counts[key] = excluded_artist_counts.get(key, 0) + 1
        return selected
