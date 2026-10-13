# Put Still on Netlify

This project has two parts: **Netlify serves the website**, and a **Python backend stores accounts and music**. The app is implemented and can run locally now. No hosting account, live backend, domain, Google client, or Apple client has been created by this task.

## 1. Try it locally

From this folder:

```powershell
python -m pip install -r requirements.txt
python server.py
```

Open http://127.0.0.1:8766. Sign up with an email address (including Gmail), then choose your public username and a default avatar or uploaded photo. Upload audio from My library or DJ Mixes. Passwords need 10–128 characters. All uploaded files are private until their owner shares a playlist with an accepted friend.

The database and uploads default to `%USERPROFILE%\.still-music`, outside the website directory. Set `STILL_DATA_DIR` to change that location. Do not deploy using the old `python -m http.server` command: it cannot run the account API.

## 2. Create the persistent backend

A `render.yaml` Blueprint is included as one deployment option. It uses Waitress, a Python web service, and a persistent 10 GB disk. **This specifies a paid service/disk; review pricing before creating it.** No paid resource has been created. You can instead use another Python host with persistent storage and HTTPS.

1. Put this repository in your GitHub account.
2. In Render, create a Blueprint from the repository. Review the service and disk before confirming.
3. Set `STILL_ORIGIN` to your exact future Netlify URL, for example `https://your-site.netlify.app`, without a trailing slash.
4. The Blueprint sets `STILL_HTTPS=1` and `STILL_DATA_DIR=/var/data/still`.
5. Copy the backend HTTPS URL. `/api/health` should return `{"ok":true}`.

Do not use ephemeral storage for SQLite or uploaded audio. Back up the database and uploads together, preferably with the service stopped or using SQLite's backup API. The app uses one service instance; horizontal scaling needs a shared database and object store instead.

## 3. Connect Netlify

1. Create a Netlify project from the same repository. Choose your site name.
2. Set the Netlify build environment variable `STILL_API_ORIGIN` to the backend URL, e.g. `https://your-backend.onrender.com`.
3. `netlify.toml` sets the build command to `node tools/build-netlify.cjs` and publish directory to `dist`.
4. Deploy. The build copies only eight public files and generates an `/api/*` proxy to your backend.
5. Make sure the backend's `STILL_ORIGIN` exactly matches the live Netlify origin. Update it if you change domain.

The proxy keeps browser requests and session cookies on the website's origin. `/api/*` responses must not be cached. Sessions use HttpOnly, SameSite=Strict cookies, and Secure cookies in deployment. Keep provider secrets only on the backend. Do not upload the whole repository through Netlify Drop; it includes server source and cannot run the backend by itself.

Test on the real domain after deployment: create two accounts, upload a small audio file, accept a friend request, share a playlist, sign out, and check access isolation. Netlify proxy timeouts and host limits apply to uploads; test larger files on the chosen plan. The app's limits are 50 MB per song, 250 MB per DJ mix, and 500 MB of audio per account. Profile photos accept JPEG, PNG, or WebP up to 5 MB and are resized to 256 × 256 PNG.

## 4. Enable Google sign-in

1. Create a Google Cloud OAuth client of type **Web application** and configure its consent screen and test users as appropriate.
2. Add the exact authorized redirect URI:
   `https://YOUR-SITE.netlify.app/api/oauth/google/callback`
3. On the backend set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, then restart it.
4. The Google button enables automatically. Test sign-in on the deployed site.

For local testing, register `http://127.0.0.1:8766/api/oauth/google/callback` separately and use a matching origin. The integration uses authorization code flow with PKCE, nonce validation, signed ID-token verification, and server-side sessions. Provider logins create their own account identity; they are not automatically merged with email/password accounts by email.

## 5. Enable Apple sign-in, including iPhone/iPad

1. In your Apple Developer account, configure Sign in with Apple for your primary App ID and create/configure a web **Services ID** associated with it.
2. Register the website domain and this exact return URL:
   `https://YOUR-SITE.netlify.app/api/oauth/apple/callback`
3. Create a Sign in with Apple key and keep its downloaded `.p8` private key safe.
4. On the backend set `APPLE_CLIENT_ID` (Services ID), `APPLE_TEAM_ID`, `APPLE_KEY_ID`, and `APPLE_PRIVATE_KEY` (full `.p8` contents).
5. Ensure `STILL_ORIGIN` is HTTPS and `STILL_HTTPS=1`; restart the backend.
6. Test on Safari/iOS and another browser. The button is offered on all devices; Apple sign-in is not limited to iOS.

The backend generates a short-lived ES256 client secret, validates Apple's signed identity token, checks nonce/state and a browser-binding cookie, and handles Apple's cross-site form POST. Apple requires the actual configured HTTPS web domain; the local localhost preview cannot complete a real Apple login. Membership and configuration requirements are managed by Apple.

## Offline behavior

- A first online visit installs the offline app shell. Uploaded audio is saved to IndexedDB automatically when space is available. Friends' songs can be saved with **Save offline**.
- Reloading the app without the server/network restores the last signed-in account's cached library. This is local device access, not new offline authentication.
- Offline listening and theme changes work offline. Theme changes sync on reconnect. Registration, sign-in, uploads, friendship changes, and playlist edits require connection.
- Signing out clears app-owned offline data on that device. Offline sign-out also queues session revocation for reconnection.
- Downloads are local copies, not DRM. Sharing revocation prevents future server downloads, and the app removes revoked cached tracks on the next successful sync; it cannot remotely erase a disconnected device or independently copied files.
- Browsers may evict storage, and clearing site data removes saved songs. Persistent storage is requested but not guaranteed. Keep original audio files. HTTPS (or localhost during development) is required for the service worker.
- YouTube links cannot become offline audio through an embed. This version uses actual uploaded audio files.

## Current limits

This is a small single-server application, not a large-scale streaming service. Email verification, password recovery, account deletion UI, and moderation/reporting are not implemented. An administrator dashboard with user blocking and deletion is available; see README.md for granting access on the backend. New accounts use email and password or configured Google/Apple identities, followed by public username selection. Existing username/password accounts can still sign in with their old username. Email ownership is not verified. Profile pictures are visible to the account owner and connected or pending friends. Existing browser-only YouTube playlists are not imported. Upload only music you have permission to store and share.

## Verification

```powershell
python -m unittest discover -s tests -v
node --check public/script.js
node --check public/sw.js
```

Backend tests cover account separation, password hashing, session logout, uploads larger than the multipart buffer, audio range requests, friend consent, ownership, sharing revocation, themes, email onboarding, username conflicts, avatar validation and access, DJ mix metadata and size limits, legacy migrations, same-origin checks, rate limits, and mocked signed OAuth flows. Live Google/Apple login and deployed Netlify proxy behavior need the real hosting and provider configuration above.

References: [Netlify proxy routing](https://docs.netlify.com/manage/routing/redirects/rewrites-proxies/), [Render persistent disks](https://render.com/docs/disks), [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect), [Apple web sign-in configuration](https://developer.apple.com/help/account/capabilities/configure-sign-in-with-apple-for-the-web/), [Offline service workers](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API/Using_Service_Workers).
