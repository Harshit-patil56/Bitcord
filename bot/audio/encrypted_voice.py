"""discord.py 2.7.1 adapter for davey 0.2's explicit key transitions.

See https://github.com/Snazzah/davey/wiki/Migrating-to-0.2.0.
Keep this scoped to Bitcord's voice clients; upstream modules are not patched.
"""
import asyncio
import logging
import struct

import discord
from discord.gateway import DiscordVoiceWebSocket
from discord.utils import MISSING
from discord.voice_state import ConnectionFlowState, VoiceConnectionState

logger = logging.getLogger(__name__)


class DaveWebSocket(DiscordVoiceWebSocket):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recognized_users = set()

    def recognized_user_ids(self):
        state = self._connection
        ids = self.recognized_users | {state.user.id}
        ids.update(member.id for member in state.voice_client.channel.members)
        return list(ids)

    async def received_message(self, message):
        op, data = message['op'], message['d']
        if op == self.CLIENTS_CONNECT:
            self.recognized_users.update(int(user) for user in data.get('user_ids', []))
        elif op == self.CLIENT_DISCONNECT:
            self.recognized_users.discard(int(data['user_id']))
        elif op == self.DAVE_PREPARE_TRANSITION and self._connection.dave_session:
            self._connection.dave_session.prepare_transition(data['transition_id'], data['protocol_version'])
        await super().received_message(message)

    async def received_binary_message(self, message):
        op = message[2]
        if op not in (self.MLS_ANNOUNCE_COMMIT_TRANSITION, self.MLS_WELCOME):
            return await super().received_binary_message(message)
        self.seq_ack = struct.unpack_from('>H', message, 0)[0]
        state = self._connection
        if state.dave_session is None:
            return
        transition = struct.unpack_from('>H', message, 3)[0]
        try:
            if op == self.MLS_WELCOME:
                state.dave_session.process_welcome(message[5:], self.recognized_user_ids())
            elif not state.dave_session.process_commit(message[5:]):
                return
            state.dave_session.prepare_transition(transition, state.dave_protocol_version)
            if transition:
                state.dave_pending_transitions[transition] = state.dave_protocol_version
                await self.send_transition_ready(transition)
            logger.info('DAVE key transition prepared: %s, ready=%s', transition, state.dave_session.ready)
        except Exception as error:
            logger.warning('DAVE key transition recovery: %s', type(error).__name__)
            await state._recover_from_invalid_commit(transition)


class DaveConnectionState(VoiceConnectionState):
    @property
    def can_encrypt(self):
        return bool(self.dave_protocol_version and self.dave_session and self.dave_session.can_encrypt)

    async def _connect_websocket(self, resume):
        seq_ack = self.ws.seq_ack if self.ws is not MISSING else -1
        websocket = await DaveWebSocket.from_connection_state(self, resume=resume, hook=self.hook, seq_ack=seq_ack)
        self.state = ConnectionFlowState.websocket_connected
        return websocket

    async def _execute_transition(self, transition_id):
        if transition_id in self.dave_pending_transitions and transition_id and self.dave_session:
            self.dave_session.execute_transition(transition_id)
        await super()._execute_transition(transition_id)
        logger.info('DAVE key transition executed: %s, encryption_ready=%s', transition_id, self.can_encrypt)


class BitcordVoiceClient(discord.VoiceClient):
    def create_connection_state(self):
        return DaveConnectionState(self)

    async def wait_for_encryption(self, timeout=15):
        async def wait():
            while self._connection.dave_protocol_version and not self._connection.can_encrypt:
                await asyncio.sleep(0.05)
        try:
            await asyncio.wait_for(wait(), timeout)
        except asyncio.TimeoutError:
            raise RuntimeError('Discord encrypted voice is not ready. Reconnect Bitcord with /leave and /join.') from None

    def send_audio_packet(self, data, *, encode=True):
        # Never fall back to clear Opus while an encrypted session lacks a key.
        if self._connection.dave_protocol_version and not self._connection.can_encrypt:
            return
        return super().send_audio_packet(data, encode=encode)
