// ======================= Schnell hin: beste Piste, Powder, über den Wolken – mit Lawinengefahr am Ziel =======================
function goFrom(r){return ME.fix&&rtHv([ME.fix.lon,ME.fix.lat],[r.lon,r.lat])<15000?[ME.fix.lon,ME.fix.lat]:null}
function goBlock(r){if(!r||r.pt)return '';return '<div class="goRow"><span class="m">🎯 Bring mich hin:</span><span class="goBtns"><button class="btn" data-go2="best" data-r="'+r.i+'">⛷ Beste Piste</button><button class="btn" data-go2="pow" data-r="'+r.i+'">❄️ Powder</button><button class="btn" data-go2="sun" data-r="'+r.i+'">☀️ Über den Wolken</button></span></div>'}
// Lawinengefahr genau an einem Punkt (offizieller Lagebericht der Region, Höhe & Hangrichtung des Punkts)
async function aviPoint(ll,z,sl){try{await lawLoad()}catch(e){}if(!LAW.d)return null;const t=S.loaded?S.t:(S.now||0),ms=S.T[t]||Date.now();
 const reg=lawReg(ll[1],ll[0]);if(reg==null||reg<0)return null;const x=lawDay(reg,ms);if(!x)return {none:1};
 if(z==null||!isFinite(z))z=absElev(ll);if(z==null||!isFinite(z))return null;
 const k=sl?Math.round(sl.asp/45)%8:null,lv=k!=null?(lawAsp(x.b,z,k,ms)||lawLvZ(x.b,z,ms)[0]):lawLvZ(x.b,z,ms)[0];
 const pr=[...new Set(lawProbs(x.b,z,ms).filter(lawReal).map(p=>LAW_PR[p[0]]||p[0]))];return {lv,z,sl,k,pr,reg:LAW.d.ids[reg]}}
function aviPointHTML(a){if(!a)return '';if(a.none)return '<div class="goAvi">⚠️ Für diesen Ort gibt es gerade keinen Lawinenlagebericht. Abseits der Piste nur mit Ausrüstung und Erfahrung.</div>';
 const steep=a.sl&&a.sl.sl>=30;
 return '<div class="goAvi" style="border-left-color:'+(AVA_COL[a.lv]||'#55606e')+'"><div><b>⚠️ Lawinengefahr am Ziel</b> '+avaBadge(a.lv)+'</div><div class="m">'+Math.round(a.z).toLocaleString(LOC||'de-DE')+' m'+(a.k!=null?' · '+ASP8(a.sl.asp)+'-Hang':'')+(a.sl?' · '+Math.round(a.sl.sl)+'°':'')+(steep?' · <b style="color:#ff9f43">steil (≥ 30°)</b>':'')+'</div>'
  +(a.pr.length?'<div class="m">Lawinenprobleme: '+a.pr.join(', ')+'</div>':'')+'<div class="m" style="font-size:11.5px">Aus dem offiziellen Lagebericht. Abseits der Piste nur mit LVS-Gerät, Schaufel, Sonde – und Erfahrung.</div></div>'}
// Kandidaten im Gebiet bewerten: Schneequalität (Modell wie „Schneequalität“) + Weg dorthin
async function goPick(r,mode){if(GO.busy)return;GO.busy=true;try{
 const t=S.loaded?S.t:(S.now||0),h=r.h;if(!h||!h.temp){msg('Wetterdaten für '+esc(r.n)+' laden noch – gleich nochmal versuchen.',3500);return}
 if(popup)popup.remove();if(PHONE())sheet(false);const from=goFrom(r),ref=from||[r.lon,r.lat];
 msg('🔎 Suche '+(mode==='pow'?'die beste Powder-Lage':'die beste Piste')+' …',2500);
 map.stop();map.flyTo({center:ref,zoom:13,pitch:50,duration:1400,essential:true});
 for(let k=0;k<24;k++){if([...PI.feat.values()].some(f=>f.properties.k==='p'&&rtHv(f.geometry.coordinates[0],ref)<6000))break;await new Promise(z=>setTimeout(z,400))}
 await terPrep([ref[0]-.09,ref[1]-.065,ref[0]+.09,ref[1]+.065],12);
 const H={T:S.T,temp:h.temp,pr:h.pr,sun:h.sun,gust:h.gust},zRef=lvlEl(r),dep=val(r,t,'depth'),i0=Math.max(0,t-120);
 if(!h.sp)h.sp=S.T.map(ms=>sunPos(ms+1800e3,r.lat,r.lon));
 const C=[];for(const f of PI.feat.values()){const p=f.properties;if(p.k!=='p')continue;const c=f.geometry.coordinates;if(!c||c.length<3)continue;
  if(mode==='best'&&p.d==='freeride')continue;
  // oberes Drittel der Abfahrt (dort ist der Schnee meist am besten) – Richtung über die Höhe bestimmen
  const zA=terAt(c[0][0],c[0][1],12),zB=terAt(c[c.length-1][0],c[c.length-1][1],12);const up=isFinite(zA)&&isFinite(zB)&&zB>zA;
  const m=c[up?Math.floor(c.length*.75):Math.floor(c.length*.25)],d=rtHv(ref,m);if(d>7000)continue;
  const z=terAt(m[0],m[1],12),sl=terSlope(m[0],m[1],12);if(!isFinite(z)||!sl)continue;C.push({f,p,m,d,z,sl})}
 C.sort((a,b)=>a.d-b.d);const cand=C.slice(0,140);if(!cand.length){msg('Keine Pisten in der Nähe gefunden.',3000);return}
 let best=null;for(const x of cand){const zf=Math.max(.25,Math.min(1.5,1+(x.z-zRef)/1500));
  const sc=sqScore(sqRun(H,i0,t,x.z-zRef,x.m[1],x.m[0],x.sl.asp,Math.max(5,x.sl.sl),h.sp),dep!=null&&isFinite(dep)?dep*zf:null);if(!sc)continue;x.sc=sc;
  x.score=mode==='pow'?(sc.k==='pow'?45:sc.k==='fresh'?30:sc.k==='heavy'?8:sc.k==='wind'?4:0)+sc.q*.5+(x.sl.sl>=22&&x.sl.sl<=38?10:0)+(x.p.d==='freeride'||x.p.d==='expert'||x.p.d==='advanced'?6:0)-x.d/1000*1.5
   :sc.q-x.d/1000*2.5;
  if(!best||x.score>best.score)best=x}
 if(!best){msg('Für dieses Gebiet fehlen gerade Schneedaten.',3000);return}
 const nm=pName(best.p.n,best.p.ref,'Piste')||(best.p.d==='freeride'?'Skiroute':'Piste');GO.pick={ll:best.m,label:(mode==='pow'?'❄️ ':'⛷ ')+nm};
 const off=mode==='pow'||best.p.d==='freeride'||best.sl.sl>=30,av=off?await aviPoint(best.m,best.z,best.sl):null;
 const html='<div class="pp"><h3>'+(mode==='pow'?'❄️ Beste Powder-Lage':'⛷ Beste Piste')+'</h3><div><b class="notr">'+esc(nm)+'</b></div>'
  +'<div class="m">Schnee: <b style="color:'+SQ_COL(best.sc.q)+'">'+best.sc.q+' %</b> · '+(SQ_LAB[best.sc.k]||'')+' · '+Math.round(best.z).toLocaleString(LOC||'de-DE')+' m · '+ASP8(best.sl.asp)+'-Hang '+Math.round(best.sl.sl)+'°'+(from?' · '+rtFmtD(best.d)+' entfernt':'')+'</div>'
  +aviPointHTML(av)+'<div class="wkBtns"><button class="btn on" id="goRoute">🧭 '+(from?'Route von meinem Standort':'Route hierher')+'</button></div></div>';
 map.flyTo({center:best.m,zoom:14.2,pitch:55,duration:1500,essential:true});
 map.once('moveend',()=>{popup=new maplibregl.Popup({maxWidth:'300px',offset:12}).setLngLat(best.m).setHTML(html).addTo(map);
  const b=document.getElementById('goRoute');if(b)b.onclick=()=>{popup.remove();if(from)RT.A={ll:from,label:'📍 Mein Standort'};rtSet('B',GO.pick.ll,GO.pick.label);if(!from)msg('Tippe auf die Karte für den Start – oder unten auf 📍 Mein Standort.',4000)}})
}finally{GO.busy=false}}
const GO={busy:false,pick:null};
document.addEventListener('click',e=>{const b=e.target.closest('[data-go2]');if(!b)return;const r=R[+b.dataset.r];if(!r)return;const m=b.dataset.go2;if(m==='sun')wolkGo(r);else goPick(r,m)});
// Ziel der Route: abseits der Piste oder steil → Lawinengefahr direkt im Routenfenster
async function rtAviUpd(){const B=RT.B;RT.aviH='';const el=$('rtAvi');if(el)el.innerHTML='';if(!B)return;
 let dp=1e9;for(const f of PI.feat.values()){if(f.properties.k!=='p'&&f.properties.k!=='l')continue;if(f.properties.d==='freeride')continue;const c=f.geometry.coordinates;for(let i=0;i<c.length;i++){const d=rtHv(B.ll,c[i]);if(d<dp)dp=d}}
 await terPrep([B.ll[0]-.01,B.ll[1]-.008,B.ll[0]+.01,B.ll[1]+.008],12);const z=terAt(B.ll[0],B.ll[1],12),sl=terSlope(B.ll[0],B.ll[1],12);
 if(!(dp>80||(sl&&sl.sl>=28)||RT.tour||RT.free))return;const a=await aviPoint(B.ll,z,sl);if(RT.B!==B)return;RT.aviH=aviPointHTML(a);const e2=$('rtAvi');if(e2)e2.innerHTML=RT.aviH}
// Lawinengefahr an beliebiger Stelle (Langdrücken-Menü)
async function aviHere(ll){await terPrep([ll[0]-.01,ll[1]-.008,ll[0]+.01,ll[1]+.008],12);const z=terAt(ll[0],ll[1],12),sl=terSlope(ll[0],ll[1],12),a=await aviPoint(ll,z,sl);
 if(popup)popup.remove();popup=new maplibregl.Popup({maxWidth:'300px',offset:8}).setLngLat(ll).setHTML('<div class="pp">'+(a?aviPointHTML(a).replace('Lawinengefahr am Ziel','Lawinengefahr hier'):'<div class="m">Hier gibt es keinen Lawinenlagebericht.</div>')+'</div>').addTo(map)}

// ======================= Ziel mit Freunden teilen: Ankunftszeit live, Weg auf der Karte =======================
// Wer seine Position teilt, kann sein Routen-Ziel teilen. Freunde in der Nähe bekommen eine Mitteilung,
// alle Freunde sehen den restlichen Weg und die Ankunftszeit – die wird laufend aus dem echten Tempo neu berechnet.
function frRouteGeo(){const L=[];for(const st of RT.steps)for(const c of st.coords){const l=L[L.length-1];if(!l||rtHv(l,c)>25)L.push(c)}return L}
function frEncode(L){let o='',pa=0,po=0;const e=v=>{v=v<0?~(v<<1):v<<1;while(v>=32){o+=String.fromCharCode((32|(v&31))+63);v>>=5}o+=String.fromCharCode(v+63)};for(const [lo,la] of L){const a=Math.round(la*1e5),b=Math.round(lo*1e5);e(a-pa);e(b-po);pa=a;po=b}return o}
async function frDestToggle(){if(!FR.tok)return;try{
 if(FR.dest){await frApi('DELETE','/v1/dest');FR.dest=null;msg('Ziel wird nicht mehr geteilt.',2500);rtUI();return}
 const sm=FR.me&&FR.me.share.mode,act=sm==='always'||(sm==='today'&&FR.me.share.until>Date.now());
 if(!act){msg('Teile zuerst deinen Standort (Freunde → „Heute“), dann sehen Freunde auch dein Ziel.',5000);return}
 if(!RT.B||!RT.steps.length){msg('Erst eine Route berechnen.',3000);return}
 const L=frRouteGeo(),sec=Math.round(RT.sec||0);
 FR.dest=await frApi('PUT','/v1/dest',{lat:RT.B.ll[1],lon:RT.B.ll[0],name:String(RT.B.label||'').replace(/^[^\p{L}\p{N}]+/u,'').slice(0,60),sec,route:frEncode(L)});
 msg('📣 Ziel geteilt – Freunde sehen deinen Weg und wann du ankommst.',4000);rtUI()}catch(e){msg('⚠ '+frEsc(e.message),4000)}}
// beim Ankommen oder Beenden der Route das geteilte Ziel wieder entfernen
function frDestEnd(){if(FR.dest){FR.dest=null;frApi('DELETE','/v1/dest').catch(()=>{})}}
// Ankunftszeit eines Freundes: geplantes Tempo, nach den ersten Metern gemischt mit seinem echten Tempo
function frEta(f){const D=f.dest;if(!D||!D.route)return null;const L=D._L||(D._L=frDecode(D.route));if(L.length<2)return null;
 if(!D._cum){D._cum=[0];for(let i=1;i<L.length;i++)D._cum.push(D._cum[i-1]+rtHv(L[i-1],L[i]))}
 const tot=D._cum[D._cum.length-1]||1,me=f.lat!=null?[f.lon,f.lat]:null;let bi=0,bd=1e9;if(me)L.forEach((c,i)=>{const d=rtHv(me,c);if(d<bd){bd=d;bi=i}});
 const rest=tot-D._cum[bi],done=tot-rest,el=(Date.now()-D.start)/1000,plan=(D.sec||tot/6)/tot;
 let pace=plan;if(done>250&&el>90)pace=Math.min(plan*3,Math.max(plan*.35,.5*plan+.5*(el/done)));
 if(me&&rtHv(me,L[L.length-1])<70)return {arr:true,rest:0,L,bi};return {t:Date.now()+rest*pace*1000,rest,L,bi}}
const FR_DEST={mk:new Map()};
function frDestDraw(){if(!map.getSource('frDest')){map.addSource('frDest',{type:'geojson',data:{type:'FeatureCollection',features:[]}});
  map.addLayer({id:'frDest-l',type:'line',source:'frDest',paint:{'line-color':['get','c'],'line-width':4,'line-opacity':.9,'line-dasharray':[1.2,1.2]},layout:{'line-cap':'round','line-join':'round'}})}
 const feats=[],seen=new Set();
 for(const f of FR.live){if(!f.dest||f.lat==null||!frInGrp(f.id))continue;const e=frEta(f);if(!e)continue;seen.add(f.id);
  if(!e.arr)feats.push({type:'Feature',properties:{c:frCol(f.id)},geometry:{type:'LineString',coordinates:[[f.lon,f.lat],...e.L.slice(e.bi+1)]}});
  const tt=e.arr?frT('angekommen'):'~'+new Date(e.t).toLocaleTimeString(LOC||'de-DE',{hour:'2-digit',minute:'2-digit'});
  let m=FR_DEST.mk.get(f.id);const html='<span class="frDF">🏁</span><span class="frDT"><b class="notr">'+frEsc(frFirst(f.name))+'</b> → <span class="notr">'+frEsc(f.dest.name||'')+'</span><br>'+tt+'</span>';
  if(!m){const el=document.createElement('div');el.className='frDest';m=new maplibregl.Marker({element:el,anchor:'bottom'}).setLngLat([f.dest.lon,f.dest.lat]).addTo(map);FR_DEST.mk.set(f.id,m)}
  else m.setLngLat([f.dest.lon,f.dest.lat]);const el=m.getElement();if(el.__h!==html){el.innerHTML=html;el.__h=html}el.style.setProperty('--c',frCol(f.id))}
 for(const [id,m] of FR_DEST.mk)if(!seen.has(id)){m.remove();FR_DEST.mk.delete(id)}
 map.getSource('frDest').setData({type:'FeatureCollection',features:feats})}
