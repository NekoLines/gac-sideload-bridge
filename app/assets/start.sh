#!/system/bin/sh
# 启动安装桥（在系统命令页里执行）
D=/sdcard/Download/gac_eng
LOG=$D/bridge.log

if command -v nohup >/dev/null 2>&1; then
  nohup app_process -Djava.class.path=$D/bridge.jar /system/bin EngBridge 18080 > $LOG 2>&1 &
else
  app_process -Djava.class.path=$D/bridge.jar /system/bin EngBridge 18080 > $LOG 2>&1 &
fi

echo "started pid=$! port=18080 log=$LOG"
