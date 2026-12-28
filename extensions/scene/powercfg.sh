#!/system/bin/sh
MOD=/data/adb/modules/feather_tune
DATA=/data/adb/feather
STATE=/data/adb/feather_scene

case "${1:-}" in
    init|standby|stop|exit|reset|disable) set -- release ;;
    powersave|balance|performance|fast)
        PID=$(pidof scene-daemon) || exit 1
        case "$PID" in ''|*[!0-9]*) exit 1 ;; esac
        set -- "$1" "$PID"
        ;;
    *) exit 2 ;;
esac
[ -x "$MOD/bin/feather" ] && [ -f "$STATE/installed/powercfg.json" ] || exit 1
[ ! -e "$MOD/disable" ] && [ ! -e "$MOD/remove" ] && [ ! -e "$DATA/stop" ] || exit 1
export FEATHER_DATA="$DATA"
# 切档和暂停检查均在守护进程的同一轮命令中完成，不再先查询后写入
exec timeout 3 sh "$MOD/bin/ctl.sh" scene "$@"
