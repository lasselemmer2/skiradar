// ======================= Raus aus den Wolken (über ODER unter der Wolkenschicht) & Wolkenfrei-Tagesplan =======================
// Wolkenschicht je Stunde aus dem Wettermodell (Unter-/Obergrenze); frei ist, was mind. 50 m darunter oder 60 m darüber liegt.
const wkFree=(w,z)=>!w||w.b>=9000||z<w.b-50||(w.tp!=null&&z>w.tp+60);
// Pisten im Gebiet mit Höhe oben/unten (einmal je Gebiet berechnet)
async function goPistes(r,ref){map.stop();map.flyTo({center:ref,zoom:12.8,pitch:50,duration:1300,essential:true});
 for(let k=0;k<24;k++){if([...PI.feat.values()].some(f=>f.properties.k==='p'&&rtHv(f.geometry.coordinates[0],[r.lon,r.lat])<9000))break;await new Promise(z=>setTimeout(z,400))}
 await terPrep([r.lon-.13,r.lat-.09,r.lon+.13,r.lat+.09],12);const L=[];
 for(const f of PI.feat.values()){const p=f.properties;if(p.k!=='p')continue;const c=f.geometry.coordinates;if(!c||c.length<2||typeof c[0][0]!=='number')continue;if(rtHv(c[0],[r.lon,r.lat])>10000)continue;
  const za=terAt(c[0][0],c[0][1],12),zb=terAt(c[c.length-1][0],c[c.length-1][1],12);if(!isFinite(za)||!isFinite(zb))continue;
  let len=0;for(let i=1;i<c.length;i++)len+=rtHv(c[i-1],c[i]);const up=zb>za;
  L.push({p,c,top:up?c[c.length-1]:c[0],bot:up?c[0]:c[c.length-1],zt:Math.max(za,zb),zb:Math.min(za,zb),len,nm:pName(p.n,p.ref,'Piste')||'Piste',ofp:p.d==='freeride'||/skiroute|freeride|itinerar|tour/i.test(p.n||'')})}
 return L}
// nächster Ort im Gebiet, der jetzt nicht in den Wolken hängt
async function goClear(r){if(GO.busy)return;GO.busy=true;try{const t=S.loaded?S.t:(S.now||0),w=wolkAt(r,t);
 if(!w){msg('Wolkendaten für '+esc(r.n)+' laden noch.',3000);return}if(popup)popup.remove();if(PHONE())sheet(false);
 const [lo,hi]=wolkRange(r);if(wkFree(w,hi)&&wkFree(w,lo)&&wkFree(w,(lo+hi)/2)){msg('☀️ Gerade hängt in '+esc(r.n)+' nichts in den Wolken – freie Sicht überall.',4500);return}
 const from=goFrom(r),ref=from||[r.lon,r.lat],L=await goPistes(r,ref);let best=null;
 for(const x of L){if(x.ofp)continue;for(let i=0;i<x.c.length;i+=Math.max(1,x.c.length>>4)){const c=x.c[i],z=terAt(c[0],c[1],12);if(!isFinite(z)||!wkFree(w,z))continue;
  const above=w.tp!=null&&z>w.tp+60,d=rtHv(ref,c)-(above?400:0);if(!best||d<best.d)best={d,c,z,x,above}}}
 if(!best){let nx=null;for(let k=t+1;k<Math.min(S.T.length,t+12);k++){const y=wolkAt(r,k);if(L.some(x=>wkFree(y,x.zt)||wkFree(y,x.zb))){nx=k;break}}
  msg('☁️ Gerade hängt das ganze Gebiet in den Wolken.'+(nx!=null?' Frei wird es voraussichtlich ab ~'+new Date(S.T[nx]).getHours()+':00 – schau in den Wolkenfrei-Plan.':''),6000);return}
 // wie lange bleibt es dort frei?
 let till=null;for(let k=t+1;k<Math.min(S.T.length,t+10);k++){if(!wkFree(wolkAt(r,k),best.z)){till=k;break}}
 const lbl=(best.above?'☀️ ':'🌤 ')+best.x.nm+' (~'+rnd50(best.z)+' m)';
 if(from)RT.A={ll:from,label:goStartLbl(r)};rtSet('B',best.c,lbl);
 msg((best.above?'☀️ Über den Wolken':'🌤 Unter den Wolken – freie Sicht')+': '+esc(best.x.nm)+' (~'+rnd50(best.z)+' m)'+(till!=null?' · frei bis ca. '+new Date(S.T[till]).getHours()+':00':' · bleibt frei')+(from?'':' – tippe noch den Start an.'),6500)}finally{GO.busy=false}}
// Tagesplan: je Stunde, wo es wolkenfrei ist, welche Pisten dort liegen und wann man aufbrechen muss
async function wolkPlan(r){if(GO.busy)return;GO.busy=true;try{const t=S.loaded?S.t:(S.now||0);if(!wolkAt(r,t)){msg('Wolkendaten für '+esc(r.n)+' laden noch.',3000);return}
 if(popup)popup.remove();if(PHONE())sheet(false);const from=goFrom(r),ref=from||[r.lon,r.lat];const L=(await goPistes(r,ref)).filter(x=>!x.ofp);
 const [lo,hi]=wolkRange(r),d0=new Date(S.T[t]);let i0=t;while(i0>0&&new Date(S.T[i0-1]).toDateString()===d0.toDateString()&&new Date(S.T[i0-1]).getHours()>=8)i0--;
 const H=[];for(let k=Math.max(t,i0);k<S.T.length;k++){const d=new Date(S.T[k]);if(d.toDateString()!==d0.toDateString()||d.getHours()>16)break;if(d.getHours()<8)continue;
  const w=wolkAt(r,k);let z;   // Zone: all = überall frei, up = oben über den Wolken, dn = unten unter den Wolken, fog = alles in Wolken
  if(wkFree(w,hi)&&wkFree(w,lo)&&wkFree(w,(lo+hi)/2))z={k:'all'};else if(w.tp!=null&&w.tp+60<hi)z={k:'up',a:rnd50(w.tp+60),b:hi};else if(w.b-50>lo)z={k:'dn',a:lo,b:rnd50(w.b-50)};else z={k:'fog'};
  H.push({k,h:d.getHours(),z})}
 if(!H.length){msg('Für heute gibt es keine Skistunden mehr – morgen früh wieder.',3500);return}
 const G=[];for(const x of H){const g=G[G.length-1];if(g&&g.z.k===x.z.k&&Math.abs((g.z.a||0)-(x.z.a||0))<=200&&Math.abs((g.z.b||0)-(x.z.b||0))<=200){g.h1=x.h;g.ks.push(x.k)}else G.push({z:x.z,h0:x.h,h1:x.h,ks:[x.k]})}
 const pick=g=>{if(g.z.k==='fog')return [];const ok=x=>g.ks.every(k=>wkFree(wolkAt(r,k),x.zt)&&wkFree(wolkAt(r,k),x.zb));let c=L.filter(ok);if(!c.length)c=L.filter(x=>g.ks.every(k=>wkFree(wolkAt(r,k),x.zt)));
  return c.sort((a,b)=>(b.len-a.len)).slice(0,3)};
 const hh=h=>String(h).padStart(2,'0')+':00';GO.plan=[];
 let html='<div class="pp wkPlan"><h3>🗓 Wolkenfrei-Plan · <span class="notr">'+esc(r.n)+'</span></h3><div class="m">Heute '+dtf.format(S.T[H[0].k]).replace(/,.*$/,'')+' · aktualisiert sich mit jeder neuen Vorhersage · Start: <span class="notr">'+(from?esc(goStartLbl(r)):'–')+'</span></div><ol class="wkL">';
 G.forEach((g,gi)=>{const P=pick(g),nx=G[gi+1],now=t>=g.ks[0]&&t<=g.ks[g.ks.length-1];
  const lab=g.z.k==='all'?'☀️ Überall freie Sicht':g.z.k==='up'?'☀️ Oben über den Wolken (ab ~'+g.z.a+' m)':g.z.k==='dn'?'🌤 Unten unter den Wolken (bis ~'+g.z.b+' m)':'☁️ Alles in den Wolken – Zeit für die Hütte 🍽';
  let go='';if(P.length){GO.plan.push(P[0]);go='<button class="btn" data-wpl="'+(GO.plan.length-1)+'" data-r="'+r.i+'">🧭 Hin</button>'}
  let leave='';if(nx&&g.z.k!=='fog'&&nx.z.k!==g.z.k&&nx.z.k!=='all'){const m=new Date(S.T[nx.ks[0]]);m.setMinutes(m.getMinutes()-25);leave='<div class="wkLeave">⏰ spätestens '+m.toLocaleTimeString(LOC||'de-DE',{hour:'2-digit',minute:'2-digit'})+' '+(nx.z.k==='up'?'nach oben fahren':nx.z.k==='dn'?'nach unten fahren':'zur Hütte oder ins Tal')+'</div>'}
  html+='<li class="'+(now?'now':'')+'"><div class="wkT">'+hh(g.h0)+'–'+hh(g.h1+1)+(now?' <b class="wkNow">jetzt</b>':'')+'</div><div class="wkB"><div>'+lab+'</div>'+(P.length?'<div class="m">'+P.map(x=>'<span class="notr">'+esc(x.nm)+'</span> <small>('+rnd50(x.zb)+'–'+rnd50(x.zt)+' m)</small>').join(' · ')+'</div>':'')+leave+'</div>'+go+'</li>'});
 html+='</ol><div class="m" style="font-size:11.5px">Wolken aus dem Wettermodell (Schätzung, ±200 m). Grob je Stunde – vor Ort immer selbst schauen.</div><div class="wkBtns"><button class="btn" data-go2="plan" data-r="'+r.i+'">↻ Neu berechnen</button><button class="btn" data-wk="z" data-r="'+r.i+'">🗺 Wolkenzone auf der Karte</button></div></div>';
 popup=new maplibregl.Popup({maxWidth:'340px',offset:10,className:'wkPP'}).setLngLat([r.lon,r.lat]).setHTML(html).addTo(map);GO.planR=r}finally{GO.busy=false}}
document.addEventListener('click',e=>{const b=e.target.closest('[data-wpl]');if(!b)return;const r=R[+b.dataset.r],x=GO.plan[+b.dataset.wpl];if(!r||!x)return;if(popup)popup.remove();const from=goFrom(r);
 if(from)RT.A={ll:from,label:goStartLbl(r)};rtSet('B',x.top,'🌤 '+x.nm+' (~'+rnd50(x.zt)+' m)');if(!from)msg('Tippe noch auf die Karte für den Start – oder unten auf 📍 Mein Standort.',4000)});
// Plan läuft mit: neue Vorhersage oder neue Stunde → offenen Plan neu rechnen
setInterval(()=>{if(GO.planR&&popup&&popup.isOpen&&popup.isOpen()&&popup.getElement()&&popup.getElement().querySelector('.wkPlan'))wolkPlan(GO.planR)},15*60e3);
