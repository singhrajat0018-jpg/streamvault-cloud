export interface StreamDTO {
  id: string; name: string; description: string; category: string; timezone: string; profile: string;
  video_bitrate_kbps: number; audio_bitrate_kbps: number; fps: number; encoder: string;
  source_mode: string; playlist_id?: string; media_id?: string; live_input_id?: string; fallback_playlist_id?: string;
  input_timeout_seconds: number; auto_recover: boolean; state: string; desired_state: string;
  current_source: string; current_media_id: string; uptime_seconds: number;
  started_at?: string; last_heartbeat_at?: string; last_frame_at?: string; last_successful_reconnect_at?: string;
  error_count: number; last_error: string; has_stream_key: boolean;
  destination?: { kind: string; ingest_url: string; oauth_account: string } | null;
  worker?: { status: string; pid?: number; frames: number; dropped_frames: number; bitrate_kbps: number; fps_actual: number; resolution: string; restart_count: number; worker_host: string } | null;
}
export interface MediaDTO {
  id: string; name: string; original_filename: string; mime_type: string; size_bytes: number;
  duration_seconds?: number; width?: number; height?: number; video_codec: string; audio_codec: string;
  status: string; probe_error: string;
}
export interface PlaylistDTO {
  id: string; name: string; loop: boolean; shuffle: boolean; repeat_item_id: string;
  total_duration_seconds: number;
  items: { id: string; media_id: string; position: number; repeat_count: number; name: string; duration_seconds?: number; status: string }[];
}
export type Page = "overview" | "streams" | "media" | "playlists" | "inputs" | "scheduler" | "analytics" | "cloud" | "settings";
