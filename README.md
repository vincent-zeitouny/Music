# Still — your listening room

A music library with personal themes, offline listening, friends, shared playlists, and a dedicated DJ Mixes section.

## Run locally

```sh
python -m pip install -r requirements.txt
python server.py
```

Open http://127.0.0.1:8766. Sign up with your email and a password of 10–128 characters, then choose your public username and profile picture. Email addresses are private; friends find each other by username. Existing accounts can still log in using their original username.

## Features

- Upload songs up to 50 MB or DJ mixes up to 250 MB, with optional genre. Audio quota: 500 MB per account.
- Save audio on your device for offline listening after an online sign-in. Browser storage may be cleared or evicted, so keep your originals.
- Accept friend requests and explicitly share playlists. Uploads remain private until shared.
- Choose four default avatars or upload a JPEG, PNG, or WebP photo up to 5 MB. Drag and zoom to crop your photo before saving. Photos are resized and metadata is removed.
- Seven account themes, including Black and White.
- Google and Apple login integrations, enabled after provider credentials are configured.

## Deploy

See [deployment guide](docs/DEPLOYMENT.md) for GitHub → Netlify frontend and a persistent Python backend. GitHub Pages and a static Netlify upload alone cannot run the account or upload API. No live deployment or provider credentials are included.

Runtime data defaults to `~/.still-music`, outside this repository. Keep database files, uploads, `.env` files, and private keys out of GitHub. Configure environment variables using [.env.example](.env.example) as a reference; the app reads environment variables, not the file automatically.

## Verify

```sh
python -m unittest discover -s tests -v
node --check public/script.js
node --check public/sw.js
```

GitHub Actions runs the tests and static build on Windows and Linux. Tests cover account isolation, sharing, audio streaming, email/profile setup, avatar processing, DJ mixes, legacy database migration, and signed OAuth flows with mocked providers.

## Scope

This is a single-server application using SQLite and local files. Email verification, password recovery, account deletion UI, and moderation are not implemented. Real Google/Apple login and production uploads require testing with the configured hosting services. YouTube links do not provide offline audio; upload audio files you have permission to store and share.

## Administrator dashboard

Open `/admin.html`, or use the Admin link while signed in as an administrator. It shows searchable users, audio/storage totals, playlists, friendships, and user upload/playlist details. Administrators can block/unblock users or permanently delete them after typing their username. Blocking revokes active sessions and prevents password and provider login. Deletion removes the account and its server-side uploads, playlists, and social links. You cannot block or delete your own account. Passwords and session tokens are never returned. Previously downloaded copies on disconnected devices cannot be remotely erased.

On the backend host, grant access to an existing account:

```sh
python tools/admin_account.py YOUR_USERNAME
```

Revoke it with `python tools/admin_account.py YOUR_USERNAME --revoke`. Use the same `STILL_DATA_DIR` as your running server. Roles are stored by account ID and remain after username changes. New registrations never receive admin access automatically. Local roles/data are not shipped to a new deployment: create your production account and grant it access there. Admin data requires a connection and is not stored in the offline library.

## Project layout

- `public/` — browser app, admin page, styles, and offline service worker.
- `server.py`, `social_auth.py` — backend and authentication.
- `tests/` — automated regression and access-control tests.
- `tools/` — Netlify build and administrator setup commands.
- `docs/` — hosting and configuration instructions.
- `.github/workflows/` — Windows and Linux checks.

Generated `dist/`, local previews/legacy assets in `.local-archive/`, and private runtime data are excluded from Git. Deploy from the repository root.
