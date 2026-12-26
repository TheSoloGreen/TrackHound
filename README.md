<img src="frontend/public/trackhound.png" width="96" height="96" alt="" />

# TrackHound

TrackHound checks local movies and shows for audio and subtitle issues. Choose the languages you need, follow optional dubs in your files and listen to uncertain tracks before deciding what to change. Plex, Sonarr and Radarr are optional.

[Release notes](CHANGELOG.md) · [Scan rules](docs/SCANNING.md) · [Backup and recovery](docs/OPERATIONS.md) · [Architecture and issue status](docs/IMPLEMENTATION_PROGRESS.md)

**Upgrading an existing installation?** Follow the [post-upgrade checklist](docs/OPERATIONS.md#post-upgrade-checklist). Save the previous image, catalog and both keys first. Keep media mounted read-only during the upgrade. Check `/api/info` for `1.5.0` and the intended revision after recreating the container. A full scan fills in new episode, subtitle and file identity evidence.

## What you can do

| Goal | Where to go |
| --- | --- |
| Start a scan or see files that need attention | **Overview → Review issues** or **Start Scan** |
| Choose what to flag or follow | **Settings → Preferences → What should need review?** |
| Find a newly available dub | **Overview → English by title and season** (or your chosen language) or **Jobs → Scan history** |
| Require different languages for a show or folder | **Settings → Profiles**, then assign the profile |
| Filter by track, save a view or export evidence | **Files → More filters & saved views** and **File tools → Export filtered files** |
| Verify a language after listening | Open a file and choose **Verify spoken language** |
| Preview a batch or compare exact copies | **Files → File tools → Select files** or **Find duplicates** |
| Choose Plex libraries and map their paths | **Account → Server, libraries & folder mapping** |
| Connect a manager or schedule read-only scans | **Settings → Integrations** or **Schedules** |
| Run diagnostics, back up or reset the catalog | **Settings → Maintenance** |
| Recover an eligible MKV backup | **Jobs → Edit history and backup recovery** |

**Access defaults to None.** Anyone who can reach the app in that mode has the shared owner's access. Keep it private. Enable **Settings → Sign-in → Require login** before sharing access. Media writes are disabled by default.

### Listen before verifying a language

The instance owner can enable **Settings → Sign-in → Allow audio previews**. Previews start off on new installs and upgrades. With login disabled, anyone who can reach the app can turn them on and listen. With login enabled, listeners can preview files in their own catalog.

Open **Files → Audio details → Verify spoken language** and press **Play**. Switch tracks to compare the same 15 seconds, choose **Another sample** to skip an intro, or drag the timeline. Short files may play for less than 15 seconds. When duration is unknown, playback starts at the beginning and seeking is unavailable.

The server uses FFmpeg on demand. The browser keeps the current scene in memory until you change scenes, switch files or close the panel. Playback works with media writes off and never saves a language decision. If TrackHound reports a changed file, rescan it before trying again.

## Quick Start

### Published image

The stable image is `ghcr.io/thesologreen/trackhound:1.5.0`. For an existing installation, preserve `/app/data`, your keys, database settings, user permissions and media paths. See [upgrades and rollback](docs/OPERATIONS.md) before recreating it.

For a fresh, local SQLite install, create a private folder containing `compose.yaml` and `.env`. Generate two different values with `openssl rand -hex 32` and save them as `SECRET_KEY` and `ENCRYPTION_KEY` in `.env`. Keep a secure copy of both. Replace the sample host paths below with an empty, persistent data folder writable by UID/GID 1000 and an existing media folder readable by that user. Keep the folders separate.

```yaml
services:
  trackhound:
    image: ghcr.io/thesologreen/trackhound:1.5.0
    ports:
      - "127.0.0.1:8383:8000"
    environment:
      SECRET_KEY: ${SECRET_KEY:?Set SECRET_KEY in .env}
      ENCRYPTION_KEY: ${ENCRYPTION_KEY:?Set ENCRYPTION_KEY in .env}
      CORS_ORIGINS: http://localhost:8383
      MEDIA_WRITES_ENABLED: "false"
    volumes:
      - /srv/trackhound-data:/app/data
      - /srv/media/movies:/media/movies:ro
```

Run `docker compose up -d` and visit [TrackHound on this computer](http://localhost:8383). This example listens on the host only. **None** shares owner access with everyone who can reach the service. Before allowing access from another device, require login, restrict the network, and set the port binding and `CORS_ORIGINS` for the address you use. [Unraid setup](#docker-deployment-unraid) also supports a saved container template.

### Build from source with Docker Compose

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

1. On **Overview**, select **Choose viewing preferences** or **Skip setup**. Either choice works without Plex, Sonarr or Radarr. You can return to **Settings → Preferences** later.
2. Start with **Inventory only**, **Preferred audio**, **Subtitles first**, **Dual audio** or **Custom**. Search for a language by name and use **Add**. Use **Preview changes**, read the before and after counts, then **Apply viewing rules**. This queues a catalog check. It does not enable editing, scheduled scans or downloads.
3. Go to **Settings → Folders → Add Scan Location**. Choose the container folder (for example `/media/movies`), select its type, give it a recognizable name and choose **Add**. Rename it later without changing the path, mappings or saved filters.
4. Return to **Overview → Start Scan**. When the scan finishes, open **Review issues**. A file can have several reasons. Compare its applied rule with the dialogue, default and subtitle evidence. Use **Jobs** to check warnings, see new issues or find a particular file by name.
5. Under **Settings → Maintenance**, run diagnostics and **Back up now**. Verify the recorded checksum on a copy kept off the server. A [catalog backup](docs/OPERATIONS.md#managed-catalog-backups) excludes your keys and media. Keep separate copies and [rehearse recovery](docs/OPERATIONS.md#restoring-a-managed-snapshot) before allowing writes.

### Watch subbed anime first

**Subtitles first** requires Japanese dialogue and English dialogue subtitles and follows optional English audio. To use that combination for anime alone, choose your account default, expand **Separate rules for movies, TV or anime**, select **Add Anime** and use **Choose preset**. Preview and apply. Existing **Sub first** users keep their settings and saved views on upgrade.

Under **Overview**, open **English by title and season** for the new rules. A title may pass review while a followed dub is missing. **Unknown** means TrackHound needs better evidence. **Jobs → Scan history** links to audio detected after a previously recorded absence. These results describe local files. They cannot tell you whether a dub has been released elsewhere.

TrackHound checks embedded subtitle metadata and matching SRT, ASS, SSA, SUP and VTT
files such as Episode.en.srt and Episode.eng.sdh.ass. It lists forced tracks and signs-only labels separately from full dialogue. If an embedded track is both default and forced without an explicit supplemental label, check dialogue coverage in playback. TrackHound cannot verify translation quality or detect subtitles
burned into the picture.

### Authentication and shared access

Authentication defaults to **None**. Open TrackHound to go directly to the shared
library without a login. Upgrades keep the previously selected authentication mode. Older catalogs that predate authentication settings start in shared mode. Existing credentials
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
and build revision, for example `TrackHound v1.5.0 · abc123def456`. Hover over the
label for the full revision. `/api/info` returns the same values without caching;
`/api/health` also includes them. Published images embed the Git commit of the
merged build, so successive builds are distinguishable even within one release.
Local builds show `development` unless you pass
`docker build --build-arg BUILD_REVISION=$(git rev-parse HEAD) -t trackhound .`.

Master builds publish `ghcr.io/thesologreen/trackhound:latest` and a commit-pinned
`sha-<commit>` tag. Approved `vX.Y.Z`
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

### Optional services

Use **Account** to connect Plex and select a server. Choose the libraries to include, then match their roots to enabled TrackHound scan folders when paths differ. If multiple servers are available, choose one to enable enrichment. Local scanning continues when Plex is unavailable.

In **Settings → Integrations**, the owner can add one Sonarr and one Radarr server. Enter the hostname, port and API key, select HTTPS if needed, then choose **Test connection**. Pair each manager root with the enabled TrackHound folder containing the same files. Save to connect without restarting the container. TrackHound uses each title’s existing quality profile. [Automatic replacements](docs/OPERATIONS.md#automatic-audio-replacements) require separate server and folder approval.

### Development Setup

#### Backend

```bash
cd backend

# Create virtual environment
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows

# Install dependencies
pip install --require-hashes -r requirements.txt

# Install MediaInfo, MKVToolNix and FFmpeg (including ffprobe and libmp3lame).

# Copy environment file
cp ../.env.example .env
# Configure keys and ALLOWED_PLEX_USER_IDS as above.
# Set CORS_ORIGINS=http://localhost:5173 for the Vite dev server.
# Set CATALOG_BACKUP_DIR=./data/backups for a local data directory.

# Run development server
uvicorn app.main:app --reload
```

#### Frontend

Use Node.js 24 and npm, matching the build container and CI.

```bash
cd frontend

# Install dependencies
npm ci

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
npm test
npm run build
```

The GitHub Actions workflow runs both checks on pushes and pull requests to `master`.
It also exercises real MKV editing, validates both Compose configurations, and
checks production container startup and health before publishing an image. Local
test runs skip native cases when the tools are missing. PostgreSQL tests require a separate disposable database. See the workflow for its test-only connection settings.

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
records original default flags. Default edits keep the original in a .bak file. Keep media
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
| `ENCRYPTION_KEY` | Encrypts Plex tokens and manager keys. Retain across upgrades and restores | Required in production |
| `REPLACEMENT_REQUESTS_ENABLED` | Legacy environment-based connections only. For servers saved in Settings, use the server and folder controls there | `false` |
| `SONARR_URL`, `RADARR_URL` | Optional legacy defaults. Owner-saved server settings take precedence | Unset |
| `SCAN_WEBHOOK_URL`, `SCAN_WEBHOOK_TOKEN` | Fixed webhook URL and optional bearer credential | Unset |
| `NTFY_URL`, `NTFY_TOKEN` | Full topic URL and optional bearer credential | Unset |
| `CATALOG_BACKUP_DIR` | Dedicated persistent catalog backup folder outside media | `./data/backups` under the app directory |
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

The Docker image and both Compose examples include the TrackHound icon and WebUI shortcut. Recreate the container to pick up the labels. If your saved Unraid template overrides them, open **Docker → TrackHound → Edit → Advanced View**, set **Icon URL** to the address below and **WebUI** to `http://[IP]:[PORT:8000]/`, then apply the changes. Keep your existing paths, port and keys.

```text
https://raw.githubusercontent.com/TheSoloGreen/TrackHound/master/frontend/public/trackhound.png
```

The [Unraid template](unraid/trackhound.xml) is available for new SQLite installations. Choose your media folder, set the browser origin, and generate two separate keys with `openssl rand -hex 32`. The data directory must be writable by UID/GID 1000. Use a trusted network because login is disabled on first launch.

### Compose setup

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
space for two additional copies plus 64 MiB.

The UI reports why an edit is unavailable, and the API checks access again before
writing. Single-file edits start with all tracks kept. Choose **Use suggested removals**
to apply your keep rules, or uncheck individual tracks. Confirm the exact changes. It preserves the original as `<filename>.mkv.bak`
and refuses to overwrite an existing backup. Default-audio changes also keep a backup and
verify a working copy before replacing the original. See [recovery and editing limits](docs/OPERATIONS.md).

### Apply several audio changes at once

Expand a file in **Files → Edit audio tracks**. Check which tracks to keep,
choose a retained main track as the default and select any verified language
tags to write. **Keep all** reverses track removal choices. Verify
spoken languages in the catalog first. Review the exact changes under
**Apply audio changes**. The worker queues one edit with one original backup.

After checking playback, go to **Jobs → Edit history and backup recovery →
Review backup**. Eligible edits offer **Delete backup** with a separate
permanent deletion confirmation. Jobs records rejected confirmations and
explains missing backups, changes and permission errors. A late timestamp
can require an extra checksum pass. Older backups without recorded content
hashes require manual review. Never discard a backup based on job status alone.

### Before you change tracks

**Verify in catalog** updates checks and dub status only. **Preview MKV tag change** and **Confirm MKV change** form a separate, opt-in physical operation. **File tools → Select files** lets you preview at most 100 files, including exact track choices and required space. Batch removal keeps the original as a `.bak`, protects unknown and default audio and skips selections that would introduce new policy issues. Review outcomes and recovery paths under Jobs.

## API Documentation

When running, visit `/docs` for interactive API documentation (Swagger UI).

API clients that remove tracks by index must send `expected_last_scanned` from
the file response or `GET /api/media/files/{id}/audio-tracks/plan`. A stale or
missing revision is rejected so indices from an older scan cannot be reused.

## Feedback

[Report an issue](https://github.com/TheSoloGreen/TrackHound/issues/new) with the running version, browser or device, steps, expected behavior and actual result. Use an invented example. Remove real titles, library names, usernames, paths, addresses, tokens and keys from text, screenshots and logs. Keep media, full diagnostics, databases and configuration files private. See the [usability and release checks](docs/REVIEW_REGRESSIONS.md#150-viewing-and-usability-checks).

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
