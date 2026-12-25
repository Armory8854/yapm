#!/bin/bash
# Podman management script for YAPM on Linux. Keep it matching podman.ps1 (Windows)

### YAPM
YAPM_PORT=8000
YAPM_NAME="podman_yapm"
YAPM_IMAGE="localhost/yapm:latest"
# Everything YAPM saves is in this folder. Change it to move to another drive
YAPM_PATH="$HOME/yapm-data"
DATA_PATH="$YAPM_PATH/data"         # database, login and subscriptions.opml
PODCAST_PATH="$YAPM_PATH/podcasts"  # episodes
IMAGE_PATH="$YAPM_PATH/image"       # cover art

### ntfy.sh
NTFY_PORT=8001
NTFY_NAME="podman_ntfy"
NTFY_IMAGE="docker.io/binwiederhier/ntfy:v2.5.0"
NTFY_PATH="$HOME/podman/ntfy"

SCRIPT_PATH="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

show_usage() {
    cat <<EOF
Podman management script for YAPM. Flags you can pass below are:

--start:        Start the containers (recreates them if they already exist)
--stop:         Stop and remove the containers
--build:        Build the image. Do this after changing code or API keys
--full-rebuild: Stop everything, delete the images, build again and start
--delete-all:   Stop everything and delete the images
--just-ntfy:    Only start ntfy
--logs:         Follow the YAPM output (Ctrl+C to stop following)
--help:         Display this text

Nothing here deletes your files. They are all in: $YAPM_PATH
If the database is lost, YAPM rebuilds it from data/subscriptions.opml
and the podcasts folder the next time it starts.
EOF
}

fail() {
    echo "Failed to $1." >&2
    exit 1
}

build_yapm() {
    podman build -t "$YAPM_IMAGE" "$SCRIPT_PATH" || fail "build YAPM"
}

start_yapm() {
    mkdir -p "$DATA_PATH" "$PODCAST_PATH" "$IMAGE_PATH" || fail "create $YAPM_PATH"
    podman run --replace --detach --restart always --name "$YAPM_NAME" \
        -p "$YAPM_PORT:8000" \
        --volume "$DATA_PATH:/app/data" \
        --volume "$PODCAST_PATH:/app/static/podcasts" \
        --volume "$IMAGE_PATH:/app/static/image" \
        "$YAPM_IMAGE" || fail "start YAPM"
    echo "YAPM: http://127.0.0.1:$YAPM_PORT"
    echo "Files: $YAPM_PATH"
}

start_ntfy() {
    mkdir -p "$NTFY_PATH/data" || fail "create $NTFY_PATH"
    podman run --replace --detach --restart always --name "$NTFY_NAME" \
        -p "$NTFY_PORT:80" \
        --volume "$NTFY_PATH/data:/var/cache/ntfy" \
        "$NTFY_IMAGE" serve || fail "start ntfy"
    echo "ntfy: http://127.0.0.1:$NTFY_PORT (in YAPM settings use http://host.containers.internal:$NTFY_PORT)"
}

stop_all() {
    podman rm --force --ignore --time 10 "$YAPM_NAME" "$NTFY_NAME" || fail "stop the containers"
}

remove_images() {
    podman rmi --ignore "$YAPM_IMAGE" "$NTFY_IMAGE" || fail "delete the images"
}

if [ $# -eq 0 ]; then show_usage; exit; fi

# Read every flag first, so they run in the same order however they are typed
for flag in "$@"; do
    case "$flag" in
        --start) start=1 ;;
        --stop) stop=1 ;;
        --build) build=1 ;;
        --full-rebuild) full_rebuild=1 ;;
        --delete-all) delete_all=1 ;;
        --just-ntfy) just_ntfy=1 ;;
        --logs) logs=1 ;;
        --help) help=1 ;;
        *) echo "Unknown flag: $flag (see --help)" >&2; exit 1 ;;
    esac
done

if [ "$help" ]; then show_usage; exit; fi

if [ "$stop" ]; then stop_all; fi
if [ "$delete_all" ]; then stop_all; remove_images; fi
if [ "$full_rebuild" ]; then stop_all; remove_images; fi
if [ "$build" ] || [ "$full_rebuild" ]; then build_yapm; fi
if [ "$start" ] || [ "$full_rebuild" ]; then start_yapm # ntfy already runs on this Pi as its own service
elif [ "$just_ntfy" ]; then start_ntfy; fi
if [ "$logs" ]; then podman logs --follow "$YAPM_NAME"; fi
