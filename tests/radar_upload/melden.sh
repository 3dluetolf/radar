#!/bin/bash
# Ergebnis in die Zusammenfassung des Laufs und als eine Meldung (ohne Anmeldung lesbar)
{ echo "### $2"; echo '```'; cat "$1"; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
printf '::notice title=%s::' "$2"; sed 's/%/%25/g' "$1" | cut -c1-330 | awk '{printf "%s%%0A", $0}'; echo
