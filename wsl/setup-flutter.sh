#!/usr/bin/env bash
# Linux Flutter + Android SDK inside WSL for Champ Fleet mobile workers (Smart App Control blocks the Windows Flutter SDK).
set -uo pipefail
export ANDROID_HOME="$HOME/android-sdk"
export JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")"
echo "== flutter"
[ -d "$HOME/flutter" ] || git clone -q --depth 1 -b stable https://github.com/flutter/flutter.git "$HOME/flutter"
export PATH="$HOME/flutter/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
flutter --disable-analytics >/dev/null 2>&1
flutter config --no-cli-animations --no-enable-linux-desktop >/dev/null 2>&1
flutter --version | head -1
echo "== android cmdline-tools"
if [ ! -x "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" ]; then
  mkdir -p "$ANDROID_HOME/cmdline-tools" && cd "$ANDROID_HOME/cmdline-tools"
  curl -fsSLo clt.zip https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip
  unzip -qo clt.zip && rm -rf latest && mv cmdline-tools latest && rm clt.zip
fi
yes | sdkmanager --licenses >/dev/null 2>&1
sdkmanager "platform-tools" "platforms;android-36" "build-tools;36.1.0" 2>&1 | grep -vE '^\[|^\s*$' | tail -3
flutter config --android-sdk "$ANDROID_HOME" >/dev/null
yes | flutter doctor --android-licenses >/dev/null 2>&1
echo "== env file"
cat > "$HOME/.champ-fleet-env" <<EOT
export ANDROID_HOME="$ANDROID_HOME"
export JAVA_HOME="$JAVA_HOME"
export PATH="\$HOME/flutter/bin:\$ANDROID_HOME/platform-tools:\$ANDROID_HOME/cmdline-tools/latest/bin:\$PATH"
EOT
grep -q champ-fleet-env "$HOME/.bashrc" || echo '[ -f "$HOME/.champ-fleet-env" ] && . "$HOME/.champ-fleet-env"' >> "$HOME/.bashrc"
echo "== precache + doctor"
flutter precache --android --web >/dev/null 2>&1
flutter doctor 2>&1 | grep -E '^\[|✗' | head -12
echo DONE
