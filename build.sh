#!/usr/bin/env bash
# 构建 JAR 与 APK（需要 JDK、Android SDK build-tools、platforms）
set -e
TS=${TS:-$(date -u +%Y%m%d-%H%M)}
BD=${BD:-D:/android-sdk/build-tools/34.0.0}
AJ=${AJ:-D:/android-sdk/platforms/android-34/android.jar}
D8=${D8:-D:/android-sdk/android-14/lib/d8.jar}
KS=${KS:-D:/test/10_凭据证书/aosp_devkeys}

echo "[1/6] JAR"
rm -rf bridge/out && mkdir -p bridge/out/classes bridge/out/dex
javac -source 8 -target 8 -encoding UTF-8 -d bridge/out/classes bridge/src/EngBridge.java 2>/dev/null
java -cp "$D8" com.android.tools.r8.D8 --release --min-api 26 --lib "$AJ" --output bridge/out/dex bridge/out/classes/*.class
python - <<'PY'
import zipfile
z=zipfile.ZipFile('bridge/bridge.jar','w',zipfile.ZIP_DEFLATED); z.write('bridge/out/dex/classes.dex','classes.dex'); z.close()
PY
mkdir -p bridge/release && cp bridge/bridge.jar "bridge/release/bridge-$TS.jar"

echo "[2/6] 资源"
rm -rf app/out && mkdir -p app/out/classes app/out/dex
"$BD/aapt2.exe" compile --dir app/res -o app/res.zip
"$BD/aapt2.exe" link -o app/base.apk -I "$AJ" --manifest app/AndroidManifest.xml --min-sdk-version 26 --target-sdk-version 29 app/res.zip

echo "[3/6] 代码"
javac -source 8 -target 8 -encoding UTF-8 -bootclasspath "$AJ" -d app/out/classes $(find app/src -name '*.java')
java -cp "$D8" com.android.tools.r8.D8 --release --min-api 26 --lib "$AJ" --output app/out/dex $(find app/out/classes -name '*.class')

echo "[4/6] 合包"
cp bridge/bridge.jar app/assets/bridge.jar
python - <<'PY'
import zipfile
zin=zipfile.ZipFile('app/base.apk'); zout=zipfile.ZipFile('app/unaligned.apk','w',zipfile.ZIP_DEFLATED)
for it in zin.infolist(): zout.writestr(it, zin.read(it.filename))
zin.close()
zout.write('app/out/dex/classes.dex','classes.dex')
for a in ('bridge.jar','start.sh'): zout.write('app/assets/'+a, 'assets/'+a)
zout.close()
PY
"$BD/zipalign.exe" -f -p 4 app/unaligned.apk app/aligned.apk

echo "[5/6] 签名"
java -jar "D:/android-sdk/android-14/lib/apksigner.jar" sign --key "$KS/platform.pk8" --cert "$KS/platform.x509.pem" \
  --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true \
  --out "app/release/app-$TS.apk" app/aligned.apk

echo "[6/6] 校验"
"$BD/aapt.exe" dump badging "app/release/app-$TS.apk" | grep -E '^package|application-label'
sha256sum "app/release/app-$TS.apk" "bridge/release/bridge-$TS.jar"
echo "TS=$TS"
