#!/bin/bash
# Builds YAPM for Linux in a container, for the kind of processor this computer has. Needs podman or docker
#   bash linux/build.sh glibc    for most systems (2.28 or newer: Debian 10, Ubuntu 20.04, Fedora, Arch, Raspberry Pi OS)
#   bash linux/build.sh musl     for Alpine
# Makes dist/yapm-VERSION-KIND-PROCESSOR.tar.gz. Set VERSION for a release
set -e
cd "$(dirname "${BASH_SOURCE[0]}")/.."
KIND="${1:-glibc}"
VERSION="${VERSION:-$(git describe --tags --always --dirty 2>/dev/null || echo unknown)}"
ENGINE="$(command -v podman || command -v docker)" || { echo "Needs podman or docker" >&2; exit 1; }
PYTHON=3.14
PYINSTALLER=6.22.3
UV=0.14.0
case "$KIND" in
    # An old system, because a build does not run on anything older than where it was made
    glibc) IMAGE=docker.io/library/almalinux:8
        SETUP="dnf install -yq binutils python3.12-pip >/dev/null && python3.12 -m pip install -q --root-user-action ignore uv==$UV && uv venv -q --seed --python $PYTHON --managed-python /venv" ;;
    musl) IMAGE=docker.io/library/python:$PYTHON-alpine
        SETUP="apk add -q binutils tar && python -m venv /venv" ;;
    *) echo "glibc or musl, not $KIND" >&2; exit 1 ;;
esac
NAME="yapm-$VERSION-$KIND-$(uname -m)"
mkdir -p dist
# Only what is listed here gets in, so never bin/api_config.ini with your own key
"$ENGINE" run --rm -v "$PWD:/src:ro" -v "$PWD/dist:/dist" -e "NAME=$NAME" -e "VERSION=$VERSION" -e "SETUP=$SETUP" -e "PYINSTALLER=$PYINSTALLER" "$IMAGE" sh -ec '
eval "$SETUP"
/venv/bin/pip install -q --disable-pip-version-check --root-user-action ignore -r /src/requirements.txt "pyinstaller==$PYINSTALLER"
mkdir -p /build/app/static "/build/$NAME" && cd /build
cp -r /src/flask/main.py /src/flask/yapm.py /src/flask/templates app/
mkdir app/bin && cp /src/flask/bin/*.py app/bin/
cp -r /src/flask/static/js /src/flask/static/national-park /src/flask/static/styles.css app/static/
echo "$VERSION" > app/version
/venv/bin/pyinstaller --log-level ERROR --noconfirm --name yapm --paths app --distpath "$NAME" --add-data app/templates:templates --add-data app/static:static --add-data app/version:. \
    --hidden-import gunicorn.glogging --hidden-import gunicorn.workers.gthread --strip app/main.py
cd /src/linux && cp install.sh yapm.conf yapm.initd yapm.confd yapm@.service ../flask/bin/api_config.example.ini ../LICENSE "/build/$NAME/"
chmod 755 "/build/$NAME/install.sh"
"/build/$NAME/yapm/yapm" --version
tar -C /build --owner=0 --group=0 -czf "/dist/$NAME.tar.gz" "$NAME"
'
ls -lh "dist/$NAME.tar.gz"
