#!/bin/sh
# telescope_login.sh
# Runs one command on the simulated telescope computer. The simulator's ssh
# server starts it for every login, with HOME set to the stand-in home folder
# (see telescope_ssh.py). It gives no interactive shell.
cd "${HOME:?}" || exit 255
if [ -z "${SSH_ORIGINAL_COMMAND:-}" ]; then
  echo "The simulated telescope computer runs commands only." >&2
  exit 255
fi
# Its own programs come first (computer_log.py and clock_fault.py).
if [ -n "${ASTROMETRICS_SIMULATOR_CLOCK_BIN:-}" ]; then
  PATH="$ASTROMETRICS_SIMULATOR_CLOCK_BIN:$PATH"
fi
exec sh -c "$SSH_ORIGINAL_COMMAND"
