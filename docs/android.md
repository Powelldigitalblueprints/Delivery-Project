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

## FCM push — fail-closed

No `google-services.json` is committed (gitignored). Until Abdul
creates the Firebase project for `com.yenkopa.app` and drops that file
into `android/app/` locally, `registerNativePush()` reports
`not-configured` and web push (VAPID) remains the live channel.
Backend FCM sending + device-token storage are a follow-up slice;
do not advertise Android push until a real device receives one.

## Release checklist (not in this PR)

- Play Console account ($25, Abdul) + D-U-N-S if organisation account
- Signing keystore generated and backed up by Abdul, never committed
- Privacy policy URL (yenkopa.com/privacy) + data-safety form:
  precise location (rider, background), notifications
- Internal-testing track first; pilot riders before public rollout
