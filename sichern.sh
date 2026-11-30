#!/bin/bash
# Quelltext + Werkzeuge in den Zweig "quelle" sichern (ein Commit je Aufruf)
set -e
cd /home/claude/skiradar
git fetch -q origin quelle 2>/dev/null && P="-p FETCH_HEAD" || P=""
idx=/tmp/quelle_idx_$$; rm -f $idx; export GIT_INDEX_FILE=$idx
for f in /home/claude/alpen-schneekarte.html /home/claude/build_html.py /home/claude/pv.sh /home/claude/sichern.sh /home/claude/i18n/* /home/claude/swift/*.swift /home/claude/swift/*.js /home/claude/swift/widget/*.swift; do
  b=$(git hash-object -w "$f"); n=${f#/home/claude/}; git update-index --add --cacheinfo 100644,$b,"$n"
done
t=$(git write-tree); unset GIT_INDEX_FILE; rm -f $idx
c=$(git commit-tree $t $P -m "Quelle $(date -u +%F_%H:%M)")
git push -q origin $c:refs/heads/quelle && echo gesichert $c
