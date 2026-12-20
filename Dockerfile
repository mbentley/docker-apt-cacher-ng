# syntax=docker/dockerfile:1
# rebased/repackaged base image that only updates existing packages
ARG BASE=mbentley/debian:trixie

# rebuild the distro's apt-cacher-ng source package with the fixes in patches/
# (apt-cacher-ng 3.7.x breaks under parallel client access; see README)
FROM ${BASE} AS build
RUN . /etc/os-release &&\
  printf 'deb-src http://deb.debian.org/debian %s main\ndeb-src http://deb.debian.org/debian %s-updates main\n' "${VERSION_CODENAME}" "${VERSION_CODENAME}" > /etc/apt/sources.list.d/acng-src.list &&\
  apt-get update &&\
  DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y build-essential devscripts dpkg-dev quilt &&\
  DEBIAN_FRONTEND=noninteractive apt-get build-dep --no-install-recommends -y apt-cacher-ng

WORKDIR /src
COPY --link patches /patches
RUN apt-get source apt-cacher-ng &&\
  cd apt-cacher-ng-*/ &&\
  mkdir -p debian/patches &&\
  while read -r PATCH; do cp "/patches/${PATCH}" debian/patches/ && echo "${PATCH}" >> debian/patches/series; done < /patches/series &&\
  QUILT_PATCHES=debian/patches quilt push -a &&\
  DEBEMAIL="mbentley@mbentley.net" DEBFULLNAME="Matt Bentley" dch --local "+mbentley" "Apply concurrency fixes from Debian #1022043 and #1050850" &&\
  DEB_BUILD_OPTIONS="nocheck parallel=$(nproc)" dpkg-buildpackage -b -uc -us &&\
  mkdir /debs &&\
  cp /src/apt-cacher-ng_*.deb /debs/

FROM ${BASE}
LABEL maintainer="Matt Bentley <mbentley@mbentley.net>"

# bind mount the patched package from the build stage so the .deb never lands in a layer
RUN --mount=type=bind,from=build,source=/debs,target=/tmp/debs \
  apt-get update &&\
  DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y /tmp/debs/apt-cacher-ng_*.deb busybox-static ca-certificates cron gosu logrotate s6 rsyslog xz-utils &&\
  chown -R apt-cacher-ng:apt-cacher-ng /var/run/apt-cacher-ng &&\
  echo 'PassThroughPattern: ^(.*):443$' >> /etc/apt-cacher-ng/zzz_acng.conf &&\
  echo 'ReuseConnections: 1' >> /etc/apt-cacher-ng/zzz_acng.conf &&\
  sed -i "s#size 10M#size 25M#g" /etc/logrotate.d/apt-cacher-ng &&\
  sed -i '/imklog/s/^/#/' /etc/rsyslog.conf &&\
  rm -rf /var/lib/apt/lists/*

# add image to use for a lazy health check via image
COPY --link cache.png /usr/share/doc/apt-cacher-ng/cache.png

# run as root by default
ENV PUID=0 PGID=0

COPY --link s6 /etc/s6
COPY --link entrypoint.sh /entrypoint.sh

VOLUME ["/var/cache/apt-cacher-ng"]
EXPOSE 3142
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 CMD ["busybox", "wget", "-q", "-O", "/dev/null", "http://localhost:3142/acng-report.html"]

ENTRYPOINT ["/entrypoint.sh"]
CMD ["s6-svscan","/etc/s6"]
