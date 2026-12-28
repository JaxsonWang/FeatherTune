#!/system/bin/sh
# 原配置单独保留到恢复完成，工作目录只存可丢弃的副本
set -eu
umask 077
ROOT=/data
STATE=$ROOT/adb/feather_scene
SCENE=$(CDPATH='' cd "${0%/*}" && pwd -P)
FILES="powercfg.sh powercfg.json"
ORIGINAL=$STATE/original
INSTALLED=$STATE/installed
PENDING=$STATE/pending

case "${1:-}" in
    install) mkdir -p "$STATE" ;;
    uninstall) [ -d "$STATE" ] || exit 0 ;;
    *) exit 2 ;;
esac
if [ "${2:-}" != --locked ]; then
    exec "$SCENE/../bin/feather" _lock "$STATE/lock" sh "$SCENE/manage.sh" "$1" --locked
fi
WORK=$(mktemp -d "$STATE/.work.XXXXXX")
ROLLBACK=0

matches() {
    if [ -f "$1/$2" ]; then
        cmp -s "$1/$2" "$ROOT/$2"
    else
        [ ! -e "$ROOT/$2" ]
    fi
}

# 断电后每个目标可能停留在上次版本或待提交版本，其他内容一律原样保留
check_targets() {
    for NAME in $FILES; do
        if [ -L "$ROOT/$NAME" ] || { [ -e "$ROOT/$NAME" ] && [ ! -f "$ROOT/$NAME" ]; }; then
            echo "Scene: unsupported $ROOT/$NAME" >&2
            return 1
        fi
        if [ -f "$PENDING/uninstall" ] && matches "$ORIGINAL" "$NAME"; then
            continue
        fi
        if [ -n "$1" ] && ! matches "$1" "$NAME" && ! matches "$2" "$NAME"; then
            echo "Scene: $NAME changed, preserving current files and $ORIGINAL" >&2
            return 1
        fi
    done
}

replace_files() {
    for NAME in $FILES; do
        if [ -f "$1/$NAME" ]; then
            cp -p "$1/$NAME" "$WORK/$NAME" || return 1
            mv -f "$WORK/$NAME" "$ROOT/$NAME" || return 1
        else
            rm -f "$ROOT/$NAME" || return 1
        fi
    done
}

snapshot_current() {
    mkdir "$1"
    for NAME in $FILES; do
        if [ -f "$ROOT/$NAME" ]; then
            cp -p "$ROOT/$NAME" "$1/$NAME"
        fi
    done
}

cleanup() {
    if [ "$ROLLBACK" = 1 ] && [ -d "$PENDING" ] &&
        check_targets "$PENDING/before" "$PENDING/after"; then
        # 普通 I/O 错误尽量当场回滚，若回滚仍失败则保留待恢复的快照
        replace_files "$PENDING/before" || echo "Scene: recovery pending at $PENDING" >&2
        if [ -d "$WORK/old" ] && [ ! -e "$INSTALLED" ]; then
            mv "$WORK/old" "$INSTALLED" || echo "Scene: snapshot recovery pending" >&2
        fi
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT

# 提交前持久保留前后两份快照，最后一步失败也可以安全重试或直接卸载
finish_pending() {
    [ -d "$ORIGINAL" ] && [ -d "$PENDING/before" ] && [ -d "$PENDING/after" ] || exit 1
    check_targets "$PENDING/before" "$PENDING/after"
    ROLLBACK=1
    if [ -f "$PENDING/uninstall" ]; then
        replace_files "$ORIGINAL"
        check_targets "$ORIGINAL" "$ORIGINAL"
        TRASH=$(mktemp -d "$ROOT/adb/.feather_scene.XXXXXX")
        mv "$STATE" "$TRASH/restored"
        ROLLBACK=0
        rm -rf "$TRASH"
        return
    fi
    replace_files "$PENDING/after"
    cp -Rp "$PENDING/after" "$WORK/new"
    if [ -d "$INSTALLED" ]; then
        mv "$INSTALLED" "$WORK/old"
    fi
    mv "$WORK/new" "$INSTALLED"
    mv "$PENDING" "$WORK/done"
    ROLLBACK=0
    rm -f "$STATE/mode"
}

if [ -d "$PENDING" ]; then
    if [ "$1" = uninstall ]; then
        # 即使提交 installed 的故障尚未消失，卸载也能直接恢复用户配置
        : > "$PENDING/uninstall"
    fi
    finish_pending
    if [ ! -d "$STATE" ]; then
        [ "$1" = uninstall ] && exit 0
        exec sh "$SCENE/manage.sh" install
    fi
fi

if [ -d "$INSTALLED" ]; then
    [ -d "$ORIGINAL" ] || exit 1
    check_targets "$INSTALLED" "$INSTALLED"
    PREVIOUS=$INSTALLED
elif [ -d "$ORIGINAL" ]; then
    # 兼容旧版在替换文件和提交 installed 之间中断的情况
    check_targets "$ORIGINAL" "$SCENE"
    snapshot_current "$WORK/current"
    PREVIOUS=$WORK/current
else
    [ "$1" = install ] || exit 0
    check_targets "" ""
    snapshot_current "$WORK/original"
    mv "$WORK/original" "$ORIGINAL"
    PREVIOUS=$ORIGINAL
fi

if [ "$1" = install ] && [ -d "$INSTALLED" ] &&
    cmp -s "$SCENE/powercfg.sh" "$INSTALLED/powercfg.sh" &&
    cmp -s "$SCENE/powercfg.json" "$INSTALLED/powercfg.json"; then
    exit 0
fi
mkdir "$WORK/txn"
cp -Rp "$PREVIOUS" "$WORK/txn/before"
if [ "$1" = uninstall ]; then
    cp -Rp "$ORIGINAL" "$WORK/txn/after"
    : > "$WORK/txn/uninstall"
else
    mkdir "$WORK/txn/after"
    cp "$SCENE/powercfg.sh" "$SCENE/powercfg.json" "$WORK/txn/after/"
    chmod 0755 "$WORK/txn/after/powercfg.sh"
    chmod 0644 "$WORK/txn/after/powercfg.json"
fi
mv "$WORK/txn" "$PENDING"
finish_pending
