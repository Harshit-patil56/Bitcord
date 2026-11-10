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

Put local MP3, FLAC, OGG or WAV files in subfolders of `playlists`.
Keep volume at or below 100% to avoid clipping. A higher channel bitrate cannot
improve the quality of a poor original recording.

## YouTube authentication

Public tracks may work without cookies. YouTube can still require authentication,
rate-limit a connection or reject playback. This bot cannot guarantee access to
every video or bypass account restrictions.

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

## Verification

Offline checks do not log into Discord or download music:

```bash
python deploy/verify.py
python deploy/verify_audio.py
python deploy/verify_encrypted_voice.py
python deploy/verify_youtube.py
python deploy/verify_controls.py
python deploy/check_release.py
```

Real Discord voice playback requires a listening check with `/soundcheck`.
`discord.py` and `davey` are pinned because the encrypted voice adapter uses their
voice internals. Test compatibility before changing those versions.

## Credits

Based on [noxianwill/DiscordMusicBot](https://github.com/noxianwill/DiscordMusicBot),
upstream commit `2b0f4f2551b1775184b12d39e71eeec9f8e7513f`.
Original copyright and the MIT license are retained in [LICENSE](LICENSE).
