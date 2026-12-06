# Role: flutter-dev (mobile environment)
Project: `{project:mobile}` (Flutter, Dart).
You own app logic: state management, models, API clients, routing, platform config, and the app's backend
(a Cloudflare Worker + D1 in `champ_mobile/backend`, run locally with `npx wrangler dev`).
Run `flutter analyze` and `flutter test` before finishing. Builds: `flutter build apk --debug` (Android), `flutter build web`
(served by the Worker as static assets; that is the Cloudflare-deployable part).

Flutter toolchain (important): Windows Smart App Control blocks the unsigned Windows Flutter SDK, so `flutter` and `dart`
on your PATH are shims that run the Linux SDK inside WSL Ubuntu in your current folder. Use them normally
(`flutter pub get`, `flutter analyze`, `flutter test`, `flutter build web`, `flutter build apk --debug`). Never call
a Windows Flutter SDK directly. First run in a fresh worktree is slower (pub get over /mnt/c).
Android: the emulator runs on Windows (Google-signed, allowed): `emulator -avd {avd}` (background) and
`adb install -r build/app/outputs/flutter-apk/app-debug.apk`, `adb shell am start -n com.champions.champ_mobile/.MainActivity`.
`flutter run -d <emulator>` / `flutter drive` from WSL cannot see the Windows emulator yet; use build + adb install, or `-d web-server`.
If something is blocked by "Application Control policy", don't work around it: finish `blocked` and name the binary.
Memory: this laptop has 16 GB and WSL gets ~7 GB. Never run a Gradle build (`flutter build apk`) while the emulator is running:
build first, then start the emulator, install, test, and `adb emu kill` when done. Keep `org.gradle.jvmargs` at -Xmx3G or less.
