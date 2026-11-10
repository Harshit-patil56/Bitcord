"""A shared, live Discord music panel with transport and discovery controls."""
import asyncio
import logging

import discord

from bot.audio.queue import LoopMode
from bot.discord.permissions import PermissionLevel, get_user_permission

logger = logging.getLogger(__name__)


def timestamp(seconds):
    minutes, seconds = divmod(max(0, int(seconds or 0)), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes}:{seconds:02d}'


def track_line(track):
    title = discord.utils.escape_markdown(track.title[:90])
    badge = ' · Recommended' if track.metadata.get('recommended') else ''
    return f'**{title}** · {track.duration_str()}{badge}'


class NowPlayingView(discord.ui.View):
    """One player panel per guild; browsing is open to members in the same voice channel."""
    READ_CONTROLS = {'bitcord:queue', 'bitcord:suggestions', 'bitcord:refresh'}

    def __init__(self, player, interaction=None):
        super().__init__(timeout=None)
        self.player = player
        self.message = None
        self._ticker = None
        self._refresh_lock = asyncio.Lock()

    async def interaction_check(self, interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message('Use playback controls in your server.', ephemeral=True)
            return False
        if self.player and self.player.panel is not self:
            await interaction.response.send_message('This panel has been replaced. Open /control for the current player.', ephemeral=True)
            return False
        config = interaction.client.config
        custom_id = (getattr(interaction, 'data', None) or {}).get('custom_id')
        if custom_id not in self.READ_CONTROLS and get_user_permission(interaction.user, config.dj_role_name) < PermissionLevel.DJ:
            await interaction.response.send_message('You need the DJ role to control playback.', ephemeral=True)
            return False
        voice_client = interaction.guild.voice_client
        member_voice = interaction.user.voice
        if not voice_client or not member_voice or member_voice.channel.id != voice_client.channel.id:
            await interaction.response.send_message("Join Bitcord's voice channel to use this panel.", ephemeral=True)
            return False
        return True

    async def build_embed(self):
        player = self.player
        current = await player.queue.current()
        active = player.state.name in {'PLAYING', 'PAUSED'} and current
        status = 'Paused' if player.state.name == 'PAUSED' else 'Now playing'
        embed = discord.Embed(title=status if active else 'Ready to play', color=0x22D3EE)
        embed.set_author(name='BITCORD  /  MUSIC')
        if active:
            title = discord.utils.escape_markdown(current.title[:180])
            artist = discord.utils.escape_markdown((current.artist or 'Unknown artist')[:100])
            position = player.position
            duration = current.duration
            ratio = min(1, position / duration) if duration else 0
            cursor = min(11, int(ratio * 12))
            bar = '━' * cursor + '●' + '━' * (11 - cursor)
            embed.description = f'**{title}**\n{artist}\n\n`{timestamp(position)}  {bar}  {timestamp(duration) if duration else "LIVE / unknown"}`'
            if current.thumbnail_url and current.thumbnail_url.startswith('https://'):
                embed.set_thumbnail(url=current.thumbnail_url)
            embed.add_field(name='Added by', value=(current.requester_name or 'Unknown')[:100], inline=True)
        else:
            embed.description = 'Join voice and use **/play** to start a song.\nAutoplay can keep the music going with related tracks.'
        upcoming = await player.queue.upcoming()
        embed.add_field(name=f'Up next · {len(upcoming)}',
                        value='\n'.join(f'{i}. {track_line(t)}' for i, t in enumerate(upcoming[:3], 1)) or 'Your queue is empty.', inline=False)
        embed.add_field(name='Music discovery', value=player.recommendation_status[:300], inline=False)
        embed.set_footer(text=f'Volume {round(player.volume * 100)}%  ·  Repeat {player.queue.loop_mode.name.lower()}  ·  Autoplay {"on" if player.autoplay_enabled else "off"}')
        self.toggle_playback.label = 'Resume' if player.state.name == 'PAUSED' else 'Pause'
        self.toggle_playback.emoji = '▶️' if player.state.name == 'PAUSED' else '⏸️'
        self.toggle_autoplay.label = f'Autoplay {"on" if player.autoplay_enabled else "off"}'
        self.toggle_autoplay.style = discord.ButtonStyle.success if player.autoplay_enabled else discord.ButtonStyle.secondary
        self.cycle_loop.label = f'Repeat: {player.queue.loop_mode.name.lower()}'
        for item in (self.toggle_playback, self.skip_track, self.previous_track):
            item.disabled = not bool(active)
        return embed

    async def refresh(self):
        if not self.message or self.is_finished():
            return
        async with self._refresh_lock:
            try:
                await self.message.edit(embed=await self.build_embed(), view=self)
            except (discord.NotFound, discord.Forbidden):
                self.stop()
            except discord.HTTPException:
                logger.debug('Player panel refresh temporarily unavailable.')

    def bind(self, message):
        self.message = message
        self._ticker = asyncio.create_task(self._refresh_loop())

    async def _refresh_loop(self):
        while not self.is_finished():
            await asyncio.sleep(10)
            if self.player.state.name == 'PLAYING':
                await self.refresh()

    def stop(self):
        super().stop()
        if self._ticker and self._ticker is not asyncio.current_task():
            self._ticker.cancel()

    async def close(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
        self.stop()

    async def on_error(self, interaction, error, item):
        logger.warning('Player control failed: %s', type(error).__name__)
        message = 'That control could not complete. Check /control and try again.'
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    async def finish_action(self, interaction, action):
        await interaction.response.defer()
        await action()
        await self.refresh()

    @discord.ui.button(label='Previous', emoji='⏮️', custom_id='bitcord:previous', row=0)
    async def previous_track(self, interaction, button):
        await self.finish_action(interaction, self.player.previous)

    @discord.ui.button(label='Pause', emoji='⏸️', style=discord.ButtonStyle.primary, custom_id='bitcord:pause', row=0)
    async def toggle_playback(self, interaction, button):
        action = self.player.resume if self.player.state.name == 'PAUSED' else self.player.pause
        await self.finish_action(interaction, action)

    @discord.ui.button(label='Next', emoji='⏭️', custom_id='bitcord:next', row=0)
    async def skip_track(self, interaction, button):
        await self.finish_action(interaction, self.player.skip)

    @discord.ui.button(label='Stop', emoji='⏹️', style=discord.ButtonStyle.danger, custom_id='bitcord:stop', row=0)
    async def stop_playback(self, interaction, button):
        await self.finish_action(interaction, self.player.stop)

    @discord.ui.button(label='Shuffle', emoji='🔀', custom_id='bitcord:shuffle', row=1)
    async def shuffle_queue(self, interaction, button):
        await self.finish_action(interaction, self.player.queue.shuffle)

    @discord.ui.button(label='Repeat: off', emoji='🔁', custom_id='bitcord:repeat', row=1)
    async def cycle_loop(self, interaction, button):
        modes = [LoopMode.OFF, LoopMode.TRACK, LoopMode.QUEUE]
        mode = modes[(modes.index(self.player.queue.loop_mode) + 1) % len(modes)]
        await self.finish_action(interaction, lambda: self.player.set_loop(mode))

    @discord.ui.button(label='Autoplay on', emoji='♾️', custom_id='bitcord:autoplay', row=1)
    async def toggle_autoplay(self, interaction, button):
        await self.finish_action(interaction, lambda: self.player.set_autoplay(not self.player.autoplay_enabled))

    @discord.ui.button(label='−10%', emoji='🔉', custom_id='bitcord:quieter', row=2)
    async def quieter(self, interaction, button):
        await self.finish_action(interaction, lambda: self.player.set_volume(max(0, self.player.volume - 0.1)))

    @discord.ui.button(label='+10%', emoji='🔊', custom_id='bitcord:louder', row=2)
    async def louder(self, interaction, button):
        await self.finish_action(interaction, lambda: self.player.set_volume(min(1, self.player.volume + 0.1)))

    @discord.ui.button(label='Queue', emoji='📋', custom_id='bitcord:queue', row=2)
    async def show_queue(self, interaction, button):
        tracks = await self.player.queue.upcoming()
        embed = discord.Embed(title='Up next', color=0x22D3EE,
            description='\n'.join(f'{i}. {track_line(t)}' for i, t in enumerate(tracks[:10], 1)) or 'Your queue is empty.')
        embed.set_footer(text=f'{len(tracks)} upcoming tracks · Manual requests play before recommendations')
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label='Similar songs', emoji='✨', custom_id='bitcord:suggestions', row=2)
    async def show_suggestions(self, interaction, button):
        tracks = [t for t in await self.player.queue.upcoming() if t.metadata.get('recommended')]
        embed = discord.Embed(title='Similar songs', color=0x22D3EE,
            description='\n'.join(track_line(t) for t in tracks[:3]) or self.player.recommendation_status)
        embed.set_footer(text='Recommended songs are automatically queued after your requests when autoplay is on.')
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label='Refresh', emoji='🔄', custom_id='bitcord:refresh', row=2)
    async def refresh_button(self, interaction, button):
        await interaction.response.defer()
        await self.refresh()


async def show_player_panel(player, channel):
    existing = player.panel
    if existing and existing.message and not existing.is_finished() and existing.message.channel.id == channel.id:
        await existing.refresh()
        return existing.message
    if existing:
        await existing.close()
    view = NowPlayingView(player)
    player.panel = view
    try:
        message = await channel.send(embed=await view.build_embed(), view=view)
    except discord.HTTPException:
        view.stop()
        player.panel = None
        raise
    view.bind(message)
    return message
