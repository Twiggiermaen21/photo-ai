// Typy odpowiadające schematom Pydantic z backend/app/schemas.py.

export type ArchiveStatus = "PENDING" | "PROCESSING" | "DONE" | "FAILED";
export type PhotoStatus = "NEW" | "DUPLICATE" | "TRASH_CANDIDATE" | "PHOTO_ANALYZED" | "DELETED" | "KEPT";
export type DuplicateKind = "EXACT" | "NEAR";

export interface Archive {
  id: number;
  path: string;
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
  created_at: string;
  updated_at: string;
}

export interface PhotoDetail extends Photo {
  duplicates: Photo[];
}

export interface Page<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
}

export interface DuplicateGroup {
  original: Photo;
  duplicates: Photo[];
}

export interface Stats {
  archives_by_status: Record<ArchiveStatus, number>;
  photos_total: number;
  photos_by_status: Record<PhotoStatus, number>;
  duplicates_by_kind: Record<DuplicateKind, number>;
  skipped_extensions: Record<string, number>;
  worker: { running: boolean; current_archive_id: number | null };
}

export interface ImportCandidate {
  path: string;
  name: string;
  size: number;
  modified_at: string;
  archive_id: number | null;
  archive_status: ArchiveStatus | null;
}

export interface ImportListing {
  import_dirs: string[];
  items: ImportCandidate[];
}
