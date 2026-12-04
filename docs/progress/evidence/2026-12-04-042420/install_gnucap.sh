#!/usr/bin/env bash
# Install GnuCAP (GNU Circuit Analysis Package) into an isolated prefix.
# Idempotent / resumable: re-running continues an interrupted build.
# Step 0 installs missing host prerequisites (Debian/Ubuntu: g++, make).
set -euo pipefail
PREFIX="${GNUCAP_PREFIX:-$HOME/.cache/textlayout-gnucap}"
WORK="${GNUCAP_WORK:-$HOME/.cache/textlayout-gnucap-src}"
COMMIT="dc8103a79e73a8f9507a100f24bd807b4cb5d77e"
TARBALL_SHA256="f87de21317e7ba632a151908c9110a444bb8c9942370a719a5dc9eba0eb7b7ab"
URL="https://codeload.github.com/gnucap/gnucap/tar.gz/${COMMIT}"
# Step 0: host prerequisites (best effort; no-op when present).
# GnuCAP's default build wants readline headers (libreadline-dev), but
# this VM's apt mirror is too slow to fetch the package lists, and only
# lib/ap_construct.cc uses readline at all (interactive line editing).
# The upstream INSTALL documents the no-readline build explicitly
# ("build using $ make HAVE_LIBREADLINE= LIBREADLINE="), so the install
# below uses it: batch-mode use loses nothing, and no host -dev package
# or sudo apt step is needed. g++/make are the only host prerequisites.
if ! command -v g++ >/dev/null 2>&1 || ! command -v make >/dev/null 2>&1; then
  if command -v sudo >/dev/null 2>&1; then
    sudo apt-get update -qq && sudo apt-get install -y -qq g++ make
  elif command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq && apt-get install -y -qq g++ make
  else
    echo "ERROR: g++ and make are required but no installer is available" >&2
    exit 1
  fi
fi
mkdir -p "$WORK" "$PREFIX"
cd "$WORK"
if [ ! -f "gnucap-${COMMIT}.tar.gz" ]; then
  curl -sSL -o "gnucap-${COMMIT}.tar.gz" "$URL"
fi
echo "${TARBALL_SHA256}  gnucap-${COMMIT}.tar.gz" | sha256sum -c -
if [ ! -d "gnucap-${COMMIT}" ]; then
  tar xzf "gnucap-${COMMIT}.tar.gz"
fi
SRC="$WORK/gnucap-${COMMIT}"
BUILD="$WORK/build"
mkdir -p "$BUILD"
cd "$BUILD"
if [ ! -f config.log ]; then
  "$SRC/configure" --prefix="$PREFIX"
fi
# The installed binary links libgnucap.so from $PREFIX/lib with no
# rpath upstream, so it would need LD_LIBRARY_PATH at every invocation.
# Link with a $ORIGIN-relative rpath instead: the installed binary
# then finds its own library wherever the prefix lives, and no
# environment variable is needed by the adapter, the doctor probe, or
# a user running the binary directly. (In make, $$ORIGIN becomes
# $ORIGIN on the linker command line; the single quotes keep bash
# from expanding $$ to the shell PID.) NOTE: the generated per-subdir
# MakeConf sets LDFLAGS=-L../lib, and a command-line LDFLAGS replaces
# it entirely -- so -L../lib must be repeated here, or the main and
# modelgen links fail with "cannot find -lgnucap". NOTE 2: the recipe
# is executed by /bin/sh unquoted, so a bare $ORIGIN would be expanded
# to empty by the shell (first attempt produced RUNPATH /../lib);
# the value below carries \$$ORIGIN, which make collapses to \$ORIGIN
# and the shell then passes through as the literal $ORIGIN the
# dynamic loader expands at run time.
RPATH_LDFLAGS='LDFLAGS=-L../lib -Wl,-rpath,\$$ORIGIN/../lib'
# Regenerate build/conf/gnucap-conf if it is missing (it is produced by
# the conf configure step; a stale build tree that lost it fails
# `make install` with "No rule to make target 'gnucap-conf'").
if [ ! -f "$BUILD/conf/gnucap-conf" ]; then
  (cd "$BUILD/conf" && "$SRC/conf/configure" --prefix="$PREFIX" --srcdir="$SRC/conf" --preset=default --top-builddir=.. --top-srcdir="$SRC")
fi
make -j"$(nproc)" HAVE_LIBREADLINE= LIBREADLINE= "$RPATH_LDFLAGS"
make install HAVE_LIBREADLINE= LIBREADLINE= "$RPATH_LDFLAGS"
echo "GnuCAP installed to $PREFIX"
"$PREFIX/bin/gnucap" --version || true
