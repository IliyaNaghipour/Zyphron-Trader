import fs from "node:fs";
import path from "node:path";

const root = process.cwd();
const androidDir = path.join(root, "android");
const pkgDir = path.join(androidDir, "app", "src", "main", "java", "ir", "zyphron", "trader");
const manifestPath = path.join(androidDir, "app", "src", "main", "AndroidManifest.xml");
const buildGradlePath = path.join(androidDir, "app", "build.gradle");
const versionName = process.env.APP_VERSION_NAME || "1.0.0";
const versionCode = Number.parseInt(process.env.APP_VERSION_CODE || "1", 10) || 1;

if (!fs.existsSync(androidDir)) {
  throw new Error("android/ directory not found. Run 'npx cap add android' first.");
}

// 1. Copy native Android Keystore + BiometricPrompt plugin
fs.mkdirSync(pkgDir, { recursive: true });
fs.copyFileSync(
  path.join(root, "native", "ZyphronVaultPlugin.java"),
  path.join(pkgDir, "ZyphronVaultPlugin.java"),
);

// 2. Register ZyphronVaultPlugin before super.onCreate in MainActivity.java
const mainActivityPath = path.join(pkgDir, "MainActivity.java");
const mainActivitySrc = `package ir.zyphron.trader;

import android.os.Bundle;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(ZyphronVaultPlugin.class);
        super.onCreate(savedInstanceState);
    }
}
`;
fs.writeFileSync(mainActivityPath, mainActivitySrc, "utf8");

// 3. Patch AndroidManifest.xml (strict TLS, no backup, biometric perm, singleTask, zyphron:// deep-link)
let manifest = fs.readFileSync(manifestPath, "utf8");
if (!manifest.includes("android.permission.USE_BIOMETRIC")) {
  manifest = manifest.replace(
    /<uses-permission\s+android:name="android\.permission\.INTERNET"\s*\/>/,
    `<uses-permission android:name="android.permission.INTERNET" />\n    <uses-permission android:name="android.permission.USE_BIOMETRIC" />`,
  );
}
if (/android:usesCleartextTraffic="[^"]*"/.test(manifest)) {
  manifest = manifest.replace(/android:usesCleartextTraffic="[^"]*"/g, 'android:usesCleartextTraffic="false"');
} else {
  manifest = manifest.replace("<application", `<application\n        android:usesCleartextTraffic="false"`);
}
if (/android:allowBackup="[^"]*"/.test(manifest)) {
  manifest = manifest.replace(/android:allowBackup="[^"]*"/g, 'android:allowBackup="false"');
} else {
  manifest = manifest.replace("<application", `<application\n        android:allowBackup="false"`);
}
manifest = manifest.replace(/android:launchMode="[^"]*"/g, 'android:launchMode="singleTask"');
if (!manifest.includes('android:scheme="zyphron"')) {
  const intentFilter = `
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="zyphron" />
            </intent-filter>`;
  manifest = manifest.replace("</activity>", `${intentFilter}\n        </activity>`);
}
fs.writeFileSync(manifestPath, manifest, "utf8");

// 4. Patch android/app/build.gradle (supports both 'prop val' and 'prop = val' Groovy syntax)
let gradle = fs.readFileSync(buildGradlePath, "utf8");
gradle = gradle.replace(/versionCode\s*=?\s*\d+/, `versionCode ${versionCode}`);
gradle = gradle.replace(/versionName\s*=?\s*"[^"]+"/, `versionName "${versionName}"`);

if (!gradle.includes("androidx.biometric:biometric")) {
  gradle = gradle.replace(
    "dependencies {",
    `dependencies {\n    implementation "androidx.biometric:biometric:1.1.0"`,
  );
}

if (!gradle.includes("KEYSTORE_PATH")) {
  // Attach signingConfig to buildTypes.release FIRST so we never match signingConfigs.release.
  gradle = gradle.replace(
    /buildTypes\s*\{\s*release\s*\{/,
    (m) => `${m}\n            if (System.getenv("KEYSTORE_PATH")) {\n                signingConfig signingConfigs.release\n            }`,
  );
  const signingBlock = `
    signingConfigs {
        release {
            def ksPath = System.getenv("KEYSTORE_PATH")
            if (ksPath) {
                storeFile file(ksPath)
                storePassword System.getenv("KEYSTORE_PASSWORD")
                keyAlias System.getenv("KEY_ALIAS")
                keyPassword System.getenv("KEY_PASSWORD")
            }
        }
    }
`;
  gradle = gradle.replace("buildTypes {", `${signingBlock}\n    buildTypes {`);
}
fs.writeFileSync(buildGradlePath, gradle, "utf8");

console.log(`Configured Android project for ir.zyphron.trader v${versionName} (${versionCode}).`);
