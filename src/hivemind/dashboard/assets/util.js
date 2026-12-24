/* Pure helpers shared by every dashboard page, in both views.
   Memory text is untrusted: repo content, git messages and AI agents write
   it. Every such string goes through E() before it reaches innerHTML or an
   attribute, and maps keyed by memory text are made with dict(). */
var root=document.documentElement;
function E(v){return String(v==null?'':v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function dict(){return Object.create(null);}
function fmt(n){n=+n||0;if(n>=1e6)return (Math.round(n/1e5)/10)+'M';if(n>=1e4)return (Math.round(n/1e2)/10)+'K';return n.toLocaleString();}
function ago(ts){if(!ts)return '—';var s=Math.max(0,(Date.now()-new Date(ts))/1000);if(isNaN(s))return '—';
  if(s<60)return 'just now';if(s<3600)return Math.floor(s/60)+'m ago';if(s<86400)return Math.floor(s/3600)+'h ago';
  if(s<2592000)return Math.floor(s/86400)+'d ago';if(s<31536000)return Math.floor(s/2592000)+'mo ago';return Math.floor(s/31536000)+'y ago';}
function hm(d){return d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hourCycle:'h23'});}
function plural(n,one,many){return n+' '+(n===1?one:(many||one+'s'));}
var TYPE={
  issue:{c:'var(--crit)',g:'!',l:'issue'},
  attempt:{c:'var(--warn)',g:'↻',l:'attempt',dk:1},
  fix:{c:'var(--good)',g:'✓',l:'fix'},
  decision:{c:'var(--accent)',g:'◆',l:'decision'},
  note:{c:'var(--neutral)',g:'•',l:'note'},
  hypothesis:{c:'var(--neutral)',g:'?',l:'hypothesis',hollow:1}};
var ORDER=['decision','fix','issue','attempt','note','hypothesis'];
function typeOf(t){return TYPE[t]||{c:'var(--neutral)',g:'·',l:t};}

/* how a project was left, read from its last session */
function leftState(events,lastTs,endType){
  if(!events)return {l:'empty',c:'var(--neutral)'};
  var days=(Date.now()-(lastTs?new Date(lastTs).getTime():0))/864e5;
  if(days>60)return {l:'idle · '+Math.round(days/30)+' mo',c:'var(--neutral)'};
  if(endType==='issue'||endType==='attempt')return {l:'mid-problem',c:'var(--serious)'};
  if(endType==='fix')return {l:'wrapped up',c:'var(--good)'};
  return {l:'capturing',c:'var(--accent)'};
}
function weekEnd(i,n){return new Date(Date.now()-(n-1-i)*7*864e5).toLocaleDateString(undefined,{month:'short',day:'numeric'});}
