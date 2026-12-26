# Library review regression checks

## 1.5.0 viewing and usability checks

Use a disposable catalog with generated fixtures, no personal media and no external services. Start with read-only media and writes disabled. Exercise SQLite and PostgreSQL. Compare file totals across Overview, Files, a saved filter and a JSON export. A single file can have several review reasons. Use Jobs for changes since the previous scan.

| Scenario | Input | Expected result |
| --- | --- | --- |
| Fresh movie library | Choose Inventory only or skip setup, add a folder and scan | Setup is optional. Inventory only accepts known dialogue in any language. Missing audio, failed probes and unknown speech remain visible. No empty anime panels. |
| Spanish audio, French subtitles | Two movies with Spanish dialogue, one with French dialogue subtitles, the other with French signs only | One subtitle issue. Adding an English commentary track cannot clear it. Mark a default mismatch as information and verify the review count stays at one. |
| Bilingual TV | A single season with Spanish only, English only and both | Accepting either language flags none. Requiring both flags the first two. Preview shows the change before saving. The only season opens automatically. |
| Subtitles first | Japanese dialogue with English dialogue subtitles, seasons with full, partial, absent and untagged English audio | Missing optional English alone is clean. Verify the four groups and matching episode links. Replace a known missing example with a dual-audio fixture. Only that scan reports added English. Rechecking rules never reports an arrival. |
| Optional languages | Follow Spanish on movies and shows, then follow a language already present | Counts reconcile with Files. A change from unknown or previously unchecked to available adds no notification. Only required audio can enter a replacement proposal under new rules. |
| Conflicting rules | Assign a title, nested folders and a media type with different languages | Check title, nearest folder, media type and account precedence. Compare saved and pending rules. Recheck cached data with the source offline. Missing inventory must still ask for a scan. |
| Upgrade | Restore isolated 1.0.0 and 1.4.2 databases with Sub first, saved views and a profile | Skip onboarding automatically. Verify stored preferences, assignments, English links, scan totals and saved filters. Rehearse rollback with the matching old image and catalog. |
| Two accounts | Use distinct owners of catalog rows and a non-owner session | Cross-account views, histories and preferences stay separate. The ordinary account cannot change login, previews or manager policy. Saving viewing rules queues only a cached check. No pruning, media writes, schedule or network request. |

Keep the native edit suite separate. Use only generated writable MKVs in a disposable test environment with independent originals. Check unchanged defaults, tag-only, default-only and combined edits, explicit suggestions, default loss, stale plans, interruption, checksum failure, missing parent folders and protected move errors. Verify restore and cleanup have independent confirmations. Never use a real library for a failure test.

### Desktop, phone and keyboard

- Test at widths of 320, 375, 390, 412, 430, 767, 768, 800, 929, 930, 1024 and 1280 CSS pixels. Use a long title, a movie, TV and anime. Check title wrapping, navigation collisions, horizontal overflow, labels and touch access to full folder paths.
- Use Tab and Shift+Tab through verification, track selection and Settings. Keep the label, focus outline and control above the mobile bar. Escape and Cancel must return focus to the original manager button without saving.
- Filter a long season to a flagged finale, open its file, then return. Repeat from an expanded scan and a dub season. Verify search, page, filter, scroll and focus. When an item disappears, show a useful return point. Switching main sections should start at the heading.
- Check a warning-only scan, a failed scan and expired results. Follow a new issue to its file and resolve it in the test catalog. Confirm the original scan still shows the finding alongside the current status.

### Opt-in first-use study

Before wider promotion, invite a small group of consenting first-time users for short individual sessions, split between desktop and phone. Include a keyboard user and a multilingual household. Provide only a private demo and synthetic fixtures. Ask participants to think aloud. Do not collect telemetry, credentials, real library data or recordings.

1. Set up the sample library and find the first scan without connecting a service.
2. Explain a flagged file, which rule produced it and what can be verified from tags.
3. Follow a preferred dub, find a missing episode and explain whether this will request a download.
4. Change a requirement, predict its effect, preview it, then return to the same episode. Explain which steps could change a real file.

Record device class, task, outcome (independent, prompted or blocked), time, point of confusion and suggested wording under an anonymous participant number. Stop if the user believes an unintended write or deletion is about to happen. Block wider promotion for any unsafe misunderstanding, access failure or task that cannot be completed. File reproducible issues and retest fixes before inviting more participants.

Report only sanitized steps, expected and actual behavior, browser version, build and an invented example through [GitHub Issues](https://github.com/TheSoloGreen/TrackHound/issues/new). Remove titles, folder and server names, cookies, account identifiers, addresses, API keys, tokens and screenshots containing them. Do not attach media, databases, full logs or configuration. The study is a plan. No invitations or data collection are part of the release.

## 1.4.2 remote share and queue checks

1. On a disposable two-track MKV, remove the first track and make the second
   the default. Simulate a timestamp change just after replacement, including
   a delayed backup timestamp. Verify both SHA-256 values, the retained
   streams, the refreshed catalog and the edit record before reviewing cleanup.
2. Change bytes at the same size and timestamp, swap a file, add a link or move a timestamp
   again during verification. Check the log and confirm that no cleanup runs.
3. Rescan a file with the prior combined edit failure. Only complete evidence,
   matching tracks and two stable checksum reads may allow a fresh review.
   Check that the failure is retained and review still requires confirmation.
   Cancel during verification and confirm the edit stays under review. Move
   the backup and confirm a catalog refresh cannot authorize deletion.
4. Commit scan progress between edit preflight and admission on another SQLite
   connection. Check for one reservation, refusal of duplicate or stale requests
   and a bounded busy response with no queued job if a writer holds the lock.
   Reuse a scan location ID with another path and check admission is rejected.

## 1.1.0 release checklist

Follow the [post-upgrade checklist](OPERATIONS.md#post-upgrade-checklist). Test automatic requests against simulated managers only. Verify a missing language, a locally fixable default, an untagged score, an uncertain main track, a pending download, a failed submission and an imported file that still lacks required dialogue. Confirm opt-out prevents new requests.

Use a disposable database and media copies. Keep real credentials and production
paths out of screenshots, fixtures and logs. Make a pre-upgrade backup, preserve
both keys and record the current image digest. Follow [Operations](OPERATIONS.md)
for stop, restore and rollback steps.

### Read-only checks

1. Verify `/api/info` and the footer show **1.1.0** and the intended revision.
   Check the expected sign-in mode. In a new shared instance all reachable clients
   act as owner. With login enabled, use two test accounts and verify that saved
   views, files, exports, jobs, mappings and profile assignments are isolated.
2. Run diagnostics and a full scan with writes disabled. Include a movie, a
   special, `S01E01`, `S01E02-E03`, a second edition, an unnumbered extra and
   an absolute-numbered episode. Verify distinct episode counts per season,
   independent file counts and visible evidence for uncertain numbering.
3. Include Japanese main audio, English commentary and a matching English
   sidecar. Select **Use Sub first** and save. English commentary does not
   satisfy the dub filter. Confirm **Missing English dub** still finds the
   file even after dual-audio warnings disappear. Forced subtitles alone
   should fail the dialogue requirement. A sidecar for a different edition
   must not satisfy it.
4. Save a named filter on Files. It should appear immediately and survive
   reload. Verify URL navigation, exports and batch previews agree. At phone
   width check the whole expanded filter panel, file details and Jobs.
   Preview a metadata rescan and compare the per-file results with the plan.
5. Assign profiles at folder and title level. Check precedence, the displayed
   effective policy, pending counts and cached reevaluation. Verify a language,
   confirm the measured tag remains visible, then replace a test copy and scan
   again. The old verification should be stale.
6. Add a local English main track to a previously undubbed fixture. Run a
   library scan and check **Jobs → Scan history → English audio added**.
   Run another incremental scan. Unchanged files should be skipped with no
   duplicate change notice. Test an empty scheduled mount without losing rows.
7. With mock services, verify Plex selection, conflicting matches, read-only
   manager requests and stable external IDs. Confirm alerts omit paths and
   credentials, retry failures and stop after account access is removed.
8. Include an exact copy, an equal-size different file, a hard link and a `.bak`.
   Only opt-in hashing should mark exact content matches. Inspect the storage
   estimate and verify all files still exist.
9. Back up SQLite and PostgreSQL independently, verify SHA-256 and restore each
   to a clean target. A restored managed backup should cancel any queued
   work. Confirm previous good copies survive failed backups and damaged
   newer files. Verify the same encryption key can still read test credentials.

### Physical edit checks on disposable MKVs

Enable writes only for the test mount. Exercise an exact default, reviewed
removal and a separately approved tag correction. A corrected verification
must invalidate an earlier removal approval. Batches must keep unknown audio
and skip a plan that would leave only commentary. Verify space checks and
existing backup rejection. Restore a copy from Jobs and compare it to the
original. Test interruption and recovery in isolation. Restore read-only
mounts and disable writes afterwards.

The [CI workflow](../.github/workflows/ci.yml) and [source roadmap](IMPLEMENTATION_PROGRESS.md)
track automated coverage and delivery. The checks below record older upgrade
paths and specific regressions. Use the version of the image being tested
when repeating an older scenario.

## 0.3.0 structured issue migration

Back up the catalog and retain both deployment keys. Migration
`0008_structured_issues` adds code-based issue records while preserving legacy
messages. Legacy findings keep their evidence and are marked as legacy until a
scan or classification update evaluates them using the new rules. A full scan is
required to apply the new default/main-audio checks to unchanged files.

The default-audio issue category now includes absent and multiple flags, auxiliary
defaults, and wrong-language defaults. Commentary/audio-description roles use
explicit track titles; they are hints, not a claim about the spoken content.
The exact-track selector retains access to every track for a deliberate manual
choice. Default changes require MKVToolNix inspection as well as editing and are
verified after the native edit.

Removal suggestions include the languages required by the title's current
rules, in addition to saved keep languages. Manual overrides use a server-side
preview, show any newly introduced issues, and bind acknowledgment to the policy
revision. Refresh a plan after a scan, classification change, or preference
change. Existing backups are never overwritten.

On a disposable catalog or a copy of the live catalog, first test with media
writes disabled:

1. Confirm version 0.3.0, startup migration, authentication mode, and artwork.
2. Scan Western animation and anime fixtures and verify classification reasons.
3. Review files with no defaults, multiple defaults, commentary-only English,
   unknown languages, and a nonpreferred codec. Follow the matching dashboard
   links and compare Files and exported issue codes/counts.
4. Preview a dual-audio anime removal: Japanese should be kept by default.
   Uncheck it and verify the warning, cancel once, then review again.
5. On expendable MKVs only, enable writes and set an exact main track default.
   Rescan and verify exactly one flagged track. Test stale selections and changed
   preferences before confirming a remux. Verify the original `.bak` remains.
6. Restart the container and verify issue records and review notes persist.

Focused safety coverage: `test_audio_policy.py`, `test_audio_fixer.py`, the real
native-tool tests in `test_mkv_integration.py`, migration upgrades on both engines,
and frontend `MediaActions.test.tsx`. Preference changes still require a full scan
for unchanged files; durable jobs and edit recovery are later milestones.

## Anime classification

Plex genre detection now requires an exact match against the configured anime
genre labels. The defaults are `Anime` and `アニメ`; `Animation` and
`Japanese Animation` do not classify a title as anime unless explicitly added in
Settings. An empty genre list disables genre hints. TV and movie enrichment use
the same mapping.

The default folder keyword is now `anime`. Folder detection matches whole terms,
including space, hyphen, and underscore separators, so `NotAnime` and a filename
containing `anime` do not trigger it. Saved custom keywords are preserved. If an
older installation still has `animation` in its saved keywords, remove it in
Settings to stop treating those folders as anime.

Run a **Full scan** after adjusting detection settings to refresh unchanged
titles and their audio issues. Explicit anime locations and manual positive or
negative overrides retain precedence. The title detail page explains whether
classification came from a manual choice, scan location, folder keyword, or
Plex genre. This classification change does not itself edit media.

Focused coverage: `test_anime_classification.py`, saved genre mapping scans and
manual override cases in `test_scanner_run_scan.py`, and frontend
`PreferencesForm.test.tsx` and `MediaActions.test.tsx`.

## Catalog correctness and artwork credentials

Migration `0007_artwork_security` replaces stored Plex poster URLs with thumbnail
paths and removes Plex-token query parameters from public avatar URLs. Invalid
poster references are cleared; another Plex-enriched scan can refresh them.
Browser-visible poster URLs point to TrackHound, whose artwork endpoint verifies
the active account's catalog ownership. The frontend fetches posters with its
current session and displays a fallback if Plex is unavailable. Artwork requests
are size-limited, accept raster images only, and do not follow upstream redirects.

Distinct Plex identities are no longer merged by title. Run a **Full scan** with
Plex connected to separate historically merged movies and refresh stored language
results. Incremental scans continue to skip unchanged files. Existing review
notes stay with their file records; this upgrade does not modify media files.

Regional language tags normalize to their primary language. Title-based hints
must contain explicit language names, bounded three-letter codes, or bracketed
two-letter labels. Conflicting hints remain unknown; original tags and titles
remain available for review.

Focused coverage: `test_artwork_security.py`, `test_movie_identity.py`,
`test_language_analysis.py`, the artwork upgrade test in
`test_database_migrations.py`, and frontend `ShowArtwork.test.tsx`.

## Upgrade and scan behavior

The normal database upgrade adds the nullable `language_review_note` column in
migration `0004_language_review`. Back up the catalog before upgrading; follow
the recovery procedure in [OPERATIONS.md](OPERATIONS.md).

Run a full scan after upgrading to refresh Plex movie metadata, normalized
language tags, and stored issue descriptions for unchanged files. Incremental
scans deliberately skip unchanged files. Unknown tags mean the language needs
review; they do not prove that an English or Japanese audio track is absent.

Review notes belong to the catalog file record and survive rescans. They do not
change embedded media tags or dismiss issue flags. Recheck a note if the media
is replaced. Removing/resetting that catalog record also removes its note.

## Automated coverage

- `backend/tests/test_scan_lock_recovery.py`: independent SQLite writer conflict,
  retry exhaustion/cancellation, and no repeated probes or physical edits.
- `backend/tests/test_movie_metadata.py`: movie sections, exact paths, remakes,
  year disambiguation, and unavailable matches.
- `backend/tests/test_issue_drilldowns.py`: dashboard/list/export agreement,
  ownership boundaries, unknown tags, and review-note persistence.
- `frontend/src/test/ReviewIssues.test.tsx`: URL navigation, accessible controls,
  axe checks, API error feedback/retry, and review notes.
- `backend/tests/test_database_migrations.py`: fresh/legacy upgrades and
  backup/restore on SQLite and PostgreSQL (set `TEST_POSTGRES_URL`).

## Browser regression checklist

Use a disposable catalog containing a long filename and at least four audio
tracks, including an unknown tag and descriptive track titles.

1. At 320px, 390px, and 768px widths, open Files and expand the filename using
   Enter, then Space. Verify filters wrap, the document does not scroll sideways,
   and the table itself scrolls horizontally when needed. Scroll to the final
   column and inspect all expanded track details and controls.
2. Save a language review note, reload, and confirm the note and expanded row
   remain. Clear the note and save to remove it.
3. Open a file from a title's selected season. Use the return link and browser
   Back/Forward; confirm the season and Files filters/page/expansion survive.
4. Follow dashboard issue counts for every media type. Confirm the matching
   Files count and exported rows; categories overlap and should not be summed.
5. In Settings, test an invalid/duplicate location and unavailable directory.
   Verify a useful error, preserved draft, and retry. Check failed toggle/delete
   requests retain their current state. Use test data, not a production location.

The 2026-09-20 local browser check used a synthetic catalog and the production
frontend build. At 320/390px the 600px table was contained in its own scroll area;
at 768px it fit its container. Keyboard expansion and note save/reload worked.

## 0.4.0 durable jobs live test

Back up the catalog and keys, record the current image, and initially keep
`MEDIA_WRITES_ENABLED=false`. Use disposable media for write/restart tests.

1. Confirm `/api/info` reports 0.4.0 and the expected merged revision. Open Jobs;
   old catalog records should be unchanged and the new queue initially empty.
2. Start a scan of one small test location. The request should return promptly,
   Overview should show queued/running status, and Jobs should retain progress.
   Reload/navigate away/back; work continues. The finished scan summary survives
   a normal container restart. Existing library review notes remain intact.
3. Queue a title rescan. Confirm the HTTP response is 202, progress/errors appear
   in Jobs, and file/title/dashboard caches update when it finishes. Include a
   missing/unreadable disposable file: other successes must be retained.
4. Queue/cancel a scan before it starts. Cancel another during probing. Check
   cancellation reporting and that incomplete scans do not reconcile missing
   files. Reset/location changes must return a useful conflict until work stops.
5. In a disposable catalog, force-stop a running read-only scan and restart.
   It must show interrupted, not restart automatically. Separately verify queued
   work resumes. Do not force-stop a production remux to exercise this check.
6. On copied MKVs only, explicitly enable writes. Queue an exact default change,
   then a reviewed removal with backup. Verify final flags, retained tracks,
   reported backup path, and byte-identical original backup. A running edit must
   not expose a cancel action. An intervening rescan/policy change must reject
   stale queued selections before native editing.
7. Check Jobs at narrow widths, keyboard cancellation/review links, failed API
   messages, interrupted outcomes, and pagination. Failed/interrupted work must
   never be presented as successful or automatically retried.

Automated coverage: `test_jobs.py` (SQLite/PostgreSQL, native queued edits in CI),
`test_probe_deadlines.py` (actual child termination/reaping), migration tests,
and frontend `Jobs.test.tsx` plus the existing audio safety/regression suites.

## 0.5.0 cached audio regression test

Back up the catalog/keys first and keep media writes disabled. This checkpoint
does not itself authorize a deployment, release tag, or production preference change.

1. Verify version 0.5.0 and the intended merged revision in `/api/info`. On an
   upgraded catalog, open Settings → Maintenance → Audio checks. Existing saved tracks
   should be pending reevaluation; historical empty analyses may need a scan.
2. Queue cached reevaluation. Reload/navigate away and watch saved progress in
   Jobs. Confirm issue counts/filters/exports update after completion, while file
   scan timestamps, review notes, raw track tags and media timestamps stay intact.
3. In a disposable catalog, change an audio requirement or codec preference.
   Confirm saving queues reevaluation automatically. Save another rule rapidly;
   the queued work should use the newest policy, and old running revisions should
   show superseded. Automatic-edit preferences must not cause media writes here.
4. Cancel a multi-batch reevaluation and retry. Earlier batches remain committed;
   retry completes pending files. Restart during a read-only job in a disposable
   catalog and verify interrupted reporting and a working manual retry.
5. Compare missing-cache records with a newly analyzed zero-audio fixture. Only
   absent/untrusted analysis needs another physical probe. Confirm an incremental
   scan re-probes the missing-cache record; otherwise unchanged records stay fast.
6. For an explicitly approved version release, tag the merged, already-published
   commit and wait for the tag workflow. Verify `X.Y.Z` and its source SHA resolve
   to the same digest and `latest` has not moved. Wrong version/ancestor/revision
   or conflicting existing version tags must fail before publication.

Coverage: `test_reevaluation.py`, cached-analysis migration checks,
`test_release.py`, `PolicyEvaluation.test.tsx`, and existing queue/audio/native
integration regressions. Actual version-tag promotion remains an approval-gated
release operation, not something a PR test publishes.

### Plex TV identity and UI follow-up

Use a disposable catalog with Plex enrichment and media writes disabled:

1. Give two shows generic `Season 01/E01.mkv` names. An exact path must choose its
   own show; an unknown show folder must not pick the first filename match.
2. Include duplicate title aliases/remakes and identical relative paths under
   different roots. Ambiguous identities must remain unresolved with a file-specific
   warning in Overview and Jobs. A title/year may resolve unique title fallback;
   it must not override ambiguous stronger path evidence.
3. Rescan a known Plex-classified anime while its identity is ambiguous. Its saved
   title/artwork/identity and applicable classification must not be replaced; other
   files should still enrich. Automatic edits must be skipped for that file.
4. Compare Overview's last scan, completed scan summary, and Jobs in a non-UTC
   browser timezone. They must show the same completion instant.
5. Rapidly type and paste searches into Library and Files. All characters must
   remain; filters/page reset and browser Back/Forward must still restore URL state.

Coverage: `test_tv_metadata.py`, `test_tv_identity_scan.py`, `Dates.test.tsx`, and
`SearchInput.test.tsx`. The matching tests use synthetic Plex objects and disposable
files; they neither access a real Plex server nor change physical media.
