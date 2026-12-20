# mbentley/apt-cacher-ng

docker image for apt-cacher-ng
based off of debian:trixie, with a patched build of apt-cacher-ng (see [Patched apt-cacher-ng](#patched-apt-cacher-ng))

To pull this image:
`docker pull mbentley/apt-cacher-ng`

## Image Tags

### Multi-arch Tags

The following tags have multi-arch support for `amd64` and `arm64` and will automatically pull the correct tag based on your system's architecture:

* `latest`, `trixie`

There are also architecture specific tags if you wish to use an explicit architecture tag:

* `latest-amd64`, `trixie-amd64`
* `latest-arm64`, `trixie-arm64`

The `bookworm` and `bullseye` tags are no longer built. They still exist on Docker Hub but will not receive updates.

### Date Specific Tags

The `latest` and `trixie` tags also have unique manifests that are generated daily.  These are in the format `<tag>-YYYYMMDD` (e.g. - `latest-20220215`) and can be viewed on [Docker Hub](https://hub.docker.com/repository/docker/mbentley/apt-cacher-ng/tags?page=1&ordering=last_updated&name=latest-20).  Each one of these tags will be generated daily and is essentially a point in time snapshot of the `latest` tag's manifest that you can pin to if you wish.  Please note that these tags will remain available on Docker Hub for __6 months__ and will not receive security fixes.  You will need to update to newer tags as they are published in order to get updated images.  If you do not care about specific image digests to pin to, I would suggest just using the `latest` or `trixie` tags.

## Patched apt-cacher-ng

apt-cacher-ng 3.7.x (the version in bookworm and trixie) breaks when several clients request the same file at the same time, for example when many hosts run `apt-get update` in the same second. Clients get `503 Error with cache data`, truncated responses, `BADSIG` errors on `InRelease` files or hang, and the cache directory fills up with `InRelease.<timestamp>` files and a stray `var/cache/apt-cacher-ng` directory. This has not been fixed in Debian or upstream, which is unmaintained.

This image rebuilds Debian's own `apt-cacher-ng` source package with the patches in [`patches/`](patches) applied. The resulting package version has a `+mbentley1` suffix (e.g. `3.7.5-1+mbentley1`).

| Patch | Author | Fixes |
| --- | --- | --- |
| `acregistry.patch` | Godefroy Ponsinet | A file that is still downloading is treated as stuck, so every parallel client restarts the download; side files named with a seconds-only timestamp collide and return a 503 |
| `finish-response-when-item-completes.patch` | Sebastian Marsching | Completed keep-alive responses are dropped, which also aborts downloads shared with other clients |
| `treat-zero-byte-sendfile-as-error.patch` | Sebastian Marsching | A request spins at 100% CPU forever when the cache file is shorter than expected |
| `fix-abandoned-item-absolute-path.patch` | Sebastian Marsching | Files are written to `/var/cache/apt-cacher-ng/var/cache/apt-cacher-ng/...` |
| `reject-mismatched-range-resume.patch` | Matt Bentley | Resuming a partially cached file from a mirror or proxy that ignores `If-Range` stitches two versions of the file together (`BADSIG` on `InRelease`) |

References:

* [Debian #1022043](https://bugs.debian.org/1022043) - fails with several concurrent requests
* [Debian #1050850](https://bugs.debian.org/1050850) - writes files to `/var/cache/apt-cacher-ng/var/cache/apt-cacher-ng`
* [Debian #1003865](https://bugs.debian.org/1003865) - BADSIG errors on InRelease files
* [Launchpad #1998865](https://bugs.launchpad.net/ubuntu/+source/apt-cacher-ng/+bug/1998865) - corrupt/bad InRelease files
* [Launchpad #1983856](https://bugs.launchpad.net/ubuntu/+source/apt-cacher-ng/+bug/1983856) - apt clients stuck on parallel access

### Testing

[`test/run.sh`](test/run.sh) builds the image and runs regression tests for these bugs against a fake mirror ([`test/mirror.py`](test/mirror.py)) on a private Docker network, so no internet access is needed once the images are built. It takes about 15 seconds:

```
test/run.sh                 # build this repo and test it
test/run.sh --image TAG     # test an existing image
test/run.sh --stock         # test unpatched Debian apt-cacher-ng (fails, shows the tests catch the bugs)
test/run.sh --online        # also send parallel requests to real Debian mirrors through the cache
test/run.sh --keep          # leave the containers running afterwards
```

## Example usage

```
docker run -d \
  --name apt-cacher-ng \
  -p 3142:3142 \
  -e TZ="America/New_York" \
  -e PUID=0 \
  -e PGID=0 \
  -v /data/apt-cacher-ng:/var/cache/apt-cacher-ng \
  mbentley/apt-cacher-ng
```

To change the UID/GID that apt-cacher-ng itself runs as, set `PUID` and `PGID` to whatever numerical values you wish.

This image runs `apt-cacher-ng`, `cron`, and `rsyslogd` to ensure that apt-cacher-ng functions properly with scheduled jobs and appropriate logging.

In order to configure a host to make use of apt-cacher-ng on a box, you should create a file on the host, such as `/etc/apt/apt.conf.d/99acng`, with the following lines:

```
Acquire::http::Proxy "http://<docker-host>:3142";
```

If the host also uses [remaps](#remaps), it needs a second line as well.

You can also bypass the apt caching server on a per client basis by using the following syntax in the same file:

```
Acquire::HTTP::Proxy::<repo-url> "DIRECT";
```

For example:

```
Acquire::HTTP::Proxy::get.docker.com "DIRECT";
Acquire::HTTP::Proxy::download.virtualbox.org "DIRECT";
```

Note:  The above assumes that you are mapping port 3142 on the docker host and 3142 is accessible from all machines.

You can also update the /etc/apt-cacher-ng/acng.conf and add one or more `PassThroughPattern` lines to force clients to bypass a repository:

```
PassThroughPattern: get\.docker\.com
PassThroughPattern: download\.virtualbox\.org
```

By default, I've enabled a passthrough pattern for anything using port 443.

## Drop-in configuration

Instead of bind mounting individual config files, you can mount a directory of `*.conf` files (plus any files they reference, like `backends_*` lists) at `/etc/apt-cacher-ng/config.d`:

```
docker run -d \
  --name apt-cacher-ng \
  -p 3142:3142 \
  -v /data/apt-cacher-ng:/var/cache/apt-cacher-ng \
  -v /data/apt-cacher-ng-config.d:/etc/apt-cacher-ng/config.d:ro \
  mbentley/apt-cacher-ng
```

On startup, the files in the top level of `config.d` are symlinked into `/etc/apt-cacher-ng`:

* `*.conf` files are linked as `zzzz-dropin-<name>.conf` so they are loaded after the default config files and override them
* all other files (e.g. `backends_*`) are linked with their original name so relative `file:` references in your `*.conf` files resolve, since apt-cacher-ng looks them up in `/etc/apt-cacher-ng`

For example, with `config.d/backends_docker` containing `https://download.docker.com/linux`, a `config.d/docker.conf` can reference it like any other backends file:

```
Remap-docker: /docker ; file:backends_docker
```

A drop-in is skipped with a warning if a file with the same name already exists in `/etc/apt-cacher-ng` (for example, `backends_debian` and `backends_ubuntu` ship with the image), so drop-ins can't replace the default files. To use a conflicting file anyway, give it a different name or reference it by absolute path (`file:/etc/apt-cacher-ng/config.d/backends_debian`). Add or remove files and restart the container to apply the changes.

### Drop-in permissions

Unlike the rest of `/etc/apt-cacher-ng`, the entrypoint does not change the ownership of anything in `config.d` because it is typically a read-only bind mount and changing ownership would modify the files on the host. Since apt-cacher-ng runs as `PUID`/`PGID` (`0`/`0` by default), the drop-in files must be readable by that user or group. If you set a non-root `PUID`/`PGID`, either make the files world-readable or have them owned by (or group-readable by) that UID/GID:

```
chmod 644 /data/apt-cacher-ng-config.d/*
```

If a drop-in isn't readable by that user, apt-cacher-ng won't be able to load its settings.

## Remaps

A `Remap-` line serves a repository from a path on apt-cacher-ng itself, so clients use the cache's URL instead of the upstream one. This is how to cache HTTPS-only repositories, which can't be cached through the proxy (port 443 is passed through). With `Remap-docker: /docker ; file:backends_docker` (see [Drop-in configuration](#drop-in-configuration)), a client's source looks like this (the path after `/docker` is appended to the backend URL):

```
Types: deb
URIs: http://<docker-host>:3142/docker/debian
Suites: trixie
Components: stable
Signed-By: /etc/apt/keyrings/docker.gpg
```

Point a remap at the most general URL that serves the repository, and keep anything specific to a distribution or release in the client's path or `Suites:` instead. Here `/docker/debian` and `/docker/ubuntu` both work through the same remap. A remap of `https://packages.microsoft.com/repos` serves `/microsoft/microsoft-debian-trixie-prod` today and `/microsoft/microsoft-debian-forky-prod` later without changing apt-cacher-ng's configuration.

A client that also uses apt-cacher-ng as its proxy must connect to apt-cacher-ng directly for these sources. Otherwise apt sends the request through the proxy and apt-cacher-ng rejects it with `403 Configuration error (confusing proxy mode) or prohibited port (see AllowUserPorts)`. Add a `DIRECT` line for the cache's host name:

```
// proxy all http repos through apt-cacher-ng
Acquire::http::Proxy "http://<docker-host>:3142";
// but talk to apt-cacher-ng directly; required for remaps (e.g. http://<docker-host>:3142/docker/debian)
Acquire::http::Proxy::<docker-host> "DIRECT";
```

The `DIRECT` line only matches that host name, so every other repository still goes through the proxy. Use the same name as in the sources' `URIs`; apt matches the name, not the IP address. Alternatively, a client that has the proxy set can use the remap name as the host (`URIs: http://docker/debian`) without the `DIRECT` line.

The old `bullseye` image (apt-cacher-ng 3.6.4) accepted remap requests through the proxy because of a bug in its port check. It fetched them from itself and cached every file twice, once under the remap's directory and once under a directory named after the cache's host name (e.g. `/var/cache/apt-cacher-ng/<docker-host>`). If you upgraded from it, you can delete that second directory.
