# Changelog

## 1.5.0

- Choose the audio and dialogue subtitles you need, follow optional dubs and preview the effect of new preferences on your catalog. Existing accounts keep their current settings and saved views.
- Review a title or a whole season, compare audio samples and see which rule flagged a file. The audio editor starts with every track kept. Removing tracks requires an explicit choice.
- Find scans, edits, verification and backup history in Jobs. Check playback and keep an independent backup before confirming any deletion. TrackHound still refuses cleanup when the filesystem cannot provide the required protection.
- Search across jobs by title, filename or number. Warning-only scans are separate from failed scans. Follow new issues to files and compare the original result with the current catalog.
- Rename folders without losing assignments. Open a flagged episode, inspect its audio and return to the same place. Filter chips, focused file review, wider title headers and keyboard navigation make smaller screens easier to use.
- Updated the build tools and runtime dependencies, including session handling. Keep your existing signing and encryption keys. The frontend build now uses Node.js 24.

Use `ghcr.io/thesologreen/trackhound:1.5.0`. Finish active jobs and back up the catalog and both keys before upgrading. Migration `0026_viewing_rules` adds language coverage and history fields. Keep media read-only during verification. Run **Recheck saved results** for older analyses and scan for missing evidence. Existing Sub first settings remain active. If you roll back, restore the matching pre-upgrade database and keys with the old image.

## 1.4.2

- Remote shares can report a new modification time immediately after replacing an MKV. TrackHound now checks the installed file and backup against both recorded SHA-256 checksums. It also rereads the staged MKV before replacement to detect same-size rewrites even when the timestamp stays unchanged. Allow extra time for these reads on large files.
- If a combined removal and default change failed with “Unexpected output. Inspect the source and backup.” keep both files and use **Files → Rescan File**. When the original job, edit record, tracks and both checksums agree, edit history shows the verifying rescan. The original job stays failed. Check playback before separately reviewing and confirming any backup deletion.
- Queue requests can recover from SQLite conflicts during a scan. TrackHound rechecks access, selected files and scan folders before accepting work. A busy catalog gets a short retry window. An outdated selection needs fresh review. No media edit is retried.

Use `ghcr.io/thesologreen/trackhound:1.4.2` with your existing data and keys. No database migration is required from v1.4.1. Finish active work before upgrading. Test with a disposable MKV on your share.

## 1.4.1

- If only the staged MKV timestamp changes during the first checksum, TrackHound independently repeats the edit from the original. Both outputs and a stable reread must match before verification continues. This check needs an anonymous temporary file on the media volume. Allow extra time on remote shares.
- Backup review can verify a delayed timestamp against the recorded SHA-256. Confirmation is tied to the exact files reviewed. Another change invalidates the review.
- Jobs distinguishes a missing backup, changed content or identity, and permission errors. A rejected deletion confirmation now leaves a failed history entry with its reason, even when no work was queued.
- A missing backup alone provides no evidence of who removed it. Check the mount and edit history before retrying.

Use `ghcr.io/thesologreen/trackhound:1.4.1` with your existing data and keys. No database migration is needed from v1.4.0. Finish pending recovery jobs before upgrading and reopen any old reviews. Keep older backups without verification evidence. Test a disposable MKV first and check playback before confirming deletion.

## 1.4.0

- Use **Files → Edit audio tracks** to remove unwanted tracks, choose a retained default and write verified language tags in one job with one original backup.
- Post-edit scans can reconcile a late timestamp change on remote shares after verifying the content against SHA-256 evidence. Unstable analysis is discarded and repeated once.
- After checking playback, open **Jobs → Edit history and backup recovery → Review backup**. Eligible edits offer separately confirmed permanent backup deletion. The worker checks both files and refuses unsafe cleanup. Restore also verifies recorded backup hashes.

Use `ghcr.io/thesologreen/trackhound:1.4.0` with your existing data and keys. No database migration is required from v1.3.5. Keep older backups for manual review. Cleanup requires a protected temporary directory and atomic no-replace rename support on the media share. Test with a fresh disposable MKV first.

## 1.3.5

- MKV edits now handle a late modification-time refresh at the final check before replacement. TrackHound reopens the staged file and requires its full SHA-256 hash to match the original verified output.
- Recovery records and automatic scans use the refreshed timestamp. Further changes, a failed journal update or a changed source or backup stop replacement.
- The container log records the job ID, both timestamps and the hash check outcome. Allow one extra full read of the staged file if its timestamp changes at this step.

Use `ghcr.io/thesologreen/trackhound:1.3.5` with your existing data and keys. No database migration is required from v1.3.4. Preserve earlier backups and test with a fresh disposable MKV on the remote share.

## 1.3.4

- MKV edits now create independent backups on every volume. TrackHound opens a new file exclusively, syncs it, reopens it and compares every byte with the original before replacement. This avoids relying on matching file IDs across hard-linked names.
- Allow two file sizes plus 64 MiB of free space for a backed-up edit. Copying and verifying the backup adds I/O, particularly on remote shares.
- Jobs identifies the failed backup stage. Container logs include the job ID, paths and exception. Failed copies may be incomplete. Preserve both files for inspection.
- Restoring a missing MKV requires an atomic operation that refuses an existing destination. If the volume lacks support, the restore stops and keeps the backup.

Use `ghcr.io/thesologreen/trackhound:1.3.4` with your existing data and keys. No database migration is required from v1.3.3. Existing backups remain protected. Test with a fresh disposable MKV that has no adjacent backup.

## 1.3.3

- Fixed a verification failure when a remote share refreshes the staged MKV's modification time on the first open after writing. TrackHound holds the file open across the edit and hashes the result before reopening it.
- For default-audio and language-tag edits, a timestamp refresh on the unedited working copy requires a byte-for-byte comparison with the original.
- A timestamp refresh requires a second matching SHA-256 read through a fresh handle. Changes during hashing or probing still stop the edit. Track removal also checks the temporary file's identity before cleanup.

Use `ghcr.io/thesologreen/trackhound:1.3.3` with your existing data and keys. No database migration is required from v1.3.2. Test a disposable MKV on the remote mount and check playback, retained tracks and the adjacent backup before editing other media.

## 1.3.2

- MKV edits now handle a delayed modification time before verification when the staged file has a stable SHA-256 baseline and a second read confirms identical content. Each edit adds one full read of the staged file, plus another if the timestamp settles late.
- A change during the initial hash or media probe still stops the edit. Source, backup, track and replacement checks remain in force.
- Jobs identifies the verification stage and changed attributes. Container logs include the expected and observed file identities.

Use `ghcr.io/thesologreen/trackhound:1.3.2` with your existing data and keys. No database migration is required from v1.3.1. Test a disposable MKV on the remote mount first and verify playback, the remaining tracks and the adjacent backup.

## 1.3.1

- Fixed MKV edits on writable SMB shares that enforce ownership and file permissions. Track removal skips redundant permission changes. Working copies tolerate unsupported timestamp updates while still checking access modes.
- Jobs distinguishes a planned backup path from a confirmed backup. Filesystem errors now identify the failed operation and include the OS error code. Container logs retain the traceback.
- Existing backups remain protected. Required permission changes, copy errors and failed verification still stop the edit.

Use `ghcr.io/thesologreen/trackhound:1.3.1` with your existing data, keys and media paths. No database migration is required from v1.2.1 or v1.3.0. On a remote share, test with a disposable MKV first and verify both playback and the adjacent backup.

## 1.3.0

- Listen to a 15-second audio sample inside **Files → Verify spoken language**. Switch tracks to compare the same scene, jump to another sample or choose a position on the timeline.
- Replay tracks from the current scene in browser memory. Leaving the scene or closing the player clears those clips.
- Enable previews under **Settings → Sign-in → Allow audio previews**. Previews start off and work independently of media writes. With login disabled, anyone who can reach TrackHound can turn them on and listen.
- The Docker image includes FFmpeg. Playback checks file identity and library access, and leaves media and language decisions unchanged.

Upgrade to `ghcr.io/thesologreen/trackhound:1.3.0` with your existing data, keys and media mounts. No database migration or full rescan is required from v1.2.1.

## 1.2.1

- Failed scans now appear under **Has Issues** and have a dedicated **Scan failed** filter. Counts and exports show the failure until a successful rescan.
- MediaInfo retries a timeout once with a fresh process and a longer deadline. Other probe errors and cancellations do not trigger another attempt.
- Embedded subtitles marked both default and forced with unclear dialogue coverage now prompt a playback check. Explicit signs-only tracks remain supplemental.

Update to `ghcr.io/thesologreen/trackhound:1.2.1` with the same data and keys. Run an incremental scan with media writes disabled to retry failed files and revisit affected subtitle results. No database migration is needed from v1.2.0.

## 1.2.0

- Configure one Sonarr and one Radarr server in Settings, test each connection and map multiple folders. Existing titles keep their quality profiles. Automatic requests require separate approval and can change media even with read-only mounts.
- Default audio changes now verify a working copy before replacement and retain an adjacent `.bak`. Jobs supports reviewed restores. Allow room for two full copies on shares without hard links.
- TrackHound checks native MKV flags, file identity and language evidence before audio edits. It blocks unsafe dialogue removal, linked files and edits that would invalidate active language decisions. Lost Plex matches prevent automatic edits.
- Files marks failed scans and explains rejected selections. The dashboard uses the latest scan completion time.

Before upgrading from v1.1.1, back up the catalog and both keys. The database migrates on startup. Recreate the container with `ghcr.io/thesologreen/trackhound:1.2.0` and your existing data and paths. Keep media read-only, leave automatic manager requests off and run a full scan before considering writes. See the [upgrade checklist](https://github.com/TheSoloGreen/TrackHound/blob/v1.2.0/docs/OPERATIONS.md#post-upgrade-checklist).

## 1.1.1

TrackHound now uses a hound with an audio waveform in its ear across the navigation header, sign-in page, browser tab, README and Unraid template. The Docker image and both Compose files include the Unraid icon and WebUI labels.

Recreate the container with `ghcr.io/thesologreen/trackhound:1.1.1`, keeping your keys, data and mounts. If Unraid still shows the old icon, set **Icon URL** to [the PNG](https://raw.githubusercontent.com/TheSoloGreen/TrackHound/master/frontend/public/trackhound.png) in Advanced View. See the [Unraid instructions](https://github.com/TheSoloGreen/TrackHound/blob/v1.1.1/README.md#docker-deployment-unraid). No migration or rescan is needed from v1.1.0.

## 1.1.0

### Review your library

- Files lists every review reason beside the filename, with track numbers where available. Untagged music-only tracks, isolated scores and commentary no longer trigger language review by themselves. Ambiguous dialogue still requires review.
- Overview and Files now agree on missing subtitle inventory after upgrades. English dub tracking remains independent.
- Account and diagnostics distinguish a linked Plex account from a missing server choice.

### Optional automatic replacements

TrackHound can request approved Sonarr or Radarr releases for missing audio, then check the imported file. English dubs for Sub first anime require a separate opt-in. The feature defaults to off. A manager can replace media independently of TrackHound’s local write setting. See [setup, limits and verification](https://github.com/TheSoloGreen/TrackHound/blob/v1.1.0/docs/OPERATIONS.md#automatic-audio-replacements).

### Upgrade

Save the previous image digest, database and both keys first. Deploy `ghcr.io/thesologreen/trackhound:1.1.0` with the existing data and mounts. Migration 0024 adds replacement plans and attempts. Follow the [post-upgrade checklist](https://github.com/TheSoloGreen/TrackHound/blob/v1.1.0/docs/OPERATIONS.md#post-upgrade-checklist). Recheck saved audio to refresh existing review flags, or run a full scan to collect missing evidence. To roll back, restore the matching pre-upgrade database, image and keys together.

## 1.0.0

TrackHound can now tell you which files gained English audio since your last library scan. Open **Jobs → Scan history → English audio added**. To watch subbed anime first, choose **Settings → Preferences → Use Sub first**. Missing English dubs remain easy to find even when the file passes all your rules.

### Review and organize

- Assign audio, subtitle, commentary, codec and channel rules to a folder or title. Unassigned files keep using your existing preferences.
- Review specials, absolute episode numbering and multi-episode files. Inspect embedded and external subtitles, including forced and SDH flags.
- Verify a spoken language without editing your files. Original tags and review history remain visible. Replacements invalidate the verification.
- Save filters, sort files and stream detailed CSV or JSON exports. The dashboard uses two aggregate queries.
- Compare estimated track sizes and opt in to read-limited SHA-256 checks for exact duplicates. The report has no delete action.

### Operate and recover

- Preview up to 100 files before queuing rescans, default changes or track removal. Stale plans and unsafe removals are blocked. MKV tag corrections require a separate confirmation and a backup.
- Select Plex servers and libraries, map folders and review ambiguous matches. Optional read-only Sonarr and Radarr connections report quality and aired, monitored episode gaps.
- Schedule read-only scans that report missing paths without pruning the catalog. Opt in to summary alerts via webhook or ntfy. Run diagnostics and configure verified database backups in Maintenance. Restoring a managed backup cancels historical queued jobs and pending alerts.
- Backend dependencies now use hashed lockfiles. The repository includes the MIT license.

### Upgrade and rollback

1. Let Jobs finish. Save the previous image digest, database, `SECRET_KEY` and `ENCRYPTION_KEY` securely. Preserve media backups separately.
2. Recreate the container on `ghcr.io/thesologreen/trackhound:1.0.0`, with existing data and mounts and `MEDIA_WRITES_ENABLED=false`. Use one application worker. Upgrading from 0.6.0 applies migrations 0013 through 0023.
3. Verify `/api/info`, access mode and catalog counts. Run diagnostics, then a full scan for complete subtitle, episode, Plex and file identity evidence. Configure new integrations and schedules only if wanted.
4. To roll back, stop the app and restore the previous image with its matching pre-upgrade database and keys. Keep the migrated copy separately. Never run an older image against the upgraded catalog.

See the [operations guide](https://github.com/TheSoloGreen/TrackHound/blob/v1.0.0/docs/OPERATIONS.md) and [verification checklist](https://github.com/TheSoloGreen/TrackHound/blob/v1.0.0/docs/REVIEW_REGRESSIONS.md).

## 0.6.0

- Overview puts scan controls and Review issues first. The new responsive interface defaults to dark mode with orange accents. Reset catalog moved to Settings → Maintenance and still requires confirmation.
- Choose **Settings → Preferences → Use Sub first**, then save to require Japanese audio and English subtitles for anime. English audio stays optional and is kept in suggested edits. Existing preferences remain in place until you change them.
- Overview and Files let you browse anime with or without an English dub. Unclear audio tags appear separately. Results reflect local files, even when they have no issues.
- Scans check embedded subtitles and matching SRT, ASS, SSA and VTT files. Forced or signs-only tracks do not satisfy the dialogue requirement.

**Upgrade** — Back up your database and keys before updating. Migration 0012_anime uses saved audio metadata for dub status. After saving Sub first, let the cached recheck finish and run a normal scan to check subtitles on older anime. Rolling back requires the matching pre-upgrade database.

## 0.5.0

Back up the catalog and signing/encryption keys before upgrading. Start with
media writes disabled. Rollback requires the matching pre-upgrade database.

- Migration 0011_edit_sessions adds per-account edit history and server-side revocation of the current session on logout.
- Jobs shows original default flags, interrupted writes and reviewed backup restoration. A restore keeps the backup and any matching edited copy. In-place flag changes still need separate backups.
- Track removal checks capacity and verifies retained stream metadata and chapter counts. Windows library detail routes now work on direct navigation.

- Saving changed audio-evaluation rules atomically queues a read-only cached reevaluation. Rapid saves coalesce; older running policy jobs stop as superseded.
- Settings shows current/pending/missing-analysis counts and a manual retry action. Jobs retains revision, progress, outcomes, and files requiring a physical scan.
- Reevaluation preserves tracks, review notes, title classifications, and scan timestamps. It never probes media, contacts Plex, or invokes edits—even with automatic default fixing enabled.
- Migration `0010_cached_evaluation` separates successful analysis from policy freshness. Existing cached tracks remain reusable; ambiguous historical empty analyses require a physical scan. Incremental scanning now re-probes records without current analysis.
- Release checks validate aligned backend/frontend/lockfile versions and changelog notes. A matching `vX.Y.Z` tag on a master-reachable commit gates a stable `X.Y.Z` container tag and GitHub release behind the full checks.
- Stable tags promote the already-published SHA image by digest, refuse to overwrite a different existing version, and leave `latest` unchanged. Normal master builds still publish `latest` and SHA tags.
- Plex TV matching retains colliding aliases and paths, requires unique fallback candidates, and uses explicit years to distinguish remakes (#67). Ambiguity is reported in saved scan/job warnings; local analysis continues without guessed metadata or automatic media edits for the affected file.
- Dashboard, scan summaries, and Jobs consistently interpret server timestamps as UTC. Library and Files keep rapid search input responsive while preserving URL filters and navigation.
- Architecture, trust boundaries, scan/edit limits, and linked implementation status replace stale pre-job documentation (#73).

Back up the catalog and retain both keys before upgrading. Initially keep media writes disabled. Cached audio reevaluation uses saved title classification; anime detection/extension changes still apply on subsequent scans. Roll back the image and matching pre-upgrade catalog together. See [release and upgrade operations](docs/OPERATIONS.md) and the [live test checklist](docs/REVIEW_REGRESSIONS.md).

## 0.4.0

Durable bounded execution (issue #64):

- Scans, single-file/title rescans, default-audio edits, and track removals run through one database-backed FIFO worker, outside HTTP requests.
- The Jobs page retains progress, results, errors, and reported backup paths across browser and application restarts (200 finished jobs per account; 100 active-job queue limit).
- Queued work survives restart. Running work becomes interrupted and is never automatically replayed, including media writes.
- MediaInfo runs in a disposable process with a 60-second deadline and cooperative cancellation. Native edits retain their existing deadlines and cannot be cancelled mid-write.
- Duplicate target jobs are rejected; catalog resets and location changes are blocked while that account has queued/running jobs. A lifetime database/file lock rejects a second app worker.
- Migration `0009_durable_jobs` adds the queue without changing catalog/media data. Mutating scan/media endpoints now acknowledge queued jobs with HTTP 202; clients must poll for outcomes.

Use one app process/container per catalog. Back up the catalog and keys before upgrading; roll back the image and matching pre-upgrade database together. Start with media writes disabled and follow the [0.4.0 live test](docs/REVIEW_REGRESSIONS.md#040-durable-jobs-live-test). Full per-file catalog-change history (#78), edit journaling/recovery (#66), scheduling, and batch actions remain separate work.

## 0.3.0

Audio review and individual editing correctness (issues #61, #62, #63, #65):

- Explicit anime detection defaults, configurable Plex genre mapping, and visible classification reasons.
- Missing/multiple default-track detection and title-based commentary/audio-description roles. Auxiliary tracks do not satisfy main-audio requirements or automatic default selection.
- Exact-track default selection with stale-selection checks and native flag verification.
- Removal suggestions preserve required languages and unknown-language tracks. Explicit overrides preview introduced policy issues and require acknowledgment of the reviewed policy.
- One structured evaluator stores stable issue codes, severity, and evidence for scans, rescans, classification changes, summaries, filters, and exports.
- Migration `0008_structured_issues` preserves historical descriptions and marks legacy findings. A full scan applies the new rules to unchanged files.

Before a live upgrade, back up the catalog and retain the existing keys. Initially keep media writes disabled and follow the [release verification checklist](docs/REVIEW_REGRESSIONS.md). For a rollback to 0.2.0, restore the matching pre-upgrade catalog backup and image together.

Durable jobs, edit journaling/recovery, queued batch actions, and automatic preference reevaluation remain separate roadmap work. This release does not introduce those workflows.
