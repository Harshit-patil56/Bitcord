# Bitcord operations

See [README.md](README.md) for setup, startup commands, permissions and authentication.

## Troubleshooting playback

1. Check local process status with `start-local.ps1 -Action Status`.
2. Join the bot's voice channel and run `/soundcheck`. A quiet six-second chime
   checks Discord voice without contacting YouTube.
3. If the chime is silent, check Connect/Speak permissions and server mute status.
   Reconnect using `/leave` and `/join`, then inspect `logs/bot.log`.
4. If the chime works but a song fails, try a public track, check the error and
   refresh `data/cookies.txt` when authentication is required.

## Player controls and discovery

Use `/control` (or `!control`) to open the live panel. `/play` opens it automatically.
Queue, Similar Songs and Refresh are available to listeners in the bot's voice
channel; changing playback requires the configured DJ role or administrator access.
The panel is refreshed as playback changes and updates its progress while playing.

Autoplay queues up to three recommendations after user requests. Turn it off using
the panel or `/autoplay enabled:false`. Turning it off removes only upcoming
recommendations. Stop/Leave cancels pending discovery. `/queue clear` keeps the
current track and clears pending tracks, including recommendations in flight.

`data/voice-diagnostics.json` contains audio frame counters, sampled levels,
buffer depth and encryption readiness. It does not store audio or encryption
keys. It can contain Discord guild/channel IDs, so keep it private.

YouTube download failures propagate to the player rather than appearing as a
successful, silent stream. Startup buffers audio before playback; short tracks
and underruns are handled without blocking the voice audio clock.

## Updating

Stop the bot before updating its code or dependencies. Run the offline checks,
then start it again and verify `/soundcheck` and a public track.
Keep the pinned voice-library versions together until their adapter is tested
with newer versions. YouTube extractor updates may be needed as YouTube changes.

## Private files

Tokens, cookies, configuration, logs, playlists, runtime data, virtual environments
and deployment archives are excluded from Git. Retired account-specific cloud
migration helpers remain local and are excluded from this repository's release.
Local startup does not access a cloud account or require billing credentials.
