"""Regression checks for davey 0.2 key transitions and no clear-audio fallback."""
import asyncio
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.audio.encrypted_voice import BitcordVoiceClient, DaveConnectionState, DaveWebSocket


async def verify():
    session = Mock()
    session.ready = False
    session.can_encrypt = False
    state = SimpleNamespace(user=SimpleNamespace(id=11),
        voice_client=SimpleNamespace(channel=SimpleNamespace(members=[SimpleNamespace(id=22)])),
        dave_session=session, dave_protocol_version=1, dave_pending_transitions={})
    websocket = DaveWebSocket(Mock(), asyncio.get_running_loop())
    websocket._connection = state
    websocket.send_transition_ready = AsyncMock()
    await websocket.received_binary_message(struct.pack('>HBH', 1, websocket.MLS_WELCOME, 0) + b'welcome')
    session.process_welcome.assert_called_once_with(b'welcome', [11, 22])
    session.prepare_transition.assert_called_once_with(0, 1)
    websocket.send_transition_ready.assert_not_awaited()

    session.reset_mock()
    session.process_commit.return_value = True
    await websocket.received_binary_message(struct.pack('>HBH', 2, websocket.MLS_ANNOUNCE_COMMIT_TRANSITION, 9) + b'commit')
    session.prepare_transition.assert_called_once_with(9, 1)
    websocket.send_transition_ready.assert_awaited_once_with(9)
    assert state.dave_pending_transitions[9] == 1

    session.reset_mock()
    websocket.send_transition_ready.reset_mock()
    session.process_commit.return_value = False
    await websocket.received_binary_message(struct.pack('>HBH', 3, websocket.MLS_ANNOUNCE_COMMIT_TRANSITION, 10) + b'ignored')
    session.prepare_transition.assert_not_called()
    websocket.send_transition_ready.assert_not_awaited()

    session.reset_mock()
    await websocket.received_message({'op': websocket.DAVE_PREPARE_TRANSITION,
        'd': {'transition_id': 12, 'protocol_version': 1}})
    session.prepare_transition.assert_called_once_with(12, 1)
    websocket.send_transition_ready.assert_awaited_once_with(12)

    session.reset_mock()
    connection = object.__new__(DaveConnectionState)
    connection.dave_pending_transitions = {9: 1}
    connection.dave_protocol_version = 1
    connection.dave_downgraded = False
    connection.dave_session = session
    await connection._execute_transition(9)
    session.execute_transition.assert_called_once_with(9)
    assert 9 not in connection.dave_pending_transitions

    client = object.__new__(BitcordVoiceClient)
    client._connection = SimpleNamespace(dave_protocol_version=1, can_encrypt=False)
    with patch('discord.VoiceClient.send_audio_packet') as send:
        client.send_audio_packet(b'private audio')
        send.assert_not_called()
        client._connection.can_encrypt = True
        client.send_audio_packet(b'private audio')
        send.assert_called_once_with(b'private audio', encode=True)
    await client.wait_for_encryption(timeout=0.01)
    client._connection.can_encrypt = False
    try:
        await client.wait_for_encryption(timeout=0.01)
    except RuntimeError:
        pass
    else:
        raise AssertionError('Playback was allowed before the encryption key became ready')
    print('PASS: welcome/commit/prepare/execute transitions, ignored commits, encryption readiness and clear-audio prevention')


asyncio.run(verify())
