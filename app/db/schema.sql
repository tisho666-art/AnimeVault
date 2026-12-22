PRAGMA foreign_keys = ON;

CREATE TABLE schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);

CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE anime (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anilist_id INTEGER UNIQUE,
  mal_id INTEGER UNIQUE,
  tvdb_id INTEGER,
  tmdb_id INTEGER,
  anidb_id INTEGER,
  title_official TEXT NOT NULL,
  title_romaji TEXT,
  title_english TEXT,
  title_native TEXT,
  format TEXT,
  status TEXT,
  season TEXT,
  season_year INTEGER,
  episode_count INTEGER,
  synopsis TEXT,
  cover_url TEXT,
  cover_cache_path TEXT,
  banner_url TEXT,
  banner_cache_path TEXT,
  metadata_source TEXT NOT NULL DEFAULT 'anilist',
  metadata_synced_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_anime_tvdb ON anime(tvdb_id);
CREATE INDEX idx_anime_tmdb ON anime(tmdb_id);
CREATE INDEX idx_anime_title ON anime(title_official);
CREATE INDEX idx_anime_status ON anime(status);

CREATE TABLE anime_aliases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anime_id INTEGER NOT NULL REFERENCES anime(id) ON DELETE CASCADE,
  alias TEXT NOT NULL,
  language TEXT,
  source TEXT,
  UNIQUE (anime_id, alias)
);
CREATE INDEX idx_anime_aliases_alias ON anime_aliases(alias);

CREATE TABLE episodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anime_id INTEGER NOT NULL REFERENCES anime(id) ON DELETE CASCADE,
  episode_number INTEGER NOT NULL,
  absolute_number INTEGER,
  season_number INTEGER,
  is_special INTEGER NOT NULL DEFAULT 0,
  title TEXT,
  air_date TEXT,
  UNIQUE (anime_id, episode_number, is_special)
);

CREATE TABLE library_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anime_id INTEGER NOT NULL UNIQUE REFERENCES anime(id) ON DELETE CASCADE,
  monitored INTEGER NOT NULL DEFAULT 1,
  preferred_resolution TEXT,
  allowed_groups TEXT,
  blocked_groups TEXT,
  required_words TEXT,
  excluded_words TEXT,
  preferred_audio_subs TEXT,
  library_season INTEGER NOT NULL DEFAULT 1,
  relative_path TEXT,
  transfer_mode TEXT,
  imported_from TEXT,
  remote_list_status TEXT,
  last_search_at TEXT,
  added_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_library_monitored ON library_items(monitored);
CREATE INDEX idx_library_last_search ON library_items(last_search_at);

CREATE TABLE indexers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  indexer_type TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  priority INTEGER NOT NULL DEFAULT 50,
  base_url TEXT NOT NULL,
  api_key TEXT,
  extra_params TEXT,
  categories TEXT,
  privacy TEXT NOT NULL DEFAULT 'public',
  username TEXT,
  password TEXT,
  passkey TEXT,
  cookie TEXT,
  use_flaresolverr INTEGER NOT NULL DEFAULT 0,
  cloudflare_fallback INTEGER NOT NULL DEFAULT 1,
  last_success_at TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  indexer_id INTEGER NOT NULL REFERENCES indexers(id) ON DELETE CASCADE,
  anime_id INTEGER REFERENCES anime(id) ON DELETE SET NULL,
  guid TEXT NOT NULL,
  title TEXT NOT NULL,
  info_hash TEXT,
  magnet_uri TEXT,
  download_url TEXT,
  size_bytes INTEGER,
  seeders INTEGER,
  leechers INTEGER,
  published_at TEXT,
  resolution TEXT,
  audio_subs TEXT,
  release_group TEXT,
  parsed_json TEXT,
  fetched_at TEXT NOT NULL,
  expires_at TEXT,
  UNIQUE (indexer_id, guid)
);
CREATE INDEX idx_releases_hash ON releases(info_hash);
CREATE INDEX idx_releases_resolution ON releases(resolution);
CREATE INDEX idx_releases_audio ON releases(audio_subs);
CREATE INDEX idx_releases_seeders ON releases(seeders);
CREATE INDEX idx_releases_published ON releases(published_at);
CREATE INDEX idx_releases_expires ON releases(expires_at);

CREATE TABLE search_cache (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cache_key TEXT NOT NULL UNIQUE,
  indexer_id INTEGER REFERENCES indexers(id) ON DELETE SET NULL,
  query_title TEXT,
  query_group TEXT,
  filter_resolution TEXT,
  filter_audio_subs TEXT,
  sort_by TEXT,
  result_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE indexer_request_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  indexer_id INTEGER REFERENCES indexers(id) ON DELETE SET NULL,
  request_url TEXT,
  query TEXT,
  attempt INTEGER NOT NULL DEFAULT 1,
  used_flaresolverr INTEGER NOT NULL DEFAULT 0,
  http_status INTEGER,
  cloudflare_detected INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER,
  success INTEGER NOT NULL,
  error_message TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_indexer_logs_indexer ON indexer_request_logs(indexer_id, created_at);
CREATE INDEX idx_indexer_logs_created ON indexer_request_logs(created_at);
CREATE INDEX idx_indexer_logs_success ON indexer_request_logs(success, created_at);

CREATE TABLE download_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  library_item_id INTEGER REFERENCES library_items(id) ON DELETE SET NULL,
  anime_id INTEGER REFERENCES anime(id) ON DELETE SET NULL,
  episode_id INTEGER REFERENCES episodes(id) ON DELETE SET NULL,
  release_id INTEGER REFERENCES releases(id) ON DELETE SET NULL,
  indexer_id INTEGER REFERENCES indexers(id) ON DELETE SET NULL,
  release_title TEXT NOT NULL,
  info_hash TEXT,
  magnet_uri TEXT,
  torrent_url TEXT,
  qbit_hash TEXT,
  qbit_category TEXT,
  save_path TEXT,
  status TEXT NOT NULL,
  progress REAL,
  download_speed INTEGER,
  eta_seconds INTEGER,
  is_batch INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  grabbed_at TEXT NOT NULL,
  completed_at TEXT,
  imported_at TEXT,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_jobs_hash_title ON download_jobs(info_hash, release_title)
  WHERE info_hash IS NOT NULL;
CREATE INDEX idx_jobs_qbit ON download_jobs(qbit_hash);
CREATE INDEX idx_jobs_status ON download_jobs(status);
CREATE INDEX idx_jobs_hash ON download_jobs(info_hash);

CREATE TABLE media_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  anime_id INTEGER NOT NULL REFERENCES anime(id) ON DELETE CASCADE,
  episode_id INTEGER REFERENCES episodes(id) ON DELETE SET NULL,
  download_job_id INTEGER REFERENCES download_jobs(id) ON DELETE SET NULL,
  info_hash TEXT,
  release_title TEXT NOT NULL,
  source_path TEXT NOT NULL,
  library_path TEXT NOT NULL UNIQUE,
  transfer_mode TEXT NOT NULL,
  resolution TEXT,
  size_bytes INTEGER,
  imported_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_media_hash_title ON media_files(info_hash, release_title)
  WHERE info_hash IS NOT NULL;
CREATE INDEX idx_media_episode ON media_files(anime_id, episode_id);
CREATE INDEX idx_media_source ON media_files(source_path);

CREATE TABLE media_subtitles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  media_file_id INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
  source_path TEXT NOT NULL,
  library_path TEXT NOT NULL UNIQUE,
  format TEXT NOT NULL,
  language_suffix TEXT NOT NULL,
  imported_at TEXT NOT NULL
);

CREATE TABLE path_mappings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client TEXT NOT NULL,
  remote_path TEXT NOT NULL,
  local_path TEXT NOT NULL,
  UNIQUE (client, remote_path)
);

CREATE TABLE library_refresh_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target TEXT NOT NULL,
  library_path TEXT,
  requested_at TEXT NOT NULL,
  not_before_at TEXT NOT NULL,
  status TEXT NOT NULL,
  manual INTEGER NOT NULL DEFAULT 0,
  error_message TEXT
);
CREATE INDEX idx_refresh_due ON library_refresh_queue(status, not_before_at);

CREATE TABLE telegram_notification_settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  notify_episode_sent INTEGER NOT NULL DEFAULT 1,
  notify_download_imported INTEGER NOT NULL DEFAULT 1,
  notify_critical_errors INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);

CREATE TABLE list_imports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  list_status TEXT NOT NULL,
  remote_username TEXT,
  status TEXT NOT NULL,
  imported_count INTEGER,
  skipped_count INTEGER,
  error_message TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE list_import_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  list_import_id INTEGER NOT NULL REFERENCES list_imports(id) ON DELETE CASCADE,
  anilist_id INTEGER,
  mal_id INTEGER,
  anime_id INTEGER REFERENCES anime(id) ON DELETE SET NULL,
  library_item_id INTEGER REFERENCES library_items(id) ON DELETE SET NULL,
  result TEXT NOT NULL
);

CREATE TABLE scheduled_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_key TEXT NOT NULL UNIQUE,
  enabled INTEGER NOT NULL DEFAULT 1,
  interval_seconds INTEGER NOT NULL,
  last_run_at TEXT,
  last_status TEXT,
  last_error TEXT,
  next_run_at TEXT
);

CREATE TABLE job_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_key TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  items_processed INTEGER,
  error_message TEXT
);
CREATE INDEX idx_job_runs_key ON job_runs(job_key, started_at);

CREATE TABLE module_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  module TEXT NOT NULL,
  level TEXT NOT NULL,
  message TEXT NOT NULL,
  details_json TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_module_logs_module ON module_logs(module, created_at);
CREATE INDEX idx_module_logs_created ON module_logs(created_at);
