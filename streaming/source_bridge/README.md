# Source Bridge
Lightweight local agent (Python + FFmpeg required on the capture PC only).
Captures camera/microphone/screen and pushes RTMP to the cloud input gateway,
heartbeating every 10s with its bridge token. Register the input in the desktop
**Live Inputs** page first — the token is shown once.

Honest limitation: a local camera/screen **cannot** continue after this PC is
shut down. For PC-off operation use pre-recorded playlists. If the heartbeat
stops past the stream timeout, the cloud auto-switches to the fallback playlist.
