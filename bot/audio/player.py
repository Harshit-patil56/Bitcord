import asyncio
import collections
import logging
import queue
import subprocess
import threading
import time
import os
import re
import shutil
import sys
from enum import Enum, auto
from pathlib import Path
from typing import Optional, List, Dict, Any

import discord
import yt_dlp

from .source import AudioTrack, SourceType
from .queue import PlaybackQueue, LoopMode
from .voice import VoiceManager
from .diagnostics import MeteredVolumeTransformer
from .encrypted_voice import BitcordVoiceClient
from .recommendations import MusicRecommendations
from ..ffmpeg import require_ffmpeg_executable

logger = logging.getLogger(__name__)

class AudioBufferRecoveryTimeout(TimeoutError):
    """Raised when a depleted YouTube buffer cannot refill in time."""


def music_encoder_options(channel) -> Dict[str, Any]:
    """Use the voice channel's available bitrate with full-band music encoding."""
    bitrate = max(16, min(384, int(channel.bitrate) // 1000))
    return dict(application='audio', bitrate=bitrate, bandwidth='full',
                signal_type='music', fec=True, expected_packet_loss=0.05)

def get_ytdlp_cmd() -> List[str]:
    """
    Returns the executable command list for running yt-dlp.
    Guarantees execution even if yt-dlp is not on system PATH by:
    1. Checking the virtualenv / Python bin directory where the running interpreter lives.
    2. Checking system PATH via shutil.which.
    3. Falling back to [sys.executable, '-m', 'yt_dlp'].
    """
    venv_bin = Path(sys.executable).parent
    for name in ('yt-dlp', 'yt-dlp.exe'):
        candidate = venv_bin / name
        if candidate.exists() and candidate.is_file():
            return [str(candidate)]

    which_bin = shutil.which('yt-dlp')
    if which_bin:
        return [which_bin]

    return [sys.executable, '-m', 'yt_dlp']


def find_cookie_file() -> Optional[Path]:
    """Finds cookies.txt across standard and fallback locations."""
    candidates = [
        Path("cookies.txt"),
        Path("data/cookies.txt"),
        Path.home() / "DiscordMusicBot" / "cookies.txt",
        Path.home() / "musicbot" / "cookies.txt",
    ]
    for p in candidates:
        try:
            if p.exists() and p.is_file() and p.stat().st_size > 0:
                return p
        except Exception:
            continue
    return None

def _get_cookie_header() -> Optional[str]:
    """Extracts critical cookies from cookies.txt for FFmpeg HTTP headers."""
    cookie_file = find_cookie_file()
    if cookie_file:
        try:
            cookies = []
            with open(cookie_file, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    parts = line.split('\t')
                    if len(parts) >= 7:
                        cookies.append(f"{parts[5]}={parts[6]}")
            if cookies:
                cookie_str = "; ".join(cookies)
                if len(cookie_str) > 4000:
                    critical = [
                        'SID', 'HSID', 'SSID', 'APISID', 'SAPISID',
                        '__Secure-1PSID', '__Secure-3PSID', '__Secure-1PAPISID', '__Secure-3PAPISID',
                        'LOGIN_INFO', 'PREF', 'VISITOR_INFO1_LIVE', '__Secure-BUCKET'
                    ]
                    filtered = [c for c in cookies if any(c.startswith(f"{k}=") for k in critical)]
                    cookie_str = "; ".join(filtered) if filtered else cookie_str[:4000]
                return cookie_str
        except Exception as e:
            logger.warning(f"Could not read cookies: {e}")
    return None

class YTDLPPipeAudio(discord.FFmpegPCMAudio):
    """Pipes audio directly from yt-dlp to FFmpeg stdin to eliminate 403 Forbidden errors."""
    def __init__(self, url: str, seek_seconds: float = 0, before_options: Optional[str] = None, options: Optional[str] = '-vn'):
        ffmpeg_executable = require_ffmpeg_executable()
        cmd = get_ytdlp_cmd() + [
            '--format', 'bestaudio/ba/b/best',
            '--no-playlist',
            '--quiet',
            '--no-warnings',
            '--remote-components', 'ejs:github',
        ]
        cookie_file = find_cookie_file()
        if cookie_file:
            cmd.extend(['--cookies', str(cookie_file)])
        else:
            logger.info("No YouTube cookies configured; account-restricted videos are unavailable.")
        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget
            cmd.extend(['--impersonate', 'chrome'])
        except Exception:
            pass
            
        if seek_seconds > 0:
            cmd.extend(['--download-sections', f'*{seek_seconds}-inf'])
            
        target = url if (url.startswith('http://') or url.startswith('https://')) else f"ytsearch1:{url}"
        cmd.extend(['-o', '-', target])
        
        self.ytdl_process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        self.download_errors = collections.deque(maxlen=8)
        self.stderr_thread = threading.Thread(target=self._read_download_errors, daemon=True)
        self.stderr_thread.start()
        super().__init__(
            self.ytdl_process.stdout,
            pipe=True,
            before_options=before_options,
            options=options,
            executable=ffmpeg_executable,
        )

    def _read_download_errors(self):
        for line in self.ytdl_process.stderr:
            self.download_errors.append(line.decode('utf-8', errors='replace').strip()[:2048])

    def read(self):
        data = super().read()
        if not data and self.ytdl_process:
            try:
                code = self.ytdl_process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                code = self.ytdl_process.poll()
            if code not in (None, 0):
                self.stderr_thread.join(timeout=0.5)
                detail = ' '.join(self.download_errors) or f'yt-dlp exited with status {code}'
                raise RuntimeError(f'YouTube audio download failed: {detail}')
        return data

    def cleanup(self):
        if hasattr(self, '_process'):
            super().cleanup()
        ytdl_process = getattr(self, 'ytdl_process', None)
        if ytdl_process:
            try:
                ytdl_process.kill()
                ytdl_process.wait(timeout=1)
            except Exception:
                pass
            self.ytdl_process = None


class BufferedAudioSource(discord.AudioSource):
    """
    Wraps an AudioSource with a background worker thread and a thread-safe jitter buffer.
    Paces audio delivery and absorbs network delays/DASH fragment pauses, preventing 
    discord.py AudioPlayer from falling behind real-time (which causes sudden fast-forward catchup).
    """
    def __init__(
        self,
        original_source: discord.AudioSource,
        prebuffer_seconds: float = 5.0,
        rebuffer_timeout_seconds: float = 30.0,
    ):
        self.original = original_source
        self.chunks_per_sec = 50  # 50 chunks of 3840 bytes = 1 sec of 48kHz 16-bit stereo PCM
        self.prebuffer_chunks = int(prebuffer_seconds * self.chunks_per_sec)
        self.rebuffer_timeout_seconds = rebuffer_timeout_seconds
        
        # Buffer up to 10 seconds of decoded PCM audio (~1.9 MB in RAM)
        self.buffer = queue.Queue(maxsize=10 * self.chunks_per_sec)
        self.stopped = threading.Event()
        self.finished = threading.Event()
        self.ready = threading.Event()
        self.reader_error = None
        self._in_underflow = False
        self._underflow_started = None
        
        self.reader_thread = threading.Thread(target=self._reader_worker, daemon=True)
        self.reader_thread.start()
        logger.debug(f"BufferedAudioSource worker thread started (target pre-buffer: {self.prebuffer_chunks} chunks)")

    def _reader_worker(self):
        while not self.stopped.is_set():
            try:
                data = self.original.read()
                if not data:
                    self.finished.set()
                    self.ready.set()
                    break
                while not self.stopped.is_set():
                    try:
                        self.buffer.put(data, timeout=0.1)
                        if self.buffer.qsize() >= self.prebuffer_chunks:
                            self.ready.set()
                        break
                    except queue.Full:
                        continue
            except Exception as e:
                self.reader_error = e
                logger.error(f"Error in buffered reader: {e}")
                self.finished.set()
                self.ready.set()
                break

    def read(self) -> bytes:
        if self.stopped.is_set():
            return b''
        if self.buffer.empty() and self.finished.is_set():
            if self.reader_error:
                raise self.reader_error
            return b''

        if self.buffer.empty():
            if not self._in_underflow:
                logger.warning("YouTube audio buffer depleted; waiting for source refill")
                self._in_underflow = True
                self._underflow_started = time.monotonic()
            deadline = time.monotonic() + self.rebuffer_timeout_seconds
            while not self.stopped.is_set():
                if self.finished.is_set() or self.buffer.qsize() >= self.prebuffer_chunks:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AudioBufferRecoveryTimeout(
                        f"YouTube audio buffer did not refill within "
                        f"{self.rebuffer_timeout_seconds:g} seconds"
                    )
                self.stopped.wait(min(0.02, remaining))
            if self.stopped.is_set():
                return b''

        try:
            chunk = self.buffer.get_nowait()
            if self._in_underflow:
                elapsed = time.monotonic() - self._underflow_started
                logger.info("YouTube audio buffer recovered after %.2f seconds", elapsed)
                self._in_underflow = False
                self._underflow_started = None
            return chunk
        except queue.Empty:
            if self.finished.is_set():
                if self.reader_error:
                    raise self.reader_error
                return b''
            return self.read()

    def cleanup(self):
        self.stopped.set()
        self.ready.set()
        if hasattr(self.original, 'cleanup'):
            self.original.cleanup()


class PlayerState(Enum):
    """The current playback state of a GuildPlayer."""
    IDLE = auto()
    PLAYING = auto()
    PAUSED = auto()
    STOPPED = auto()
    ERROR = auto()

class GuildPlayer:
    """Central audio player for a specific Discord guild."""
    
    def __init__(self, bot: discord.Client, guild_id: int):
        self.bot = bot
        self.guild_id = guild_id
        self.queue = PlaybackQueue(max_size=getattr(getattr(bot, 'config', None), 'max_queue_size', 100))
        self.voice_manager = VoiceManager(bot)
        self.volume: float = 1.0
        self.history: collections.deque = collections.deque(maxlen=100)
        self.state: PlayerState = PlayerState.IDLE
        self._play_lock = asyncio.Lock()
        self._play_generation: int = 0  # Monotonic counter to ignore stale callbacks
        self.autoplay_enabled = getattr(getattr(bot, 'config', None), 'autoplay', True)
        self.recommendations = MusicRecommendations(find_cookie_file())
        self._recommendation_task = None
        self._recommendation_epoch = 0
        self.recommendation_status = 'Play a YouTube song to discover related music.'
        self.panel = None
        self._position_base = 0.0
        self._position_started = time.monotonic()
        self._current_track = None
        self._advance_lock = asyncio.Lock()
        self._skip_requested = False

    @property
    def position(self):
        value = self._position_base
        if self.state == PlayerState.PLAYING:
            value += time.monotonic() - self._position_started
        duration = self._current_track.duration if self._current_track else None
        return min(value, duration) if duration else value

    async def refresh_panel(self):
        if self.panel:
            try:
                await self.panel.refresh()
            except Exception:
                logger.debug('Player panel could not refresh.', exc_info=True)

    def _cancel_recommendations(self):
        self._recommendation_epoch += 1
        if self._recommendation_task and not self._recommendation_task.done():
            self._recommendation_task.cancel()
        self._recommendation_task = None

    def schedule_recommendations(self, seed):
        self._cancel_recommendations()
        if not self.autoplay_enabled or seed.source_type != SourceType.YOUTUBE:
            self.recommendation_status = ('Autoplay is off. Only requested tracks will play.' if not self.autoplay_enabled
                                          else 'Related music is available for YouTube songs.')
            return
        epoch = self._recommendation_epoch
        self.recommendation_status = 'Finding similar songs…'
        self._recommendation_task = asyncio.create_task(self._fill_recommendations(seed, epoch))

    async def _fill_recommendations(self, seed, epoch):
        try:
            upcoming = await self.queue.upcoming()
            existing = sum(bool(t.metadata.get('recommended')) for t in upcoming)
            if existing >= 3:
                self.recommendation_status = 'Related songs are ready in the queue.'
                return
            candidates = await self.recommendations.find(seed, [*self.history, *upcoming], limit=3 - existing)
            current = await self.queue.current()
            if (epoch != self._recommendation_epoch or not self.autoplay_enabled
                    or self.state not in (PlayerState.PLAYING, PlayerState.PAUSED)
                    or not current or current.id != seed.id):
                return
            added = await self.queue.add_recommendations(candidates)
            self.recommendation_status = (f'{added} related song(s) added after your requests.' if added
                                          else 'No new related songs found. Your queue is unchanged.')
        except asyncio.CancelledError:
            return
        except Exception as error:
            logger.info('Song recommendations unavailable: %s', type(error).__name__)
            self.recommendation_status = 'Recommendations are temporarily unavailable. Music continues normally.'
        finally:
            await self.refresh_panel()

    async def set_autoplay(self, enabled):
        self.autoplay_enabled = enabled
        self._cancel_recommendations()
        if not enabled:
            await self.queue.remove_recommendations()
            self.recommendation_status = 'Autoplay is off. Only requested tracks will play.'
        else:
            current = await self.queue.current()
            if current and self.state in (PlayerState.PLAYING, PlayerState.PAUSED):
                self.schedule_recommendations(current)
        await self.refresh_panel()

    async def clear_upcoming(self):
        self._cancel_recommendations()
        await self.queue.clear_upcoming()
        await self.refresh_panel()

    @property
    def guild_str(self) -> str:
        """Returns human-readable guild name and ID for logging."""
        guild = self.bot.get_guild(self.guild_id)
        if guild and guild.name:
            return f"'{guild.name}' (ID: {self.guild_id})"
        return f"guild {self.guild_id}"
        
    async def _extract_youtube_url(self, url_or_query: str) -> Dict[str, Any]:
        """Uses yt-dlp (and YouTube Data API when available) to resolve media metadata rapidly."""
        logger.info(f"Resolving YouTube media: '{url_or_query}' in {self.guild_str}")

        # 1. Instant resolution via official YouTube Data API if configured (< 200ms)
        if getattr(self.bot, 'youtube_service', None) and getattr(self.bot.youtube_service, 'enabled', False):
            yt_id_match = re.search(r'(?:v=|\/|youtu\.be\/)([0-9A-Za-z_-]{11})', url_or_query)
            if yt_id_match:
                video_id = yt_id_match.group(1)
                try:
                    video = await self.bot.youtube_service.get_video(video_id)
                    if video:
                        info = {
                            'title': video.title,
                            'uploader': video.channel_title,
                            'duration': video.duration_seconds,
                            'webpage_url': f"https://www.youtube.com/watch?v={video.id}",
                            'thumbnail': video.thumbnail_url,
                            'id': video.id,
                        }
                        logger.info(f"Resolved YouTube via Data API: '{info.get('title')}' (Duration: {info.get('duration')}s)")
                        return info
                except Exception as e:
                    logger.debug(f"YouTube Data API resolution skipped ({e}), falling back to yt-dlp...")

        # 2. Fast yt-dlp extraction
        cookie_file = find_cookie_file()
        is_verbose = bool(getattr(getattr(self.bot, 'config', None), 'log_ytdlp_verbose', False))

        ydl_options = {
            'format': 'bestaudio/ba/b/best',
            'noplaylist': True,
            'skip_download': True,
            'extract_flat': 'in_playlist',
            'quiet': not is_verbose,
            'verbose': is_verbose,
            'no_warnings': not is_verbose,
            'default_search': 'ytsearch',
            'source_address': '0.0.0.0',
            'remote_components': ['ejs:github'],
        }

        if cookie_file:
            ydl_options['cookiefile'] = str(cookie_file)

        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget
            ydl_options['impersonate'] = ImpersonateTarget.from_str('chrome')
        except Exception:
            pass
        
        target = url_or_query if (url_or_query.startswith('http://') or url_or_query.startswith('https://')) else f"ytsearch1:{url_or_query}"

        def extract():
            opts = dict(ydl_options)
            # Let yt-dlp choose supported clients for this authentication state.
            # Retain cookies on failures: anonymous retries cannot access restricted videos.
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target, download=False)
                if info and 'entries' in info:
                    info = info['entries'][0]
                return info

        info = await asyncio.to_thread(extract)
        if info:
            logger.info(f"Resolved YouTube: '{info.get('title')}' (Duration: {info.get('duration')}s)")
        return info

    async def play_track(self, track: AudioTrack, seek_seconds: float = 0):
        """Plays a specific audio track in the guild's voice channel."""
        async with self._play_lock:
            # Increment generation so any in-flight callback from a previous
            # track will see a stale generation and bail out.
            self._play_generation += 1
            current_gen = self._play_generation

            guild = self.bot.get_guild(self.guild_id)
            if not guild:
                self.state = PlayerState.ERROR
                return
                
            vc = guild.voice_client
            if not vc or not vc.is_connected():
                self.state = PlayerState.ERROR
                return

            if vc.is_playing() or vc.is_paused():
                vc.stop()

            audio_source = None
            try:
                ffmpeg_options = '-vn'
                before_options = ''
                
                if seek_seconds > 0:
                    before_options += f'-ss {seek_seconds} '

                if track.source_type == SourceType.LOCAL_FILE:
                    source_uri = track.source_uri
                    ffmpeg_executable = require_ffmpeg_executable()
                    audio_source = discord.FFmpegPCMAudio(
                        source_uri, 
                        before_options=before_options.strip() or None, 
                        options=ffmpeg_options,
                        executable=ffmpeg_executable,
                    )
                elif track.source_type == SourceType.YOUTUBE:
                    # Pipe yt-dlp into FFmpeg with fast probing and wrap in jitter buffer
                    # to eliminate network stutter, buffer starvation, and fast-forward catchup
                    pipe_before = f"-probesize 32k -analyzeduration 0 {before_options}".strip() or None
                    raw_source = YTDLPPipeAudio(
                        track.source_uri,
                        seek_seconds=seek_seconds,
                        before_options=pipe_before,
                        options=ffmpeg_options
                    )
                    config = getattr(self.bot, 'config', None)
                    prebuffer_seconds = getattr(config, 'youtube_prebuffer_seconds', 5.0)
                    rebuffer_timeout_seconds = getattr(config, 'youtube_rebuffer_timeout_seconds', 30.0)
                    audio_source = BufferedAudioSource(
                        raw_source,
                        prebuffer_seconds=prebuffer_seconds,
                        rebuffer_timeout_seconds=rebuffer_timeout_seconds,
                    )
                    # Fill the buffer before starting Discord's 20 ms audio clock.
                    # Keep the event loop responsive while the source starts.
                    if not await asyncio.to_thread(audio_source.ready.wait, rebuffer_timeout_seconds):
                        audio_source.cleanup()
                        raise AudioBufferRecoveryTimeout(
                            f"Audio stream did not become ready within "
                            f"{rebuffer_timeout_seconds:g} seconds"
                        )
                    if audio_source.buffer.empty():
                        error = audio_source.reader_error or RuntimeError('YouTube returned no playable audio')
                        audio_source.cleanup()
                        raise error
                else:
                    raise ValueError(f"Unknown source type: {track.source_type}")
                
                volume_transformer = MeteredVolumeTransformer(audio_source, volume=self.volume)

                # Create a generation-scoped callback.  When play_track() is
                # called again (skip, previous, seek, etc.) the generation
                # increments and this closure's captured `current_gen` will no
                # longer match → the callback returns immediately instead of
                # cascading through _advance_queue.
                def after_callback(error, *, _gen=current_gen):
                    if _gen != self._play_generation:
                        logger.debug(f"Ignoring stale playback callback (gen {_gen} vs current {self._play_generation})")
                        return
                    self._playback_finished(error)

                encoder_options = music_encoder_options(vc.channel)
                if isinstance(vc, BitcordVoiceClient):
                    await vc.wait_for_encryption()
                if current_gen != self._play_generation:
                    raise RuntimeError('Playback was stopped while the track was loading.')
                vc.play(volume_transformer, after=after_callback, **encoder_options)
                logger.info("Music encoder: 48 kHz stereo, %s kbps Opus, full bandwidth",
                            encoder_options['bitrate'])
                self.state = PlayerState.PLAYING
                self._current_track = track
                self._position_base = max(0, seek_seconds)
                self._position_started = time.monotonic()
                if seek_seconds == 0:
                    if not track.metadata.get('recommended'):
                        await self.queue.remove_recommendations()
                    self.schedule_recommendations(track)
                logger.info(f"Now playing: '{track.title}' [{track.source_type.name}] in {self.guild_str}")

                # Update bot presence to show currently playing track
                pm = getattr(self.bot, 'presence_manager', None)
                if pm:
                    await pm.set_playing(track.title, track.artist, track.playlist_name)
                await self.refresh_panel()
                
            except Exception as e:
                if current_gen != self._play_generation:
                    if audio_source:
                        audio_source.cleanup()
                    raise RuntimeError('Playback was interrupted before this track could start.') from None
                logger.error(f"Error playing track {track.title}: {e}")
                if isinstance(e, AudioBufferRecoveryTimeout):
                    await self._handle_buffer_recovery_timeout()
                else:
                    self.state = PlayerState.ERROR
                    asyncio.run_coroutine_threadsafe(self._advance_queue(), self.bot.loop)
                raise

    def _playback_finished(self, error: Optional[Exception]):
        """Callback invoked by discord.py when playback finishes naturally."""
        if error:
            logger.error(f"Playback error: {error}")
            if isinstance(error, AudioBufferRecoveryTimeout):
                asyncio.run_coroutine_threadsafe(self._handle_buffer_recovery_timeout(), self.bot.loop)
                return
            
        if self.state in (PlayerState.STOPPED, PlayerState.IDLE):
            return
            
        asyncio.run_coroutine_threadsafe(self._advance_queue(), self.bot.loop)

    async def _handle_buffer_recovery_timeout(self):
        if self.state in (PlayerState.STOPPED, PlayerState.IDLE):
            return
        self._position_base = self.position
        self.state = PlayerState.ERROR
        pm = getattr(self.bot, 'presence_manager', None)
        if pm:
            await pm.set_idle()
        await self.refresh_panel()

    async def _advance_queue(self):
        """Advances the queue and plays the next track."""
        async with self._advance_lock:
            await self._advance_queue_locked()

    async def _advance_queue_locked(self):
        if self.state == PlayerState.STOPPED:
            return
        # A quick skip can finish before related music has loaded.
        task = self._recommendation_task
        if not await self.queue.upcoming() and task and not task.done():
            await task
        if self.state == PlayerState.STOPPED:
            return
        current = await self.queue.current()
        if current:
            self.history.append(current)
            
        force_next = self._skip_requested
        self._skip_requested = False
        next_track = await self.queue.advance(force_next=force_next)
        if next_track:
            logger.info(f"Advancing to next track: '{next_track.title}' in {self.guild_str}")
            await self.play_track(next_track)
        else:
            logger.info(f"Queue reached end, entering IDLE state in {self.guild_str}")
            self.state = PlayerState.IDLE
            self._cancel_recommendations()
            self._position_base = 0
            # Revert bot presence to idle status
            pm = getattr(self.bot, 'presence_manager', None)
            if pm:
                await pm.set_idle()
            await self.refresh_panel()

    async def play(self, track: AudioTrack):
        """Adds a track to the queue and starts playing if idle."""
        if not await self.queue.add(track):
            raise RuntimeError('The queue is full. Remove a track before adding more.')
        if self.state in (PlayerState.IDLE, PlayerState.STOPPED, PlayerState.ERROR):
            next_track = await self.queue.current()
            if next_track:
                await self.play_track(next_track)
        await self.refresh_panel()

    async def pause(self):
        """Pauses the current playback."""
        guild = self.bot.get_guild(self.guild_id)
        if guild and guild.voice_client and guild.voice_client.is_playing():
            self._position_base = self.position
            guild.voice_client.pause()
            self.state = PlayerState.PAUSED
            logger.info(f"Playback paused in {self.guild_str}")
            pm = getattr(self.bot, 'presence_manager', None)
            if pm:
                await pm.set_paused()
            await self.refresh_panel()

    async def resume(self):
        """Resumes the paused playback."""
        guild = self.bot.get_guild(self.guild_id)
        if guild and guild.voice_client and guild.voice_client.is_paused():
            guild.voice_client.resume()
            self.state = PlayerState.PLAYING
            self._position_started = time.monotonic()
            logger.info(f"Playback resumed in {self.guild_str}")
            # Restore playing presence with current track
            current = await self.queue.current()
            pm = getattr(self.bot, 'presence_manager', None)
            if pm and current:
                await pm.set_playing(current.title, current.artist, current.playlist_name)
            await self.refresh_panel()

    async def stop(self):
        """Stops playback and clears the queue."""
        self.state = PlayerState.STOPPED
        self._skip_requested = False
        self._play_generation += 1
        self._cancel_recommendations()
        self._position_base = 0
        self._current_track = None
        guild = self.bot.get_guild(self.guild_id)
        if guild and guild.voice_client:
            guild.voice_client.stop()
        await self.queue.clear()
        logger.info(f"Playback stopped and queue cleared in {self.guild_str}")
        pm = getattr(self.bot, 'presence_manager', None)
        if pm:
            await pm.set_idle()
        await self.refresh_panel()

    async def skip(self):
        """Skips the currently playing track."""
        guild = self.bot.get_guild(self.guild_id)
        logger.info(f"Skip requested in {self.guild_str}")
        self._skip_requested = True
        if guild and guild.voice_client:
            if guild.voice_client.is_playing() or guild.voice_client.is_paused():
                guild.voice_client.stop() # triggers _playback_finished
            else:
                await self._advance_queue()

    async def previous(self):
        """Plays the previous track in the queue."""
        prev_track = await self.queue.go_back()
        if prev_track:
            logger.info(f"Returning to previous track: '{prev_track.title}' in {self.guild_str}")
            await self.play_track(prev_track)

    async def seek(self, seconds: float):
        """Seeks to a specific position in the current track."""
        current = await self.queue.current()
        if current:
            logger.info(f"Seeking to {seconds}s in track '{current.title}' ({self.guild_str})")
            await self.play_track(current, seek_seconds=seconds)

    async def set_volume(self, vol: float):
        """Sets the volume of the player."""
        self.volume = max(0.0, min(2.0, vol))
        guild = self.bot.get_guild(self.guild_id)
        if guild and guild.voice_client and guild.voice_client.source:
            if isinstance(guild.voice_client.source, discord.PCMVolumeTransformer):
                guild.voice_client.source.volume = self.volume
        logger.info(f"Volume changed to {int(self.volume * 100)}% in {self.guild_str}")
        await self.refresh_panel()

    async def set_loop(self, mode: LoopMode):
        """Sets the loop mode."""
        self.queue.loop_mode = mode
        logger.info(f"Loop mode changed to {mode.name} in {self.guild_str}")
        await self.refresh_panel()

    async def play_youtube(self, query: str, requester_id: int, requester_name: str) -> AudioTrack:
        """Searches or extracts a YouTube video and adds it to the queue."""
        info = await self._extract_youtube_url(query)
        
        track = AudioTrack(
            title=info.get('title', 'Unknown Title'),
            artist=info.get('artist') or info.get('uploader'),
            duration=float(info.get('duration', 0)) if info.get('duration') else None,
            source_type=SourceType.YOUTUBE,
            source_uri=info.get('webpage_url', query),
            stream_url=info.get('url'),
            requester_id=requester_id,
            requester_name=requester_name,
            thumbnail_url=info.get('thumbnail')
        )
        
        await self.play(track)
        return track

    async def play_youtube_playlist(self, url: str, requester_id: int, requester_name: str) -> List[AudioTrack]:
        """Extracts a YouTube playlist and adds its tracks to the queue."""
        logger.info(f"Extracting YouTube playlist: '{url}' in {self.guild_str}")
        cookie_file = find_cookie_file()
        is_verbose = bool(getattr(getattr(self.bot, 'config', None), 'log_ytdlp_verbose', False))

        ydl_options = {
            'extract_flat': True,
            'quiet': not is_verbose,
            'verbose': is_verbose,
            'no_warnings': not is_verbose,
            'remote_components': ['ejs:github'],
        }

        if cookie_file:
            ydl_options['cookiefile'] = str(cookie_file)

        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget
            ydl_options['impersonate'] = ImpersonateTarget.from_str('chrome')
        except Exception:
            pass
        
        def extract():
            opts = dict(ydl_options)
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=False)

        info = await asyncio.to_thread(extract)
        tracks = []
        
        if info and 'entries' in info:
            playlist_title = info.get('title')
            for entry in info['entries']:
                if entry:
                    track = AudioTrack(
                        title=entry.get('title', 'Unknown Title'),
                        artist=entry.get('uploader'),
                        duration=float(entry.get('duration', 0)) if entry.get('duration') else None,
                        source_type=SourceType.YOUTUBE,
                        source_uri=entry.get('url', entry.get('webpage_url', '')),
                        requester_id=requester_id,
                        requester_name=requester_name,
                        playlist_name=playlist_title
                    )
                    tracks.append(track)
                    
            added = await self.queue.add_many(tracks)
            tracks = tracks[:added]
            
            if self.state in (PlayerState.IDLE, PlayerState.STOPPED, PlayerState.ERROR):
                current = await self.queue.current()
                if current:
                    await self.play_track(current)

        logger.info(f"Loaded {len(tracks)} tracks from playlist '{info.get('title') if info else url}' into queue ({self.guild_str})")
        return tracks

    async def destroy(self):
        """Cleans up player resources and disconnects."""
        await self.stop()
        if self.panel:
            await self.panel.close()
            self.panel = None
        guild = self.bot.get_guild(self.guild_id)
        if guild:
            await self.voice_manager.disconnect(guild)
        pm = getattr(self.bot, 'presence_manager', None)
        if pm:
            await pm.set_idle()
