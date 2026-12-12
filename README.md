# TrackHound

Media audio track scanner with optional Plex integration. Scans your media library to identify files missing preferred audio languages and flags issues based on customizable rules.

Release status and scope are tracked in the [implementation checkpoint](docs/IMPLEMENTATION_PROGRESS.md).
Features described in a candidate branch are not available in an installed container
until that code is merged, published, and deployed; check the running `/api/info`.

## Features

- **Multi-Location Scanning**: Scan media files across multiple NAS drives/mount points
- **Durable Jobs**: Queued scans, rescans, and individual edits with saved progress, cancellation, and restart reporting
- **Cached Policy Refresh**: Apply changed audio rules to saved analysis without rereading or editing media files
- **Audio Track Analysis**: Extract detailed audio track information (language, codec, channels, bitrate)
- **Flexible Sign-in**: Use a local username/password or optional Plex sign-in; connect Plex for metadata
- **Anime Detection**: Automatically identify anime from Plex genres, folder names, or manual tagging
- **Preference Rules**:
  - Require English audio for non-anime content
  - Require English dialogue subtitles for anime
  - Require Japanese audio for anime
  - Require dual audio (English + Japanese) for anime
  - Check default audio track settings
- **Issue Flagging**: Identify and flag files that don't meet your preferences
- **Export**: Export results to CSV or JSON
- **Optional MKV Editing**: Change default audio and remove selected tracks, with write access disabled until an administrator enables it

## Tech Stack

### Backend
- FastAPI (Python async web framework)
- SQLAlchemy with async support (SQLite or PostgreSQL)
- pymediainfo for audio analysis
- plexapi for Plex integration

### Frontend
- React 19 with TypeScript
- Tailwind CSS with project-owned React components and Lucide icons
- TanStack Query for state management

## Quick Start

### Docker (Recommended)

```bash
# Clone the repository
git clone https://github.com/TheSoloGreen/TrackHound.git
cd TrackHound

# Copy and configure environment
cp .env.example .env
# Edit .env with unique SECRET_KEY and ENCRYPTION_KEY values.
# Generate them separately: openssl rand -hex 32
# Configure CORS_ORIGINS and the media paths in docker-compose.yml.

# Build and run with Docker Compose
docker compose up -d --build

# Access at http://localhost:8383
```

### Finding your way around

Start in **Settings → Folders**, add a scan location, then open **Overview**
and select **Start Scan**. Use **Review issues** to see flagged files.
Select a file to check its tracks or add a note. **Settings → Preferences**
controls audio rules, anime detection and file types. **Settings → Maintenance**
provides manual audio checks and catalog reset. TrackHound starts in dark mode.
Use the sun or moon in the header to save a theme on this device.

### Watch subbed anime first

In **Settings → Preferences**, select **Use Sub first** and **Save preferences**.
This requires Japanese audio and English subtitles, makes English audio optional,
and adds English to the languages kept in suggested edits. Saving queues a
recheck of saved results. Once it finishes, run a normal scan to check older
anime files for subtitles.

On Overview, **Missing English dub** lists anime files without a tagged English
main track, even if they pass all your rules. **Has English dub** lists files
ready for a dubbed rewatch. **Dub unknown** separates ambiguous audio tags.
These lists reflect your last scan and do not check online release schedules.

TrackHound checks embedded subtitle metadata and matching SRT, ASS, SSA and VTT
files such as Episode.en.srt and Episode.eng.sdh.ass. It skips forced tracks
and signs-only labels. It cannot verify translation quality or detect subtitles
burned into the picture.

### Authentication and shared access

Authentication defaults to **None**. Open TrackHound to go directly to the shared
library; no username, password, or Plex sign-in is needed. This also applies the
first time an older installation upgrades to this version. Existing credentials
and media records are retained. A single existing account keeps its library; on
multi-user upgrades the first local account is used for shared access (or a new
local account is created if there is no local account). Other catalogs are not
merged or reassigned.

In **Settings → Sign-in → Authentication**, choose **Require login** and set the username
and password you want to use. Passwords require 12–128 characters. Saving enables
login immediately and takes you to the sign-in page, where local credentials and
Plex are both available. Once enabled, only the instance owner can change the
mode. Choose **None** again to remove the login requirement. Anyone who can reach
the instance can use its shared library and settings while None is selected.

The selected mode persists across restarts and updates; resetting audio/scan
preferences does not reset it. Enabling or disabling login invalidates the
owner's previous sessions. Account settings can update local credentials or
connect Plex without changing the mode. Connect Plex from Account to use that
same library through Plex sign-in; unlinked Plex identities retain separate
accounts. Local scanning works without a Plex connection.

### Confirming a container update

The footer on every page, including Login, displays the running server's version
and build revision, for example `TrackHound v0.5.0 · abc123def456`. Hover over the
label for the full revision. `/api/info` returns the same values without caching;
`/api/health` also includes them. Published images embed the Git commit of the
merged build, so successive builds are distinguishable even within one release.
Local builds show `development` unless you pass
`docker build --build-arg BUILD_REVISION=$(git rev-parse HEAD) -t trackhound .`.

Master builds publish `ghcr.io/thesologreen/trackhound:latest` and a commit-pinned
`sha-<commit>` tag. Starting with the 0.5.0 release workflow, approved `vX.Y.Z`
Git tags publish a checked `ghcr.io/thesologreen/trackhound:X.Y.Z` image and GitHub
release notes. A version tag is available only after its release workflow succeeds;
bumping the app version alone does not publish it. See [release operations](docs/OPERATIONS.md#versioned-releases).

Pulling an image does not replace an existing running container. Recreate the
container with the intended repository/tag while preserving its appdata mapping,
keys, and media mounts. The bundled Compose files use `build: .`; they build a
local checkout instead of pulling the registry image. To use published images,
use an `image:`-based deployment definition instead of `build:`. Verify `/api/info`
after updating rather than relying on the container manager's update message.

Plex sign-in is restricted to the numeric account IDs in `ALLOWED_PLEX_USER_IDS`.
A non-empty list controls both new Plex logins and existing Plex sessions.
Local password authentication is independent of this list. With authentication
set to None, the shared account is available without either login method. On a fresh database,
an empty list allows the first Plex-verified account to claim the instance; from then
on, only that stored Plex account can sign in or use its existing sessions while the
list remains empty. To add accounts, set the complete list in `.env` (for example,
`ALLOWED_PLEX_USER_IDS=123456,789012`) and run `docker compose up -d` to recreate the
container. Rejected logins show the verified Plex account ID. Removing an ID from a
configured list and restarting also blocks that account's existing sessions.

The production image refuses to start with default keys or keys shorter than 32
characters. Existing installations should read the [upgrade and recovery notes](docs/OPERATIONS.md)
before updating; preserve existing valid encryption keys.

### Development Setup

#### Backend

```bash
cd backend

# Create virtual environment
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows

# Install dependencies
pip install --require-hashes -r requirements.txt

# Install MediaInfo and MKVToolNix with your operating system's package manager.
# The test suite also uses ffmpeg for its real MKV integration test.

# Copy environment file
cp ../.env.example .env
# Configure keys and ALLOWED_PLEX_USER_IDS as above.

# Run development server
uvicorn app.main:app --reload
```

#### Frontend

```bash
cd frontend

# Install dependencies
npm install

# Run development server
npm run dev
```

### Tests and Build Checks

```bash
# Backend tests
cd backend
python -m venv venv
source venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
python -m pytest -q

# Frontend production build
cd ../frontend
npm ci
npm run build
```

The GitHub Actions workflow runs both checks on pushes and pull requests to `master`.
It also exercises real MKV editing, validates both Compose configurations, and
checks production container startup and health before publishing an image. Local
test runs skip the real MKV test if ffmpeg or MKVToolNix is unavailable.

### Updating Python dependencies

Use a clean Python 3.11+ environment. Runtime dependencies live in
`backend/requirements.in`. Tests include the same inputs and constrain them
to the production lock. From `backend` with uv 0.13.14, regenerate both files
in order. Omit `--upgrade` to preserve unrelated pins or replace it with
`--upgrade-package NAME` for a focused update.

```sh
uv pip compile requirements.in --python-version 3.11 --universal --no-python-downloads --generate-hashes --no-header --no-annotate --upgrade -o requirements.txt
uv pip compile requirements-dev.in --python-version 3.11 --universal --no-python-downloads --generate-hashes --no-header --no-annotate --upgrade -o requirements-dev.txt
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip check
python -m pytest -q
```

Dependabot checks for updates weekly. Review both locks together, including
transitive changes. Run the container smoke checks before merging an update.

## Configuration

### Trust and editing boundaries

Keep the service on a trusted network, especially with authentication set to None.
Anyone who can reach a no-login instance can use its shared catalog and settings;
this mode is not a read-only guest view. Required-login mode scopes catalog access
to the authenticated account and checks configured Plex access restrictions on
requests. Successful logout revokes that token on the server. Other signed-in
sessions stay active. A failed network request can only clear the local token.

Media analysis reads metadata, not spoken content. Unknown language tags and
title-inferred audio roles require human review. MKV editing additionally requires
the server write gate, native tools, and a writable in-scope path. Removal backups
can be reviewed under Jobs > Edit history and backup recovery. The journal
records original default flags. In-place flag edits still need independent backups. Keep media
writes disabled until you have backups and have tested disposable copies. See
[#66](https://github.com/TheSoloGreen/TrackHound/issues/66) and the
[operations guide](docs/OPERATIONS.md) for the remaining recovery limits.

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DEBUG` | Enable debug mode | `false` |
| `DATABASE_URL` | Database connection string | SQLite |
| `ENVIRONMENT` | `production`, `development`, or `test`; Docker uses `production` | `development` outside Docker |
| `SECRET_KEY` | Unique JWT signing key, at least 32 characters in production | Required in production |
| `ENCRYPTION_KEY` | Key for stored Plex tokens; retain it across upgrades and restores | Required in production |
| `ALLOWED_PLEX_USER_IDS` | Comma-separated numeric Plex account IDs; when empty, a fresh database binds access to its first verified Plex account | Empty: first-user bootstrap/sole stored owner |
| `MEDIA_WRITES_ENABLED` | Permit MKV edits when the tools and filesystem also allow them | `false` |
| `CORS_ORIGINS` | Allowed CORS origins | `http://localhost:3000,http://localhost:5173` |

### Database Options

**SQLite (Default)**
```
DATABASE_URL=sqlite+aiosqlite:///./data/trackhound.db
```

**PostgreSQL**
```
DATABASE_URL=postgresql+asyncpg://user:password@host:5432/dbname
```

## Docker Deployment (Unraid)

1. Create a new container using the docker-compose file
2. Map your media volumes (read-only recommended):
   ```yaml
   volumes:
     - /mnt/user/Media/TV:/media/tv:ro
     - /mnt/user/Media/Anime:/media/anime:ro
   ```
3. Set secure `SECRET_KEY` and `ENCRYPTION_KEY` values and configure `ALLOWED_PLEX_USER_IDS` using the setup steps above. These are required when running the published image directly, too.
4. Access via `http://your-server:8383` for the default Compose file, or port `8080` for `docker-compose.postgres.yml`. Set `CORS_ORIGINS` to the address you use.

### Enable media editing

Keep the default read-only mounts for scanning. To enable edits, set
`MEDIA_WRITES_ENABLED=true` and change only the intended media mount from `:ro`
to `:rw`. Recreate the container. Its user (UID/GID `1000:1000`) needs file write
permission; removing tracks also needs directory write permission and enough free
space for another copy of the media file.

The UI reports why an edit is unavailable, and the API checks access again before
writing. Track removal starts with your saved keep-language preferences and asks
you to review the exact tracks. It preserves the original as `<filename>.mkv.bak`
and refuses to overwrite an existing backup. Default-audio changes edit the MKV
in place and do not create that backup. See [recovery and editing limits](docs/OPERATIONS.md).

## API Documentation

When running, visit `/docs` for interactive API documentation (Swagger UI).

API clients that remove tracks by index must send `expected_last_scanned` from
the file response or `GET /api/media/files/{id}/audio-tracks/plan`. A stale or
missing revision is rejected so indices from an older scan cannot be reused.

## Contributing Without Merge Conflicts

If your pull request frequently shows conflicts, keep your branch synced before you push:

```bash
# From your feature branch
git fetch origin
git rebase origin/master

# Resolve any conflicts, then continue
git add <resolved-files>
git rebase --continue

# Update your remote branch after rebase
git push --force-with-lease
```

Tips:
- Make smaller PRs to reduce overlap with other changes.
- Rebase right before opening a PR (and again before merge if the branch gets stale).
- Avoid committing generated files unless they are required by the project.

## License

[MIT](LICENSE) © 2026 TheSoloGreen and TrackHound contributors.
