#!/system/bin/sh
# 备份独立于上游卸载时会清空的 /data/adb/feather
set -eu
umask 077
ROOT=/data
STATE=$ROOT/adb/feather_scene
SCENE=$(CDPATH='' cd "${0%/*}" && pwd -P)
FILES="powercfg.sh powercfg.json"

# 用同一文件系统内的重命名替换，避免 Scene 读到半个文件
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

case "${1:-}" in
    install) mkdir -p "$STATE" ;;
    uninstall) [ -d "$STATE" ] || exit 0 ;;
    *) exit 2 ;;
esac
WORK=$(mktemp -d "$STATE/.work.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
for NAME in $FILES; do
    TARGET=$ROOT/$NAME
    if [ -L "$TARGET" ] || { [ -e "$TARGET" ] && [ ! -f "$TARGET" ]; }; then
        echo "Scene: unsupported $TARGET" >&2
        exit 1
    fi
    if [ -d "$STATE/installed" ] && ! cmp -s "$STATE/installed/$NAME" "$TARGET"; then
        echo "Scene: $TARGET changed, preserving current files and $STATE/original" >&2
        exit 1
    fi
done

if [ "$1" = uninstall ]; then
    if [ -d "$STATE/installed" ]; then
        [ -d "$STATE/original" ] || exit 1
        replace_files "$STATE/original" || {
            replace_files "$STATE/installed"
            exit 1
        }
    fi
    rm -rf "$STATE"
    exit 0
fi

if [ ! -d "$STATE/original" ]; then
    [ ! -d "$STATE/installed" ] || exit 1
    mkdir "$WORK/original"
    for NAME in $FILES; do
        if [ -f "$ROOT/$NAME" ]; then
            cp -p "$ROOT/$NAME" "$WORK/original/$NAME"
        fi
    done
    mv "$WORK/original" "$STATE/original"
fi
PREVIOUS=$STATE/original
if [ -d "$STATE/installed" ]; then
    PREVIOUS=$STATE/installed
    if cmp -s "$SCENE/powercfg.sh" "$PREVIOUS/powercfg.sh" &&
        cmp -s "$SCENE/powercfg.json" "$PREVIOUS/powercfg.json"; then
        exit 0
    fi
fi

mkdir "$WORK/new"
cp "$SCENE/powercfg.sh" "$SCENE/powercfg.json" "$WORK/new/"
chmod 0755 "$WORK/new/powercfg.sh"
chmod 0644 "$WORK/new/powercfg.json"
replace_files "$WORK/new" || {
    replace_files "$PREVIOUS"
    exit 1
}
if [ -d "$STATE/installed" ]; then
    mv "$STATE/installed" "$WORK/old"
fi
mv "$WORK/new" "$STATE/installed"
