#!/usr/bin/env bash
# Generate fictional audio on macOS. This does not call a cloud TTS API.
set -euo pipefail

if [[ $# != 1 ]]; then
  printf 'Usage: bash %s NEW_OUTPUT_DIRECTORY\n' "$0" >&2
  exit 2
fi

mkdir -- "$1"
make_fixture() {
  local name=$1 voice=$2 phrase=$3
  say -v "$voice" -r 160 -o "$name.aiff" "$phrase"
  afconvert -f WAVE -d LEI16@24000 -c 1 "$name.aiff" "$name.wav"
}

(
  cd -- "$1"
  make_fixture no_heat Samantha 'The furnace stopped working. What happens next?'
  make_fixture water_leak Daniel 'Water is leaking under the sink. Can you help me?'
  make_fixture human_request Samantha 'I would like to speak to a human dispatcher, please.'
  make_fixture unsure_consent Daniel 'Maybe later. Please do not schedule anything yet.'
)
