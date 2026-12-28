#!/system/bin/sh
# 只移动独立监督进程自身，子进程继承新分组，不调整管理器或其他应用
scene_detach_supervisor() {
    while IFS=: read -r ID CONTROLLERS GROUP; do
        [ "$ID" = 0 ] && [ -z "$CONTROLLERS" ] || continue
        case "$GROUP" in
            /apps/uid_*/pid_*|/uid_*/pid_*)
                printf '%s\n' "$$" > /sys/fs/cgroup/cgroup.procs || return 1
                ;;
        esac
    done < "/proc/$$/cgroup"
}
