import asyncio
import random
from enum import Enum, auto
from typing import List, Optional, Tuple

from .source import AudioTrack

class LoopMode(Enum):
    """Playback loop modes."""
    OFF = auto()
    TRACK = auto()
    QUEUE = auto()

class PlaybackQueue:
    """Thread-safe queue for managing playback order."""
    
    def __init__(self, max_size: int = 1000):
        self._tracks: List[AudioTrack] = []
        self.current_index: int = -1
        self.loop_mode: LoopMode = LoopMode.OFF
        self._lock = asyncio.Lock()
        self.max_size = max_size

    async def add(self, track: AudioTrack) -> bool:
        """Adds a single track to the end of the queue."""
        async with self._lock:
            return self._insert(track)

    def _insert(self, track):
        # Discard consumed history only when room is needed; keep looped queues intact.
        while len(self._tracks) >= self.max_size and self.current_index > 0 and self.loop_mode == LoopMode.OFF:
            self._tracks.pop(0)
            self.current_index -= 1
        if len(self._tracks) >= self.max_size and not track.metadata.get('recommended'):
            # Make room for a real request before rejecting it because autoplay filled the queue.
            for index in range(len(self._tracks) - 1, self.current_index, -1):
                if self._tracks[index].metadata.get('recommended'):
                    self._tracks.pop(index)
                    break
        if len(self._tracks) >= self.max_size:
            return False
        position = len(self._tracks)
        if not track.metadata.get('recommended'):
            position = next((i for i in range(max(0, self.current_index + 1), len(self._tracks))
                             if self._tracks[i].metadata.get('recommended')), position)
        self._tracks.insert(position, track)
        if self.current_index == -1:
            self.current_index = 0
        return True

    async def add_many(self, tracks: List[AudioTrack]) -> int:
        """Adds multiple tracks to the end of the queue."""
        async with self._lock:
            added = 0
            for track in tracks:
                if self._insert(track):
                    added += 1
                else:
                    break
            if self.current_index == -1 and added > 0:
                self.current_index = 0
            return added

    async def remove_recommendations(self):
        async with self._lock:
            split = max(0, self.current_index + 1)
            self._tracks[split:] = [t for t in self._tracks[split:] if not t.metadata.get('recommended')]

    async def clear_upcoming(self):
        async with self._lock:
            del self._tracks[max(0, self.current_index + 1):]

    async def add_recommendations(self, tracks):
        async with self._lock:
            known = {t.source_uri for t in self._tracks}
            added = 0
            for track in tracks:
                if track.source_uri not in known and self._insert(track):
                    known.add(track.source_uri)
                    added += 1
            return added

    async def remove(self, index: int) -> Optional[AudioTrack]:
        """Removes a track at the specified index."""
        async with self._lock:
            if 0 <= index < len(self._tracks):
                track = self._tracks.pop(index)
                if index < self.current_index:
                    self.current_index -= 1
                elif index == self.current_index and self.current_index >= len(self._tracks):
                    self.current_index = len(self._tracks) - 1 if self._tracks else -1
                return track
            return None

    async def move(self, from_idx: int, to_idx: int) -> bool:
        """Moves a track from one index to another."""
        async with self._lock:
            if 0 <= from_idx < len(self._tracks) and 0 <= to_idx < len(self._tracks):
                track = self._tracks.pop(from_idx)
                self._tracks.insert(to_idx, track)
                
                # Update current_index to track the playing song
                if from_idx == self.current_index:
                    self.current_index = to_idx
                elif from_idx < self.current_index <= to_idx:
                    self.current_index -= 1
                elif to_idx <= self.current_index < from_idx:
                    self.current_index += 1
                return True
            return False

    async def clear(self):
        """Clears all tracks from the queue."""
        async with self._lock:
            self._tracks.clear()
            self.current_index = -1

    async def shuffle(self):
        """Shuffles the remaining upcoming tracks."""
        async with self._lock:
            if self.current_index < 0 or len(self._tracks) <= self.current_index + 1:
                return
            
            upcoming_tracks = self._tracks[self.current_index + 1:]
            requested = [t for t in upcoming_tracks if not t.metadata.get('recommended')]
            recommended = [t for t in upcoming_tracks if t.metadata.get('recommended')]
            random.shuffle(requested)
            random.shuffle(recommended)
            self._tracks = self._tracks[:self.current_index + 1] + requested + recommended

    async def current(self) -> Optional[AudioTrack]:
        """Returns the currently playing track."""
        async with self._lock:
            if 0 <= self.current_index < len(self._tracks):
                return self._tracks[self.current_index]
            return None

    async def advance(self, force_next=False) -> Optional[AudioTrack]:
        """Advances to the next track, respecting the current loop mode."""
        async with self._lock:
            if not self._tracks:
                return None
                
            if self.loop_mode == LoopMode.TRACK and not force_next:
                pass # current_index stays same
            elif self.loop_mode == LoopMode.QUEUE:
                self.current_index = (self.current_index + 1) % len(self._tracks)
            else:
                if self.current_index + 1 < len(self._tracks):
                    self.current_index += 1
                else:
                    self.current_index = len(self._tracks) # past the end
                    return None
                    
            if 0 <= self.current_index < len(self._tracks):
                return self._tracks[self.current_index]
            return None

    async def go_back(self) -> Optional[AudioTrack]:
        """Moves back to the previous track."""
        async with self._lock:
            if not self._tracks:
                return None
                
            if self.current_index > 0:
                self.current_index -= 1
            else:
                if self.loop_mode == LoopMode.QUEUE:
                    self.current_index = len(self._tracks) - 1
                else:
                    self.current_index = 0
                    
            return self._tracks[self.current_index]

    async def get_page(self, page: int, per_page: int = 10) -> Tuple[List[AudioTrack], int, int]:
        """Returns a paginated view of the queue."""
        async with self._lock:
            total_pages = max(1, (len(self._tracks) + per_page - 1) // per_page)
            page = max(1, min(page, total_pages))
            start = (page - 1) * per_page
            end = start + per_page
            return self._tracks[start:end], page, total_pages

    def __len__(self) -> int:
        return len(self._tracks)

    @property
    def is_empty(self) -> bool:
        return len(self._tracks) == 0

    async def upcoming(self) -> List[AudioTrack]:
        """Returns all tracks scheduled to play after the current one."""
        async with self._lock:
            if 0 <= self.current_index < len(self._tracks):
                return self._tracks[self.current_index + 1:]
            return []
