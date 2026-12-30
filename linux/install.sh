#!/bin/sh
# Installs or updates YAPM. Run it as root: sudo ./install.sh [USER]
# Your settings in /etc/yapm and your podcasts are never overwritten
set -e
cd "$(dirname "$0")"
fail() { echo "$1" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "This needs root: sudo ./install.sh"
user="${1:-$SUDO_USER}"
[ -n "$user" ] || fail "Which user should YAPM run as? ./install.sh USER"
id "$user" >/dev/null 2>&1 || fail "There is no user $user"
[ "$(id -u "$user")" != 0 ] || fail "YAPM should run as a normal user, not root: ./install.sh USER"
# Before anything is replaced
./yapm/yapm --version || fail "This build does not run here. Alpine needs the musl build and other systems the glibc one, for the same kind of processor"

mkdir -p /usr/local/bin /usr/local/lib
rm -rf /usr/local/lib/yapm.new
cp -r yapm /usr/local/lib/yapm.new
chown -R 0:0 /usr/local/lib/yapm.new
chmod -R u=rwX,go=rX /usr/local/lib/yapm.new
rm -rf /usr/local/lib/yapm
mv /usr/local/lib/yapm.new /usr/local/lib/yapm
ln -sf ../lib/yapm/yapm /usr/local/bin/yapm

# The database, login and pictures. If the user changes later, the service gives it to the new one
[ -e /var/lib/yapm ] || install -d -m 700 -o "$user" /var/lib/yapm

mkdir -p /etc/yapm
chmod 755 /etc/yapm
[ -e /etc/yapm/yapm.conf ] || install -m 644 yapm.conf /etc/yapm/yapm.conf
# Only this user can read the key
[ -e /etc/yapm/api_config.ini ] || install -m 600 -o "$user" api_config.example.ini /etc/yapm/api_config.ini

echo
echo "Installed. Settings: /etc/yapm/yapm.conf"
echo "To search for podcasts by name, put your Podcast Index key in /etc/yapm/api_config.ini"
if [ -d /run/systemd/system ]; then
    install -m 644 yapm@.service /etc/systemd/system/yapm@.service
    systemctl daemon-reload
    echo "Start it now and with the computer:  systemctl enable --now yapm@$user"
    echo "After an update or a change:         systemctl restart yapm@$user"
elif [ -x /sbin/openrc-run ]; then
    install -m 755 yapm.initd /etc/init.d/yapm
    if [ ! -e /etc/conf.d/yapm ]; then
        sed "s/^yapm_user=.*/yapm_user=\"$user\"/" yapm.confd > /etc/conf.d/yapm
    fi
    echo "Start it now and with the computer:  rc-update add yapm && rc-service yapm start"
    echo "After an update or a change:         rc-service yapm restart"
else
    echo "Start it as $user:  yapm"
fi
