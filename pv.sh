#!/bin/bash
# Vorschau bauen und auf Branch vorschau legen; gibt Commit-SHA aus
set -e
cd /home/claude && python3 build_html.py alpen-schneekarte.html /mnt/user-data/outputs/alpen-schneekarte_v82_app.html /mnt/user-data/outputs/alpen-schneekarte_v82_web.html ${1:-/home/claude/rel/alpen-pisten.json.gz} >/dev/null
python3 - <<PY
p="/mnt/user-data/outputs/alpen-schneekarte_v82_web.html";h=open(p,encoding="utf-8").read();k="if(ok)map.loaded()?meStart():map.once('load',meStart)})();";assert h.count(k)==1;open(p,"w",encoding="utf-8").write(h.replace(k,k+"window.__dbgMap=map;window.__dbgHUT=HUT;window.__dbgME=ME;window.__me={meFix,meGo,meStart,meHead,rtCanReturn,pisteRetCheck,rtLocal,rtGraph,rtAttach,rtDijkstra,rtPrepElev,rtElev,planGo,planNet,planCam,planFit,terAt,terPrep,upBear,ub:()=>PLAN.ub,meLiftRide,lawReg,lawPix,lawLoad,law:()=>LAW,bundle:()=>BUNDLE,pisteArea,mautCentral,applyHome,tollAll,tollCached,costOf,ta:()=>TA,home:()=>HOME,mautReset:()=>{MAUT.p=null;MAUT.k.clear();return idb.set('mautIdx',null)},planCamFor,planPreSeed,planSwitch,plan:()=>PLAN};window.__dbgR=R;window.__dbgS=S;window.__dbgSQ=sqFor;window.__dbgVal=val;window.__dbgF={fScore,fWhy,fParts,hutCount,wxCat,tipUpd};window.__dbgSim=sqRun;window.__dbgSc=sqScore;window.__dbgSP=sunPos;window.__dbgPI=PI;window.__dbgPC=pisteClick;window.__dbgSU=sunUpdate;window.__nav={rtNav,rtNavUpdate,get RT(){return RT},get VO(){return VO}};window.__fr={FR,frLoad,frStart,frOpen,frRender,frPoll};window.__go={goPick,aviPoint,aviHere,frEta,frDestDraw,get GO(){return GO},get RT(){return RT}};window.__wk={WOLK,wolkSet,wolkGo,cloudBlock,wolkAt};window.__ter={SUN,terPrep,terAt,terSlope,terSun,terShade,DT,pisteSunDay,pisteExtra};"))
PY
cd skiradar && git fetch -q origin vorschau
b1=$(git hash-object -w /mnt/user-data/outputs/alpen-schneekarte_v82_app.html); b2=$(git hash-object -w /mnt/user-data/outputs/alpen-schneekarte_v82_web.html)
t=$(printf "100644 blob $b1\tkarte.html\n100644 blob $b2\tkarte_web.html\n" | git mktree); c=$(git commit-tree $t -p FETCH_HEAD -m "Vorschau Karte")
git push -q origin $c:refs/heads/vorschau && echo $c
