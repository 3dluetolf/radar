#!/bin/bash
# Ergebnis in die Zusammenfassung des Laufs und als Meldungen (ohne Anmeldung lesbar, je hoechstens rund 4000 Zeichen)
{ echo "### $2"; echo '```'; cat "$1"; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
sed 's/%/%25/g' "$1" | cut -c1-260 | awk -v t="$2" 'BEGIN{n=1; printf "::notice title=%s %d::", t, n} {if (l+length($0) > 3300) {n++; l=0; printf "\n::notice title=%s %d::", t, n} l+=length($0)+3; printf "%s%%0A", $0} END{print ""}'
