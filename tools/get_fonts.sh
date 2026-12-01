#!/usr/bin/env bash
# Open fonts for the bench (tools/fontmatch.py): matched against lettering in photos and drawn with on the bench page.
# From Google's font repository (github.com/google/fonts), each family with its licence (SIL Open Font License; Apache
# for Roboto Slab), into build/fonts/<family>/. About 15 MB. Needs the gh CLI and curl.
# Usage: tools/get_fonts.sh   (from the repo root)
set -euo pipefail
dest=build/fonts
fetch() { # licence-dir family [regex of files]
  lic=$1; fam=$2; pat=${3:-.}
  mkdir -p "$dest/$fam"
  gh api "repos/google/fonts/contents/$lic/$fam" --jq ".[] | select(.name | test(\"(\\\\.ttf$|^OFL.txt$|^LICENSE.txt$)\")) | select(.name | test(\"Italic\") | not) | select(.name | test(\"$pat\") or test(\"txt$\")) | .download_url" |
  while read -r url; do curl -sSfL --retry 2 -o "$dest/$fam/$(basename "${url//%5B/[}" | sed 's/%5D/]/g; s/%2C/,/g')" "$url"; done
}
for f in nunito varelaround comfortaa quicksand rubik montserrat poppins outfit lexend josefinsans inter roboto opensans worksans barlow barlowcondensed librefranklin archivo titilliumweb exo2 saira oswald bebasneue anton playfairdisplay librebaskerville arvo pacifico lobster dancingscript caveat; do fetch ofl $f; done
fetch ofl lato "Lato-(Regular|Bold|Black)"
fetch ofl firasans "FiraSans-(Regular|Medium|Bold|Black)"
fetch apache robotoslab
fetch apache permanentmarker
