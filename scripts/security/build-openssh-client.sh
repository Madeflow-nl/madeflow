#!/bin/sh
# Tijdelijke Debian-backport; bronhashes en vervangprocedure in het runbook.
set -eu
export DEBIAN_FRONTEND=noninteractive
export DEB_BUILD_PROFILES='noudeb pkg.openssh.nognome'
export DEB_BUILD_OPTIONS='parallel=4'

sed -i 's/Types: deb$/Types: deb deb-src/; s|http://deb.debian.org|https://deb.debian.org|g' \
    /etc/apt/sources.list.d/debian.sources
apt-get update
apt-get install -y --no-install-recommends build-essential dpkg-dev fakeroot ca-certificates
apt-get build-dep -y --no-install-recommends openssh=1:10.0p1-7+deb13u4
apt-get source --download-only openssh=1:10.0p1-7+deb13u4
printf '%s\n' \
    '021a2e709a0edf4250b1256bd5a9e500411a90dddabea830ed59cef90eb9d85c  openssh_10.0p1.orig.tar.gz' \
    '102e1065030c6002acabd7f896eeba1462bf54b4d7393bac34b0308312868ec6  openssh_10.0p1-7+deb13u4.debian.tar.xz' \
    | sha256sum --check --strict
dpkg-source -x openssh_10.0p1-7+deb13u4.dsc source
cd source
patch --batch --fuzz=0 -p1 < /build/openssh-CVE-2026-60002.patch
{ printf '%s\n' \
    'openssh (1:10.0p1-7+deb13u4+madeflow1) trixie; urgency=high' '' \
    '  * Backport upstream e8bdfb1: keep connection state alive during rekey.' '' \
    " -- ${OPENSSH_BACKPORT_MAINTAINER:-MadeFlow <maintainer@example.invalid>}  Wed, 04 Nov 2026 12:00:00 +0000" ''; \
    cat debian/changelog; } > debian/changelog.new
mv debian/changelog.new debian/changelog
dpkg-buildpackage --build=binary --no-sign
mkdir -p /out
cp ../openssh-client_10.0p1-7+deb13u4+madeflow1_*.deb /out/
cp ../openssh_10.0p1-7+deb13u4+madeflow1_*.buildinfo /out/
cp /build/openssh-CVE-2026-60002.patch /out/
sha256sum /out/*.deb > /out/package.sha256
