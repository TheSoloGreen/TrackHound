# Deployment, upgrades, and recovery

## Before upgrading an existing installation

1. Stop TrackHound so scans and media edits have finished, then record the current
   image tag or digest for a possible rollback.
2. Back up the database and deployment configuration, including both keys. For
   SQLite, copy the entire stopped container's persisted `/app/data` directory,
   including any SQLite journal files. For PostgreSQL, take a database backup
   with `pg_dump` and retain the database credentials. Store keys securely, with
   access limited to the administrator; do not commit `.env` or backups to Git.
3. Keep existing non-default `SECRET_KEY` and `ENCRYPTION_KEY` values if each is
   at least 32 characters. The production image now rejects weaker values.
4. Prefer configuring `ALLOWED_PLEX_USER_IDS` with the numeric IDs of every account
   permitted to use the instance. A non-empty list is authoritative for new logins
   and existing sessions; removing an ID and recreating the container revokes it.
   When no Plex account has been stored, an empty list lets the first verified
   Plex account sign in. After that, an empty list accepts only that same stored
   Plex account and rejects every other account. A denial includes the verified
   Plex account ID so an administrator can add it to the configured list.
5. Keep `MEDIA_WRITES_ENABLED=false` while verifying startup, sign-in, and scans.
   Explicitly enable writes and writable media mounts only for libraries you
   intend TrackHound to edit.

Startup now upgrades through a versioned Alembic chain before serving requests.
All pending schema changes commit together; an error rolls the entire upgrade back
and prevents startup. SQLite table rebuilds run under one write transaction, with
foreign keys checked before commit and re-enabled afterward. PostgreSQL upgrades
use a transaction and an advisory lock.

The baseline covers the initial, pre-ownership, and previously unversioned schemas.
As in the earlier ownership migration, unowned legacy rows go to the oldest stored
user, or an inactive bootstrap owner if no user exists. Rows whose parents were
already deleted are cleaned up before foreign keys are enforced. Back up first;
inspect legacy ownership before exposing a restored instance to additional users.
Future schema changes require new revisions; do not edit applied revisions.

## Post-upgrade checklist

Before replacing the image, finish Jobs and follow [the backup steps above](#before-upgrading-an-existing-installation). Preserve the previous image digest, database, `SECRET_KEY` and `ENCRYPTION_KEY` together. Keep a separate copy of your media. Keep local media editing and automatic requests off during verification. Check **Settings → Integrations** for each server.

1. Compare `/api/info` and the footer with the version and commit in the GitHub release. Verify the title and file counts. A completed job dated before this container started describes an earlier build.
2. Review **Settings → Sign-in**. With login disabled, anyone who can reach the app acts as the owner. Limit access to trusted clients and require login before sharing with other users.
3. In **Settings → Maintenance**, run diagnostics. Check the database, tools, backup storage, free space and each enabled mount. Confirm files are actually present on network shares. If Plex is linked, use **Account → Server, libraries & folder mapping** to select the intended server when several are available. Check the libraries, save and rerun diagnostics.
4. Choose **Back up now**. Check the job completed and find its timestamp, size and SHA-256 in **Backup records**. Verify a separate copy against that checksum and rehearse recovery in isolation. You can leave scheduling off or choose a repeat interval and retention count under **Schedule**. Daily with seven copies is one option.
5. In **Overview**, select **Full scan** and **Start Scan** after checking mounts. A manual scan can reconcile absent catalog paths. In **Jobs**, check the new job’s start time, status, errors and warnings. Inspect **Scan history → English audio added** for newly detected dubs. A first scan may have no earlier evidence for comparison.
6. Check **Overview → Subtitles not checked** if present. Follow the count to the affected files and inspect **Subtitles** on a sample file. An empty inventory means the scan found no tracks. An unchecked inventory still needs a physical scan. **Settings → Maintenance → Audio checks** can recheck stored audio without reading media.
7. Sonarr, Radarr and webhook or ntfy notifications are optional. Configure each only if wanted in **Integrations** or **Schedules**. A disconnected optional service is expected on a local-only installation.

### Upgrading to 1.5.0

Migration `0026_viewing_rules` adds account setup state, language coverage, applied rule evidence, scan arrivals and retained edit outcomes. Existing accounts keep their preferences, profiles, folder identities and saved views. Setup is skippable for new accounts. Check **Settings → Preferences** before changing rules. Run **Recheck saved results** for older cached analyses and use a scan for missing evidence. Verify one known title and one saved filter. To roll back, restore the earlier image, matching pre-upgrade database and original keys together.

## Durable jobs

Run exactly one application process/container per catalog. The supplied Docker
command starts one Uvicorn worker. Do not add `--workers`, set `WEB_CONCURRENCY`
above one, or scale replicas against the same database. A lifetime SQLite file
lock or PostgreSQL session advisory lock rejects a second worker before job
recovery runs. The SQLite `.worker.lock` sidecar is intentionally retained;
closing/stopping the worker releases its OS lock. Do not delete it while running.

Scan/start and file/title rescan/edit requests return HTTP **202**, not a finished
media response. Scan/start retains its scan-status response plus `job_id`;
the media actions return a job. Poll `/api/jobs/{id}` or open **Jobs** for the
outcome. `/api/scan/status` reads the latest persisted library-scan status.
`POST /api/jobs/{id}/cancel` cancels queued work immediately, or requests a safe
stop for a running scan/rescan. A running media edit cannot be cancelled; its
native command and verification finish before another job starts. Closing the
browser does not cancel anything. A title rescan commits each successful file
independently and reports failures without discarding the other files.

The worker runs FIFO across accounts. Each account may have 100 queued/running
jobs; a repeated job for the same file/title or a second library scan is rejected.
The latest 200 terminal outcomes per account are retained. Open **Jobs → Scan history**
to filter per-file changes for up to 20 recent scans. Filter for audio added in the languages you follow or require. Existing English links keep their original meaning. Historical results may differ from current file flags. Warning-only scans show **Completed with warnings**. Review warning links and check failed files separately. **Needs attention** can locate older problems by title, filename or job number.

**Edit history and backup recovery** links edits to verification, restore and cleanup attempts. Summaries of related outcomes are retained when detailed jobs expire. Older outcomes already discarded before this upgrade cannot be reconstructed. Missing or unreadable files never count as resolved issues.

A completed **File rescan** means the catalog was refreshed. Only an explicit verification result confirms the earlier edit and both checksums. If a rescan cannot verify the edit, preserve the backup and investigate before retrying. After an interrupted, failed or cancelled edit, **Review tracks again** starts a fresh selection with all tracks kept.
Payloads contain catalog IDs and reviewed options, never saved Plex credentials.
Plex credentials and current preferences are loaded when work executes; write
gates, file snapshots, ownership, and reviewed removal policies are checked again.
Queued selections that have become stale fail for fresh review.
On SQLite, standalone requests reserve the writer after their read-only checks.
TrackHound rechecks the session and the selected file or enabled scan folders
before admitting work. If another writer holds the catalog
through four attempts, the request returns HTTP 503 and no job is queued.
Wait briefly and retry. A selection that changed during admission requires
fresh review. Retrying the lock never repeats a media operation.

Graceful shutdown stops read-only work cooperatively and waits for a running
native write. TrackHound stops and reaps a timed-out MediaInfo probe after 60 seconds,
then retries once with a fresh process and a 120-second deadline. Cancellation
stops the active probe without retrying. Use **Files → Issue type → Scan failed**
to find previously cataloged files awaiting a successful scan. Check Jobs for
failures on new files without catalog entries. MKV probes/default edits/remuxes retain 30/60/3600-second native
command deadlines. Filesystem discovery checks cancellation between directories;
an OS-level blocked network filesystem call cannot be forcibly interrupted.
Allow adequate container stop time for intentional large remuxes, or wait for the
Jobs page to become idle before upgrading. A forced stop may interrupt a write.

On a normal restart, eligible queued jobs resume. Running jobs become
**interrupted** and need manual review. A restored managed snapshot or a
hard stop during backup triggers [additional safeguards](#managed-catalog-backups). An interrupted scan keeps
already committed files but does not finish missing-file reconciliation. Rescan
affected files after an interrupted edit and inspect any `.bak` or temporary
files before reviewing another edit. Jobs > Edit history and backup recovery records
original default flags and marks unfinished writes as interrupted after restart. Never delete recovery copies to
clear an error without verifying the original first.

Changing a title's classification, verifying audio, resetting the catalog or
changing locations returns 409 while
that account has queued/running jobs. Finish/cancel those jobs first. A reset
does not erase retained job outcomes or media backups. It does remove titles,
files, notes, title assignments and the catalog references needed for in-app
recovery. Resolve any interrupted media work first.

## Scheduled scans and notifications

In **Settings → Schedules**, choose an interval per enabled folder from 1 to
720 hours. The default mode is incremental. An overdue schedule runs once and
advances to the next future interval. The worker checks due work between jobs.
It groups due folders for the same account and scan mode. Long jobs delay scans.
Scheduled scans do not change media or prune missing catalog rows. Check the
mount before a manual scan. See [scan behavior](SCANNING.md).

Notifications start off. Set `SCAN_WEBHOOK_URL` or `NTFY_URL` on the server,
optionally with `SCAN_WEBHOOK_TOKEN` or `NTFY_TOKEN`, and recreate the container.
Use a trusted HTTPS URL, including the topic for [ntfy](https://docs.ntfy.sh/publish/).
Each account chooses one configured channel or Off. The recipient gets a job
number, outcome and counts of new issues and errors. When a tracked audio language becomes available, the payload also includes its language code and file count. No filenames, media paths
or account credentials appear in the payload. No alerts are sent for an
unchanged, successful scan. Failed sends retry after 1, 5 and 30 minutes.
Use the job ID to deduplicate deliveries. Look under Schedules for failures.

Removing an account's only Plex authorization prevents new scheduled work,
dispatch of previously queued jobs and pending alert delivery. Password access
and the shared owner follow the instance's sign-in mode. Explicitly disable
schedules and alerts before decommissioning an account.

## Optional library services

- **Plex** connects through Account. In **Account → Server, libraries & folder mapping**, select the
  intended server, libraries and local folder mappings. Choose a server explicitly
  if several are available. Verify that the mapped paths identify the same files
  on both systems. Recheck a few matches after a full scan.
- **Sonarr and Radarr** are optional. The instance owner can configure one of each in
  **Settings → Integrations**. Add enabled scan folders in **Settings → Folders** first.
  Enter a hostname or IP reachable from the TrackHound container, the port (Sonarr 8989,
  Radarr 7878 by default), and the API key from the manager’s **Settings → General → Security**.
  Use HTTPS when available. For a reverse proxy, enter its URL base such as `/sonarr` without `/api/v3`.
- **Test connection** checks the service identity and loads its root folders without saving.
  Match each desired root to the TrackHound folder containing the same files. Use separate,
  non-overlapping paths. Select **Save**. No container restart is needed. A title spanning
  multiple mappings is skipped for manual matching to avoid combining unrelated evidence.
- Keys are encrypted and never returned to the browser. Leave the key blank when editing the
  same destination. A new destination requires a fresh key. Removing a mapping removes its
  cached details, approvals and request history. Rotating keys stops automatic requests.
- Existing `SONARR_URL` and `RADARR_URL` connections retain their original endpoint binding
  until the owner saves the server in Settings. For these legacy connections only,
  `REPLACEMENT_REQUESTS_ENABLED` controls whether the owner can approve requests. Once saved
  in Settings, the address and request permission there take precedence over those variables.
- Use the title's refresh action to read [Sonarr](https://sonarr.tv/docs/api/)
  or [Radarr](https://radarr.video/docs/api/) context. TrackHound uses GET requests
  to the manager, maps local paths and records provider IDs, external IDs and file
  quality. Sonarr gaps include monitored episodes that have aired. The result is a
  snapshot. These lookups stay read-only. Automatic replacement is a separate opt-in.

## Automatic audio replacements

**Off by default.** Sonarr or Radarr can download and replace media even if TrackHound has read-only mounts. Keep independent backups and review the manager’s upgrade, quality and recycling settings first. Use trusted services and protect access to TrackHound. Anyone with access to a shared owner session can approve requests when the server permits them.

1. Map the server folders and run a full scan first. In **Settings → Integrations**, edit the server, test the connection, select **Allow automatic requests on this server** and save. This alone starts no downloads. Each title keeps its existing Sonarr or Radarr quality profile.
2. Open **Automatic requests** under the intended folder mapping. Classic account preferences offer a separate anime dub switch. With classic Sub first, that explicit approval can seek Japanese and English audio together. A title, folder or new viewing rule ignores this switch. Followed languages never authorize a request. A previously enabled plan checks the current required languages on its next run. Turn requests off before changing rules if you want to review candidates again.
3. Choose **Preview eligible files**. This checks local evidence only. Review the candidates and skips. **Enable library requests** applies to current and future files throughout that mapping. Changing the dub choice requires a new preview.
4. **Jobs → Audio replacement** reports the filename, missing languages and search or verification outcome. Turn off requests in **Integrations** to stop future checks. Manage any download already submitted in the manager.

Each approved folder mapping runs at most one scheduled check per hour, starting after approval. The worker rotates through local candidates and checks pending imports first. It requires explicit language tags or verified dialogue languages. Track titles alone cannot authorize a request or verify an import. It skips uncertain main languages and files with adequate dialogue, including files that only need a different default. It requires a current file identity, an exact mapped path and stable manager IDs. Sonarr requests are restricted to a single monitored episode. Season packs and ambiguous matches are skipped.

The worker checks the queue and examines the manager’s prioritized release results. It accepts only an approved, downloadable, mapped candidate declaring all required audio languages. It submits the manager’s existing release reference with no override. See the [Sonarr release API](https://github.com/Sonarr/Sonarr/blob/develop/src/Sonarr.Api.V3/Indexers/ReleaseController.cs) and [Radarr release API](https://github.com/Radarr/Radarr/blob/develop/src/Radarr.Api.V3/Indexers/ReleaseController.cs). A manager that rejects all upgrades under its quality rules will yield no request. Language labels are estimates. Only the subsequent file scan can check the actual imported tags and subtitle inventory.

Connection and mapping checks back off for 12 hours without spending a search. After a search miss, the same file and policy have a seven-day cooldown and at most three searches. Pending submissions, including ambiguous responses, are checked for up to 72 hours without resubmitting. A new managed file must appear before TrackHound rescans it. Check the manager and Jobs if the file is still unsuitable or cannot be verified. TrackHound does not delete the original or control the manager’s import process. Changing the manager address, rotating its API key, resetting the catalog or recovering a managed snapshot disables automatic requests. Review the library before opting in again.

## Cached policy reevaluation

Saving changed audio-evaluation rules creates a durable `reevaluate` job in the
same transaction as the preference save. Queue-full errors roll back the save,
so a successful response cannot lose the requested work. Rapid saves replace the
pending job's policy; a running older revision stops as **superseded** at a batch
boundary. Cancellation/interruption preserves earlier committed batches and can
be retried from Settings. Changing only automatic-edit/keep-language options or
file extensions does not unnecessarily reevaluate issue flags.

Settings → Maintenance → Audio checks reports current, pending, and missing-analysis
counts for the active account. **Recheck saved results** queues a manual retry
or applies the evaluator to upgraded legacy cached tracks. Jobs records policy
revision, counts, and outcomes. The HTTP endpoints are
`GET /api/settings/evaluation` and `POST /api/settings/reevaluate` (202).

The worker uses bounded batches of saved tracks and the existing title's anime
classification. It does not stat/open/probe media, contact Plex, reclassify titles,
or call editing tools—even when automatic fixing is enabled. Scan timestamps,
raw/normalized tags, track IDs, review notes, and media files remain unchanged.
Cached results describe the last successful analysis: a later external file
replacement still requires a scan to discover new evidence. Anime detection and
extension changes take effect on subsequent scans, not on cached evaluation.

Migration `0010_cached_evaluation` marks existing saved tracks as usable analysis
and leaves policy freshness pending until reevaluation. Historical empty results
cannot safely prove that a file had no audio, so they require a new physical
analysis; incremental scans now re-probe those records instead of skipping them.
New successful no-audio analyses are tracked explicitly and can be reevaluated
without another probe. A failed physical probe preserves previous analysis.

For future implementation changes, increment `EVALUATION_VERSION` when evaluator
semantics change, and `ANALYSIS_VERSION` when saved probe evidence needs refreshing.
Evaluation revisions include the evaluator version, so existing cached results
become visibly pending rather than silently appearing current under changed code.

Back up the catalog and both keys before upgrading. Migration only changes the
catalog, not media. Roll back with the matching pre-upgrade catalog and image;
do not start an older app against the newer schema.

## Versioned releases

Normal master builds continue to publish `latest` and `sha-<commit>` only after
all checks succeed. A reviewed release is a separate, explicit maintainer action:

1. Merge the candidate and wait for the master image-publishing workflow to pass.
2. Confirm backend `VERSION`, frontend package/lockfile, and the changelog agree.
3. Create and push an annotated `vX.Y.Z` tag at that exact merged commit. Do not
   tag an unmerged feature commit or move an already-published release tag.
4. The tag workflow rechecks versions, notes, master ancestry, tests and the exact
   already-published SHA container. It verifies the full embedded Git revision.
5. After all gates pass, it promotes that image by digest to `X.Y.Z`, then creates
   GitHub release notes with the image digest and revision. It does not rebuild
   the release image or move `latest`. If a version already points to another
   digest, publication fails; use a new patch version instead of overwriting it.

Docker documents that copying a single image index with `imagetools create`
preserves the index; the workflow checks the resulting digest as well.
See [Docker's promotion behavior](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/)
and [GitHub CLI release/tag checks](https://cli.github.com/manual/gh_release_create).
Immutability is enforced by this workflow, not a claim that registry administrators
cannot manually change tags. Restrict tag/package-write access appropriately.

If a release tag is pushed before its SHA image is published, the workflow fails
without creating a version image/release. After master publication succeeds, rerun
the failed tag workflow. A successful rerun is idempotent when the digest matches.
Older commits whose workflow predates this mechanism do not acquire version tags
retroactively. Verify the release workflow before changing an installation's tag.

For installation, select the published `X.Y.Z` image (or its full digest), preserve
the existing appdata/mounts/keys, and recreate the container. Keep media writes
disabled for initial verification. The footer and `/api/info` must show the expected
version **and** revision. A Docker restart alone keeps the old image; an `image:`
deployment and the repository's local `build:` Compose flow are different update
paths. Do not delete appdata or rotate keys to resolve an image-version mismatch.

## Keys and Plex reconnection

`SECRET_KEY` signs browser sessions. Changing it requires users to sign in again.
`ENCRYPTION_KEY` decrypts stored Plex tokens and Sonarr/Radarr API keys. Changing or losing it makes previously
encrypted tokens unreadable; this update does not rotate or re-encrypt those tokens.
Restore the matching key with a database backup. If an insecure key must be
replaced, preserve the old database and key securely first, generate a new key,
and have each approved user sign in again to replace their stored Plex token.
Verify their Plex connection before starting another scan.

The allowlist applies equally to development and production. All approved users
can use the instance's mounted media, subject to its filesystem permissions and
write policy. It is an instance access restriction, not a per-library permissions
system. Do not rely on empty-list bootstrap to add another account: configure a
non-empty list before inviting additional users. Restoring a database also restores
its bootstrap owner; an empty list does not transfer ownership to the next login.

## Media edits and recovery

The server needs `MEDIA_WRITES_ENABLED=true`, a writable mount under `/media` and
the relevant MKVToolNix tools. Keep the gate off for a read-only installation.
Only a manually started scan can use the optional non-anime English default fix.
It skips profiles, ambiguous metadata and active language reviews. If that fix is active in a running manual scan, stop the scan in Jobs or wait for it to finish before changing the rules. No scan removes audio, writes language tags or edits subtitles.

- **Verify in catalog** changes only catalog evidence. Listening and confirming a spoken language can correct a non-linguistic `zxx` tag. An explicit music-only title still marks the track as supplementary. Conflicting music and speech evidence blocks automatic replacement. A reviewed, separate
  **Preview MKV tag change** checks the original, space and existing backup.
  **Confirm MKV change** writes a copy, verifies the target and other tracks,
  preserves the original as `.bak` and reanalyzes the result.
- **Files → File tools → Select files** accepts 1–100 matching files. Check the per-file
  target or keep/remove list, skipped files, backup paths and space per volume.
  Free-space checks budget twice the file size plus 64 MiB per ready edit.
  Batch removal preserves defaults, untagged/unknown audio and main dialogue.
  It skips plans introducing new policy issues. A preview can expire after a
  rescan, verification, policy change or replacement. Preview it again.
- Batches run sequentially and can stop between files. They are not atomic.
  Check every result and its recovery link. A failed final analysis can follow
  a completed physical write. Rescan before deciding whether to retry.
- **Files → File tools → Find duplicates** covers the entire catalog. The storage report estimates bytes from bitrate and duration. Backup space and
  remux overhead affect actual savings. Optional SHA-256 checks read same-size
  candidates in 1 MiB chunks at the chosen limit. Review duplicate paths
  manually. There is no automatic deletion.


Before removing tracks, TrackHound requires free space on the source volume
equal to twice the file size plus 64 MiB for overhead with backups enabled.
The media API requires a backup for track removal.
If capacity cannot be checked,
the edit stops. This estimate does not reserve space against other writers.

TrackHound writes a temporary MKV next to the source. Before replacement it
checks the output is nonempty, compares the selected audio and all non-audio
tracks by type, codec, language and name, compares chapter entry counts, and
checks that the source has not changed. These checks cannot detect corruption
inside a stream or changes to chapter text or timestamps. The **Edit audio tracks** panel can
combine removals, a new default and verified language corrections into one
job. The editor starts with every track kept and existing flags intact. Choosing **Use suggested removals** or unchecking a track changes that selection. Confirm the resulting default or explicitly accept its loss before proceeding. The removal endpoint accepts `default_track_index` and `write_languages`
(for example `{"1":"en"}`) along with explicit keep indices, scan time and
policy revision. All indices refer to the file before editing. Include all
active verified languages or clear the decisions first. The worker checks
the retained tracks in their new positions.

TrackHound creates an independent `<filename>.mkv.bak` and verifies it byte
for byte against the original before installing the edit. An existing backup is never
intentionally overwritten. Move a prior backup to secure storage before a later
edit. TrackHound creates the backup before replacing the source in one rename.
If replacement fails, inspect both paths before retrying. A failed analysis after
an edit reports that the media changed while retaining the previous database
analysis. Rescan the file before another edit.

### Remote shares and edit failures

TrackHound opens the staged file before the MKV tool runs and keeps that
handle open to read the finished file in full for a SHA-256 baseline.
If only the timestamp changes during this first read, the checksum alone
cannot rule out a rewrite of bytes that TrackHound had yet to read.
TrackHound checks the source again, repeats the edit once on a separate
temporary file and requires that checksum to match. Remuxes use a unique
deterministic seed per edit so the check can reproduce the bytes.
Default and language edits start the second pass from a fresh copy of
the original. The Linux container writes the extra copy through an open
file descriptor on the media volume. It must have no directory links.
If the mount cannot provide this, the edit stops with the original intact.
A late timestamp on the extra copy allows one more matching read.
TrackHound closes that copy and requires another matching, timestamp-stable
read of the first output before probing it. The container logs the job ID
and the outcome. Allow time for one extra edit and two or three more reads.
The temporary verification copy uses space reserved for the later backup.
After the short settling window TrackHound reopens the staged file and requires
stable timestamps and a second matching hash before probing, even when a
same-size rewrite could have happened within a single filesystem clock tick.
If only the staged modification time changes at the final check after backup,
TrackHound reopens the file and compares a fresh SHA-256 hash with the first
one. The log records `late staged mtime verified by SHA-256` on success.
TrackHound saves the updated file identity for recovery and rechecks the
source, backup and staged file before replacement. Any further drift before
replacement stops the edit. This extra read can take time on a remote share.
A change of file, size or link count, a checksum mismatch, or a change
during the stable reread or probe stops the edit. Keep the original and any
backup. Record the job ID, stage and changed fields from Jobs and the
corresponding container log entry.

A writable SMB share can allow creating and writing files while denying
changes to timestamps or permissions. TrackHound checks the working file's
mode before changing it. If the share already supplies matching permissions,
the editor can continue without setting timestamps. A failed data copy,
required permission change, backup or replacement still stops the edit.

Check **Jobs → Edit history and backup recovery** and the container log for
the failed operation and OS error. Search the container log for `job=<number>`
and `backup stage=`. A failed backup may be partial or a hard link left by an
older release. Do not edit either file in place. A planned backup path alone does not
establish that a backup exists. A temporary MKV can disappear during normal
cleanup after a failure. Preserve the original and any backups, then confirm
the current tracks before deciding whether to retry. Test share behavior
with disposable media first. Do not run the container as root to bypass
ownership restrictions.

### Installed files and backup cleanup

A successful replacement and a successful library refresh are separate steps.
If the edit journal says completed but Jobs reports a failed refresh, preserve
both files, rescan and check the resulting tracks before deciding what to do.
Immediately after replacement, TrackHound reads the installed MKV and original
backup and verifies both SHA-256 checksums. A late modification time during
the post-edit scan triggers another full read of both files. Allow extra time
on remote shares. Both files must stay at their recorded paths with one
link, the same device, inode and size, and a stable timestamp throughout the
reads. An unstable analysis is discarded and repeated once. The journal records
the verified identities. Cleanup still needs a successful post-edit scan.

For a previous combined track removal and default change that failed with
**Unexpected output. Inspect the source and backup.**, preserve both files.
Run **Rescan File** on that individual file in **Files**. The latest edit must
match the retained failed job, its exact selection and the same catalog file.
TrackHound checks that only the installed timestamp moved, verifies both
checksums and confirms the retained tracks, default and requested language
tags. **Jobs → Edit history and backup recovery** shows the verifying rescan.
The original job remains failed. This rescan writes no media and queues no
deletion. Library scans, interrupted edits, unrelated errors and missing
evidence cannot promote a review. If the current MKV is stable but backup
verification fails, the catalog can still refresh. Jobs warns that the old
edit needs manual review. Keep both files and check the log for the job and
edit numbers. Cancelling before verification commits leaves the review open.

**Check file locations** reports current path metadata and a timestamp without authorizing an action. An unavailable mount cannot prove that a backup was removed. A successful edit and a failed cleanup are separate outcomes. For a blocked move, retain the backup and inspect the mount and any temporary path. A checksum error requires preserving both files and investigating their contents.

**Review backup** checks the recorded path again. If only the backup
timestamp changed, review and confirmation each verify the full backup
against its recorded SHA-256. This can take several minutes. Reviews leave
the journal unchanged. Both actions bind confirmation to the observed
backup identity. A further change requires another review. Missing files,
a changed backup and permission problems have separate messages. Check
the share and any temporary path before drawing conclusions about a missing
backup. The recorded path alone cannot establish who removed a file.

A confirmed deletion refused by the file safety checks appears in Jobs as
**rejected** with the reason and job number. No deletion runs for that
request. Opening or cancelling a review creates no job. Old confirmation
keys expire on upgrade, so finish pending restores and deletions first.

**Keep edited file** leaves the backup in place when you close the review. **Restore original** opens its own confirmation. Check playback before choosing **Review backup → Delete backup**. Stop other
writers first. Confirming queues permanent deletion for this edit only.
The worker rechecks ownership, write access, catalog identity and hashes of
the edited MKV and original backup. It moves the backup into a unique directory
without overwriting anything, then verifies it again before deletion. Cleanup requires
the Linux container, a temporary directory owned by the worker without group
or other write access, and atomic no-replace rename support. Fixed-mode SMB
mounts may refuse cleanup. Preserve the backup if that happens. If interrupted,
check the temporary path in edit history as well as the original backup path.
Older edits without hashes, missing files and unverified edits are ineligible.

### Reviewed restore

Open **Jobs > Edit history and backup recovery**. The edit journal persists
independently of the last 200 jobs and includes automatic default edits.
An interrupted entry requires inspection. Nothing is automatically replayed.
For an eligible removal or tag edit, use **Review backup**, check both paths and the size,
then **Confirm restore**. Stop external writers first. The worker rechecks
catalog ownership, the write gate and file identity (device, inode, size and
modification time). A changed mount or a missing catalog record may require
manual recovery. These checks cannot detect changes that preserve all four values.

The worker copies the original, checks its recorded SHA-256 when available,
verifies the MKV has audio, keeps the .bak
and retains any matching edited version as .before-restore-ID. Allow room for
both copies on all volumes. Recover a missing source before
running another scan that might reconcile it out of the catalog. Restoring a
missing file requires an atomic rename without overwrite or a hard link.
If neither is supported, use manual recovery below. If recovery
is interrupted, inspect all copies before taking any further action. A journal
path describes an intended location and does not guarantee a complete file.
A restored file is reanalyzed. Check playback and job status before cleanup.

### Manual media recovery

1. Stop TrackHound and any other process writing the media file.
2. Verify the reported `.bak` file exists and contains the expected media. Preserve
   the current edited file under a different name before replacing anything.
3. Restore the backup to the original filename with the original permissions.
4. Restart TrackHound and rescan the file. Check playback, audio selection, and
   subtitles before discarding either copy.

Default-audio edits run `mkvpropedit` on a working copy, verify the resulting
track inventory and keep the original as `.bak`. Review recovery options in Jobs.
Allow space for two full copies plus 64 MiB per edit. Move existing backups to safe
storage before another edit. Avoid linked media. Write or clear active language
decisions before changing defaults or removing tracks.

Use the default **one application worker and one container per media library**.
The edit lock serializes operations within one process; it does not coordinate
multiple containers, workers, or outside media tools. Do not modify a file with
other software during an edit. Remuxing has a one-hour timeout; file inspection
and default-audio editing have 30-second and 60-second subprocess timeouts.

The database and filesystem do not share an atomic transaction. A machine crash
between replacement steps may leave the original at its `.bak` path. Filesystem
errors, insufficient disk space, and interrupted edits still require
operator recovery. Do not treat a `.bak` file as a substitute for a separate backup.

## Managed catalog backups

**Settings → Maintenance → Run diagnostics** checks database access, enabled
folders, free space, the scanner's native library, MKV tools, backup storage
and optional Plex connectivity. A missing edit tool does not block basic
scanning. The lightweight `/api/health` endpoint only checks app availability.

Only the instance owner manages backups. Set `CATALOG_BACKUP_DIR` to a private
persistent directory outside the media mount. The Compose default is
`/app/data/backups`. For local development use `./data/backups`. The app user
needs read/write access. Snapshots include *all* accounts and encrypted
credentials. Store a separate protected, off-host copy and keep the keys apart.

1. Choose **Back up now** or open **Schedule**. Set a recurring interval
   (API range 1–90 days) and retention (1–100, default 7). The worker runs
   missed periods once. Check the result in Jobs and **Backup records**.
2. SQLite uses the online backup API and checks integrity, media table access and
   foreign keys. PostgreSQL uses a custom-format `pg_dump`, checks for media data
   and decodes the archive via `pg_restore`. The image supplies PostgreSQL 16
   client tools. For a newer server use compatible tools and test restoration.
   See [pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)
   and [pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html).
3. Verify the recorded SHA-256 against `sha256sum /path/to/snapshot` after copying.
   Check the size too. A hash detects changes after creation. Periodically
   restore a copy in isolation to test your complete recovery process.
4. Automatic retention runs after verification. Only registered, matching
   catalog files qualify. Changed, linked or unrecognized files require manual
   review. A damaged file cannot displace a good copy. Media, `.bak` files and
   the two deployment keys are outside the database backup.

### Restoring a managed snapshot

Stop the app. Preserve the existing data and verify the snapshot checksum.
For SQLite, use the `.sqlite3` file as `TRACKHOUND_BACKUP` in the fresh-directory
steps below. For PostgreSQL, use the `.dump` file as `TRACKHOUND_PG_BACKUP` in
the fresh-volume restore. Use the matching image and `ENCRYPTION_KEY`. Keep
outbound integrations disconnected and media read-only until you have checked
the restored account and schedule settings. Review login mode before exposing
the instance. A restore can rewind logout and password changes. Rotate
`SECRET_KEY` to invalidate pre-restore sessions if needed.

The database contains the backup job as running at snapshot time. On first
start TrackHound marks it interrupted and cancels pending alerts and all queued
jobs across accounts. The same precaution applies after a hard stop during a
backup. Review the interrupted job and resubmit only current work. Existing
schedules can run again. The snapshot predates its own Backup records entry.
A standalone database copy may lack the backup marker, so drain the queue
before using the manual commands below.

## Restoring the application

Stop TrackHound before restoring its data. Restore the SQLite data directory or
the PostgreSQL dump together with the matching deployment configuration and
encryption key. Restore ownership so the container's UID/GID `1000:1000` can read
and write its data. Start with media writes disabled, check `/api/health`, sign in
if login is required, and verify saved locations and a sample file scan.
Application database backups do not contain your media files; restore those
separately when needed.

If rolling back an image after future schema changes, use the backup associated
with that image rather than assuming an older version understands a newer schema.

## SQLite backup and restore commands

The backup command uses SQLite's online backup API, so committed WAL changes are
included without copying a live database file. It verifies integrity and refuses
to overwrite a previous backup. Run these from the Docker host; adjust the
container name if yours differs:

```bash
TRACKHOUND_BACKUP="trackhound-$(date -u +%Y%m%dT%H%M%SZ).db"
docker exec trackhound python -m app.backup /app/data/trackhound.db "/tmp/$TRACKHOUND_BACKUP"
docker cp "trackhound:/tmp/$TRACKHOUND_BACKUP" "./$TRACKHOUND_BACKUP"
```

Back up `.env` and the exact deployed image digest separately. A pre-upgrade
backup should be taken after stopping scans and edits. Verify the copied snapshot:

```bash
python - "$TRACKHOUND_BACKUP" <<'PY'
import sqlite3, sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro', uri=True) as db:
    print(db.execute('PRAGMA integrity_check').fetchone()[0])
    print('Media rows:', db.execute('SELECT COUNT(*) FROM media_files').fetchone()[0])
PY
```

To restore, stop the container and preserve the complete current data directory.
Restore into a new directory so old `-wal`/`-shm` files cannot be replayed onto the
snapshot. For the example Unraid mapping:

```bash
docker stop trackhound
TRACKHOUND_RESTORE_DIR="/mnt/user/appdata/trackhound-restore-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir "$TRACKHOUND_RESTORE_DIR"
cp -- "$TRACKHOUND_BACKUP" "$TRACKHOUND_RESTORE_DIR/trackhound.db"
chown -R 1000:1000 "$TRACKHOUND_RESTORE_DIR"
```

Change the container's `/app/data` mapping to that new directory, restore the
matching encryption key/configuration, and start the intended image version with
media writes disabled. The previous directory remains available for recovery.
Check health, sign-in, saved locations, row counts, and a sample rescan. Reverting
the volume mapping alone is insufficient if you also changed the encryption key.

## PostgreSQL dump, restore, and volume replacement

Use the database container's own client binaries so dump/restore versions match.
The examples use the committed PostgreSQL Compose file and its default database
name and user. Run while no scan or edit is active:

```bash
TRACKHOUND_PG_BACKUP="trackhound-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose -f docker-compose.postgres.yml exec -T db pg_dump -U trackhound -d trackhound --format=custom > "$TRACKHOUND_PG_BACKUP"
docker compose -f docker-compose.postgres.yml exec -T db pg_restore --list < "$TRACKHOUND_PG_BACKUP"
```

Check both commands' exit status before relying on the dump. Store the matching
`.env`, image digest, and migration version with it. A full dump includes the
migration-version table. To restore without deleting the existing volume, stop the
application and create a new named volume:

```bash
docker compose -f docker-compose.postgres.yml stop trackhound
TRACKHOUND_RESTORE_VOLUME="trackhound-postgres-restore-$(date -u +%Y%m%dT%H%M%SZ)"
docker volume create "$TRACKHOUND_RESTORE_VOLUME"
cat > restore.override.yml <<YAML
volumes:
  postgres_data:
    name: $TRACKHOUND_RESTORE_VOLUME
    external: true
YAML
docker compose -f docker-compose.postgres.yml -f restore.override.yml up -d db
```

Wait until `docker compose -f docker-compose.postgres.yml -f restore.override.yml
ps` reports the database healthy, then restore into its empty database:

```bash
docker compose -f docker-compose.postgres.yml -f restore.override.yml exec -T db pg_restore -U trackhound --dbname=trackhound --exit-on-error --single-transaction --no-owner < "$TRACKHOUND_PG_BACKUP"
docker compose -f docker-compose.postgres.yml -f restore.override.yml exec -T db psql -U trackhound -d trackhound -c 'SELECT COUNT(*) FROM media_files;'
docker compose -f docker-compose.postgres.yml -f restore.override.yml up -d trackhound
```

Keep the override file in use while this restored volume is active. Omitting it
selects the original volume again. Never run `down -v` as part of this procedure.
To roll back the application and schema, select the pre-upgrade image digest and
restore its matching pre-upgrade database backup and keys. Alembic downgrades are
intentionally blocked for the legacy adoption and per-user uniqueness changes;
collapsing shared paths back into a global constraint could discard data.

CI rehearses backup → upgrade → restore → upgrade on both SQLite and PostgreSQL
with users, settings, locations, shows, seasons, files, and audio tracks. It also
injects a late migration failure and checks that schema, data, token encryption,
and migration version all roll back.

## Reverse proxy and instance trust

Use HTTPS at the reverse proxy, restrict direct access to the backend port, and
set `CORS_ORIGINS` to the exact browser origin. Avoid exposing the Unraid management
interface alongside the application. Keep the account allowlist small: approved
users are trusted instance operators and share the configured mounted filesystem.
Every Plex-authenticated request checks the allowlist. Password access is
separate. Proxy identity headers do not grant access. Keep writable media mounts limited to intended paths.
