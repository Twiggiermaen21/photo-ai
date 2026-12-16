// Typy odpowiadające schematom Pydantic z backend/app/schemas.py.

export type ArchiveStatus = "PENDING" | "PROCESSING" | "DONE" | "FAILED";
export type PhotoStatus = "NEW" | "DUPLICATE" | "TRASH_CANDIDATE" | "PHOTO" | "ANALYZED" | "KEPT" | "DELETED";
export type DuplicateKind = "EXACT" | "NEAR";
export type Category = "PHOTO" | "SCREENSHOT_CHAT" | "DOCUMENT_NOTE" | "MEME_OTHER";
export type ReviewFilter = "all" | "SCREENSHOT_CHAT" | "DOCUMENT_NOTE" | "MEME_OTHER" | "DUPLICATE" | "UNREADABLE" | "RECHECK";
export type StageName = "ingest" | "triage" | "analysis" | "recheck" | "videos";

export interface RecheckSummary {
  eligible: number;
  unchecked: number;
  pending: number;
  checked: number;
  flagged_total: number;
  flagged_waiting: number;
  flagged_deleted: number;
  min_confidence: number;
  model: string;
}

export interface Archive {
  id: number;
  path: string;
  output_dir: string | null;
  label: string | null;
  status: ArchiveStatus;
  error: string | null;
  files_total: number;
  files_processed: number;
  files_skipped: number;
  skipped_extensions: Record<string, number>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RejectedPath {
  path: string;
  reason: string;
}

export interface EnqueueResult {
  queued: Archive[];
  rejected: RejectedPath[];
}

export interface Photo {
  id: number;
  archive_id: number;
  status: PhotoStatus;
  path_in_archive: string;
  extracted_path: string;
  current_path: string;
  file_size: number;
  sha256: string;
  phash: string | null;
  duplicate_of_id: number | null;
  duplicate_kind: DuplicateKind | null;
  phash_distance: number | null;
  width: number | null;
  height: number | null;
  taken_at: string | null;
  file_modified_at: string | null;
  gps_latitude: number | null;
  gps_longitude: number | null;
  gps_altitude: number | null;
  camera_make: string | null;
  camera_model: string | null;
  error: string | null;
  category: Category | null;
  category_confidence: number | null;
  category_reason: string | null;
  triaged_at: string | null;
  triage_attempts: number;
  ai_error: string | null;
  scene: string | null;
  scene_description: string | null;
  location_name: string | null;
  faces_count: number | null;
  analyzed_at: string | null;
  kept_by_user: boolean;
  deleted_at: string | null;
  sorted_path: string | null;
  created_at: string;
  updated_at: string;
}

export interface Face {
  id: number;
  person_id: number | null;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  det_score: number;
}

export interface PhotoDetail extends Photo {
  duplicates: Photo[];
  faces: Face[];
}

export interface Page<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface Stats {
  archives_by_status: Record<ArchiveStatus, number>;
  photos_total: number;
  photos_by_status: Record<PhotoStatus, number>;
  duplicates_by_kind: Record<DuplicateKind, number>;
  categories: Record<Category, number>;
  unreadable: number;
  triage_failed: number;
  persons: number;
  faces: number;
  skipped_extensions: Record<string, number>;
}

export interface Stage {
  name: StageName;
  enabled: boolean;
  running: boolean;
  current: string | null;
  queue: number;
  done_last_5_min: number;
  per_minute: number;
  last_error: string | null;
  offline_until: string | null;
}

export interface PipelineState {
  paused: boolean;
  stages: Stage[];
  ingest_progress: { archive_id: number; name: string; processed: number; total: number } | null;
  triage_ai: { base_url: string; model: string; json_schema: boolean };
  analysis_ai: { base_url: string; model: string; json_schema: boolean };
  faces: { enabled: boolean; available: boolean; reason: string | null; url: string | null };
  output_dirs: string[];
  /** PHOTOAI_OUTPUT_DIR z .env; null = folder PhotoAI obok ZIP-ów. */
  output_dir: string | null;
}

export interface OrganizeResult {
  sorted_new: number;
  already_sorted: number;
  missing_files: number;
  persons: number;
  person_links: number;
  hardlinks: boolean;
  sorted_dirs: string[];
}

export interface Person {
  id: number;
  name: string | null;
  folder_name: string;
  faces: number;
  photos: number;
  sample_photo_ids: number[];
}

export interface ReviewResult {
  changed: number;
  skipped: number;
  failed: { id: number; reason: string }[];
}

export interface ImportCandidate {
  path: string;
  name: string;
  size: number;
  modified_at: string;
  archive_id: number | null;
  archive_status: ArchiveStatus | null;
}

export interface BrowseResult {
  path: string | null;
  parent: string | null;
  roots: string[];
  dirs: { name: string; path: string }[];
  zips: ImportCandidate[];
  helper_dir: string | null;
  places: { path: string; host_path: string; available: boolean; zips: number | null }[];
  path_host: string | null;
  helper_dir_host: string | null;
}

// --- Ustawienia ---------------------------------------------------------------

export type SettingKind = "text" | "host" | "int" | "float" | "bool" | "path" | "paths" | "secret" | "model" | "timezone";
export type SettingValue = string | number | boolean | string[] | null;
export type SettingSource = "app" | "env" | "default";

export interface SettingField {
  key: string;
  label: string;
  group: string;
  kind: SettingKind;
  help: string;
  min: number | null;
  max: number | null;
  unit: string | null;
  nullable: boolean;
  env: string;
  value: SettingValue;
  secret_set: boolean | null;
  source: SettingSource;
  fallback: SettingValue;
  fallback_source: Exclude<SettingSource, "app">;
  default: SettingValue;
  restarts: StageName[];
}

export interface SettingsData {
  groups: { id: string; label: string; help: string }[];
  fields: SettingField[];
  env_only: { env: string; label: string; help: string; value: string }[];
  changed?: string[];
  restarted?: StageName[];
}

export type AITarget = "triage" | "analysis" | "faces";

export interface ConnectionResult {
  ok: boolean;
  message: string;
  models?: string[];
  providers?: string[];
}

export type PrintFormatKey = "10x15" | "9x13" | "13x18";
export type PrintFit = "fill" | "fit";

/** Układ odbitek na kartce A4; wymiary w mm, komórka już obrócona tak, jak leży na kartce. */
export interface PrintFormat {
  key: PrintFormatKey;
  label: string;
  paper: [number, number];
  cell_w: number;
  cell_h: number;
  cols: number;
  rows: number;
  per_page: number;
  origin_x: number;
  origin_y: number;
}

export interface PrintRequest {
  items: { id: number; copies: number }[];
  format: PrintFormatKey;
  fit: PrintFit;
  cut_marks: boolean;
}

export type VideoFilter = "all" | "no_date" | "no_place" | "duplicates";
export type VideoDateSource = "metadata" | "google" | "filename";

export interface Video {
  id: number;
  archive_id: number;
  archive_name: string;
  name: string;
  path_in_archive: string;
  folder: string | null;
  sorted_path: string | null;
  file_size: number;
  taken_at: string | null;
  date_source: VideoDateSource | null;
  location_name: string | null;
  gps_latitude: number | null;
  gps_longitude: number | null;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  duplicate_of_id: number | null;
  duplicate_of_name: string | null;
  error: string | null;
}

export interface VideoSummary {
  enabled: boolean;
  timezone: string;
  archives_done: number;
  archives_scanned: number;
  archives_waiting: number;
  videos: number;
  duplicates: number;
  with_date: number;
  with_place: number;
  without_date: number;
  total_bytes: number;
  moved: number;
  folders: string[];
  errors: { archive_id: number; name: string; error: string }[];
}

export interface LibrarySummary {
  total: number;
  years: { year: number | null; photos: number }[];
}

export interface LibraryDeleteResult extends ReviewResult {
  duplicates_left: number;
}

export interface FinishPlan {
  roots: string[];
  folders: { name: string; files: number; bytes: number }[];
  photos_ready: number;
  photos_ready_frees: number;
  photos_unsorted: number;
  videos_ready: number;
  videos_ready_frees: number;
  thumbnails_files: number;
  thumbnails_bytes: number;
  review_waiting: number;
  pending: number;
  busy: string | null;
}

export interface FinishResult {
  photos: number;
  videos: number;
  thumbnails: number;
  freed_bytes: number;
  failed: string[];
}
