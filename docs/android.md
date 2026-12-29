# YenkoPa Android app (Capacitor shell)

App id `com.yenkopa.app`. Wraps the built PWA (`frontend/dist`) — no
remote URL, so the app ships exactly the web build and the offline
shell keeps working. Web/PWA behaviour is unchanged: every native
call in `frontend/src/lib/native.ts` is a typed no-op off-device.

## Build (Abdul's machine / Android Studio)

```bash
cd frontend
npm install
npm run android:add     # generates android/ (gitignored, incl. binaries)
npm run android:sync    # build PWA + cap sync android
npm run android:open    # Android Studio
```

The generated `android/` project is intentionally not committed:
it contains binary assets (gradle wrapper, icons) and is fully
reproducible from `capacitor.config.ts` + `package.json`.

## Permissions to declare in AndroidManifest.xml (after android:add)

```xml
<uses-permission android:name="android.permission.INTERNET" />
<uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
<uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
<uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_LOCATION" />
<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />
```

Background location is rider-only (online / active job) and runs as a
foreground service with a visible notification — required by Android
and by Play policy. Declare the location foreground-service type and
complete Play's background-location declaration before submission.

## FCM push + background GPS — wired, fail-closed

The rider workspace in the native app shows an opt-in card
(`NativeRiderOptIn`, native-only; web keeps the VAPID card):
turning it on registers the phone's FCM token with the backend
(`PUT /push/device-tokens`) and, while the rider is online or on a
job, runs the background-GPS foreground service, posting fixes to
the existing rider location endpoint. Turning it off — or logging
out — deletes the device token. Offer / assigned / delivered events
queue FCM rows in the same push outbox (same transaction) as web
push, and the push worker sends via FCM HTTP v1; `UNREGISTERED`
tokens are pruned.

Everything is fail-closed until Abdul completes the Firebase setup
below: the card honestly reports "not switched on yet", token
registration answers 503, no FCM rows are queued, and web push +
SMS are unaffected. Do not advertise Android push until a real
device receives one.

### Firebase setup (Abdul, once)

1. Firebase console → create project (e.g. `yenkopa`) → add Android
   app with package name `com.yenkopa.app`.
2. Download `google-services.json` and drop it into `android/app/`
   on the build machine. It is gitignored — never commit it, never
   send it in chat. Re-run `npm run android:sync` and rebuild.
3. Firebase console → Project settings → Service accounts →
   Generate new private key. This downloads a service-account JSON
   — treat it as a password.
4. In Render (YenkoPa API service → Environment), set:
   - `FCM_PROJECT_ID` = the Firebase project id
   - `FCM_SERVICE_ACCOUNT_JSON` = the full contents of that JSON
     file, pasted by Abdul himself. Never in git, never in chat.
   Both are declared `sync: false` in `render.yaml`. Redeploy.
   A malformed JSON fails startup loudly (without echoing it);
   leaving either unset keeps FCM disabled.
5. Proof: install the rebuilt app on a real phone, sign in as a
   rider, turn on offer alerts, go online from a second account
   booking — the offer alert must arrive with the screen off, and
   location must stay fresh (≤60s) while backgrounded. Only then
   is Android push proven.

## Release checklist (not in this PR)

- Play Console account ($25, Abdul) + D-U-N-S if organisation account
- Signing keystore generated and backed up by Abdul, never committed
- Privacy policy URL (yenkopa.com/privacy) + data-safety form:
  precise location (rider, background), notifications
- Internal-testing track first; pilot riders before public rollout
