# Bitcord

<img src="assets/bitcord-logo.png" alt="Bitcord headphone robot logo" width="160">

A self-hosted Discord music bot with YouTube search, local playlists, queues and
encrypted voice support. Run it on your own Windows PC without a cloud account.

## Features

- Play a YouTube URL or search with `/play`, or browse local audio playlists.
- Queue, pause, skip, seek, loop and adjust volume with slash commands.
- 48 kHz stereo audio, buffered streaming and Opus music encoding at your Discord
  voice channel's bitrate, including 128 kbps when the channel supports it.
- DJ controls, administrators' access, and a local `/soundcheck` chime.
- Background startup, status and stop commands on Windows.
- A live Discord player panel with artwork, progress, transport, volume, shuffle,
  repeat, queue and similar-song controls.
- Autoplay queues up to three related YouTube songs after manually requested tracks.

## Windows quick start

1. Download or clone this repository and open PowerShell in its folder.
2. Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications).
   Enable **Message Content Intent** under Bot. Save its bot token in a local
   `discord-token.txt` file next to `main.py`. Keep the token out of chat and Git.
3. Invite it using the `bot` and `applications.commands` OAuth2 scopes. Grant
   View Channels, Send Messages, Embed Links, Read Message History, Connect,
   Speak and Use Voice Activity permissions.
4. Start Bitcord:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\start-local.ps1 -Background
   ```

The launcher installs missing Python 3.12, FFmpeg and Deno tools through WinGet,
creates a `.venv`, installs dependencies and checks the configuration. It creates
`config.txt` from `config.example.txt` when needed. First startup requires internet
access and may take a few minutes. If WinGet is unavailable, install Microsoft's
App Installer or install those three tools manually and reopen PowerShell.

Join a voice channel and try `/soundcheck`, followed by `/play song name`.
Playing a track opens the live player panel automatically. Use `/control` to
reopen it and `/nowplaying` to refresh it.
The bot applies the Bitcord name and included avatar on its first login.
Set the application name separately in the Developer Portal.

## Start, status and stop

Run these commands from the repository folder:

```powershell
# Start in the background; the PowerShell window can then close.
powershell -ExecutionPolicy Bypass -File .\start-local.ps1 -Background

# Check the background process without installing anything.
powershell -ExecutionPolicy Bypass -File .\start-local.ps1 -Action Status

# Stop the background bot and its audio subprocesses.
powershell -ExecutionPolicy Bypass -File .\start-local.ps1 -Action Stop

# Install dependencies and validate configuration without connecting to Discord.
powershell -ExecutionPolicy Bypass -File .\start-local.ps1 -SetupOnly
```

Keep the PC awake and connected to the internet. Start Bitcord again after a
reboot; automatic startup is not configured. Logs are in `logs/bot.log`.
To watch startup in your terminal, omit `-Background` and stop it with Ctrl+C.
Stop that foreground instance before starting another copy.

## Configuration and permissions

Edit `config.txt` to set the command channel, default volume, DJ role, auto-leave
delay, logging and optional YouTube Data API credentials. The Windows launcher
uses local `playlists`, `data` and `logs` folders. Environment variables override
configuration values. For manual Python startup, put the bot token in
`DISCORD_BOT_TOKEN` or your private configuration file.

Standard members can queue music. Members with the configured DJ role and server
administrators can control playback. The Play/Pause button also requires DJ
permissions and membership in Bitcord's voice channel.

## Similar songs and autoplay

Autoplay is on by default. When a YouTube song starts, Bitcord looks for related
music in its YouTube Mix and a title-based related-search fallback. It ranks
candidates to favor artists less represented in the recent history and current
recommendation batch, while preserving YouTube's result order as a relevance
signal. Up to three suggestions are marked **Recommended** and queued after your
own requests. It filters recent duplicates, live streams and short clips.
Recommendations use YouTube metadata, not audio analysis or a learned personal
taste model; missing or inaccurate artist metadata can still cause repetition.

DJs can use the panel's **Autoplay** button or `/autoplay enabled:false` to turn it
off and remove upcoming recommendations. Requested songs stay in the queue.
`/autoplay enabled:true` turns it back on. This toggle applies to the current
server session; set `AUTOPLAY=false` in `config.txt` to change the startup default.
Local files do not generate recommendations. Discovery runs in the background;
if it fails, music already playing continues normally. Stop and Leave cancel it.

The panel offers Previous, Pause/Resume, Next, Stop, Shuffle, Repeat, Autoplay,
volume down/up, Queue, Similar Songs and Refresh. DJs control playback;
listeners in the same voice channel can browse Queue/Similar Songs and refresh.
Panel volume buttons stay within 0–100%; `/volume` retains its existing range.
The panel reuses one message per channel and updates playback progress regularly.
It is inspired by familiar music-player controls, including
[Rythm's control panel](https://docs.rythm.fm/commands/), with Bitcord branding.

Put local MP3, FLAC, OGG or WAV files in subfolders of `playlists`.
Keep volume at or below 100% to avoid clipping. A higher channel bitrate cannot
improve the quality of a poor original recording.

## YouTube authentication

Public tracks may work without cookies. YouTube can still require authentication,
rate-limit a connection or reject playback. This bot cannot guarantee access to
every video or bypass account restrictions.

YouTube Data API search and OAuth features are optional. Install
`requirements-youtube-api.txt` only when using `YOUTUBE_AUTH_MODE=oauth` or
`token`; normal yt-dlp playback does not need Google API packages.

If needed, export YouTube cookies in Netscape format from an account that can
access the video. Save them as `data/cookies.txt`; refresh that file when they
expire. Alternatively, before first setup, place the export in
`youtube-cookies.txt` and the launcher copies it if no local cookies exist.
See the [yt-dlp cookie instructions](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies).
Cookies are login credentials. Never commit or share them.

## Manual Python setup

Use Python 3.12, FFmpeg, Deno and the packages in `requirements.txt`.

```bash
python -m venv .venv
# Activate .venv using the command for your shell.
python -m pip install -r requirements.txt
python main.py --setup
python main.py --check-config
python deploy/create_voice_test.py --output playlists/diagnostics/voice-test.wav
python main.py
```

## Render deployment

Create a Render Blueprint from this repository and set `DISCORD_BOT_TOKEN` when
prompted. [`render.yaml`](render.yaml) installs the Python dependencies, starts
the bot, and configures Render's health check to use `GET /head`; the endpoint
binds to Render's `PORT`. Render's native Python runtime provides FFmpeg. No
local `config.txt` is needed when the token is set as an environment variable.

The health endpoint only confirms that Bitcord's process can answer HTTP; it
does not verify Discord voice or YouTube playback. A Render Free instance has
limited CPU and memory and can restart, and its filesystem is not persistent.
YouTube access can also vary by hosting IP. Test playback and one-server load
on the deployed instance before relying on it.

If Discord returns HTTP 429 during login, Bitcord keeps `/head` available and
retries after Discord's `Retry-After` delay, or uses an increasing delay when
the response has no retry header. A persistent Cloudflare 1015 means Discord's
edge is rate-limiting the hosting connection; configuration changes cannot
force Discord to allow that IP.

An external monitor can request `https://<service-name>.onrender.com/head`.
Render's documented idle behavior responds to inbound HTTP requests, but check
Render's current terms and plan limits before using periodic requests to keep a
Free service active; the endpoint does not guarantee 24/7 uptime.

## Wispbyte deployment

For the flat Wispbyte ZIP, extract the archive contents directly into
`/home/container`; `main.py`, `requirements.txt`, and `config.txt` should be
visible together in Files. In [Startup settings](https://wispbyte.com/kb/startup-settings)
set `PY_FILE` to `main.py`, `REQUIREMENTS_FILE` to `requirements.txt`, and leave
`PY_PACKAGES` empty. These paths match Wispbyte's startup command, which checks
for `/home/container/${REQUIREMENTS_FILE}` and launches `/home/container/${PY_FILE}`.
Set the Startup environment variable `PIP_NO_CACHE_DIR=1` to avoid retaining
pip's download cache. The console log showed pip running out of disk while
downloading requirements; the startup template then continued into Python,
which explains the follow-up missing-`tinytag` crash. If the disk is already
full, remove `/home/container/.cache/pip` if present in Files, or ask Wispbyte
support to clear/expand the server disk before retrying.
The ZIP's `config.txt` contains a blank `DISCORD_BOT_TOKEN=` entry. Edit that
file in Wispbyte and add your newly rotated token after `=`. Never include a
real token in a ZIP or upload it in chat. The core requirements omit the large
`imageio-ffmpeg` download that exhausted disk in the supplied log; playback
uses system FFmpeg when available and falls back to the optional bundled
binary. The startup diagnostics identify which FFmpeg source was found. Install
`requirements-ffmpeg.txt` only if diagnostics say `FFmpeg: NOT FOUND` and the
server has enough free disk. See Wispbyte's [Music Bots guide](https://wispbyte.com/kb/music-bots).

The bot uses legacy text-prefix commands as well as slash commands, so enable
**Message Content Intent** in the Discord Developer Portal under **Bot >
Privileged Gateway Intents**. The supplied log's privileged-intent rejection is
consistent with this intent not being enabled; save the portal setting and
restart the server.

If Discord login later fails with HTTP 429 or Cloudflare 1015, that is separate
from file configuration. Wispbyte documents shared-node Discord rate limits
[here](https://wispbyte.com/kb/discord-rate-limits); app settings cannot remove
a host IP block. Contact Wispbyte support if that happens.

## Verification

Offline checks do not log into Discord or download music:

```bash
python deploy/verify.py
python deploy/verify_audio.py
python deploy/verify_encrypted_voice.py
python deploy/verify_youtube.py
python deploy/verify_controls.py
python deploy/verify_autoplay.py
python deploy/verify_panel.py
python deploy/verify_render.py
python deploy/verify_optional_youtube.py
python deploy/verify_config_path.py
python deploy/verify_wispbyte_config.py
python deploy/verify_wispbyte_import.py
python deploy/check_release.py
```

Real Discord voice playback requires a listening check with `/soundcheck`.
`discord.py` and `davey` are pinned because the encrypted voice adapter uses their
voice internals. Test compatibility before changing those versions.

## Credits

Based on [noxianwill/DiscordMusicBot](https://github.com/noxianwill/DiscordMusicBot),
upstream commit `2b0f4f2551b1775184b12d39e71eeec9f8e7513f`.
Original copyright and the MIT license are retained in [LICENSE](LICENSE).
