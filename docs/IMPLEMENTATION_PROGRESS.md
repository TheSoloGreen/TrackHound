# TrackHound 1.5.0 implementation and architecture

The [review roadmap #88](https://github.com/TheSoloGreen/TrackHound/issues/88) lists the acceptance criteria.
Use the [release notes](../CHANGELOG.md#150) for upgrades and the [workflow runs](https://github.com/TheSoloGreen/TrackHound/actions) for build results.
Check `/api/info` or the footer to identify a running installation.

## Delivery record

| Change set | Issues | Behavior |
| --- | --- | --- |
| [#89](https://github.com/TheSoloGreen/TrackHound/pull/89) | [#58](https://github.com/TheSoloGreen/TrackHound/issues/58) [#59](https://github.com/TheSoloGreen/TrackHound/issues/59) [#60](https://github.com/TheSoloGreen/TrackHound/issues/60) | Account-owned Plex artwork, distinct movies and conservative language inference |
| [#90](https://github.com/TheSoloGreen/TrackHound/pull/90) · 0.3.0 | [#61](https://github.com/TheSoloGreen/TrackHound/issues/61) [#62](https://github.com/TheSoloGreen/TrackHound/issues/62) [#63](https://github.com/TheSoloGreen/TrackHound/issues/63) [#65](https://github.com/TheSoloGreen/TrackHound/issues/65) | Anime classification, main-audio selection, removal policy and structured issues |
| [#91](https://github.com/TheSoloGreen/TrackHound/pull/91) · 0.4.0 | [#64](https://github.com/TheSoloGreen/TrackHound/issues/64) | Single-worker job queue, bounded probes and restart recovery |
| [#92](https://github.com/TheSoloGreen/TrackHound/pull/92) · 0.5.0 | [#75](https://github.com/TheSoloGreen/TrackHound/issues/75) [#81](https://github.com/TheSoloGreen/TrackHound/issues/81) | Versioned image promotion and cached policy checks |
| [0.5.0](https://github.com/TheSoloGreen/TrackHound/commit/84bc59d) | [#66](https://github.com/TheSoloGreen/TrackHound/issues/66) [#67](https://github.com/TheSoloGreen/TrackHound/issues/67) [#72](https://github.com/TheSoloGreen/TrackHound/issues/72) | Reviewed recovery, Plex ambiguity checks from [#93](https://github.com/TheSoloGreen/TrackHound/pull/93) and server-side logout |
| [0.6.0](https://github.com/TheSoloGreen/TrackHound/commit/d92538f) | [Release notes](../CHANGELOG.md#060) | Dark Overview, confirmed reset in Maintenance and independent dub tracking |
| [#94](https://github.com/TheSoloGreen/TrackHound/pull/94) · 1.0.0 | [#68](https://github.com/TheSoloGreen/TrackHound/issues/68) [#76](https://github.com/TheSoloGreen/TrackHound/issues/76) [#77](https://github.com/TheSoloGreen/TrackHound/issues/77) [#82](https://github.com/TheSoloGreen/TrackHound/issues/82) | Episode evidence, folder and title profiles, subtitle inventory, server/library selection and path mappings |
| [#94](https://github.com/TheSoloGreen/TrackHound/pull/94) · 1.0.0 | [#69](https://github.com/TheSoloGreen/TrackHound/issues/69) [#70](https://github.com/TheSoloGreen/TrackHound/issues/70) [#86](https://github.com/TheSoloGreen/TrackHound/issues/86) [#87](https://github.com/TheSoloGreen/TrackHound/issues/87) | Dashboard aggregates, streaming reports, saved filters, storage estimates and duplicate review |
| [#94](https://github.com/TheSoloGreen/TrackHound/pull/94) · 1.0.0 | [#78](https://github.com/TheSoloGreen/TrackHound/issues/78) [#79](https://github.com/TheSoloGreen/TrackHound/issues/79) [#83](https://github.com/TheSoloGreen/TrackHound/issues/83) | Scan changes, reviewed batches, verified audio languages and optional MKV tags |
| [#94](https://github.com/TheSoloGreen/TrackHound/pull/94) · 1.0.0 | [#80](https://github.com/TheSoloGreen/TrackHound/issues/80) [#84](https://github.com/TheSoloGreen/TrackHound/issues/84) [#85](https://github.com/TheSoloGreen/TrackHound/issues/85) | Scheduled scans, change alerts, Sonarr/Radarr context, diagnostics and verified backups |
| [#94](https://github.com/TheSoloGreen/TrackHound/pull/94) · 1.0.0 | [#71](https://github.com/TheSoloGreen/TrackHound/issues/71) [#73](https://github.com/TheSoloGreen/TrackHound/issues/73) [#74](https://github.com/TheSoloGreen/TrackHound/issues/74) | Hashed requirements, updated operating instructions and [MIT license](../LICENSE) |
| [1.5.0](https://github.com/TheSoloGreen/TrackHound/milestone/3) | #110–113, #129–144 | Account viewing rules and setup, optional dub coverage, navigation, edit safety and linked job history |

## How the parts fit together

- **Web app.** FastAPI on Uvicorn serves the API and compiled single-page application. React 19, TypeScript, React Router 7, TanStack Query, Axios, Tailwind CSS 4 and Lucide make up the UI. Vite 7 builds it. The project owns the components under [frontend/src](../frontend/src).
- **Storage.** SQLAlchemy 2 uses async sessions with SQLite via aiosqlite or PostgreSQL via asyncpg. Alembic upgrades the database at startup. Pydantic validates settings, requests and reusable filters. Start from [the models](../backend/app/models) and [API routes](../backend/app/api). A 0.6.0 catalog advances from revision 0012 through 0026 on first start.
- **Media.** [The scanner](../backend/app/core/scanner.py) discovers files, reconciles optional Plex metadata and runs PyMediaInfo in a disposable process. The shared [preference engine](../backend/app/core/preference_engine.py) evaluates saved evidence. A title profile overrides the nearest assigned folder, which takes priority over a media type rule and the account default. The dashboard aggregates the resulting records. Files, exports and batch previews share [filter predicates](../backend/app/core/review.py).
- **Background work.** A [single worker](../backend/app/core/jobs.py) owns a database-backed queue, schedules, retries, scans, cached checks, editing, hashing and backups. A SQLite file lock or PostgreSQL advisory lock protects the catalog. History, per-file outcomes and edit recovery records have different lifetimes. See [scan behavior](SCANNING.md).
- **External services.** Plex provides optional authentication, metadata and artwork. Sonarr and Radarr supply read-only context on explicit refresh. Version 1.1.0 adds separately approved [replacement requests](OPERATIONS.md#automatic-audio-replacements), consistent subtitle inventory, explicit Plex selection and per-file review reasons. Notifications send scan counts to a server-selected webhook or ntfy topic. Default installations require none of these services.

## Trust and limits

With authentication set to **None**, every reachable browser uses the shared owner account. This includes settings, catalog data and any enabled edit capabilities. Restrict access to trusted clients. With **Require login**, APIs scope data to the current account. A Plex allowlist controls account access. All authorized users still share the container's media mounts and filesystem permissions. Keep the media mount read-only unless edits are intended.

Only in-scope, writable MKVs with the required tools and an enabled server write gate qualify for physical editing. Default changes, track removal and language correction verify a working copy and retain an adjacent original. Subtitles, storage estimates, manager links and catalog-only verification never edit media. Metadata cannot determine what is actually spoken. [Operations](OPERATIONS.md) covers key recovery, backups, exact edit constraints and rollback.

## Reproducing the checks

Use the [locked setup](../README.md) and run `python -m pytest -q` from `backend`, then `npm test` and `npm run build` from `frontend`. The [CI workflow](../.github/workflows/ci.yml) runs against SQLite and a disposable PostgreSQL service. It exercises migrations, native media operations, container startup, Compose configuration and backup restoration. A passing build is separate from deployment to a media server. See the [release checklist](REVIEW_REGRESSIONS.md) and [dashboard benchmark](PERFORMANCE.md).
