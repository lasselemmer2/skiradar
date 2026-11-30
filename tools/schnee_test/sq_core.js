// Kopie des Schneequalitäts-Kerns aus alpen-schneekarte.html (zwischen SQ-START und SQ-END) – nicht hier ändern
/*SQ-START*/
// ---------- Schneequalität auf der Piste (0–100 %) ----------
// Stündliche Simulation der Pistenoberfläche über die letzten 5 Tage je Höhe und Hangrichtung:
// Neuschnee (trocken/nass), Regen, Erwärmung durch Luft + Sonne auf den Hang (Sonnenstand, Sonnenscheindauer), Wiedergefrieren (hart/eisig),
// Wind, Präparieren in der Nacht (~21 Uhr), Abfahren tagsüber und Schneehöhe (Steine). Reine Funktionen – dieselben laufen im Rückblick-Test (tools/schnee_test).
function sunPos(ms,lat,lon){const n=ms/864e5+2440587.5-2451545,L=(280.46+.9856474*n)%360,g=(357.528+.9856003*n)*Math.PI/180,
 lam=(L+1.915*Math.sin(g)+.02*Math.sin(2*g))*Math.PI/180,eps=(23.439-4e-7*n)*Math.PI/180,dec=Math.asin(Math.sin(eps)*Math.sin(lam)),
 ra=Math.atan2(Math.cos(eps)*Math.sin(lam),Math.cos(lam)),gmst=(18.697374558+24.06570982441908*n)%24,ha=(gmst*15+lon)*Math.PI/180-ra,la=lat*Math.PI/180;
 const el=Math.asin(Math.sin(la)*Math.sin(dec)+Math.cos(la)*Math.cos(dec)*Math.cos(ha)),az=Math.atan2(Math.sin(ha),Math.cos(ha)*Math.sin(la)-Math.tan(dec)*Math.cos(la));
 return {el:el*180/Math.PI,az:(az*180/Math.PI+180+360)%360}}   // az: 0 = Nord, 90 = Ost, 180 = Süd
// direkte Sonne auf einen Hang (0..1, Kosinus des Einfallswinkels)
function sunOnSlope(sp,asp,slope){if(sp.el<=0)return 0;const e=sp.el*Math.PI/180,s=slope*Math.PI/180;return Math.max(0,Math.sin(e)*Math.cos(s)+Math.cos(e)*Math.sin(s)*Math.cos((sp.az-asp)*Math.PI/180))}
const SQ_LAB={pow:'Pulver',fresh:'griffig mit Neuschnee',heavy:'schwerer Neuschnee',wind:'windgepresst',grip:'griffig',firm:'fest / griffig',firn:'Firn (aufgefirnt)',soft:'weich',hard:'hart',ice:'eisig',slush:'sulzig',wet:'nass / schwer',rain:'Regen – nass',old:'älterer Pistenschnee',thin:'wenig Schnee'};
// H: {T:[ms],temp,pr,sun(s/h),gust}; i0..t Stunden; dz: Zielhöhe minus Höhe der Reihe (m); asp/slope in Grad
function sqRun(H,i0,t,dz,lat,lon,asp,slope,SP){let fresh=0,heavy=0,wet=0,hard=.25,ice=0,rainIce=0,wind=0,sinceSnow=200,lastM=0,lift=0,rainNow=false,Tz=null;
 for(let i=i0;i<=t;i++){const T=H.temp[i];if(T==null)continue;Tz=T-.0065*dz;const P=H.pr[i]||0,su=H.sun[i]!=null?Math.min(1,H.sun[i]/3600):.3,g=H.gust[i]||0;
  const sp=SP?SP[i]:sunPos(H.T[i]+1800e3,lat,lon),E=sunOnSlope(sp,asp,slope)*su,hr=new Date(H.T[i]).getHours();
  const snow=Tz<.8?P*(Tz<-8?1.5:Tz<-3?1.25:Tz<-1?1:.8):0,rain=Tz>=.8?P:0;rainNow=rain>.2;
  if(snow>.1){fresh+=snow;if(Tz>-1.5)heavy+=snow;const c=Math.max(0,1-snow/5);hard*=c;ice*=c;rainIce*=c;wet*=Math.max(.3,c);sinceSnow=0;if(g>60)wind=Math.min(1,wind+.08*snow)}else sinceSnow++;
  if(rain>.1){wet=Math.min(1,wet+.25+.3*rain);rainIce=1;fresh*=.6;heavy=Math.min(heavy,fresh)}
  const m=Tz+5*E-1;lastM=m;   // Schmelzpotenzial: Luft + Sonne auf den Hang
  if(m>0){wet=Math.min(1,wet+.05*m);const k=Math.max(.6,1-.05*m);fresh*=k;heavy=Math.min(fresh,heavy+fresh*(1-k))}
  else{const f=Math.min(1,-m/4);if(wet>0){hard=Math.min(1,hard+wet*.45*f);ice=Math.min(1,ice+wet*f*(.12+.5*rainIce))}wet=Math.max(0,wet-wet*.35*f-.01)}
  if(!snow&&g>60&&fresh>0)wind=Math.min(1,wind+.03);
  fresh*=.99;heavy*=.99;wind*=.995;
  if(hr>=9&&hr<=16){lift++;fresh*=.9;heavy*=.9}   // tagsüber wird abgefahren
  if(hr===21){hard=hard*.45+wet*.4;ice*=.35;rainIce*=.5;wet*=.6;wind*=.3;lift=0}   // Pistenraupe
  if(hr===8)lift=0}
 return {fresh,heavy,wet,hard,ice,wind,sinceSnow,m:lastM,lift,rainNow,T:Tz}}
function sqScore(st,dep){if(!st)return null;let q,k;const {fresh,heavy,wet,hard,ice,wind,sinceSnow,m,lift,rainNow,T}=st;
 if(rainNow){q=22;k='rain'}
 else if(fresh>=7){if(heavy>fresh*.6){q=58;k='heavy'}else if(wind>.5){q=66;k='wind'}else{q=Math.min(98,88+(fresh-7)/2);k='pow'}}
 else if(fresh>=2.5&&heavy<fresh*.6){q=84;k='fresh'}
 else if(wet>.75){q=T>4?44:36;k=T>4?'slush':'wet'}
 else if(wet>.22&&hard>.3){q=80;k='firn'}
 else if(wet>.22){q=62;k='soft'}
 else if(ice>.55){q=30;k='ice'}
 else if(hard+ice*.5>.6){q=50;k='hard'}
 else if(hard>.32){q=68;k='firm'}
 else{q=sinceSnow>300?70:78;k=sinceSnow>300?'old':'grip'}
 if(k!=='firn'&&k!=='pow')q-=Math.min(10,lift*1.3);   // Nachmittags abgefahren
 let cap=100;if(dep!=null&&isFinite(dep)){if(dep<10){cap=12;k='thin'}else if(dep<25)cap=38;else if(dep<45)cap=68;else if(dep<70)cap=88}
 return {q:Math.round(Math.max(0,Math.min(cap,q))),k,lab:SQ_LAB[k]}}
/*SQ-END*/
