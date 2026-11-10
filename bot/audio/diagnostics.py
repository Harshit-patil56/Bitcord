"""Audio levels and voice health metadata; never records audio or encryption keys."""
import array
import asyncio
import json
import math
import time

import discord


class MeteredVolumeTransformer(discord.PCMVolumeTransformer):
    def __init__(self, original, *, volume):
        super().__init__(original, volume=volume)
        self.frames_read = 0
        self.non_silent_frames = 0
        self.rms = 0
        self.peak = 0

    def read(self):
        data = super().read()
        if data:
            self.frames_read += 1
            if data.strip(b'\x00'):
                self.non_silent_frames += 1
            if self.frames_read % 50 == 1:
                samples = array.array('h', data)
                self.rms = int(math.sqrt(sum(sample * sample for sample in samples) / len(samples)))
                self.peak = max(abs(sample) for sample in samples)
        return data


async def write_voice_diagnostics(bot):
    await bot.wait_until_ready()
    path = bot.config.data_directory / 'voice-diagnostics.json'
    while not bot.is_closed():
        records = []
        for vc in bot.voice_clients:
            state = vc.guild.me.voice
            connection = getattr(vc, '_connection', None)
            session = getattr(connection, 'dave_session', None)
            source = vc.source
            buffer = getattr(source, 'original', None)
            player = bot._players.get(vc.guild.id)
            records.append({
                'guild_id': vc.guild.id, 'channel_id': vc.channel.id,
                'connected': vc.is_connected(), 'playing': vc.is_playing(),
                'paused': vc.is_paused(), 'server_mute': getattr(state, 'mute', None),
                'self_mute': getattr(state, 'self_mute', None),
                'dave_protocol': getattr(connection, 'dave_protocol_version', None),
                'dave_ready': getattr(session, 'ready', None),
                'can_encrypt': getattr(connection, 'can_encrypt', None),
                'rtp_sequence': vc.sequence, 'rtp_timestamp': vc.timestamp,
                'player_state': player.state.name if player else None,
                'volume': getattr(source, 'volume', None),
                'frames': getattr(source, 'frames_read', None),
                'non_silent_frames': getattr(source, 'non_silent_frames', None),
                'rms': getattr(source, 'rms', None), 'peak': getattr(source, 'peak', None),
                'buffer_frames': buffer.buffer.qsize() if hasattr(buffer, 'buffer') else None,
                'source_finished': buffer.finished.is_set() if hasattr(buffer, 'finished') else None,
            })
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'updated_at': time.time(), 'voices': records}))
        temporary.replace(path)
        await asyncio.sleep(5)
