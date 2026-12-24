/* HiveMind simple view: the core every page and section builds on (the
   demo's API.md documents each function). It needs util.js first (E, dict,
   root). Every memory string goes through E() (or md(), inl(), UI.text())
   before it reaches the page. One request leaves this page: UI.post, a POST
   back to the server that sent it. */
var UI={D:DATA,write:DATA.write||'',T0:Date.now(),sections:[],counts:dict(),on:dict(),keys:[],route:null};

/* ---------- events between parts ---------- */
UI.listen=function(name,fn){(UI.on[name]||(UI.on[name]=[])).push(fn);
  return function(){var a=UI.on[name]||[],k=a.indexOf(fn);if(k>=0)a.splice(k,1);};};
UI.emit=function(name,data){(UI.on[name]||[]).slice().forEach(function(fn){try{fn(data);}catch(err){setTimeout(function(){throw err;});}});};

/* ---------- words for numbers and dates ---------- */
UI.MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
UI.MONTH=['January','February','March','April','May','June','July','August','September','October','November','December'];
UI.WD=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
UI.year=new Date(UI.T0).getFullYear();
UI.n=function(x){return (+x||0).toLocaleString('en-US');};
UI.pl=function(x,one,many){return UI.n(x)+' '+(+x===1?one:(many||one+'s'));};
UI.date=function(ts){if(ts==null||ts==='')return null;var d=ts instanceof Date?ts:new Date(ts);return isNaN(d.getTime())?null:d;};
UI.day0=function(d){var x=new Date(d);x.setHours(0,0,0,0);return x;};
UI.days=function(a,b){return Math.round((UI.day0(a)-UI.day0(b))/864e5);};
UI.time=function(ts){var d=UI.date(ts);if(!d)return '';var h=d.getHours(),m=d.getMinutes();
  return ((h%12)||12)+':'+(m<10?'0':'')+m+'\u202f'+(h<12?'am':'pm');};
UI.short=function(ts){var d=UI.date(ts);return d?d.getDate()+' '+UI.MON[d.getMonth()]+' '+d.getFullYear():'';};
UI.dm=function(ts){var d=UI.date(ts);return d?d.getDate()+' '+UI.MON[d.getMonth()]+(d.getFullYear()!==UI.year?' '+d.getFullYear():''):'';};
UI.long=function(ts){var d=UI.date(ts);return d?d.getDate()+' '+UI.MONTH[d.getMonth()]+' '+d.getFullYear():'';};
UI.full=function(ts){var d=UI.date(ts);return d?UI.WD[d.getDay()]+' '+d.getDate()+' '+UI.MONTH[d.getMonth()]+' '+d.getFullYear()+', '+UI.time(d):'';};
/* "just now", "25 minutes ago", "2 hours ago", "yesterday", "3 days ago", then "12 Dec 2026" */
UI.rel=function(ts){var d=UI.date(ts);if(!d)return 'never';var s=(UI.T0-d)/1000,dd=UI.days(UI.T0,d);
  if(s<45)return 'just now';
  if(s<3600){var m=Math.max(1,Math.round(s/60));return UI.pl(m,'minute')+' ago';}
  if(dd<=0){var h=Math.max(1,Math.round(s/3600));return UI.pl(h,'hour')+' ago';}
  if(dd===1)return 'yesterday';
  if(dd<7)return dd+' days ago';
  return UI.short(d);};
/* "Today, 4:06 pm", "Yesterday, 9:10 am", "Tuesday, 6:16 pm" (this week), else "12 Dec 2026" */
UI.stamp=function(ts){var d=UI.date(ts);if(!d)return '';var dd=UI.days(UI.T0,d);
  if(dd<=0)return 'Today, '+UI.time(d);if(dd===1)return 'Yesterday, '+UI.time(d);
  if(dd<7)return UI.WD[d.getDay()]+', '+UI.time(d);return UI.short(d);};
/* a <time> element: the words, the exact moment on hover and for software */
UI.when=function(ts,text){var d=UI.date(ts);if(!d)return '<span>'+E(text||'Never')+'</span>';
  return '<time datetime="'+E(d.toISOString())+'" title="'+E(UI.full(d))+'">'+E(text||UI.rel(d))+'</time>';};
/* a day heading: "Today", "Yesterday", "Monday 14 Dec" (the year when it is not this one) */
UI.dayHead=function(ts){var d=UI.date(ts);if(!d)return '';var n=UI.days(UI.T0,d);if(n===0)return 'Today';if(n===1)return 'Yesterday';
  return UI.WD[d.getDay()]+' '+d.getDate()+' '+UI.MON[d.getMonth()]+(d.getFullYear()!==UI.year?' '+d.getFullYear():'');};
/* how long between two moments: "1 hour 10 minutes" */
UI.dur=function(a,b){var x=UI.date(a),y=UI.date(b);var m=x&&y?Math.round(Math.abs(y-x)/6e4):0;if(m<1)return 'under a minute';
  if(m<60)return UI.pl(m,'minute');var h=Math.floor(m/60),r=m%60;if(h>=48)return UI.pl(Math.round(h/24),'day');return UI.pl(h,'hour')+(r?' '+UI.pl(r,'minute'):'');};
/* a quiet stretch: "5 days", "3 weeks", "2 months" */
UI.gap=function(ms){var h=ms/36e5;if(h<48)return UI.pl(Math.max(1,Math.round(h)),'hour');var d=Math.round(h/24);if(d<14)return UI.pl(d,'day');
  if(d<60)return UI.pl(Math.round(d/7),'week');return UI.pl(Math.round(d/30),'month');};
/* plain text cut at a word boundary with "…" (escape the result with E()) */
UI.cut=function(text,n){var s=String(text==null?'':text).replace(/\s+/g,' ').trim();n=n||120;if(s.length<=n)return s;
  var k=s.lastIndexOf(' ',n);if(k<n*0.6)k=n;return s.slice(0,k).replace(/[\s,.;:!?(\u2013\u2014-]+$/,'')+'\u2026';};
/* memory text for the page: escaped, and "#0003" becomes "Problem 3" (a link when the problem is known) */
UI.text=function(s,o){o=o||{};var h=E(s);
  h=h.replace(/(^|[^&\w#])#(\d{1,6})\b/g,function(m,pre,num){
    var id=num.length<4?('000'+num).slice(-4):num,word='Problem '+(+num);
    if(o.base)return pre+'<a href="'+E(o.base)+'#problems/'+id+'">'+word+'</a>';
    if(UI.issue(id))return pre+'<a href="#problems/'+id+'" data-ref="'+id+'">'+word+'</a>';
    return num.length===4?pre+word:m;});
  return o.br?h.replace(/\n/g,'<br/>'):h;};
UI.fileName=function(p){p=String(p||'').replace(/[\\/]+$/,'');var k=Math.max(p.lastIndexOf('/'),p.lastIndexOf('\\'));return k>=0?p.slice(k+1):p;};
UI.folderOf=function(p){p=String(p||'').replace(/[\\/]+$/,'');var k=Math.max(p.lastIndexOf('/'),p.lastIndexOf('\\'));return k>=0?p.slice(0,k):'';};

/* ---------- names for what is stored ---------- */
UI.GRADE={A:'Excellent',B:'Good',C:'Fair',D:'Basic',F:'Very little yet'};
UI.SOURCE={git_post_commit:'from a saved code change',churn_detector:'from file activity',ci_parser:'from a test run',
  git_post_merge:'from a merge',git_post_revert:'from an undo'};
UI.source=function(src){return src?(UI.SOURCE[src]||'added automatically'):'';};
UI.outcome=function(o){
  if(o==='failed')return {k:'failed',word:'Didn\u2019t work',mark:'failed',tone:'crit'};
  if(o==='worked')return {k:'worked',word:'Worked',mark:'worked',tone:'good'};
  if(o==='partial')return {k:'partial',word:'Partly worked',mark:'partial',tone:'warn'};
  return null;};
/* what kind of memory: {k, word, mark, tone, tag}; tag says where it came from */
UI.kind=function(ev){ev=ev||{};var t=ev.type,tag=ev.claude?'From Claude\u2019s own notes':ev.auto||ev.src?'Added automatically':'';
  if(t==='decision')return {k:t,word:'Decision',mark:ev.by?'dia-o':'dia',tone:'accent',tag:tag,replaced:!!ev.by};
  if(t==='note')return {k:t,word:'Note',mark:'dot',tone:'neutral',tag:tag};
  if(t==='hypothesis')return {k:t,word:'Unconfirmed idea',mark:'idea',tone:'neutral',tag:tag};
  if(t==='issue')return {k:t,word:'Problem',mark:'open',tone:'warn',tag:tag};
  if(t==='attempt'){var o=UI.outcome(ev.outcome);
    return {k:t,word:o?'Tried \u2014 '+o.word.charAt(0).toLowerCase()+o.word.slice(1):'Tried',mark:o?o.mark:'progress',tone:o?o.tone:'neutral',tag:tag};}
  if(t==='fix')return {k:t,word:'Resolved',mark:'resolved',tone:'good',tag:tag};
  return {k:t||'',word:'Memory',mark:'dot',tone:'neutral',tag:tag};};
/* how a project (home row, project DATA or chat) was left: {k, word, mark, tone} */
UI.state=function(r){r=r||{};var n=r.counts?r.counts.events:r.events,end=r.session&&r.session.end_type;
  if(!n)return {k:'new',word:'New',mark:'new',tone:'neutral'};
  var last=UI.date(r.last_ts),days=(UI.T0-(last?last.getTime():0))/864e5;
  if(days>60)return {k:'quiet',word:'Quiet for '+UI.pl(Math.round(days/30),'month'),mark:'quiet',tone:'neutral'};
  if(end==='issue'||end==='attempt')return {k:'problem',word:'Problem in progress',mark:'open',tone:'warn'};
  if(end==='fix')return {k:'fixed',word:'Ended on a fix',mark:'resolved',tone:'good'};
  return {k:'active',word:'In progress',mark:'progress',tone:'accent'};};
/* memory strength from DATA.score, a home row ({grade}) or a letter */
UI.strength=function(sc){var g,v=null;
  if(sc&&typeof sc==='object'){g=sc.grade;v=sc.score!=null?+sc.score:null;}else g=sc;
  g=String(g||'F').toUpperCase().charAt(0);if(!UI.GRADE[g])g='F';
  var seg={A:5,B:4,C:3,D:2,F:1}[g];if(v===0)seg=0;
  return {grade:g,word:UI.GRADE[g],score:v,segments:seg,text:UI.GRADE[g]+(v!=null?' \u00b7 '+Math.round(v)+' of 100':'')};};

/* ---------- icons: inline SVG on a 24 grid, stroke = currentColor ---------- */
UI.P={
  overview:'<rect x="3.5" y="3.5" width="17" height="17" rx="3"/><path d="M3.5 9.5h17M10 9.5v11"/>',
  decisions:'<path d="M6.5 3.5h7l4 4V19a1.5 1.5 0 0 1-1.5 1.5H6.5A1.5 1.5 0 0 1 5 19V5a1.5 1.5 0 0 1 1.5-1.5z"/><path d="M13.5 3.5v4h4M8.5 12.5h7M8.5 16h5"/>',
  problems:'<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5.2M12 16.3v.2"/>',
  plan:'<path d="M10 6.5h10M10 12h10M10 17.5h10"/><path d="m3.8 6.4 1.4 1.4L7.8 5.2M3.8 11.9l1.4 1.4 2.6-2.6M3.8 17.4l1.4 1.4 2.6-2.6"/>',
  history:'<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6l-2.5 2.5"/><path d="M3.5 4v4.5H8"/><path d="M12 7.5V12l3 2"/>',
  files:'<path d="M3.5 7a2 2 0 0 1 2-2h3.8l2 2.4h7.2a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
  code:'<circle cx="12" cy="12" r="3.2"/><path d="M3 12h5.8M15.2 12H21"/>',
  tidy:'<path d="M11 3.5 12.9 9l5.6 1.9-5.6 1.9L11 18.5l-1.9-5.7-5.6-1.9L9.1 9z"/><path d="M18.5 3v3.6M16.7 4.8h3.6"/>',
  search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
  home:'<path d="M3.5 10.5 12 3.8l8.5 6.7"/><path d="M5.5 9.2V19a1.5 1.5 0 0 0 1.5 1.5h3V15h4v5.5h3a1.5 1.5 0 0 0 1.5-1.5V9.2"/>',
  hex:'<path d="M12 3.5 19.4 7.75v8.5L12 20.5l-7.4-4.25v-8.5z"/>',
  chat:'<path d="M20.5 11.6a8 8 0 0 1-11.7 7.1L4 20l1.3-4.3a8 8 0 1 1 15.2-4.1z"/>',
  sun:'<circle cx="12" cy="12" r="3.8"/><path d="M12 2.8v1.9M12 19.3v1.9M5.5 5.5l1.3 1.3M17.2 17.2l1.3 1.3M2.8 12h1.9M19.3 12h1.9M5.5 18.5l1.3-1.3M17.2 6.8l1.3-1.3"/>',
  moon:'<path d="M19.5 14.6A7.8 7.8 0 0 1 9.4 4.5a7.8 7.8 0 1 0 10.1 10.1z"/>',
  monitor:'<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M8.5 20h7M12 16.5V20"/>',
  keyboard:'<rect x="2.5" y="6" width="19" height="12" rx="2.2"/><path d="M6.5 10h.01M10 10h.01M14 10h.01M17.5 10h.01M8 14.2h8"/>',
  dev:'<path d="m8.5 7.5-4.5 4.5 4.5 4.5M15.5 7.5 20 12l-4.5 4.5"/>',
  lock:'<rect x="5" y="10.5" width="14" height="10" rx="2.2"/><path d="M8.5 10.5V7.8a3.5 3.5 0 0 1 7 0v2.7"/>',
  shield:'<path d="M12 3.5 19 6v5.5c0 4.3-2.9 7.6-7 9-4.1-1.4-7-4.7-7-9V6z"/>',
  refresh:'<path d="M20 12a8 8 0 0 1-14.3 4.9M4 12a8 8 0 0 1 14.3-4.9"/><path d="M18.6 3.5v3.7h-3.7M5.4 20.5v-3.7h3.7"/>',
  plus:'<path d="M12 5.5v13M5.5 12h13"/>',
  minus:'<path d="M5.5 12h13"/>',
  edit:'<path d="M4.5 19.5h3.8L19 8.8a2.7 2.7 0 0 0-3.8-3.8L4.5 15.7z"/><path d="m13.8 6.4 3.8 3.8"/>',
  trash:'<path d="M4.5 7h15M10 11v6M14 11v6M6.5 7l.9 11.6A2 2 0 0 0 9.4 20.5h5.2a2 2 0 0 0 2-1.9L17.5 7M9.5 7V4.5h5V7"/>',
  right:'<path d="m9.5 6 6 6-6 6"/>',
  left:'<path d="m14.5 6-6 6 6 6"/>',
  down:'<path d="m6 9.5 6 6 6-6"/>',
  up:'<path d="m6 14.5 6-6 6 6"/>',
  arrow:'<path d="M5 12h13.5M13 6.5l5.5 5.5-5.5 5.5"/>',
  back:'<path d="M19 12H5.5M11 6.5 5.5 12l5.5 5.5"/>',
  check:'<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  x:'<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  menu:'<path d="M4 7h16M4 12h16M4 17h16"/>',
  clock:'<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  calendar:'<rect x="3.5" y="5" width="17" height="15.5" rx="2.2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  strength:'<path d="M5 19.5v-4M10 19.5v-8M15 19.5V8M20 19.5V4.5"/>',
  status:'<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor" stroke="none"/>',
  folder:'<path d="M3.5 7a2 2 0 0 1 2-2h3.8l2 2.4h7.2a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
  file:'<path d="M7 3.5h6.5l4 4V19a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5z"/><path d="M13.5 3.5v4h4"/>',
  commit:'<circle cx="12" cy="12" r="3.2"/><path d="M3 12h5.8M15.2 12H21"/>',
  branch:'<circle cx="6.5" cy="5.5" r="2.3"/><circle cx="6.5" cy="18.5" r="2.3"/><circle cx="17.5" cy="7.5" r="2.3"/><path d="M6.5 7.8v8.4M17.5 9.8c0 4.2-6 3.4-10.2 6.6"/>',
  merge:'<circle cx="6.5" cy="5.5" r="2.3"/><circle cx="6.5" cy="18.5" r="2.3"/><circle cx="17.5" cy="14" r="2.3"/><path d="M6.5 7.8v8.4M6.5 7.8c0 4.5 4.3 6.2 8.7 6.2"/>',
  tag:'<path d="M3.5 12.3V5a1.5 1.5 0 0 1 1.5-1.5h7.3l8.2 8.2-8.8 8.8z"/><circle cx="8.3" cy="8.3" r="1.4"/>',
  sparkles:'<path d="M10 4.5 11.6 9l4.4 1.6-4.4 1.6L10 16.7l-1.6-4.5L4 10.6 8.4 9z"/><path d="M17.5 3.5v3.5M15.8 5.2h3.5M17 14.5v4M15 16.5h4"/>',
  book:'<path d="M4.5 5.5A1.5 1.5 0 0 1 6 4h4.5A1.5 1.5 0 0 1 12 5.5V20a2 2 0 0 0-2-2H4.5z"/><path d="M19.5 5.5A1.5 1.5 0 0 0 18 4h-4.5A1.5 1.5 0 0 0 12 5.5V20a2 2 0 0 1 2-2h5.5z"/>',
  flag:'<path d="M5.5 21V4.5"/><path d="M5.5 4.5h11l-2 4 2 4h-11"/>',
  list:'<path d="M9 6.5h11M9 12h11M9 17.5h11"/><path d="M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01"/>',
  copy:'<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/>',
  move:'<path d="M13.5 4.5h4.5a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5h-4.5"/><path d="M4 12h11M11 8l4 4-4 4"/>',
  layers:'<path d="m12 3.5 8.5 4.6-8.5 4.6-8.5-4.6z"/><path d="m3.5 12.4 8.5 4.6 8.5-4.6"/><path d="m3.5 16.5 8.5 4.6 8.5-4.6"/>',
  idea:'<path d="M9.5 18h5M10.5 21h3M12 3.5a5.8 5.8 0 0 0-3.4 10.5c.6.5.9 1.1.9 1.9v.1h5v-.1c0-.8.3-1.4.9-1.9A5.8 5.8 0 0 0 12 3.5z"/>',
  info:'<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.2"/>',
  warn:'<path d="M12 4 21 19.5H3z"/><path d="M12 10v4.2M12 16.8v.2"/>',
  help:'<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.3a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.2-2.4 3.6M12 16.6v.2"/>',
  eye:'<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  user:'<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>',
  auto:'<path d="M13.5 3 5.5 13.5h6l-1 7.5 8-10.5h-6z"/>'
};
UI.ALIAS={close:'x',lightbulb:'idea',chevron:'right','chevron-right':'right','chevron-left':'left','chevron-down':'down','chevron-up':'up',
  decision:'decisions',note:'decisions',problem:'problems',issue:'problems',timeline:'history',map:'files',git:'code',review:'tidy',
  alert:'warn',settings:'monitor',question:'help',pencil:'edit',remove:'trash'};
/* status marks: shape AND colour (16 grid), always next to a word */
UI.ST={
  resolved:'<circle cx="8" cy="8" r="7" fill="var(--good)"/><path d="m5.1 8.3 1.9 1.9 3.9-4.1" fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
  open:'<circle cx="8" cy="8" r="7" fill="var(--warn)"/><path d="M8 4.5v4.1" stroke="var(--warn-ink)" stroke-width="1.8" stroke-linecap="round"/><circle cx="8" cy="11.2" r="1.05" fill="var(--warn-ink)"/>',
  failed:'<circle cx="8" cy="8" r="7" fill="var(--crit)"/><path d="m5.7 5.7 4.6 4.6m0-4.6-4.6 4.6" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/>',
  partial:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--warn)" stroke-width="1.6"/><path d="M8 3.6a4.4 4.4 0 0 1 0 8.8z" fill="var(--warn)"/>',
  worked:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--good)" stroke-width="1.6"/><path d="m5.4 8.2 1.8 1.8 3.5-3.7" fill="none" stroke="var(--good)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
  progress:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--accent)" stroke-width="1.6"/><path d="M8 3.6a4.4 4.4 0 0 1 0 8.8z" fill="var(--accent)"/>',
  'new':'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-3)" stroke-width="1.6" stroke-dasharray="2.4 2.2"/>',
  quiet:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-3)" stroke-width="1.6"/><path d="M6.4 6v4M9.6 6v4" stroke="var(--ink-3)" stroke-width="1.6" stroke-linecap="round"/>',
  todo:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-3)" stroke-width="1.5"/>',
  issue:'<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--warn)" stroke-width="1.6"/><path d="M8 5.2v3.4" stroke="var(--warn-t)" stroke-width="1.7" stroke-linecap="round"/><circle cx="8" cy="10.9" r=".95" fill="var(--warn-t)"/>',
  dia:'<rect x="4.4" y="4.4" width="7.2" height="7.2" rx="1.5" transform="rotate(45 8 8)" fill="var(--accent)"/>',
  'dia-o':'<rect x="4.9" y="4.9" width="6.2" height="6.2" rx="1.3" transform="rotate(45 8 8)" fill="none" stroke="var(--ink-3)" stroke-width="1.5"/>',
  idea:'<rect x="4.6" y="4.6" width="6.8" height="6.8" rx="1.3" transform="rotate(45 8 8)" fill="none" stroke="var(--accent)" stroke-width="1.6" stroke-dasharray="2.6 1.8"/>',
  dot:'<circle cx="8" cy="8" r="3.2" fill="var(--ink-3)"/>'
};
UI.SIZE={14:'s14',16:'s16',18:'s18',20:'',24:'s24'};
/* UI.ic(name, 'extra classes' | {cls, size, label}) */
UI.ic=function(name,o){name=UI.ALIAS[name]||name;if(!UI.P[name]&&UI.ST[name])return UI.mark(name,typeof o==='string'?{cls:o}:o);
  o=typeof o==='string'?{cls:o}:(o||{});var cls='i'+(o.size&&UI.SIZE[o.size]?' '+UI.SIZE[o.size]:'')+(o.cls?' '+o.cls:'');
  return '<svg class="'+cls+'" viewBox="0 0 24 24"'+(o.label?' role="img" aria-label="'+E(o.label)+'"':' aria-hidden="true"')+' focusable="false">'+(UI.P[name]||'')+'</svg>';};
/* UI.mark(statusKey, label | {label, size}) */
UI.mark=function(k,o){o=typeof o==='string'?{label:o}:(o||{});
  return '<svg class="st'+(o.size?' s'+o.size:'')+(o.cls?' '+o.cls:'')+'" viewBox="0 0 16 16"'+(o.label?' role="img" aria-label="'+E(o.label)+'"':' aria-hidden="true"')+' focusable="false">'+(UI.ST[k]||UI.ST.todo)+'</svg>';};
/* the logo glyph again (the page's own logo is the brand link's): seven cells, no ids */
UI.logo=function(size){size=size||24;
  var C=[['c c1',21.196,7],['c c2',26.392,16],['c c3',21.196,25],['c c4',10.804,25],['c c5',5.608,16],['c c6',10.804,7],['core',16,16]];
  return '<svg class="mark" width="'+size+'" height="'+size+'" viewBox="0 0 32 32" aria-hidden="true" focusable="false">'+C.map(function(c){
    return '<path class="'+c[0]+'" d="M'+c[1]+' '+(c[2]-4.6).toFixed(1)+'l3.984 2.3v4.6L'+c[1]+' '+(c[2]+4.6).toFixed(1)+'l-3.984-2.3v-4.6z"/>';}).join('')+'</svg>';};
/* the hero's line-art: the logo's honey cell inside three rings of cells (A) */
UI.honeycomb=function(){var R=3,w=58.9,ring=['','','',''],q,r;
  for(q=-R;q<=R;q++)for(r=Math.max(-R,-q-R);r<=Math.min(R,-q+R);r++){
    var x=w*(q+r/2),y=51*r,k=Math.max(Math.abs(q),Math.abs(r),Math.abs(q+r));
    ring[k]+='M'+x.toFixed(1)+' '+(y-34).toFixed(1)+'l29.4 17v34l-29.4 17-29.4-17v-34z';}
  return '<svg class="comb" viewBox="-210 -170 420 340" aria-hidden="true" focusable="false">'+
    ring.map(function(d,k){return '<path class="r'+k+'" d="'+d+'"/>';}).reverse().join('')+'</svg>';};

/* ---------- small pieces of HTML ---------- */
UI.chip=function(tone,word,icon){return '<span class="chip'+(tone&&tone!=='neutral'?' chip-'+tone:'')+'">'+(icon?UI.ic(icon):'')+E(word)+'</span>';};
/* a status word: its mark, then the word in the status colour. st = {mark, word, tone} */
UI.sw=function(st,word){st=st||{};return '<span class="sw sw-'+(st.tone||'neutral')+'">'+UI.mark(st.mark)+E(word||st.word||'')+'</span>';};
UI.newDot=function(){return '<span class="newdot" aria-hidden="true"></span><span class="sr">New since your last visit</span>';};
/* {eyebrow, title, lead, muted, actions(html), icon} -> the page head with its h1 */
UI.head=function(o){o=o||{};
  return '<header class="page-h">'+(o.eyebrow?'<p class="eyebrow">'+(o.icon?UI.ic(o.icon):'')+E(o.eyebrow)+'</p>':'')+
    '<h1 class="title" tabindex="-1" data-focus-key="title">'+E(o.title||'')+'</h1>'+(o.lead?'<p class="lead'+(o.muted?' muted':'')+'">'+E(o.lead)+'</p>':'')+
    (o.actions?'<div class="page-a">'+o.actions+'</div>':'')+'</header>';};
/* {icon, title, text, actions(html), center} */
UI.empty=function(o){o=o||{};
  return '<div class="empty'+(o.center?' center':'')+'">'+(o.icon?'<span class="tile">'+UI.ic(o.icon)+'</span>':'')+
    (o.title?'<p class="empty-t">'+E(o.title)+'</p>':'')+(o.text?'<p class="empty-x">'+E(o.text)+'</p>':'')+
    (o.actions?'<div class="btns">'+o.actions+'</div>':'')+'</div>';};
/* [{icon, label, html, hidden}] -> a properties list */
UI.props=function(rows){return '<dl class="props">'+rows.filter(Boolean).map(function(rw){
  return '<div class="prop"'+(rw.hidden?' hidden':'')+'><dt>'+(rw.icon?UI.ic(rw.icon):'')+E(rw.label)+'</dt><dd>'+(rw.html||'')+'</dd></div>';}).join('')+'</dl>';};
/* {value, key, caption, href, mark, id} -> one stat tile (put several in <div class="stats">) */
UI.stat=function(o){var tag=o.href?'a':'div';
  return '<'+tag+' class="stat"'+(o.href?' href="'+E(o.href)+'"':'')+(o.id?' id="'+E(o.id)+'"':'')+'><span class="stat-v">'+(o.mark?UI.mark(o.mark,{size:20}):'')+
    '<span class="num-v">'+E(o.value)+'</span></span><span class="stat-k">'+E(o.key)+'</span>'+(o.caption?'<span class="stat-c">'+E(o.caption)+'</span>':'')+'</'+tag+'>';};
/* {id, label, placeholder, value, grow} -> a search field; "/" focuses the first one on the page */
UI.searchField=function(o){o=o||{};
  return '<label class="search'+(o.grow?' grow':'')+'">'+UI.ic('search')+'<span class="sr">'+E(o.label||'Search')+'</span>'+
    '<input type="search" data-search autocomplete="off" spellcheck="false"'+(o.id?' id="'+E(o.id)+'"':'')+' placeholder="'+E(o.placeholder||o.label||'Search')+'" value="'+E(o.value||'')+'"/></label>';};
UI.loading=function(text){return '<div class="loading" role="status">'+E(text||'Loading\u2026')+'</div>';};
UI.cssq=function(s){return String(s).replace(/["\\]/g,'\\$&');};
UI.reduced=function(){return !!(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches);};
UI.narrow=function(){return !!(window.matchMedia&&matchMedia('(max-width: 1099px)').matches);};
UI._uid=0;UI.uid=function(p){return (p||'u')+(++UI._uid);};
/* put the keyboard focus on an element (made focusable when it is not) */
UI.focus=function(el,noScroll){if(!el)return false;
  if(!el.matches('a[href],button,input,select,textarea,summary,[tabindex]'))el.setAttribute('tabindex','-1');
  try{el.focus({preventScroll:!!noScroll});}catch(err){el.focus();}return document.activeElement===el;};
/* copy text; the button (when given) says "Copied" for a moment */
UI.copy=function(text,btn){
  function said(){UI.toast('Copied.');if(btn){var t=btn.querySelector('.bt')||btn,old=t.textContent;t.textContent='Copied';setTimeout(function(){t.textContent=old;},1600);}}
  function old(){var ta=document.createElement('textarea');ta.value=text;ta.setAttribute('readonly','');ta.style.position='fixed';ta.style.opacity='0';
    document.body.appendChild(ta);ta.select();var ok=false;try{ok=document.execCommand('copy');}catch(err){}ta.remove();if(btn)btn.focus();
    if(ok)said();else UI.toast('Could not copy. Select the text and copy it yourself.',{error:true});}
  if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(String(text)).then(said,old);else old();};
/* the number counts up once per session, 600ms; never under reduced motion */
UI.countUp=function(el,key){if(!el)return;var txt=el.getAttribute('data-value')||el.textContent,target=+String(txt).replace(/[^\d.]/g,'');
  if(!isFinite(target)||target<=0)return;key='hm-counted:'+(key||el.getAttribute('data-count-key')||location.pathname+':'+(el.id||'n'));
  var seen=false;try{seen=sessionStorage.getItem(key)==='1';sessionStorage.setItem(key,'1');}catch(err){}
  if(seen||UI.reduced())return;
  var fin=UI.n(target);el.innerHTML='<span aria-hidden="true">0</span><span class="sr">'+E(fin)+'</span>';var vis=el.firstChild,t0=null;
  function step(t){if(t0==null)t0=t;var p=Math.min(1,(t-t0)/600),k=1-Math.pow(1-p,3);vis.textContent=UI.n(Math.round(target*k));
    if(p<1)requestAnimationFrame(step);else el.textContent=fin;}
  requestAnimationFrame(step);};

/* ---------- since your last visit ---------- */
UI._seen=dict();
UI.pageKey=function(){return UI.D.id||'home';};
/* when this page (or key) was last seen, in ms; 0 on a first visit */
UI.seen=function(key){key=key||UI.pageKey();if(!(key in UI._seen)){var v=0;try{v=+localStorage.getItem('hm-seen:'+key)||0;}catch(err){}UI._seen[key]=v;}return UI._seen[key];};
/* true when ts is after the last visit (never on a first visit: then nothing is "new") */
UI.isNew=function(ts,key){var s=UI.seen(key),d=UI.date(ts);return !!(s&&d&&d.getTime()>s);};
window.addEventListener('pagehide',function(){var g=UI.date(UI.D.generated),now=(g||new Date()).getTime();
  Object.keys(UI._seen).forEach(function(k){try{localStorage.setItem('hm-seen:'+k,String(Math.max(now,UI._seen[k]||0)));}catch(err){}});});

/* ---------- talking to the server ---------- */
/* POST to this same server; always resolves: {ok:true, ...} or {ok:false, error} */
UI.post=function(url,body){
  if(!UI.write)return Promise.resolve({ok:false,error:'This page can only read. Open the dashboard from HiveMind again to make changes.'});
  return fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json','X-HiveMind-Token':UI.write},body:JSON.stringify(body||{})})
    .then(function(r){return r.json().then(function(j){if(!j||typeof j!=='object')j={};if(j.ok==null)j.ok=r.ok;
        if(!j.ok&&!j.error)j.error='HiveMind could not do that ('+r.status+'). Reload the page, then try again.';return j;},
      function(){return {ok:false,status:r.status,error:'HiveMind answered in a way this page did not understand ('+r.status+'). Reload the page, then try again.'};});},
      function(){return {ok:false,error:'HiveMind is not running any more. Start the dashboard again, then reload this page.'};});};
/* one of this project's actions: UI.send('review', {fresh:true}) */
UI.send=function(action,body){return UI.post('/api'+(UI.D.href||'')+'/'+action,body);};
/* after a change: reload with the server's data, say what was done, put the focus back */
UI.done=function(message,focusKey){try{if(message)sessionStorage.setItem('hm-flash',message);
    if(focusKey!=null)sessionStorage.setItem('hm-focus',JSON.stringify([].concat(focusKey)));}catch(err){}
  /* with the focus going back to an item, the browser must not put back the old scroll position after it
     has moved there: this reload starts at the top, and the next page turns it back on once loaded */
  try{if(focusKey!=null)history.scrollRestoration='manual';}catch(err){}
  location.reload();};
UI._focus=null;UI._focusUntil=0;
/* bring the focused element into view when it is under the top bar or below the window */
UI.reveal=function(){var a=document.activeElement;if(!a||a===document.body||a===document.documentElement)return;
  var b=a.getBoundingClientRect();if(b.top<72||b.bottom>innerHeight-24)a.scrollIntoView({block:'center'});};
UI.flash=function(){var m='',f=null;try{m=sessionStorage.getItem('hm-flash')||'';f=sessionStorage.getItem('hm-focus');
    sessionStorage.removeItem('hm-flash');sessionStorage.removeItem('hm-focus');}catch(err){}
  if(f){try{UI._focus=JSON.parse(f);UI._focusUntil=Date.now()+8000;}catch(err){}}
  function settle(){setTimeout(function(){try{history.scrollRestoration='auto';}catch(err){}UI.reveal();},60);}
  if(f){if(document.readyState==='complete')settle();else window.addEventListener('load',settle);}
  if(m)setTimeout(function(){UI.toast(m);},250);};
/* focus the first shown element marked data-focus-key="<key>" for the keys UI.done stored, in
   order (call after a render). One inside a closed disclosure is skipped for the next key; when
   none is on the page yet (a part still loading) the keys wait for the next call, up to 8 s. */
UI.refocus=function(){var keys=UI._focus;if(!keys)return false;if(Date.now()>UI._focusUntil){UI._focus=null;return false;}
  for(var i=0;i<keys.length;i++){var el=document.querySelector('[data-focus-key="'+UI.cssq(keys[i])+'"]');
    if(el&&el.getClientRects().length&&UI.focus(el)){UI._focus=null;return true;}}return false;};

/* ---------- toast (role=status) and failures (role=alert) ---------- */
UI._host=function(){var ds=document.querySelectorAll('dialog[open]');return ds.length?ds[ds.length-1]:document.body;};
UI.toast=function(message,o){o=o||{};if(!message)return;var err=!!o.error,t=document.getElementById(err?'alert':'toast');if(!t)return;
  var other=document.getElementById(err?'toast':'alert');if(other)other.classList.remove('on');
  var host=UI._host(),moved=t.parentNode!==host;if(moved)host.appendChild(t);
  clearTimeout(t._h);clearTimeout(t._c);t.classList.remove('on');
  setTimeout(function(){t.classList.toggle('err',err);t.innerHTML=UI.ic(o.icon||(err?'warn':'check'))+'<span></span>';t.lastChild.textContent=message;
    t.classList.add('on');t._h=setTimeout(function(){t.classList.remove('on');t._c=setTimeout(function(){t.textContent='';
      if(t.parentNode!==document.body)document.body.appendChild(t);},400);},o.time||(err?9000:5200));},moved?120:30);};
UI.notYet=function(){UI.toast('Not built yet.');};

/* ---------- views and appearance ---------- */
UI.view=function(v){document.cookie='hm-view='+v+';path=/;max-age=31536000;samesite=strict';
  var h=location.hash.replace(/^#/,''),k=h.indexOf('/'),sec=k>=0?h.slice(0,k):h,arg=k>=0?h.slice(k+1):'';
  if(v==='developer'){var to={overview:'overview',history:'timeline',problems:'issues',decisions:'knowledge',plan:'plan',files:'files',code:'git',tidy:'review',search:'timeline'};
    h=to[sec]?to[sec]+(arg&&(sec==='problems'||sec==='files'||sec==='code')?'/'+arg:''):'';}
  try{history.replaceState(null,'',location.pathname+location.search+(h?'#'+h:''));}catch(err){}
  location.reload();};
UI.themeChoice=function(){var t=null;try{t=localStorage.getItem('hm-theme');}catch(err){}return t==='light'||t==='dark'?t:null;};
UI.osDark=function(){return !!(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches);};
/* UI.theme('light'|'dark') keeps a choice; UI.theme(null) follows the computer; UI.theme() swaps light and dark */
UI.theme=function(t){if(t===undefined)t=root.getAttribute('data-theme')==='dark'?'light':'dark';
  try{if(t==='light'||t==='dark')localStorage.setItem('hm-theme',t);else localStorage.removeItem('hm-theme');}catch(err){}
  UI.applyTheme(true);};
UI.applyTheme=function(animate){var c=UI.themeChoice(),t=c||(UI.osDark()?'dark':'light');
  if(root.getAttribute('data-theme')!==t){
    if(animate&&!UI.reduced()){root.classList.add('theming');clearTimeout(UI._th);UI._th=setTimeout(function(){root.classList.remove('theming');},260);}
    root.setAttribute('data-theme',t);}
  [].forEach.call(document.querySelectorAll('[data-seg="theme"] [role=radio]'),function(b){var on=b.getAttribute('data-value')===(c||'auto');
    b.setAttribute('aria-checked',String(on));b.tabIndex=on?0:-1;});
  UI.emit('theme',t);};
if(window.matchMedia)try{matchMedia('(prefers-color-scheme: dark)').addEventListener('change',function(){if(!UI.themeChoice())UI.applyTheme(true);});}catch(err){}
window.addEventListener('storage',function(ev){if(ev.key==='hm-theme')UI.applyTheme(true);});

/* ---------- tooltip for [data-tip], on hover and on keyboard focus ---------- */
UI._tipFor=null;
UI.tip=function(el){var tip=document.getElementById('tip');if(!tip)return;
  if(!el||!el.getAttribute('data-tip')){tip.classList.remove('on');UI._tipFor=null;return;}
  var host=el.closest('dialog[open]')||document.body;if(tip.parentNode!==host)host.appendChild(tip);
  tip.textContent=el.getAttribute('data-tip');tip.classList.add('on');UI._tipFor=el;
  var r=el.getBoundingClientRect(),w=tip.offsetWidth,h=tip.offsetHeight,x=r.left+r.width/2-w/2,y=r.top-h-8;
  x=Math.min(Math.max(8,x),window.innerWidth-w-8);if(y<8)y=r.bottom+8;
  tip.style.transform='translate('+Math.round(x)+'px,'+Math.round(y)+'px)';};
document.addEventListener('mouseover',function(ev){var t=ev.target.closest&&ev.target.closest('[data-tip]');if(t!==UI._tipFor)UI.tip(t);});
document.addEventListener('mouseout',function(ev){if(!ev.relatedTarget&&UI._tipFor)UI.tip(null);});
document.addEventListener('focusin',function(ev){var t=ev.target.closest&&ev.target.closest('[data-tip]');UI.tip(t);});
document.addEventListener('focusout',function(){if(UI._tipFor)UI.tip(null);});
document.addEventListener('scroll',function(){if(UI._tipFor)UI.tip(null);},true);

/* ---------- dialogs ---------- */
UI._dlg=function(cls,role){var d=document.createElement('dialog');d.className=cls;if(role)d.setAttribute('role',role);document.body.appendChild(d);return d;};
UI._closeBtn=function(){return '<button type="button" class="btn quiet icon x" data-close aria-label="Close" data-tip="Close">'+UI.ic('x')+'</button>';};
/* a dialog closes: tooltip and toast go home, the dialog goes, focus goes back to what opened it */
UI._gone=function(d,back){var tip=document.getElementById('tip');
  ['tip','toast','alert'].forEach(function(id){var el=document.getElementById(id);if(el&&d.contains(el))document.body.appendChild(el);});
  if(tip)tip.classList.remove('on');UI._tipFor=null;d.remove();
  if(back&&back!==document.body&&document.contains(back)&&!back.closest('[inert]'))UI.focus(back,true);
  else{var m=document.getElementById('main');if(m)UI.focus(m,true);}};
UI._field=function(id,fd){var fid=id+'-'+fd.name,hid=fid+'-h',eid=fid+'-e',desc=(fd.hint?hid+' ':'')+eid,req=fd.required?' required':'';
  var lab=E(fd.label||'')+(fd.optional?' <span class="opt">(optional)</span>':'');
  var hint=fd.hint?'<p class="hint" id="'+hid+'">'+E(fd.hint)+'</p>':'',err='<p class="err" id="'+eid+'" role="alert"></p>';
  if(fd.type==='html')return '<div class="field">'+(fd.html||'')+'</div>';
  if(fd.type==='radio')return '<fieldset class="field" data-field="'+E(fd.name)+'" aria-describedby="'+desc+'"><legend class="lbl">'+lab+'</legend>'+hint+
    '<div class="choices'+(fd.columns===2?' two':'')+'">'+(fd.options||[]).map(function(op){
      return '<label class="choice"><input type="radio" name="'+E(fd.name)+'" value="'+E(op.value)+'"'+req+
        (fd.value!=null&&String(fd.value)===String(op.value)?' checked':'')+'/><span class="ct">'+E(op.label)+'</span>'+
        (op.hint?'<span class="ch">'+E(op.hint)+'</span>':'')+'</label>';}).join('')+'</div>'+err+'</fieldset>';
  if(fd.type==='checkbox')return '<div class="field" data-field="'+E(fd.name)+'"><label class="check"><input type="checkbox" name="'+E(fd.name)+'" id="'+fid+'"'+
    (fd.value?' checked':'')+' aria-describedby="'+desc+'"/><span>'+lab+'</span></label>'+hint+err+'</div>';
  var ctl;
  if(fd.type==='select')ctl='<select class="select" name="'+E(fd.name)+'" id="'+fid+'" aria-describedby="'+desc+'"'+req+'><option value="">'+
    E(fd.placeholder||'Choose\u2026')+'</option>'+(fd.options||[]).map(function(op){return '<option value="'+E(op.value)+'"'+
      (fd.value!=null&&String(fd.value)===String(op.value)?' selected':'')+'>'+E(op.label)+'</option>';}).join('')+'</select>';
  else if(fd.type==='text')ctl='<input class="input" type="text" name="'+E(fd.name)+'" id="'+fid+'" autocomplete="off" aria-describedby="'+desc+'"'+req+
    ' value="'+E(fd.value||'')+'" placeholder="'+E(fd.placeholder||'')+'"/>';
  else ctl='<textarea class="textarea" name="'+E(fd.name)+'" id="'+fid+'" rows="'+(fd.rows||4)+'" aria-describedby="'+desc+'"'+req+
    ' placeholder="'+E(fd.placeholder||'')+'">'+E(fd.value||'')+'</textarea>';
  return '<div class="field" data-field="'+E(fd.name)+'"><label class="lbl" for="'+fid+'">'+lab+'</label>'+hint+ctl+err+'</div>';};
/* UI.dialog({title, intro, icon, tone, fields:[...], body, submit, cancel, danger, wide, cls, note,
   canSubmit(v), onChange(v,ctl,ev), onSubmit(v,ctl), onOpen(ctl), onClose(ok)}) -> controller */
UI.dialog=function(o){o=o||{};var id=UI.uid('dlg'),back=document.activeElement,d=UI._dlg('dlg'+(o.wide?' wide':'')+(o.cls?' '+o.cls:'')),fields=o.fields||[];
  d.setAttribute('aria-labelledby',id+'-t');if(o.intro)d.setAttribute('aria-describedby',id+'-d');
  function label(v){return typeof o.submit==='function'?o.submit(v||{}):(o.submit||'Save');}
  d.innerHTML='<form class="dlg-in" novalidate><div class="dlg-h">'+(o.icon?'<span class="tile '+(o.tone||'accent')+'">'+UI.ic(o.icon)+'</span>':'')+
    '<h2 id="'+id+'-t">'+E(o.title||'')+'</h2>'+UI._closeBtn()+'</div><div class="dlg-b">'+
    (o.intro?'<p class="dlg-intro" id="'+id+'-d">'+E(o.intro)+'</p>':'')+'<div class="form-err" id="'+id+'-e" role="alert"></div>'+
    fields.map(function(fd){return UI._field(id,fd);}).join('')+(o.body||'')+'</div><div class="dlg-f">'+
    (o.note?'<p class="note">'+(o.noteIcon?UI.ic(o.noteIcon):'')+E(o.note)+'</p>':'')+
    (o.cancel===false?'':'<button type="button" class="btn" data-close>'+E(o.cancel||'Cancel')+'</button>')+
    '<button type="submit" class="btn '+(o.danger?'danger':'pri')+'" data-act="ok">'+E(label())+'</button></div></form>';
  var form=d.firstChild,ok=form.querySelector('[data-act="ok"]'),ctl={el:d,form:form,closed:false,busyOn:false,forced:false};
  function values(){var v={};fields.forEach(function(fd){if(!fd.name||fd.type==='html')return;
    if(fd.type==='radio'){var c=form.querySelector('input[name="'+UI.cssq(fd.name)+'"]:checked');v[fd.name]=c?c.value:'';}
    else if(fd.type==='checkbox'){var b=form.querySelector('input[name="'+UI.cssq(fd.name)+'"]');v[fd.name]=!!(b&&b.checked);}
    else{var el=form.querySelector('[name="'+UI.cssq(fd.name)+'"]');v[fd.name]=el?String(el.value).trim():'';}});return v;}
  function ctrls(fd){return [].slice.call(form.querySelectorAll('[name="'+UI.cssq(fd.name)+'"]'));}
  function setErr(fd,msg){var el=document.getElementById(id+'-'+fd.name+'-e');if(el)el.innerHTML=msg?UI.ic('warn')+E(msg):'';
    ctrls(fd).forEach(function(c){if(msg)c.setAttribute('aria-invalid','true');else c.removeAttribute('aria-invalid');});}
  function sync(){var v=values();if(typeof o.submit==='function')ok.textContent=label(v);
    if(o.canSubmit)ok.disabled=!o.canSubmit(v);return v;}
  /* "Discard your changes?" is about what was typed: a choice (radio, checkbox, list) is quick to make again */
  function typed(){var v=values(),t={};fields.forEach(function(fd){if(fd.name in v&&fd.type!=='radio'&&fd.type!=='checkbox'&&fd.type!=='select')t[fd.name]=v[fd.name];});
    return JSON.stringify(t);}
  var first=typed();
  ctl.values=values;ctl.field=function(name){return form.querySelector('[name="'+UI.cssq(name)+'"]');};
  ctl.dirty=function(on){if(on!=null)ctl.forced=!!on;return ctl.forced||typed()!==first;};
  ctl.error=function(msg){var el=document.getElementById(id+'-e');el.innerHTML=msg?UI.ic('warn')+'<span>'+E(msg)+'</span>':'';
    if(msg)el.scrollIntoView({block:'nearest'});};
  ctl.busy=function(on){ctl.busyOn=!!on;ok.classList.toggle('busy',!!on);form.setAttribute('aria-busy',String(!!on));
    if(on)ok.setAttribute('aria-disabled','true');else ok.removeAttribute('aria-disabled');};
  ctl.close=function(result){if(ctl.closed)return;ctl.closed=true;ctl.result=!!result;if(d.open)d.close();else{UI._gone(d,back);if(o.onClose)o.onClose(ctl.result);}};
  ctl.tryClose=function(){if(ctl.busyOn||ctl.closed)return;
    if(!ctl.dirty()){ctl.close(false);return;}
    UI.confirm({title:'Discard your changes?',text:'What you typed here will be lost.',yes:'Discard',no:'Keep editing',danger:true,permanent:false})
      .then(function(y){if(y)ctl.close(false);});};
  function settle(r){
    if(r&&typeof r.then==='function'){ctl.busy(true);r.then(function(x){ctl.busy(false);settle(x);},
      function(){ctl.busy(false);ctl.error('Could not save. Your text is still here. Try again.');});return;}
    if(r===false||ctl.closed)return;
    if(typeof r==='string'){ctl.error(r);return;}
    if(r&&typeof r==='object'&&r.ok===false){ctl.error(r.error||'Could not save. Your text is still here. Try again.');return;}
    ctl.close(true);}
  form.addEventListener('submit',function(ev){ev.preventDefault();if(ctl.busyOn||ok.disabled)return;var v=values(),bad=null;
    fields.forEach(function(fd){if(!fd.required||fd.type==='html')return;var empty=fd.type==='checkbox'?!v[fd.name]:!String(v[fd.name]||'').trim();
      setErr(fd,empty?(typeof fd.required==='string'?fd.required:(fd.type==='radio'||fd.type==='select'?'Choose one.':'Write something here first.')):'');
      if(empty&&!bad)bad=fd;});
    if(bad){var c=ctrls(bad)[0];if(c)c.focus();return;}
    if(o.canSubmit&&!o.canSubmit(v))return;
    ctl.error('');settle(o.onSubmit?o.onSubmit(v,ctl):undefined);});
  form.addEventListener('input',function(ev){var nm=ev.target&&ev.target.name;
    fields.forEach(function(fd){if(fd.name===nm&&fd.required)setErr(fd,'');});var v=sync();if(o.onChange)o.onChange(v,ctl,ev);});
  var downOut=false;
  d.addEventListener('mousedown',function(ev){downOut=ev.target===d;});
  d.addEventListener('click',function(ev){if(ev.target===d&&downOut){ctl.tryClose();return;}
    if(ev.target.closest('[data-close]')){ev.preventDefault();ctl.tryClose();}});
  d.addEventListener('keydown',function(ev){if(ev.key==='Escape'){ev.preventDefault();ev.stopPropagation();ctl.tryClose();}});
  d.addEventListener('cancel',function(ev){ev.preventDefault();ctl.tryClose();});
  d.addEventListener('close',function(){ctl.closed=true;UI._gone(d,back);if(o.onClose)o.onClose(!!ctl.result);});
  d.showModal();sync();
  var f=d.querySelector('[data-autofocus]')||d.querySelector('.dlg-b textarea, .dlg-b input:not([type=hidden]), .dlg-b select')||ok;
  UI.focus(f,true);if(f&&f.tagName==='TEXTAREA')try{f.setSelectionRange(f.value.length,f.value.length);}catch(err){}
  if(o.onOpen)o.onOpen(ctl);
  return ctl;};
/* a permanent action, named in full: UI.confirm({title, text, quote, consequences, yes, no, danger,
   permanent, alt:{label,onClick}, action()}) -> Promise<boolean> */
UI.confirm=function(o){o=o||{};return new Promise(function(resolve){
  var id=UI.uid('cf'),back=document.activeElement,d=UI._dlg('dlg alert','alertdialog'),answer=false,busy=false;
  var danger=o.danger!==false,perm=o.permanent!=null?!!o.permanent:danger;
  var quotes=o.quote==null?[]:[].concat(o.quote);
  var cons=(o.consequences||[]).map(function(c){if(typeof c==='string')c={html:c};
    return '<li class="'+(c.tone||'')+'">'+UI.ic(c.icon||(c.tone==='crit'?'warn':'info'))+'<span>'+c.html+'</span></li>';});
  if(perm)cons.push('<li class="crit">'+UI.ic('warn')+'<span><b>This cannot be undone.</b></span></li>');
  d.setAttribute('aria-labelledby',id+'-t');d.setAttribute('aria-describedby',id+'-d');
  d.innerHTML='<div class="dlg-in"><div class="dlg-h">'+(o.icon?'<span class="tile '+(o.tone||(danger?'crit':'accent'))+'">'+UI.ic(o.icon)+'</span>':'')+
    '<h2 id="'+id+'-t">'+E(o.title||'')+'</h2></div><div class="dlg-b"><div id="'+id+'-d">'+(o.text?'<p>'+E(o.text)+'</p>':'')+(o.html||'')+
    quotes.map(function(q){return '<blockquote class="quote">'+E(q)+'</blockquote>';}).join('')+
    (cons.length?'<ul class="cons">'+cons.join('')+'</ul>':'')+'</div><div class="form-err" id="'+id+'-e" role="alert"></div></div><div class="dlg-f">'+
    (o.alt?'<button type="button" class="btn quiet alt" data-act="alt">'+E(o.alt.label)+'</button>':'')+
    '<button type="button" class="btn" data-act="no">'+E(o.no||'Keep it')+'</button>'+
    '<button type="button" class="btn '+(danger?'danger':'pri')+'" data-act="yes">'+E(o.yes||'Continue')+'</button></div></div>';
  var yes=d.querySelector('[data-act="yes"]'),no=d.querySelector('[data-act="no"]'),alt=null;
  function fin(v){if(busy)return;answer=v;if(d.open)d.close();}
  function err(msg){var el=document.getElementById(id+'-e');el.innerHTML=msg?UI.ic('warn')+'<span>'+E(msg)+'</span>':'';}
  d.addEventListener('click',function(ev){var b=ev.target.closest('[data-act]');
    if(ev.target===d&&!busy){fin(false);return;}if(!b)return;var a=b.getAttribute('data-act');
    if(a==='no')fin(false);
    else if(a==='alt'){alt=o.alt;fin(false);}
    else if(a==='yes'&&!busy){
      if(!o.action){fin(true);return;}
      var r=o.action();if(!r||typeof r.then!=='function'){if(r&&r.ok===false)err(r.error||'That did not work. Try again.');else fin(true);return;}
      busy=true;yes.classList.add('busy');yes.setAttribute('aria-disabled','true');err('');
      r.then(function(x){busy=false;yes.classList.remove('busy');yes.removeAttribute('aria-disabled');
        if(x&&x.ok===false){err(x.error||'That did not work. Try again.');return;}fin(true);},
        function(){busy=false;yes.classList.remove('busy');yes.removeAttribute('aria-disabled');err('That did not work. Try again.');});}});
  d.addEventListener('keydown',function(ev){if(ev.key==='Escape'){ev.preventDefault();ev.stopPropagation();fin(false);}});
  d.addEventListener('cancel',function(ev){ev.preventDefault();fin(false);});
  d.addEventListener('close',function(){UI._gone(d,back);resolve(answer);if(alt&&alt.onClick)setTimeout(function(){alt.onClick();},0);});
  d.showModal();UI.focus(no,true);});};
/* a side panel over the page: UI.panel({eyebrow, title, html, foot, wide, onOpen(ctl), onClose()}) -> {el, body, set(o), close()}.
   One at a time: opening another replaces what it shows. */
UI._panel=null;
UI.panel=function(o){o=o||{};var cur=UI._panel;if(cur&&cur.el.open){cur.set(o);return cur;}
  var id=UI.uid('pn'),back=document.activeElement,d=UI._dlg('panel'+(o.wide?' wide':''));
  d.setAttribute('aria-labelledby',id+'-t');
  d.innerHTML='<div class="pn-h"><div class="pn-ht"><p class="eyebrow" id="'+id+'-y"></p><h2 id="'+id+'-t" tabindex="-1"></h2></div>'+UI._closeBtn()+'</div>'+
    '<div class="pn-b" id="'+id+'-b"></div><div class="pn-f" id="'+id+'-f" hidden></div>';
  var ctl={el:d,body:d.querySelector('.pn-b'),opts:o};
  ctl.set=function(x){x=x||{};ctl.opts=x;var y=d.querySelector('.eyebrow');y.innerHTML=(x.icon?UI.ic(x.icon):'')+E(x.eyebrow||'');y.hidden=!x.eyebrow;
    /* a long file name breaks after a slash, dot, dash or underscore rather than anywhere */
    d.querySelector('h2').innerHTML=E(x.title||'').replace(/([\/\\._-])(?=\S)/g,'$1<wbr>');ctl.body.innerHTML=x.html||'';ctl.body.scrollTop=0;
    var f=d.querySelector('.pn-f');f.innerHTML=x.foot||'';f.hidden=!x.foot;d.classList.toggle('wide',!!x.wide);
    UI.focus(d.querySelector('h2'),true);if(x.onOpen)x.onOpen(ctl);};
  ctl.close=function(){if(d.open)d.close();};
  var downOut=false;
  d.addEventListener('mousedown',function(ev){downOut=ev.target===d;});
  d.addEventListener('click',function(ev){if((ev.target===d&&downOut)||ev.target.closest('[data-close]'))ctl.close();});
  d.addEventListener('close',function(){if(UI._panel===ctl)UI._panel=null;UI._gone(d,back);var c=ctl.opts.onClose;if(c)c();});
  UI._panel=ctl;d.showModal();ctl.set(o);return ctl;};

/* ---------- segmented control: a radio group ---------- */
/* UI.segmented({name, label, options:[{value,label,count,icon}], value, style:'chips'|'quiet', small}) -> HTML.
   A choice fires a bubbling 'ui:segmented' event ({name, value}) and UI.emit('segmented', ...). */
UI.segmented=function(o){var opts=o.options||[],has=opts.some(function(op){return String(op.value)===String(o.value);});
  return '<div class="seg'+(o.style?' '+o.style:'')+(o.small?' sm':'')+'" role="radiogroup" aria-label="'+E(o.label||'')+'" data-seg="'+E(o.name||'')+'">'+
    opts.map(function(op,i){var on=String(op.value)===String(o.value);
      return '<button type="button" role="radio" aria-checked="'+on+'" tabindex="'+(on||(!has&&i===0)?0:-1)+'" data-value="'+E(op.value)+'">'+
        (op.icon?UI.ic(op.icon):'')+'<span>'+E(op.label)+'</span>'+(op.count!=null&&op.count!==''?' <span class="c">'+E(op.count)+'</span>':'')+'</button>';}).join('')+'</div>';};
UI.segPick=function(b){var g=b.closest('[data-seg]');if(!g||b.getAttribute('aria-checked')==='true')return;
  [].forEach.call(g.querySelectorAll('[role=radio]'),function(x){var on=x===b;x.setAttribute('aria-checked',String(on));x.tabIndex=on?0:-1;});
  var det={name:g.getAttribute('data-seg'),value:b.getAttribute('data-value'),el:g};
  g.dispatchEvent(new CustomEvent('ui:segmented',{bubbles:true,detail:det}));UI.emit('segmented',det);};
document.addEventListener('click',function(ev){var b=ev.target.closest&&ev.target.closest('[data-seg] [role=radio]');if(b)UI.segPick(b);});
document.addEventListener('keydown',function(ev){var b=ev.target.closest&&ev.target.closest('[data-seg] [role=radio]');if(!b)return;
  var k=ev.key,dir=k==='ArrowRight'||k==='ArrowDown'?1:k==='ArrowLeft'||k==='ArrowUp'?-1:0;if(!dir&&k!=='Home'&&k!=='End')return;
  ev.preventDefault();var all=[].slice.call(b.closest('[data-seg]').querySelectorAll('[role=radio]')),i=all.indexOf(b);
  var nx=all[k==='Home'?0:k==='End'?all.length-1:(i+dir+all.length)%all.length];nx.focus();UI.segPick(nx);});

/* ---------- charts ---------- */
/* columns, one series in one colour: UI.bars(values, {title, sub, labels, tip(i,v), ticks, unit:[one,many],
   height, mark, head:[col1,col2], zeros, cls}) -> a <figure> with the takeaway, the bars and "Show the numbers" */
UI.bars=function(vals,o){o=o||{};vals=(vals||[]).map(function(v){return +v||0;});var n=vals.length,mx=Math.max.apply(null,vals.concat([0]));
  var unit=o.unit||['memory','memories'],mark=o.mark!=null?o.mark:(mx?vals.lastIndexOf(mx):-1);
  function lab(i){return o.labels&&o.labels[i]!=null?String(o.labels[i]):String(i+1);}
  var all=!o.ticks&&n<=12&&(o.labels||[]).every(function(x){return String(x).length<=5;});
  function tick(i){if(typeof o.ticks==='function')return o.ticks(i,n);if(o.ticks)return o.ticks[i];return all||i===0||i===n-1?lab(i):null;}
  var slots='',ticks='';
  for(var i=0;i<n;i++){var v=vals[i],h=mx?Math.round(v/mx*1000)/10:0,tip=o.tip?o.tip(i,v):lab(i)+': '+UI.pl(v,unit[0],unit[1]),tk=tick(i);
    slots+='<span class="slot" data-tip="'+E(tip)+'"><span class="col'+(v?'':' z')+'" style="height:'+h+'%"></span>'+
      (i===mark&&v?'<span class="vl" style="bottom:calc('+h+'% + 4px)">'+UI.n(v)+'</span>':'')+'</span>';
    ticks+='<span>'+(tk!=null&&tk!==''?'<i'+(!all&&(i===0||i===n-1)?' class="edge"':'')+'>'+E(tk)+'</i>':'')+'</span>';}
  var zeros=o.zeros!=null?o.zeros:n<=12,rows='',left=0;
  for(var j=n-1;j>=0;j--){if(!vals[j]&&!zeros){left++;continue;}rows+='<tr><td>'+E(lab(j))+'</td><td class="n">'+UI.n(vals[j])+'</td></tr>';}
  var head=o.head||['When',unit[1].charAt(0).toUpperCase()+unit[1].slice(1)];
  return '<figure class="chart'+(o.cls?' '+o.cls:'')+'">'+(o.title||o.sub?'<figcaption>'+(o.title?'<p class="chart-t">'+E(o.title)+'</p>':'')+
      (o.sub?'<p class="chart-s">'+E(o.sub)+'</p>':'')+'</figcaption>':'')+
    '<div class="plot" aria-hidden="true" style="--h:'+(o.height||96)+'px">'+slots+'</div><div class="ticks'+(all&&n>7?' many':'')+'" aria-hidden="true">'+ticks+'</div>'+
    '<details class="disc nums"><summary>'+UI.ic('right')+'Show the numbers</summary><div class="tbl-w"><table class="tbl"><thead><tr><th scope="col">'+
      E(head[0])+'</th><th scope="col" class="n">'+E(head[1])+'</th></tr></thead><tbody>'+(rows||'<tr><td colspan="2">Nothing recorded.</td></tr>')+'</tbody></table></div>'+
      (left?'<p class="chart-s">'+E(o.zeroNote||UI.pl(left,'row')+' with nothing recorded '+(left===1?'is':'are')+' left out.')+'</p>':'')+'</details></figure>';};
/* a word-sized row of bars (never a curve): UI.spark(values, {width, height, label}) */
UI.spark=function(vals,o){o=o||{};vals=(vals||[]).map(function(v){return +v||0;});var n=Math.max(vals.length,1),W=o.width||128,H=o.height||24;
  var slot=W/n,bw=Math.max(1.5,Math.min(slot-(slot>4?2:1),o.max||10)),mx=Math.max.apply(null,vals.concat([1])),s='';
  vals.forEach(function(v,i){if(!v)return;var h=Math.max(2,(H-2)*v/mx),x=i*slot+(slot-bw)/2,y=H-1-h,r=Math.min(1.5,bw/2,h);
    s+='<path d="M'+x.toFixed(2)+' '+(H-1)+'V'+(y+r).toFixed(2)+'Q'+x.toFixed(2)+' '+y.toFixed(2)+' '+(x+r).toFixed(2)+' '+y.toFixed(2)+'H'+(x+bw-r).toFixed(2)+
      'Q'+(x+bw).toFixed(2)+' '+y.toFixed(2)+' '+(x+bw).toFixed(2)+' '+(y+r).toFixed(2)+'V'+(H-1)+'Z"/>';});
  return '<svg class="spark" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'"'+(o.label?' role="img" aria-label="'+E(o.label)+'"':' aria-hidden="true"')+
    ' focusable="false"><g style="fill:var(--bar)">'+s+'</g><line x1="0" x2="'+W+'" y1="'+(H-.5)+'" y2="'+(H-.5)+'"/></svg>';};
/* "4 of 10 steps done" over a segmented bar (never a percentage): UI.meter(done, total, {one, many, text, noText}) */
UI.meter=function(done,total,o){o=o||{};done=Math.max(0,+done||0);total=Math.max(0,+total||0);var full=total>0&&done>=total,bar='';
  if(total>0&&total<=24){for(var i=0;i<total;i++)bar+='<i'+(i<done?' class="on"':'')+'></i>';bar='<div class="meter'+(full?' full':'')+'" aria-hidden="true">'+bar+'</div>';}
  else bar='<div class="meter cont'+(full?' full':'')+'" aria-hidden="true"><i style="width:'+(total?Math.round(done/total*1000)/10:0)+'%"></i></div>';
  var text=o.text!=null?o.text:UI.n(done)+' of '+UI.pl(total,o.one||'step',o.many)+' done';
  return '<div class="meter-w">'+(o.noText?'':'<p class="meter-t">'+E(text)+'</p>')+bar+'</div>';};
/* memory strength: five pills and "Basic · 37 of 100" (the letter only in a breakdown) */
UI.strengthMeter=function(score,o){var s=UI.strength(score),b='';for(var i=0;i<5;i++)b+='<i'+(i<s.segments?' class="on"':'')+'></i>';
  return '<span class="strength"><span class="sm5" aria-hidden="true">'+b+'</span><span>'+E(o&&o.short?s.word:s.text)+'</span></span>';};
/* week labels for a weekly band that ends when the page was read: "12 Dec" */
UI.weekTo=function(i,n){var t=UI.date(UI.D.generated)||new Date(UI.T0);return UI.dm(new Date(t.getTime()-(n-1-i)*7*864e5));};
/* the one-line takeaway over a weekly band */
UI.bandTake=function(b,unit){unit=unit||['memory','memories'];b=b||[];var mx=Math.max.apply(null,b.concat([0])),n=b.length,tot=0,at=-1;
  b.forEach(function(v,i){tot+=v;if(v)at=i;});
  if(!mx)return 'Nothing recorded in the last '+UI.pl(n,'week');
  /* no week has more than one, so a "busiest week" would mean nothing: how many, and the latest */
  if(mx===1)return UI.pl(tot,unit[0],unit[1])+' in the last '+UI.pl(n,'week')+(tot===1?', ':', the latest ')+
    (at===n-1?'this week':'in the week to '+UI.weekTo(at,n));
  var last=b[n-1],ties=b.filter(function(v){return v===mx;}).length;
  if(last===mx)return (ties>1?'This week ties the busiest: ':'This week is the busiest yet: ')+UI.pl(mx,unit[0],unit[1]);
  return 'Busiest week: '+UI.pl(mx,unit[0],unit[1])+', the week to '+UI.weekTo(b.lastIndexOf(mx),n);};

/* ---------- the project page's sections (project.js starts them) ---------- */
/* UI.section({id, label, icon, hashes, count(D), when(D), load(D), render(el,arg,route), update(el,arg,route)}) */
UI.section=function(def){UI.sections.push(def);};
UI.href=function(id,arg){return '#'+id+(arg!=null&&arg!==''?'/'+encodeURIComponent(arg):'');};
/* open a section: UI.go('problems','0003'); {replace:true} changes the address without a new history entry,
   {quiet:true} without showing it again */
UI.go=function(id,arg,o){o=o||{};var h=UI.href(id,arg);if(location.hash===h&&!o.force)return;
  if(o.replace||o.quiet){try{history[o.replace?'replaceState':'pushState'](null,'',h);}catch(err){}
    if(o.quiet){if(UI.route&&UI.route.id===id)UI.route.arg=arg||'';return;}if(UI.start)UI.start();return;}
  location.hash=h;};
/* a section's count in the sidebar, set later: UI.setCount('tidy','4') */
UI.setCount=function(id,text){UI.counts[id]=text==null?'':String(text);
  [].forEach.call(document.querySelectorAll('[data-count="'+UI.cssq(id)+'"]'),function(el){el.textContent=UI.counts[id];});UI.emit('count',{id:id,text:UI.counts[id]});};
UI.markSection=function(id){[].forEach.call(document.querySelectorAll('#side [data-sec]'),function(a){
  if(a.getAttribute('data-sec')===id)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});};
UI._ev=null;
/* a memory by its id ("evt_…") or by its place in DATA.events (a number) */
UI.ev=function(id){var D=UI.D,list=D.events||[];if(!UI._ev){UI._ev={id:dict(),i:dict()};list.forEach(function(ev,k){UI._ev.id[ev.id]=ev;UI._ev.i[ev.i!=null?ev.i:k]=ev;});}
  return (typeof id==='number'?UI._ev.i[id]:UI._ev.id[id])||null;};
/* a problem by "0003", "3", 3 or "#0003" */
UI.issue=function(id){if(id==null||id==='')return null;var s=String(id).replace(/^#/,'');if(/^\d+$/.test(s))s=('000'+(+s)).slice(-Math.max(4,String(+s).length));
  if(!UI._is){UI._is=dict();(UI.D.issues||[]).forEach(function(it){UI._is[it.id]=it;});}return UI._is[s]||null;};
/* the review (Tidy up's suggestions), asked for once; {fresh:true} asks again. A review that fails is
   not kept (unless a newer request has taken its place), so the next call asks again */
UI._review=null;
UI.review=function(fresh){if(!UI._review||fresh){var p=UI._review=UI.send('review',fresh?{fresh:true}:{}).then(function(r){
    if(!(r&&r.ok&&r.findings)){r=r||{};r.ok=false;r.error=r.error||'The check did not finish.';if(UI._review===p)UI._review=null;}
    UI.emit('review',r);return r;});}
  return UI._review;};
/* the code history of one repository, asked for once per repository and size; a read that fails is not
   kept, so the next call asks again */
UI._git=dict();
UI.git=function(o){o=o||{};var repos=UI.D.git||[],repo=o.repo||(repos[0]&&repos[0].key)||'',limit=o.limit||400,k=repo+'|'+limit;
  if(!repo)return Promise.resolve({ok:false,error:'This project has no code history.'});
  if(!UI._git[k]||o.fresh){var p=UI._git[k]=UI.send('git',{repo:repo,limit:limit}).then(function(r){
    if((!r||!r.ok)&&UI._git[k]===p)delete UI._git[k];return r;});}
  return UI._git[k];};
/* plan steps, by the server's rule (data.py _TODO): '- [ ]', '* [ ]', '+ [ ]', '1. [ ]' or
   '1) [ ]' (or [x]) at any depth, then words that are still there without bold and code marks
   (UI.stepWords). The Plan part replaces UI.plan to add the lanes, by the same rule. */
UI.STEP=/^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.+)$/;
UI.stepWords=function(s){return String(s||'').replace(/\*\*|`/g,'').trim();};
UI.plan=function(text){var steps=[],open=0,done=0;String(text||'').replace(/\r\n?/g,'\n').split('\n').forEach(function(ln,k){var m=UI.STEP.exec(ln);
  if(!m||!UI.stepWords(m[2]))return;var dn=m[1]!==' ';if(dn)done++;else open++;steps.push({text:m[2],done:dn,line:k});});
  return {lanes:[],steps:steps,open:open,done:done};};
/* owned by other parts: these stand in until those parts are built */
UI.addMemory=function(){UI.notYet();};
UI.editMemory=function(){UI.notYet();};
UI.removeMemory=function(){UI.notYet();};
UI.resolve=function(){UI.notYet();};

/* ---------- keyboard ---------- */
UI.keysOn=function(){try{return localStorage.getItem('hm-keys')!=='off';}catch(err){return true;}};
/* UI.addKey('g', 'Words for the help', fn, {show:['g'], when(), help:false}) */
UI.addKey=function(key,words,fn,o){o=o||{};UI.keys.push({key:key,words:words,fn:fn,show:o.show||[key],when:o.when,help:o.help!==false});};
UI.typing=function(t){var g=t&&t.tagName;return g==='INPUT'||g==='TEXTAREA'||g==='SELECT'||!!(t&&t.isContentEditable);};
/* Esc closes what is open; with nothing open it leaves the page (UI.onEscape). A second Esc within a
   second of closing something is not taken as leaving: people press it twice to be sure */
UI._closedAt=0;
document.addEventListener('close',function(ev){if(ev.target&&ev.target.tagName==='DIALOG')UI._closedAt=Date.now();},true);
UI.escape=function(ev){
  function shut(){UI._closedAt=Date.now();return true;}
  if(UI._tipFor){UI.tip(null);return shut();}
  if(UI.popover(false))return shut();
  var side=document.getElementById('side');if(side&&side.classList.contains('open')){UI.drawer(false);return shut();}
  if(document.querySelector('dialog[open]'))return false;
  var t=ev.target;if(t&&t.tagName==='INPUT'&&t.type==='search'&&t.value){t.value='';t.dispatchEvent(new Event('input',{bubbles:true}));return shut();}
  if(UI.typing(t))return false;
  if(Date.now()-UI._closedAt<1000)return true;
  if(UI.keysOn()&&UI.onEscape){UI.onEscape();return true;}
  return false;};
/* the skip link moves the focus to the content without changing the address, which picks the section */
document.addEventListener('click',function(ev){var a=ev.target&&ev.target.closest&&ev.target.closest('a.skip');if(!a)return;
  ev.preventDefault();var m=document.getElementById('main');if(m)UI.focus(m.querySelector('h1')||m);});
document.addEventListener('keydown',function(ev){
  if(ev.defaultPrevented||ev.ctrlKey||ev.metaKey||ev.altKey||ev.isComposing)return;
  if(ev.key==='Escape'){if(UI.escape(ev))ev.preventDefault();return;}
  if(UI.typing(ev.target)||document.querySelector('dialog[open]')||!UI.keysOn())return;
  for(var i=0;i<UI.keys.length;i++){var k=UI.keys[i];if(k.key===ev.key&&k.fn&&(!k.when||k.when())){ev.preventDefault();k.fn(ev);return;}}});
UI.search=function(){if(UI.onSearch)return UI.onSearch();var f=document.querySelector('#main [data-search]');if(f){f.focus();if(f.select)f.select();}};
UI.addKey('/','Search',function(){UI.search();});
UI.addKey('r','Read the memory again',function(){location.reload();});
UI.addKey('t','Light or dark',function(){UI.theme();});
UI.addKey('v','Developer view',function(){UI.view('developer');});
UI.addKey('?','This list',function(){UI.help();});
UI.help=function(){var on=UI.keysOn();
  var rows=UI.keys.filter(function(k){return k.help&&(!k.when||k.when());}).map(function(k){return '<tr><td>'+k.show.map(function(x){
    return x==='to'||x==='or'?'<span class="to">'+x+'</span>':'<kbd>'+E(x)+'</kbd>';}).join(' ')+'</td><td>'+E(k.words)+'</td></tr>';}).join('')+
    '<tr><td><kbd>Esc</kbd></td><td>'+E(UI.onEscape?'Close what is open; with nothing open, back to all projects':'Close what is open')+'</td></tr>';
  UI.dialog({title:'Keyboard shortcuts',icon:'keyboard',intro:'Everything works with a mouse too. These keys are optional shortcuts.',cancel:false,submit:'Done',
    note:'Kept on this computer. HiveMind uploads nothing.',noteIcon:'lock',
    body:'<table class="keys'+(on?'':' keys-off')+'"><caption class="sr">Keys and what they do</caption><tbody>'+rows+'</tbody></table>'+
      '<div class="switch" style="margin-top:16px"><div><p class="sw-t" id="ks-l">Single-key shortcuts</p><p class="sw-h" id="ks-h">Turn off if you use speech input. Esc keeps closing things.</p></div>'+
      '<button type="button" class="toggle" role="switch" id="ks" aria-checked="'+on+'" aria-labelledby="ks-l" aria-describedby="ks-h"></button></div>',
    onOpen:function(c){var b=c.el.querySelector('#ks');b.addEventListener('click',function(){var v=b.getAttribute('aria-checked')!=='true';b.setAttribute('aria-checked',String(v));
      try{localStorage.setItem('hm-keys',v?'on':'off');}catch(err){}c.el.querySelector('.keys').classList.toggle('keys-off',!v);});}});};

/* ---------- the shell: sidebar, top bar, drawer, project switcher ---------- */
UI.idOf=function(href){var m=/\/p\/([^/?#]+)/.exec(String(href||''));if(!m)return '';try{return decodeURIComponent(m[1]);}catch(err){return m[1];}};
/* every project with its status (home: from each row; a project page: its own from DATA, the
   others from nav, which carries how each was left but none of its memory) */
UI.projects=function(){var D=UI.D;
  if(D.projects)return D.projects.map(function(pr){return {id:pr.id,name:pr.name,href:pr.href||'/p/'+encodeURIComponent(pr.id),state:UI.state(pr)};});
  return (D.nav||[]).map(function(pr){var id=UI.idOf(pr.href);return {id:id,name:pr.name,href:pr.href,state:id===D.id?UI.state(D):(pr.events!=null?UI.state(pr):null)};});};
UI.cur=function(){return UI.D.id||null;};
UI.version=function(){return document.body.getAttribute('data-version')||UI.D.version||'';};
UI.freshStamp=function(){var el=document.getElementById('fresh'),g=UI.date(UI.D.generated);if(!el)return;UI.T0=Date.now();
  el.innerHTML=g?'Updated '+UI.when(g):'';};
/* UI.shell({here: projectId|null, sections:[{id,label,count}], current: sectionId, primary:{label, short, icon, onClick}}) */
UI.shell=function(o){o=o||{};UI.shellOpts=o;var D=UI.D,here=o.here||null,projects=UI.projects(),me=null;
  projects.forEach(function(pr){if(pr.id===here)me=pr;});
  var viewSeg=function(cls){return UI.segmented({name:'view',label:'View',style:'quiet '+cls,value:'simple',options:[{value:'simple',label:'Simple'},{value:'developer',label:'Developer'}]});};
  var sub='';
  if(me&&o.sections)sub='<ul class="sub" aria-label="'+E(me.name)+': sections">'+o.sections.map(function(sc){
    return '<li><a class="nv" href="#'+E(sc.id)+'" data-sec="'+E(sc.id)+'"'+(sc.id===o.current?' aria-current="page"':'')+'><span class="nm">'+E(sc.label)+'</span>'+
      '<span class="ct" data-count="'+E(sc.id)+'">'+E(sc.count==null?'':sc.count)+'</span></a></li>';}).join('')+'</ul>';
  var chats=D.scratch?D.scratch.length:(D.scratch_n!=null?D.scratch_n:null),choice=UI.themeChoice()||'auto';
  var nav='<nav class="nav" aria-label="Main"><ul>'+
    '<li><button type="button" class="nv" id="search-btn">'+UI.ic('search')+'<span class="nm">Search</span></button></li>'+
    '<li><a class="nv" href="/"'+(here?'':' aria-current="page"')+'>'+UI.ic('home')+'<span class="nm">All projects</span></a></li></ul>'+
    '<p class="grp" id="grp-projects">Projects</p><ul aria-labelledby="grp-projects">'+projects.map(function(pr){var on=pr.id===here;
      return '<li><a class="nv'+(on?' here':'')+'" href="'+E(pr.href)+'"'+(on?' aria-current="true"':'')+'><span class="pm"'+(pr.state?' data-tip="'+E(pr.state.word)+'"':'')+'>'+
        (pr.state?UI.mark(pr.state.mark):UI.ic('hex'))+'</span><span class="nm">'+E(pr.name)+'</span>'+(pr.state?'<span class="sr">, '+E(pr.state.word)+'</span>':'')+'</a>'+(on?sub:'')+'</li>';}).join('')+
    (projects.length?'':'<li><p class="nv">No projects yet</p></li>')+'</ul>'+
    '<div class="side-gap"></div><ul><li><a class="nv" href="/#chats">'+UI.ic('chat')+'<span class="nm">Chats outside projects</span>'+
      (chats!=null?'<span class="ct">'+UI.n(chats)+'</span>':'')+'</a></li></ul></nav>';
  var foot='<div class="side-foot"><div class="rule"></div><div class="side-view">'+viewSeg('')+'</div>'+
    '<div class="appear-row"><p class="grp" id="appear-l">Appearance</p><div class="appear" role="radiogroup" aria-labelledby="appear-l" data-seg="theme">'+
    [['light','Light','sun'],['dark','Dark','moon'],['auto','Match my computer','monitor']].map(function(t){var on=choice===t[0];
      return '<button type="button" role="radio" aria-checked="'+on+'" tabindex="'+(on?0:-1)+'" data-value="'+t[0]+'" aria-label="'+t[1]+'" data-tip="'+t[1]+'">'+UI.ic(t[2])+'</button>';}).join('')+'</div></div>'+
    '<button type="button" class="nv" id="keys-btn">'+UI.ic('keyboard')+'<span class="nm">Keyboard shortcuts</span></button>'+
    '<p class="kept">'+UI.ic('lock')+'<span>Kept on this computer. HiveMind uploads nothing.</span></p>'+
    '<p class="ver">HiveMind '+E(UI.version())+'</p></div>';
  var body=document.getElementById('side-body');if(body)body.innerHTML=nav+foot;
  var top=document.querySelector('#side .side-top');
  if(top&&!document.getElementById('side-x'))top.insertAdjacentHTML('beforeend','<button type="button" class="btn quiet icon side-x" id="side-x" aria-label="Close the menu" data-tip="Close the menu">'+UI.ic('x')+'</button>');
  var crumbs='<nav class="crumbs" aria-label="Breadcrumb"><ol>'+(me?
      '<li><a href="/">'+UI.logo(18)+'<span class="home-t">Claude\u2019s memory</span></a></li><li class="crumb-pop">'+
      '<button type="button" class="crumb-btn" id="switch-btn" aria-expanded="false" aria-controls="switch-pop" aria-label="'+E(me.name)+': switch project">'+
      '<span class="nm">'+E(me.name)+'</span>'+UI.ic('down')+'</button><div class="pop" id="switch-pop" hidden><p class="pop-h" id="switch-h">Switch project</p>'+
      '<ul aria-labelledby="switch-h">'+projects.map(function(pr){var on=pr.id===here;
        return '<li><a href="'+E(pr.href)+'"'+(on?' aria-current="page"':'')+'>'+(pr.state?UI.mark(pr.state.mark):UI.ic('hex'))+'<span class="nm">'+E(pr.name)+'</span>'+(on?UI.ic('check'):'')+'</a></li>';}).join('')+
      '</ul><hr/><ul><li><a href="/">'+UI.ic('home')+'<span class="nm">All projects</span></a></li></ul></div></li>'
    :'<li><span class="here" aria-current="page">'+UI.logo(18)+'<span class="home-t">Claude\u2019s memory</span></span></li>')+'</ol></nav>';
  var pm=o.primary;
  document.getElementById('bar').innerHTML='<button type="button" class="btn quiet menu-btn" id="menu-btn" aria-expanded="false" aria-controls="side" aria-label="Menu" data-tip="Menu">'+
      UI.ic('menu')+'<span class="bt">Menu</span></button>'+crumbs+'<div class="topbar-r"><span class="fresh" id="fresh"></span>'+
    '<button type="button" class="btn quiet" id="refresh-btn" aria-label="Refresh" data-tip="Read the memory again">'+UI.ic('refresh')+'<span class="bt">Refresh</span></button>'+
    viewSeg('view-seg')+(pm?'<button type="button" class="btn pri" id="primary-btn" aria-label="'+E(pm.label)+'">'+UI.ic(pm.icon||'plus')+
      '<span class="bt">'+E(pm.label)+'</span><span class="bt-s">'+E(pm.short||'Add')+'</span></button>':'')+'</div>';
  UI.freshStamp();UI.applyTheme(false);UI.seen(UI.pageKey());
  if(!UI._wired)UI._wire();
  UI.flash();};
/* the project switcher in the breadcrumb: UI.popover(true|false); returns true when it closed one */
UI.popover=function(on){var b=document.getElementById('switch-btn'),p=document.getElementById('switch-pop');if(!b||!p)return false;
  if(on===false){if(p.hidden)return false;p.hidden=true;b.setAttribute('aria-expanded','false');if(p.contains(document.activeElement))b.focus();return true;}
  p.hidden=false;b.setAttribute('aria-expanded','true');var c=p.querySelector('[aria-current=page]')||p.querySelector('a');if(c)c.focus();return true;};
/* the sidebar as a drawer, below 1100px */
UI.drawer=function(open){var side=document.getElementById('side'),btn=document.getElementById('menu-btn'),scrim=document.getElementById('scrim');if(!side)return;
  if(open==null)open=!side.classList.contains('open');if(open&&!UI.narrow())return;var was=side.classList.contains('open');
  side.classList.toggle('open',!!open);if(scrim)scrim.hidden=!open;if(btn)btn.setAttribute('aria-expanded',String(!!open));
  ['bar','main'].forEach(function(id){var el=document.getElementById(id);if(!el)return;if(open)el.setAttribute('inert','');else el.removeAttribute('inert');});
  document.documentElement.style.overflow=open?'hidden':'';
  if(open){var f=side.querySelector('.sub [aria-current=page]')||side.querySelector('#side-body [aria-current]')||side.querySelector('#side-body a,#side-body button');
    setTimeout(function(){if(f)f.focus();},60);}
  else if(was&&btn&&side.contains(document.activeElement))btn.focus();};
UI._wire=function(){UI._wired=true;var bar=document.getElementById('bar'),side=document.getElementById('side');
  document.addEventListener('click',function(ev){var t=ev.target;
    if(!t.closest)return;
    if(t.closest('#refresh-btn')){location.reload();return;}
    if(t.closest('#menu-btn')){UI.drawer(true);return;}
    if(t.closest('#side-x')||t.closest('#scrim')){UI.drawer(false);return;}
    if(t.closest('#keys-btn')){UI.help();return;}
    if(t.closest('#search-btn')){UI.drawer(false);if(UI.onSearchAll)UI.onSearchAll();else UI.search();return;}
    if(t.closest('#primary-btn')){var pm=UI.shellOpts&&UI.shellOpts.primary;if(pm&&pm.onClick)pm.onClick();return;}
    if(t.closest('#switch-btn')){var p=document.getElementById('switch-pop');UI.popover(p.hidden);return;}
    if(!t.closest('.crumb-pop'))UI.popover(false);
    if(t.closest('#side-body a')&&side.classList.contains('open'))UI.drawer(false);});
  document.addEventListener('focusin',function(ev){var p=document.getElementById('switch-pop');
    if(p&&!p.hidden&&!ev.target.closest('.crumb-pop'))UI.popover(false);});
  document.addEventListener('keydown',function(ev){var p=document.getElementById('switch-pop');if(!p||p.hidden||!p.contains(ev.target))return;
    var all=[].slice.call(p.querySelectorAll('a')),i=all.indexOf(ev.target),k=ev.key;
    if(k==='ArrowDown'||k==='ArrowUp'){ev.preventDefault();all[(i+(k==='ArrowDown'?1:-1)+all.length)%all.length].focus();}
    else if(k==='Home'||k==='End'){ev.preventDefault();all[k==='Home'?0:all.length-1].focus();}});
  UI.listen('segmented',function(det){if(det.name==='view'&&det.value==='developer')UI.view('developer');
    if(det.name==='theme')UI.theme(det.value==='auto'?null:det.value);});
  function sc(){if(bar)bar.classList.toggle('scrolled',window.scrollY>4);}
  window.addEventListener('scroll',sc,{passive:true});sc();
  if(window.matchMedia)try{matchMedia('(max-width: 1099px)').addEventListener('change',function(m){if(!m.matches)UI.drawer(false);});}catch(err){}
  setInterval(UI.freshStamp,30000);};
