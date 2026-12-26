#!/usr/bin/env bash
# refusing_ssh.sh
# The `ssh` of a world with no telescope (the simulator failed, or the offline
# performance run). It comes first on the backend's PATH, so nothing in the
# app can start the real ssh and reach a telescope computer. It runs nothing:
# it prints what ssh prints when nothing listens on port 22, and exits 255.
set -u
while [ $# -gt 0 ]; do
  case "$1" in
    --) shift; break ;;
    -L|-R|-D|-W|-o|-p|-l|-i|-F|-J|-b|-c|-E|-e|-m|-O|-S|-w|-B|-I|-Q) shift; [ $# -gt 0 ] && shift ;;
    -*) shift ;;
    *) break ;;
  esac
done
echo "ssh: connect to host ${1:-localhost} port 22: Connection refused" >&2
exit 255
