import type { CapacitorConfig } from "@capacitor/cli";

/** YenkoPa Android shell: wraps the built PWA (dist/) — no remote URL,
 * so the app works offline-shell-first and ships exactly the web build.
 * FCM stays fail-closed: no google-services.json is committed; push
 * registration only succeeds once Abdul adds it locally (docs/android.md).
 */
const config: CapacitorConfig = {
  appId: "com.yenkopa.app",
  appName: "YenkoPa",
  webDir: "dist",
  backgroundColor: "#0b3d2e",
  android: {
    allowMixedContent: false,
  },
  plugins: {
    PushNotifications: {
      presentationOptions: ["badge", "sound", "alert"],
    },
  },
};

export default config;
