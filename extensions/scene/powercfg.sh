#!/system/bin/sh
# Scene 只负责选档，硬件节点和息屏策略仍交给 FeatherTune
MOD=/data/adb/modules/feather_tune
DATA=/data/adb/feather
STATE=/data/adb/feather_scene
case "${1:-}" in
    init|standby) exit 0 ;;
    powersave) MODE=battery ;;
    balance) MODE=auto ;;
    performance|fast) MODE=perf ;;
    *) exit 2 ;;
esac

[ -x "$MOD/bin/feather" ] && [ -d "$STATE" ] || exit 1
# 串行处理连续回调，避免先前的回调覆盖后到的状态
if [ "${2:-}" != --locked ]; then
    exec "$MOD/bin/feather" _lock "$STATE/lock" sh "$MOD/scene/powercfg.sh" "$1" --locked
fi
[ ! -e "$MOD/disable" ] && [ ! -e "$MOD/remove" ] && [ ! -e "$DATA/stop" ] || exit 1
[ -f "$STATE/installed/powercfg.json" ] || exit 1
export FEATHER_DATA="$DATA"
# 管理器进程被冻结时，原生 CLI 可能超时并退回离线写配置
STATUS=$(timeout 3 sh "$MOD/bin/ctl.sh" status) || exit 1
CURRENT='' PROFILE='' ENABLED=''
while IFS='=' read -r KEY VALUE; do
    case "$KEY" in
        mode) CURRENT=$VALUE ;;
        profile) PROFILE=$VALUE ;;
        cfg_enable) ENABLED=$VALUE ;;
    esac
done <<END_STATUS
$STATUS
END_STATUS
[ "$ENABLED" = 1 ] && [ -n "$CURRENT" ] || exit 1
case "$PROFILE" in
    ''|stopped|off|sched_off|starting) exit 1 ;;
esac
if [ "$CURRENT" != "$MODE" ]; then
    RESULT=$(timeout 3 sh "$MOD/bin/ctl.sh" mode "$MODE") || exit 1
    case "$RESULT" in
        applied=*) ;;
        *) exit 1 ;;
    esac
fi
printf '%s\n' "$1" > "$STATE/mode.new" && mv -f "$STATE/mode.new" "$STATE/mode"
