# Scan behavior

Each scan takes a snapshot of the user's saved audio preferences, file extensions,
and anime detection settings. Extensions are case insensitive and normalized to
values such as `.mkv`. Invalid or empty extension lists are rejected. An empty
folder keyword list disables folder-based anime detection.

## Choosing a scan

**Start Scan** checks the selected enabled folders. It skips a file when the saved analysis version, size and modification time match, any saved device/inode identity still matches, and no new subtitle or Plex evidence requires a refresh. A new sidecar, a changed mapping or missing inventory needed for an active subtitle rule can trigger analysis even on an incremental run. Older rows may lack source identity. Use **Full scan** after upgrading, replacing media while preserving timestamps, or changing detection settings. File and title rescans address existing catalog entries.

**Recheck saved results** uses the stored tracks and classification. Saving a profile assignment or issue rule also schedules cached reevaluation. It never launches MediaInfo, refreshes Plex, searches for sidecars or edits media. Manual title classification reevaluates saved evidence immediately. A title profile takes priority, followed by the closest assigned folder, a movie, TV or anime rule, then the account default. Each is a complete rule. A file shows which rule produced its saved results and, while pending, which will apply next.

### Choosing a viewing rule

Use **Settings → Preferences** to preview the number of files that will gain or lose review flags. An upgrade preserves classic preferences until you apply new rules. Files with insufficient evidence need a scan. Review totals count distinct files, so adding the reason counts can double count a file.

- **Required audio** can be empty, any one of a list or all listed languages. **Dialogue subtitles** requires every selected language independently. For example, select Spanish audio and French subtitles even when French audio is unnecessary.
- **Optional audio** and **Optional subtitles** show coverage without adding a review requirement. Missing optional audio alone cannot trigger a manager request. Playback defaults, quality and supplementary tracks can be off, informational or flagged. Scan failures, absent audio and unknown dialogue still need attention.
- The first track is never assumed to be the original language. Preferred playback guides the default check. Additional keep languages affect deliberate removal suggestions. Individual edits start with every existing track retained.
- A dub group is full when all its files have the selected dialogue, partial when only some have it, unknown when none has confirmed dialogue and some evidence is uncertain, and missing when absence is known throughout. Select a season count to inspect matching files. Status describes the last local analysis only.
- Scan history counts a language arrival only after a scan changes its known status from missing to available. A new file, an unknown tag or a preference change alone is insufficient. Old English links and saved filters still work.

### Languages and subtitles

- The scanner reads metadata. It cannot listen to the file. A catalog verification changes the effective language, retains measured tags and records who reviewed it. A replacement or changed track signature can make the verification stale. A note alone has no effect on classification.
- **Use Sub first** requires Japanese audio and English dialogue subtitles for anime under account preferences. English audio remains optional. **Missing English dub** requires known main audio with no English main track. No identifiable main track or an unresolved main language gives **Unknown** unless a known English main track is present. Commentary, audio description and music-only tracks (including the nonlinguistic tag `zxx`) do not qualify as main dialogue. An untagged main track still needs human verification.
- Embedded text streams and adjacent nonempty `.srt`, `.ass`, `.ssa`, `.sup` and `.vtt` files are inventoried. The longest matching video stem wins. For example, `Blue.Extended.eng.srt` belongs to `Blue.Extended.mkv`. An untagged `Blue.srt` has unknown language. Symlinks are ignored for sidecars.
- Check the recorded source, format, language, default, forced and SDH flags. Forced-only, commentary and signs/songs-only labels do not satisfy dialogue requirements. TrackHound does not inspect subtitle contents, validate timing or detect burned-in text. Unknown or unscanned evidence can require review.

## Classification

Manual anime marking or unmarking takes precedence over detection and scan-time
automatic audio edits. Otherwise an Anime scan location forces anime, followed
by matching folder keywords and enabled Plex genre detection. Other location
types provide the underlying movie or TV category. The deepest enabled configured
location wins when roots overlap, even if only its parent is selected for scanning.
Files discovered through overlapping roots are processed once.

`media_type` is the displayed/filterable category. `base_media_type` remembers
movie or TV so unmarking anime restores that category. `is_anime` and
`anime_source` are kept consistent with this choice. For historical anime rows
without an identifiable original category, the migration uses TV. Historical
negative manual choices are preserved where the prior flag/source reveals them.

Plex enrichment is optional. A connection/inventory failure disables enrichment
for the rest of that scan and reports one warning; a simply unmatched title does
not disable Plex. Local path parsing and media analysis continue.
An existing Plex genre classification is retained during an outage unless another
classification rule overrides it. Unreadable stored tokens also allow local scans;
sign in again or restore the matching encryption key before retrying Plex access.

### Plex TV identity and review

An unambiguous exact path takes precedence over titles. Across different mount
roots, a relative path must include the show folder and, where present, the season
folder as well as the filename, and identify only one Plex title. A generic
`Season 01/E01.mkv` suffix cannot choose between unrelated shows. Flat show folders,
specials, backslash paths, original titles, and title variants are supported as
matching evidence.

Choose the Plex server and libraries under **Settings → Integrations**. If more than one server is available, choose explicitly. Map each advertised root to an enabled TrackHound folder when the paths differ. Server identity scopes rating keys and artwork. Check the matching evidence on the file. A mapping change takes effect on the next scan.

Colliding aliases are retained. A title/year hint can distinguish remakes; a
fuzzy fallback is accepted only when a single Plex identity clears the matching
threshold, not simply because it ranks first. Ambiguous stronger evidence is not
overridden by a weaker title guess. An incomplete Plex episode inventory is not
used to establish uniqueness.

Ambiguous TV matches are left unresolved and reported with the local file path,
matching strategy, and number of candidate titles in Overview/Jobs warnings.
Local audio analysis continues and other files can still receive Plex metadata.
Existing identity/artwork are not replaced, and existing Plex-based anime
classification is retained unless another classification rule overrides it.
Automatic media edits are skipped for an ambiguous file, including when automatic
default fixing is enabled. Review the paths/title/year and rescan once identity
is clear; full scans refresh unchanged records. There is no automatic unmerge or
repair of previously misidentified records when the new lookup remains ambiguous.

### Episode numbers

The filename parser recognizes season folders, `Specials`, `Season 00`, `S01E02`, `1x02`, `OVA 01` and absolute anime numbering such as `[Group] Blue - 123v2`. `S01E02-E05` represents episodes 2 through 5. A gap in a list like `S01E02E05` needs review. Years, resolutions and conflicting seasons can also be ambiguous.

Consistent Plex media-part records can supply an episode title, season, number or contiguous range. Conflicting, incomplete or disjoint matches remain reviewable. The library counts distinct numbered episodes per season, including every number covered by a range. Overlapping editions count once. Unnumbered extras remain in the file inventory. File and issue totals count files.

## Missing files and partial scans

A **manual** library scan removes missing catalog records only after all selected directories were enumerated and processed, their identities are rechecked, and the scan has not been cancelled. Failed probes, partial discovery, changed roots and I/O errors prevent cleanup. Paths still on disk stay indexed even if excluded by a new extension filter. Pending recovery records and adjacent `.bak` copies protect missing entries for review.

The scanner scopes cleanup by account and directory boundary. It removes associated tracks, empty seasons and empty titles. A moved file appears as a new path and a missing old path. The scanner never deletes the original from disk. Check that network shares are mounted before manual scanning. **Scheduled** scans report missing files in Jobs and keep them in the catalog until a successful manual scan. They never auto-fix defaults.

The scanner ignores `.trackhound-` work directories and files, `.bak` copies and `.before-restore-` recovery files. Successful per-file results survive cancellation or failure. Folder counts reflect saved rows. The successful scan timestamp advances only after a complete run commits.

## Durable execution and retained results

Scan, rescan and media-action requests return HTTP 202 after queue admission. One FIFO worker runs per database. Each account can have 100 active jobs. Jobs retains the latest 200 finished jobs per account and the detailed file changes for up to 20 recent scans. Error and warning lists show up to 50 of each with the full counts.

Open **Jobs → Scan history** for additions, changes, missing paths, failures, skipped files, new and resolved issue codes and **English audio added**. The latter means a previously missing main English track is now available. It excludes newly discovered files and changes from unknown status. A missing file does not count as an issue resolution.

Queued jobs normally resume on restart. Interrupted running jobs do not replay. A managed backup restored to a new database, or a process killed during backup, causes queued work and pending alerts to be cancelled for safety. Check the [recovery guide](OPERATIONS.md#managed-catalog-backups).

Native analysis, Plex calls, and discovery run outside the request event loop.
MediaInfo uses a disposable process with a 60-second deadline; scan cancellation
can stop/reap that process and is checked between operations. Native default edits
and remuxes have bounded deadlines (60 and 3600 seconds respectively; native
inspection uses 30 seconds). Running physical edits cannot be cancelled mid-write;
queued edits can be cancelled. Catalog resets/location changes are blocked during
that account's active work. Scan and job times are UTC and displayed consistently
in the browser's local timezone.

Reviewed UI remuxes and language tag edits retain an original `.bak` and refuse to overwrite it. Jobs records original default flags
and offers reviewed recovery for eligible remuxes. See [Operations](OPERATIONS.md)
for capacity and verification limits.
Do not test writes or forced-restart recovery against irreplaceable media.
