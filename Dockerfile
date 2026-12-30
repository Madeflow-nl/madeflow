# Digest-gepind (C3a, supply-chain): tag blijft leesbaar, digest is de bron van waarheid.
# Bijwerken: `docker buildx imagetools inspect python:3.12-slim --format '{{.Manifest.Digest}}'`.
FROM python:3.12-slim@sha256:b18b261e1b4974b4f321451ad5251ded85abb22c2b8b262da527dda1d031ab30 AS base

# Tijdelijke trixie-backport van CVE-2026-60002; compiler/server blijven in deze stage.
FROM base AS openssh-build
WORKDIR /build
COPY scripts/security/build-openssh-client.sh scripts/security/openssh-CVE-2026-60002.patch ./
RUN sh ./build-openssh-client.sh

# Integratietests gebruiken uitsluitend loopback en tijdelijke sleutels.
FROM openssh-build AS openssh-test
RUN printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d \
    && chmod +x /usr/sbin/policy-rc.d \
    && apt-get install -y --no-install-recommends rsync age \
      /out/openssh-client_*.deb /build/openssh-server_*.deb /build/openssh-sftp-server_*.deb
RUN --network=none mkdir -p /run/sshd \
    && TEST_SSH_PORT=2222 TEST_SSH_FAIL_FATAL=yes make -C /build/source/debian/build-deb t-exec \
      LTESTS='connect proxy-connect transfer rekey knownhosts scp sftp sftp-batch'
COPY scripts/security/test-openssh-client.sh /build/
# Alleen voor age onder amd64-emulatie op Apple Silicon, zie het backport-runbook.
ARG SSH_TEST_GODEBUG=""
RUN --network=none GODEBUG="${SSH_TEST_GODEBUG}" sh /build/test-openssh-client.sh

FROM base AS runtime

# Build-time git metadata (safe; no secrets). Persisted as runtime ENV so /healthz/
# can report a deterministic release_id even when the container has no .git directory.
ARG GIT_SHA=unknown
ARG GIT_DESCRIBE=unknown
ENV GIT_SHA="${GIT_SHA}"
ENV GIT_DESCRIBE="${GIT_DESCRIBE}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    # Schrijfbare fontconfig-cache voor de non-root appuser (anders "No writable cache
    # directories" bij elke WeasyPrint-render: log-ruis + trage font-lookup).
    XDG_CACHE_HOME=/app/.cache

WORKDIR /app

COPY --from=openssh-test /out/ /tmp/openssh-backport/

# OS libs: fonts voor ReportLab PDF + WeasyPrint (Pango/Fontconfig) + libpq runtime
# postgresql-client-16 (via PGDG, niet de kale meta-pkg): de pg-client moet de server-major (pg16)
# matchen. Het trixie-base-image levert standaard pg17, en een pg17-dump laat zich niet in een
# pg16-server terugzetten (SET transaction_timeout). Zie docs/runbooks/backup-restore.md.
# Sommige netwerken blokkeren HTTP (poort 80) vanuit Docker builds → forceer HTTPS voor Debian mirrors.
# `apt-get upgrade` haalt Debian-securityfixes bovenop het gepinde base-image (Trivy-gate,
# `make security`); hij staat vóór de install zodat de openssh-backport de versie bepaalt.
# SYSTEEMUPDATES (de datum, gezet door scripts/deploy_compose_up.sh) breekt de buildcache van
# deze laag eens per dag. Zonder dat bleef een gecachte laag van vóór een Debian-fix staan: op
# 26 nov 2026 draaide prod krb5 deb13u1 terwijl deb13u2 (14 HIGH CVE's) al uit was.
ARG SYSTEEMUPDATES=onbekend
RUN set -e; \
    echo "systeemupdates: ${SYSTEEMUPDATES}"; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i \
        -e 's|http://deb.debian.org/debian|https://deb.debian.org/debian|g' \
        -e 's|http://deb.debian.org/debian-security|https://deb.debian.org/debian-security|g' \
        /etc/apt/sources.list.d/debian.sources; \
    elif [ -f /etc/apt/sources.list ]; then \
      sed -i \
        -e 's|http://deb.debian.org/debian|https://deb.debian.org/debian|g' \
        -e 's|http://security.debian.org/debian-security|https://security.debian.org/debian-security|g' \
        -e 's|http://deb.debian.org/debian-security|https://deb.debian.org/debian-security|g' \
        /etc/apt/sources.list; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    install -d /usr/share/postgresql-common/pgdg; \
    curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
      -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc; \
    echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo "$VERSION_CODENAME")-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends; \
    apt-get install -y --no-install-recommends \
      libpango-1.0-0 \
      libpangoft2-1.0-0 \
      libharfbuzz-subset0 \
      libffi8 \
      fontconfig \
      gettext \
      fonts-dejavu-core \
      libpq5 \
      postgresql-client-16 \
      cron \
      rsync \
      /tmp/openssh-backport/openssh-client_*.deb \
      age \
    && test "$(dpkg-query -W -f='${Version}' openssh-client)" = '1:10.0p1-7+deb13u4+madeflow1' \
    && install -d /usr/share/doc/openssh-client/madeflow-backport \
    && cp /tmp/openssh-backport/*.buildinfo /tmp/openssh-backport/*.patch \
      /tmp/openssh-backport/package.sha256 /usr/share/doc/openssh-client/madeflow-backport/ \
    && rm -rf /tmp/openssh-backport \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.lock /app/requirements.lock
RUN python -m pip install --upgrade pip && python -m pip install -r requirements.lock

COPY . /app

# Taalbestanden zijn image-inhoud voor web, workers en cron; geen secrets of netwerk nodig.
RUN --network=none python -m scripts.i18n_build \
    && chmod -R a+rX /opt/madeflow-generated-static /app/locale

# Huisstijl-fonts (Fraunces + DM Sans, OFL) systeembreed installeren zodat WeasyPrint ze via
# fontconfig op familienaam vindt; de getekende PDF rendert zo reproduceerbaar zonder externe call.
RUN install -d /usr/share/fonts/truetype/madeflow \
    && cp /app/static/fonts/madeflow/*.ttf /usr/share/fonts/truetype/madeflow/ \
    && fc-cache -f

RUN useradd -r -s /bin/false appuser \
    && mkdir -p /app/logs /app/staticfiles /app/media /app/audit_results /app/beat /app/.cache/fontconfig \
    && chown -R appuser:appuser /app/logs /app/staticfiles /app/media /app/audit_results /app/beat /app/.cache

USER appuser

# --no-control-socket: gunicorn >= 25.1 maakt standaard een unix-socket gunicorn.ctl
# in de werkmap (/app) voor het beheertool gunicornc. appuser mag daar niet schrijven,
# wat bij elke start een "[ERROR] Control server error: Permission denied" gaf. Het
# tool wordt niet gebruikt, dus uit. Prod/feature starten via entrypoint.prod.sh (compose
# entrypoint), daar staat dezelfde vlag; deze CMD geldt voor een kale docker run.
CMD ["gunicorn", "bakery_backoffice.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--no-control-socket"]
