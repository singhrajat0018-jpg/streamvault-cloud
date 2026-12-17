# API (see live OpenAPI at /docs when running)
Auth: POST /auth/register, /auth/login, /auth/logout · GET /auth/me
Streams: POST/GET/PATCH/DELETE /streams, POST /streams/{id}/start|stop|restart, GET /streams/{id}/events
Media: POST /media/upload/initiate, PUT /media/upload/{id}/part (local backend), POST /media/upload/complete, GET /media, GET /media/{id}, DELETE /media/{id}, POST /media/{id}/replace
Playlists: POST/GET/PATCH/DELETE /playlists, PUT /playlists/{id}/items (ordered item list)
Schedules: POST/GET/PATCH/DELETE /schedules
Inputs: POST/GET /inputs, GET /inputs/{id}/status, POST /inputs/{id}/heartbeat (bridge token)
Monitoring: GET /monitoring/overview, /monitoring/streams/{id}, /monitoring/workers, /monitoring/logs
Health: GET /health, /health/ffmpeg
WebSockets: /ws/streams/{id}?token=…, /ws/system?token=…
All errors: `{detail, code}`. Pagination: `?limit=&offset=`. Stream keys are write-only.
