/* Tidy up (SPEC D15): HiveMind's suggestions to keep Claude's memory short and
   correct, each acted on with a click and a confirmation. The review is asked
   for after the page has drawn (UI.review(): one request, shared with Overview
   and Decisions & notes), so this part draws late and calls UI.refocus() once
   it has. Removing and resolving go through their owners' confirmations
   (UI.removeMemory, UI.resolve, UI.editMemory); "Use the newer one" (retire)
   through this part's own. "Keep both" and "Leave it open" hide a suggestion on
   this page for the rest of the visit (sessionStorage, per project). Every
   memory string goes through E() or UI.text(); classes start with .td-. */
(function(){
var D=UI.D,PID=String(D.id||''),KEEP={decision:1,note:1,hypothesis:1},
  KEPT='hm-tidy-kept:'+PID,AT='hm-tidy-at:'+PID,OPEN='hm-tidy-open:'+PID,
  LEAD='Suggestions to keep Claude\u2019s memory short and correct. Nothing changes until you choose.',
  S={el:null,arg:'',last:null,drawn:null,cards:[],sel:dict(),busy:false,settled:false},HINT=null;

/* a save started on this page reloads it: where the user was, for when the item itself has gone */
try{if(sessionStorage.getItem('hm-flash')||sessionStorage.getItem('hm-focus'))HINT=JSON.parse(sessionStorage.getItem(AT)||'null');
  sessionStorage.removeItem(AT);}catch(err){HINT=null;}

/* the server's headlines, in developer words (review.py): what each one says */
var RX={
  where:/^(\d+) decisions about (.+) may disagree$/,
  alike:/^2 decisions read alike, but (.+)$/,
  both:/^2 decisions may disagree \(both about: (.+)\)$/,
  nums:/^their numbers differ \((.*)\)$/,
  rep:/^(.*?) \((identical|\d+% alike)\)(?:, but (.+))?$/,
  q1:/^Open issue #?(\d+) has had no activity for (\d+) days$/,
  qn:/^(\d+) open issues have had no activity for (\d+) days or more$/,
  gone:/ points? at (.+), which no longer exists$/,
  sDec:/^([\d,]+) decisions are in use and the summary has room for ([\d,]+): the ([\d,]+) oldest/,
  sIss:/^([\d,]+) open issues?: (.+?)\.(?: The oldest)?$/,
  sPur:/^The project purpose is ([\d,]+) characters; the summary shows the first ([\d,]+)/};
/* two arrows passing: "these may give two answers" (the core set has no such icon) */
var SWAP='<path d="M4.5 8.5h14.5M15.5 5l3.5 3.5-3.5 3.5"/><path d="M19.5 15.5H5M8.5 12 5 15.5 8.5 19"/>';
var CHECK='<path d="m6.5 12.6 3.6 3.6 7.6-8"/>';

/* ---------- small words ---------- */
function num(s){return +String(s==null?'':s).replace(/,/g,'')||0;}
function pn(id){var s=String(id==null?'':id);return 'Problem '+(/^\d+$/.test(s)?String(+s):s);}
function what(m){return m.type==='decision'?'decision':m.type==='hypothesis'?'unconfirmed idea':m.type==='note'?'note':'memory';}
function an(w){return (/^[aeiou]/i.test(w)?'An ':'A ')+w;}
function list(a){a=a.filter(Boolean);return a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];}
function noun(w){w=String(w||'');return /^hypothes/.test(w)?'unconfirmed ideas':/^entr/.test(w)?'memories':w;}
function ic(name,o){return name==='swap'||name==='ok'?'<svg class="i'+(o&&o.size===16?' s16':'')+'" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'+(name==='swap'?SWAP:CHECK)+'</svg>':UI.ic(name,o);}
/* memory text in a dialog: escaped, "#0003" in words, no links (a link would leave the dialog open behind) */
function plain(s){return UI.text(s).replace(/<a [^>]*>(Problem \d+)<\/a>/g,'$1');}
function ms(ts){var d=UI.date(ts);return d?d.getTime():0;}
function why(w){var m=RX.nums.exec(w),p;
  if(m){p=m[1].split(' / ');return p.length===2?'Their numbers differ: one says '+p[0]+', the other '+p[1]+'.':'Their numbers differ.';}
  if(/says 'not'/.test(w))return 'Only one of them says \u201cnot\u201d.';
  return '';}

/* ---------- the suggestions hidden on this page ("Keep both", "Leave it open") ---------- */
function fkey(f){var ids=(f.ids||[]).slice().sort();return f.kind+':'+(ids.length?ids.join(','):String(f.headline||''));}
function kept(){try{var a=JSON.parse(sessionStorage.getItem(KEPT)||'[]');return Array.isArray(a)?a:[];}catch(err){return [];}}
function setKept(a){try{if(a.length)sessionStorage.setItem(KEPT,JSON.stringify(a));else sessionStorage.removeItem(KEPT);}catch(err){}}
function shown(r){var k=kept();return (r&&r.ok&&r.findings||[]).filter(function(f){return k.indexOf(fkey(f))<0;});}
function count(r){return r&&r.ok?UI.n(shown(r).length):'';}
function opened(){try{var a=JSON.parse(sessionStorage.getItem(OPEN)||'[]');return Array.isArray(a)?a:[];}catch(err){return [];}}

/* ---------- what the suggestions name ---------- */
function evOf(id){var r=S.drawn,e=r&&r.entries&&r.entries[id];return e&&e.id?e:UI.ev(id);}
function prOf(id){var r=S.drawn,a=UI.issue(id),b=r&&r.issues&&r.issues[id],o={};if(!a&&!b)return null;
  [a,b].forEach(function(x){if(x)Object.keys(x).forEach(function(k){if(x[k]!=null)o[k]=x[k];});});return o;}
/* a row: {id, is:'ev'|'pr', m, tick, edit, pre (the server suggests it), keep (the server keeps it), path} */
function rowOf(id,o){o=o||{};var m=evOf(id),it;
  if(m)return {id:m.id,is:'ev',m:m,tick:!!KEEP[m.type],edit:!!KEEP[m.type],pre:!!o.pre&&!!KEEP[m.type],keep:!!o.keep,path:o.path||''};
  it=prOf(id);
  if(it&&it.id)return {id:it.id,is:'pr',m:it,tick:it.status==='open',edit:false,pre:!!o.pre&&it.status==='open',keep:!!o.keep,path:o.path||''};
  return null;}
function rowTime(rw){return rw.is==='ev'?ms(rw.m.ts):ms(rw.m.opened||rw.m.last);}
function byTime(a,b){return rowTime(a)-rowTime(b);}
function rowsOf(ids,o){return (ids||[]).map(function(id){return rowOf(id,o?o(id):null);}).filter(Boolean);}
function canRetire(o,n){return o.type==='decision'&&n.type==='decision'&&!o.by&&!n.by&&!n.supersedes;}

/* ---------- one card per suggestion (the gone files share one) ---------- */
function conflictCard(f){var h=String(f.headline||''),m,rows=rowsOf(f.ids).sort(byTime),say='They may give Claude different answers.',c;
  c={kind:'conflict',f:[f],eyebrow:'Might disagree',icon:'swap',tone:'warn',wide:true,rows:rows,title:'These decisions may disagree'};
  if((m=RX.where.exec(h)))c.title=UI.n(+m[1])+' decisions about '+UI.fileName(m[2])+' may disagree';
  else if((m=RX.alike.exec(h))){c.title='2 decisions read alike but may disagree';say=why(m[1])||say;}
  else if((m=RX.both.exec(h))){c.title='2 decisions may disagree';say='Both mention '+list(m[1].split(/,\s*/))+'.';}
  if(rows.length===2&&rows[0].is==='ev'&&rows[1].is==='ev'&&rows[0].m.type==='decision'&&rows[1].m.type==='decision'){
    c.type='pair';c.older=rows[0].m;c.newer=rows[1].m;c.retire=canRetire(c.older,c.newer);
    c.sub=E(say)+(c.retire?' If the newer one holds now, use it. If both hold, keep both.':' If the newer one holds now, remove the older one. If both hold, keep both.');
    if(!c.retire&&c.newer.supersedes)c.note='The newer one already replaces another decision, so it cannot also replace this one.';
    c.keepWord='Keep both';c.keptMsg='Kept both. It may be suggested again.';}
  else{c.type='list';
    c.sub=E(say)+' Edit or remove the ones that no longer hold. If they all hold, keep '+(rows.length===2?'both':'all')+'.';
    c.keepWord=rows.length===2?'Keep both':'Keep all';c.keptMsg=(rows.length===2?'Kept both.':'Kept all.')+' It may be suggested again.';}
  if(!rows.length)return plainCard(f);
  return c;}

function repeatCard(f){var h=String(f.headline||''),m=RX.rep.exec(h),act=f.act||[],keep=f.keep||'',isPr=/open issues? describe/.test(h),w,c;
  var rows=rowsOf(f.ids,function(id){return {pre:act.indexOf(id)>=0,keep:id===keep};}).sort(byTime),n=rows.length;
  if(!n)return plainCard(f);
  c={kind:'repeat',type:'list',f:[f],eyebrow:'Repeats',icon:'copy',tone:'accent',rows:rows};
  var alike=m&&m[2]==='identical'?'They are identical.':m?'They are '+m[2]+'.':'';
  if(isPr){c.title=UI.n(n)+' open problems describe the same thing';
    c.sub=E(alike)+' Mark the repeat'+(act.length>1?'s':'')+' as resolved, or leave '+(n===2?'both':'them')+' open.';
    c.keepWord=n===2?'Leave both open':'Leave them open';c.keptMsg='Left open. They may be suggested again.';}
  else{if(/^A note repeats a decision/.test(h))c.title='A note repeats a decision';
    else{w=/^(\d+) (\w+) say the same thing/.exec(h);c.title=w?UI.n(+w[1])+' '+noun(w[2])+' say the same thing':'These say the same thing';}
    c.sub=E(alike)+(act.length>1?' The suggested ones are ticked. The one marked Stays is kept.':' The suggested one is ticked. The one marked Stays is kept.');
    c.keepWord=n===2?'Keep both':'Keep all';c.keptMsg=(n===2?'Kept both.':'Kept all.')+' It may be suggested again.';}
  if(m&&m[3])c.warn=(why(m[3])||'They may not say quite the same thing.')+' Check before you remove one.';
  return c;}

function quietCard(f){var h=String(f.headline||''),m1=RX.q1.exec(h),rows=rowsOf(f.ids).filter(function(rw){return rw.is==='pr';}),c;
  if(!rows.length)return plainCard(f);
  c={kind:'stale',f:[f],eyebrow:'Out of date',icon:'clock',tone:'',rows:rows};
  if(rows.length===1){var it=rows[0].m,last=UI.date(it.last),gap=last?UI.gap(UI.T0-last.getTime()):m1?UI.pl(+m1[2],'day'):'a while';
    rows[0].tick=false;c.type='one';
    c.title=pn(it.id)+' has been quiet for '+gap;
    c.sub=(last?'Nothing has happened on it since '+E(UI.short(last))+'. ':'')+'If it is fixed or no longer matters, mark it as resolved. Otherwise leave it open.';
    c.keepWord='Leave it open';c.keptMsg='Left open. It may be suggested again.';}
  else{c.type='list';c.title=UI.n(rows.length)+' problems have been quiet for a month or more';
    c.sub='If one is fixed or no longer matters, tick it and mark it as resolved. Leave the rest open.';
    c.keepWord='Leave them open';c.keptMsg='Left open. They may be suggested again.';c.wide=rows.length>3;}
  return c;}

function goneCard(fs){var rows=[],seen=dict(),c;
  fs.forEach(function(f){var m=RX.gone.exec(String(f.headline||'')),path=m?m[1]:'';
    rowsOf(f.ids,function(){return {path:path};}).forEach(function(rw){if(!seen[rw.id]){seen[rw.id]=1;rows.push(rw);}});});
  if(!rows.length)return fs.map(plainCard);
  c={kind:'stale',f:fs,eyebrow:'Out of date',icon:'file',tone:'',rows:rows};
  if(rows.length===1){var rw=rows[0],w=rw.is==='pr'?'problem':what(rw.m),file=E(UI.fileName(rw.path||rw.m.loc||''));
    rw.tick=false;c.type='one';c.title=an(w)+' names a file that no longer exists';
    if(rw.is==='pr'){c.sub=file+' is no longer in the project. If the problem is fixed or no longer matters, mark it as resolved.';
      c.keepWord='Leave it open';c.keptMsg='Left open. It may be suggested again.';}
    else{c.sub=file+' is no longer in the project. If it moved, edit the '+w+' to name the new place. If the '+w+' no longer holds, remove it.';
      c.keepWord='Keep it';c.keptMsg='Kept. It may be suggested again.';}}
  else{var evs=rows.filter(function(x){return x.is==='ev';}).length,prs=rows.length-evs;
    c.type='list';c.wide=rows.length>3;
    c.title=UI.n(rows.length)+' '+(prs&&evs?'memories and problems':prs?'problems':'memories')+' name files that no longer exist';
    c.sub='The files they name are no longer in the project. If one moved, edit it to name the new place. If it no longer holds, tick it and '+(prs&&!evs?'mark it as resolved.':'remove it.');
    c.keepWord='Keep them';c.keptMsg='Kept. They may be suggested again.';}
  return c;}

function sizeCard(f){var h=String(f.headline||''),m,c={kind:'size',type:'size',f:[f],eyebrow:'Briefing too long',icon:'layers',tone:'',rows:[],
    keepWord:'Hide this',keptMsg:'Hidden. It may be suggested again.'};
  if((m=RX.sDec.exec(h))){var total=num(m[1]),room=num(m[2]),left=num(m[3]);
    c.title='Claude\u2019s briefing has room for '+UI.n(room)+' of '+UI.n(total)+' decisions';
    c.sub='The '+UI.n(left)+' oldest are left out, so Claude does not see them when a chat starts. They stay in memory, and Claude finds them when it searches. Edit or remove the ones that no longer hold.';
    c.go={href:'#decisions',label:'Open Decisions & notes'};c.slot='size:decisions';c.more='Show the '+UI.pl(left,'decision')+' left out';
    c.rows=rowsOf(f.ids);}
  else if((m=RX.sIss.exec(h))){var tot=num(m[1]),x=/([\d,]+) are listed by id only/.exec(m[2]),y=/([\d,]+) failed attempts? left out/.exec(m[2]);
    x=x?num(x[1]):0;y=y?num(y[1]):0;
    var them=y===1?'it':'them',fails=y?UI.pl(y,'thing')+' that didn\u2019t work':'';
    if(x){c.title='Claude\u2019s briefing names '+UI.pl(x,'open problem')+' by number only';
      c.sub='There are '+E(UI.pl(tot,'open problem'))+', and the briefing has room for the details of '+UI.n(Math.max(0,tot-x))+'. Claude sees only the number of the rest when a chat starts.'+
        (y?' '+E(fails.charAt(0).toUpperCase()+fails.slice(1))+(y===1?' is':' are')+' left out too, so Claude may try '+them+' again.':'')+' Mark the ones that are done as resolved.';}
    else{c.title='Claude\u2019s briefing leaves out '+(fails||'some things that didn\u2019t work');
      c.sub='There is no room for '+them+' when a chat starts, so Claude may try '+them+' again. Mark the problems that are done as resolved to make room.';}
    c.go={href:'#problems',label:'Open Problems'};c.slot='size:problems';c.rows=rowsOf(f.ids);c.more=c.rows.length?'Show the '+UI.pl(c.rows.length,'problem'):'';}
  else if((m=RX.sPur.exec(h))){c.title='The project purpose is too long for Claude\u2019s briefing';
    c.sub='It is '+UI.n(num(m[1]))+' characters, and the briefing shows the first '+UI.n(num(m[2]))+', so Claude reads only part of it. Ask Claude to shorten it to two or three sentences.';
    c.go={href:'#overview',label:'See the purpose in Overview'};}
  else{c.title='Claude\u2019s briefing is too long';c.sub=E(dev(h));c.go={href:'#decisions',label:'Open Decisions & notes'};c.rows=rowsOf(f.ids);
    c.slot='size:other';c.more=c.rows.length?'Show the '+UI.pl(c.rows.length,'memory','memories'):'';}
  return c;}

/* anything else the server may say one day: its own words, made plain */
function dev(h){return String(h||'').replace(/\b[Ii]ssue #?(\d{1,6})\b/g,function(x,n){return 'Problem '+(+n);}).replace(/#(\d{1,6})\b/g,function(x,n){return 'Problem '+(+n);}).replace(/\bissues\b/g,'problems').replace(/\bissue\b/g,'problem')
  .replace(/\bentries\b/g,'memories').replace(/\bentry\b/g,'memory');}
function plainCard(f){var rows=rowsOf(f.ids);rows.forEach(function(rw){rw.tick=false;rw.pre=false;});
  return {kind:f.kind==='stale'||f.kind==='repeat'||f.kind==='conflict'||f.kind==='size'?f.kind:'other',type:'plain',f:[f],
    eyebrow:{conflict:'Might disagree',repeat:'Repeats',stale:'Out of date',size:'Briefing too long'}[f.kind]||'Suggestion',
    icon:'tidy',tone:'',title:dev(f.headline)||'A suggestion',sub:'',rows:rows,keepWord:'Hide this',keptMsg:'Hidden. It may be suggested again.'};}

function build(fs){var g={conflict:[],repeat:[],quiet:[],gone:[],size:[],other:[]},out=[];
  fs.forEach(function(f){var h=String(f.headline||'');
    if(f.kind==='conflict')g.conflict.push(f);
    else if(f.kind==='repeat')g.repeat.push(f);
    else if(f.kind==='stale'&&(RX.q1.test(h)||RX.qn.test(h)))g.quiet.push(f);
    else if(f.kind==='stale'&&RX.gone.test(h))g.gone.push(f);
    else if(f.kind==='size')g.size.push(f);
    else g.other.push(f);});
  out=out.concat(g.conflict.map(conflictCard),g.repeat.map(repeatCard),g.quiet.map(quietCard),g.gone.length?goneCard(g.gone):[],g.size.map(sizeCard),g.other.map(plainCard));
  var cards=[];out.forEach(function(c){if(c)cards=cards.concat(c);});
  /* two columns from 1100px, two cards of a kind side by side: one left alone takes the full width */
  var run=[];function endRun(){if(run.length%2)run[run.length-1].wide=true;run=[];}
  cards.forEach(function(c,i){c.i=i;c.dom='td-c'+i;c.key=c.f.map(fkey).join('|');
    c.ids=[];c.rows.forEach(function(rw){c.ids.push(rw.id);});c.f.forEach(function(f){(f.ids||[]).forEach(function(id){if(c.ids.indexOf(id)<0)c.ids.push(id);});});
    if(c.wide||run.length&&run[0].kind!==c.kind)endRun();if(!c.wide)run.push(c);
    var had=S.sel[c.key],s=dict();
    c.rows.forEach(function(rw){if(rw.tick&&(had?had[rw.id]:rw.pre))s[rw.id]=true;});S.sel[c.key]=s;});
  endRun();
  return cards;}

/* ---------- the HTML ---------- */
function btn(act,icon,label,o){o=o||{};
  return '<button type="button" class="btn'+(o.cls?' '+o.cls:'')+'" data-td="'+act+'"'+(o.id?' data-id="'+E(o.id)+'"':'')+
    (o.key?' data-focus-key="'+E(o.key)+'"':'')+(o.desc?' aria-describedby="'+E(o.desc)+'"':'')+'>'+(icon?ic(icon):'')+'<span class="bt">'+E(label)+'</span></button>';}
function fileBit(path){return '<span class="td-f" title="'+E(path)+'">'+UI.ic('file',{size:14})+'<span>'+E(UI.fileName(path))+'</span></span>';}
function evMeta(rw){var m=rw.m,k=UI.kind(m),a=['<span class="td-k">'+E(k.word)+'</span>',UI.when(m.ts,UI.stamp(m.ts))];
  if(rw.path||m.loc)a.push(fileBit(rw.path||m.loc));return a;}
function prMeta(rw,link){var it=rw.m,tr=+it.tried||0,fl=+it.failed||0,open=it.status==='open',
  a=[link?'<a href="'+E(UI.href('problems',it.id))+'">'+E(pn(it.id))+'</a>':'<span>'+E(pn(it.id))+'</span>',
    UI.sw(open?{mark:'open',tone:'warn'}:{mark:'resolved',tone:'good'},open?'Open':'Resolved')];
  if(tr||open)a.push('<span>'+E(tr?UI.n(tr)+' tried':'Nothing tried yet')+'</span>');
  if(fl)a.push('<span>'+E(UI.n(fl)+' didn\u2019t work')+'</span>');
  if(it.last)a.push('<span>Last activity '+UI.when(it.last)+'</span>');
  if(rw.path||it.loc)a.push(fileBit(rw.path||it.loc));
  return a;}
function rowHtml(c,rw,k){var id=c.dom+'-r'+k,tid=id+'-x',key=(rw.is==='pr'?'pr:':'ev:')+rw.id,on=!!S.sel[c.key][rw.id],
    text=rw.is==='pr'?UI.text(rw.m.title||''):UI.text(rw.m.text||'')+(rw.m.cut?'\u2026':''),meta=rw.is==='pr'?prMeta(rw,rw.tick):evMeta(rw),chips='',box,lab;
  if(rw.pre)chips+=UI.chip('accent','Suggested');
  if(rw.keep)chips+='<span class="td-stays">'+UI.chip('good',rw.is==='pr'?'Stays open':'Stays','check')+'</span>';
  if(rw.tick){box='<label class="td-box"><input type="checkbox" class="td-tick" id="'+id+'" data-id="'+E(rw.id)+'" data-kind="'+rw.is+'" data-focus-key="'+E(key)+'"'+(on?' checked':'')+'/></label>';
    lab='<label class="td-x" for="'+id+'"><span class="td-clamp" id="'+tid+'">'+text+'</span></label>';}
  else{box='';
    lab=rw.is==='pr'?'<a class="td-x td-xl" href="'+E(UI.href('problems',rw.id))+'" data-focus-key="'+E(key)+'"><span class="td-clamp" id="'+tid+'">'+text+'</span></a>':
      '<p class="td-x"><span class="td-clamp" id="'+tid+'">'+text+'</span></p>';}
  return '<li class="td-row'+(rw.tick?'':' td-fixed')+(on?' on':'')+'" data-id="'+E(rw.id)+'">'+box+'<div class="td-rb">'+lab+
    '<button type="button" class="link td-more" data-td="more" aria-controls="'+tid+'" aria-expanded="false" hidden>Show all</button>'+
    '<p class="td-meta"><span class="td-dl">'+meta.join('')+'</span>'+chips+'</p></div>'+
    (rw.edit&&c.type!=='one'?'<div class="td-ra">'+btn('edit','edit','Edit\u2026',{id:rw.id,cls:'quiet',desc:tid,key:rw.tick?'':key})+'</div>':'')+'</li>';}
function listHtml(c,label){return '<ul class="td-list'+(c.rows.length>4?' td-long':'')+'" aria-label="'+E(label||c.title)+'">'+c.rows.map(function(rw,k){return rowHtml(c,rw,k);}).join('')+'</ul>';}
function tickable(c){var ev=0,pr=0;c.rows.forEach(function(rw){if(rw.tick){if(rw.is==='pr')pr++;else ev++;}});return {ev:ev,pr:pr,all:ev+pr};}
function tickLine(c){return '<p class="td-tl"><span class="td-dl"><span class="td-nt" aria-live="polite"></span>'+
  '<span><button type="button" class="link td-all" data-td="all" aria-describedby="'+c.dom+'-t">Tick all</button></span></span></p>';}
function tickActs(c){var t=tickable(c),d=c.dom+'-t';
  return (t.ev?btn('remove','trash','Remove\u2026',{desc:d}):'')+(t.pr?btn('resolve','check','Mark as resolved\u2026',{desc:d}):'');}
function well(m,word,cls,extra,id){
  return '<div class="td-w td-w-'+cls+'" role="group" aria-labelledby="'+id+'-l">'+
    '<p class="td-wl" id="'+id+'-l"><span class="td-dl"><b>'+E(word)+'</b><span><span class="sr">, </span>'+UI.when(m.ts,UI.stamp(m.ts))+'</span>'+
    (extra?'<span><span class="sr">, </span>'+E(extra)+'</span>':'')+'</span></p>'+
    '<p class="td-wx td-clamp" id="'+id+'-x">'+UI.text(m.text||'')+(m.cut?'\u2026':'')+'</p>'+
    '<button type="button" class="link td-more" data-td="more" aria-controls="'+id+'-x" aria-expanded="false" hidden>Show all</button></div>';}
function bodyHtml(c){var t=tickable(c);
  if(c.type==='pair'){var a=ms(c.older.ts),b=ms(c.newer.ts);
    return '<div class="td-pair">'+well(c.older,'Older','o','',c.dom+'-o')+well(c.newer,'Newer','n',a&&b&&b>a?UI.gap(b-a)+' later':'',c.dom+'-n')+'</div>'+
      (c.note?'<p class="td-note">'+UI.ic('info',{size:16})+'<span>'+E(c.note)+'</span></p>':'');}
  if(c.type==='size'){if(!c.rows.length||!c.more)return '';var open=opened().indexOf(c.slot)>=0;
    return '<details class="disc td-disc" data-slot="'+E(c.slot)+'"'+(open?' open':'')+'><summary>'+UI.ic('right',{size:16})+E(c.more)+'</summary><div class="disc-b">'+
      listHtml(c,c.more)+(t.all?tickLine(c)+'<div class="td-acts td-in">'+tickActs(c)+'</div>':'')+'</div></details>';}
  return (c.warn?'<p class="td-warn">'+UI.mark('issue')+'<span>'+E(c.warn)+'</span></p>':'')+listHtml(c)+(t.all&&c.type!=='one'?tickLine(c):'');}
function footHtml(c){var d=c.dom+'-t',main='',rw=c.rows[0];
  if(c.type==='pair')main=(c.retire?btn('retire','ok','Use the newer one\u2026',{desc:d,key:'ev:'+c.newer.id}):btn('remove','trash','Remove the older one\u2026',{id:c.older.id,desc:d}))+
    btn('edit','edit','Edit the older one\u2026',{id:c.older.id,desc:d,key:'ev:'+c.older.id});
  else if(c.type==='one'&&rw.is==='pr')main=rw.m.status==='open'?btn('resolve','check','Mark as resolved\u2026',{id:rw.id,desc:d}):'';
  else if(c.type==='one')main=rw.edit?btn('remove','trash','Remove the '+what(rw.m)+'\u2026',{id:rw.id,desc:d})+btn('edit','edit','Edit the '+what(rw.m)+'\u2026',{id:rw.id,desc:d,key:'ev:'+rw.id}):'';
  else if(c.type==='size')main=c.go?'<a class="btn" href="'+E(c.go.href)+'" aria-describedby="'+d+'">'+E(c.go.label)+UI.ic('arrow')+'</a>':'';
  else if(c.type!=='plain')main=tickActs(c);
  return '<div class="td-acts">'+main+'</div><button type="button" class="btn quiet td-dis" data-td="keep" aria-describedby="'+d+'">'+E(c.keepWord)+'</button>';}
function cardHtml(c){var d=c.dom;
  return '<article class="card td-card td-'+c.kind+(c.wide?' wide':'')+'" id="'+d+'" data-card="'+c.i+'" data-focus-key="'+E('td:'+c.key)+'" aria-labelledby="'+d+'-t">'+
    '<header class="td-ch"><span class="tile'+(c.tone?' '+c.tone:'')+'">'+ic(c.icon)+'</span><div class="td-cht">'+
      '<p class="td-eb">'+E(c.eyebrow)+'</p><h3 class="td-t" id="'+d+'-t">'+E(c.title)+'</h3>'+(c.sub?'<p class="td-sub">'+c.sub+'</p>':'')+'</div></header>'+
    '<div class="td-cb">'+bodyHtml(c)+'</div><div class="td-cf">'+footHtml(c)+'</div></article>';}
function sumHtml(fs,hidden){var n={conflict:0,repeat:0,stale:0,size:0,other:0},parts=[];
  fs.forEach(function(f){n[f.kind in n?f.kind:'other']++;});
  if(n.conflict)parts.push(UI.pl(n.conflict,'possible disagreement'));
  if(n.repeat)parts.push(UI.pl(n.repeat,'repeat'));
  if(n.stale)parts.push(UI.n(n.stale)+' out of date');
  if(n.size)parts.push(UI.n(n.size)+' about the briefing');
  if(n.other)parts.push(UI.n(n.other)+' other');
  return '<p class="td-sum"><b>'+E(UI.pl(fs.length,'suggestion'))+'</b>'+(parts.length>1?'<span>: '+E(list(parts))+'.</span>':'')+
    (hidden?' <span class="td-hid"><span class="td-dl"><span>'+E(UI.n(hidden))+' hidden on this page</span><span><span class="sr">, </span><button type="button" class="link" data-td="unkeep">Show '+(hidden===1?'it':'them')+' again</button></span></span></span>':'')+'</p>';}
function waitHtml(){var sk='<div class="card td-card td-skel"><div class="td-ch"><span class="tile"></span><div class="td-cht"><i class="td-sk w1"></i><i class="td-sk w2"></i><i class="td-sk w3"></i></div></div>'+
    '<i class="td-sk w4"></i><i class="td-sk w5"></i></div>';
  return '<div class="td-wait" tabindex="-1">'+UI.loading('Checking Claude\u2019s memory\u2026')+'<div class="td-grid" aria-hidden="true">'+sk+sk+'</div></div>';}
function errHtml(r){var msg=String(r&&r.error||'');if(!msg||msg==='The check did not finish.')msg='Check again in a moment. If it keeps failing, reload the page.';
  return '<div class="td-err">'+UI.empty({icon:'warn',title:'The check did not finish.',text:msg,
    actions:'<button type="button" class="btn" data-td="again">'+UI.ic('refresh')+'<span class="bt">Try again</span></button>'})+'</div>';}
function clearHtml(hidden){
  return '<div class="td-clear'+(hidden?' td-kept':'')+'" tabindex="-1" data-focus-key="td:clear">'+
    '<div class="td-glyph" aria-hidden="true"><span class="td-halo"></span>'+UI.logo(64)+'<span class="td-ok">'+ic('ok')+'</span>'+
      '<span class="td-spark s1">'+UI.ic('sparkles',{size:16})+'</span><span class="td-spark s2">'+UI.ic('sparkles',{size:14})+'</span></div>'+
    '<h2 class="td-clear-t">'+(hidden?'Nothing left to tidy.':'Nothing to tidy.')+'</h2>'+
    '<p class="td-clear-x">'+(hidden?E(UI.pl(hidden,'suggestion'))+(hidden===1?' is':' are')+' hidden on this page.':'Claude\u2019s memory looks short and correct.')+'</p>'+
    (hidden?'<button type="button" class="link td-again" data-td="unkeep">Show '+(hidden===1?'it':'them')+' again</button>':'')+'</div>';}

/* ---------- drawing ---------- */
function bodyEl(){return S.el&&S.el.querySelector('.td-body');}
function draw(r){var body=bodyEl();S.drawn=r;if(!body)return;
  if(!r||!r.ok){S.cards=[];body.innerHTML=errHtml(r);return;}
  var fs=shown(r),hidden=r.findings.length-fs.length;S.cards=build(fs);
  if(!S.cards.length){body.innerHTML=clearHtml(hidden);return;}
  body.innerHTML=sumHtml(fs,hidden)+'<div class="td-grid">'+S.cards.map(cardHtml).join('')+'</div>';
  S.cards.forEach(sync);
  if(window.requestAnimationFrame)requestAnimationFrame(measure);else measure();}
/* "Show all" only under a text that is cut short */
function measure(){if(!S.el)return;
  [].forEach.call(S.el.querySelectorAll('.td-more'),function(b){var x=document.getElementById(b.getAttribute('aria-controls'));if(!x)return;
    if(b.getAttribute('aria-expanded')==='true'){b.hidden=false;return;}b.hidden=!(x.scrollHeight>x.clientHeight+2);});}
function more(b){var x=document.getElementById(b.getAttribute('aria-controls')),on=b.getAttribute('aria-expanded')!=='true';if(!x)return;
  x.classList.toggle('td-open',on);b.setAttribute('aria-expanded',on?'true':'false');b.textContent=on?'Show less':'Show all';}
/* the ticks, the "1 of 2 ticked" line and the buttons that act on them */
function sync(c){var art=document.getElementById(c.dom);if(!art)return;var s=S.sel[c.key]||dict(),t=0,all=0,ev=0,pr=0;
  [].forEach.call(art.querySelectorAll('.td-tick'),function(b){var on=!!s[b.getAttribute('data-id')],li=b.closest('.td-row');b.checked=on;all++;
    if(on){t++;if(b.getAttribute('data-kind')==='pr')pr++;else ev++;}if(li)li.classList.toggle('on',on);});
  var nt=art.querySelector('.td-nt'),ab=art.querySelector('.td-all');
  if(nt)nt.textContent=UI.n(t)+' of '+UI.n(all)+' ticked';
  if(ab)ab.textContent=all&&t===all?'Untick all':'Tick all';
  label(art.querySelector('[data-td="remove"]:not([data-id])'),ev,ev?'Remove '+UI.pl(ev,'memory','memories')+'\u2026':'Remove\u2026');
  label(art.querySelector('[data-td="resolve"]:not([data-id])'),pr,pr?'Mark '+UI.pl(pr,'problem')+' as resolved\u2026':'Mark as resolved\u2026');}
function label(b,n,text){if(!b)return;b.querySelector('.bt').textContent=text;if(n)b.removeAttribute('aria-disabled');else b.setAttribute('aria-disabled','true');}
function picked(c){var s=S.sel[c.key]||dict(),out={ev:[],pr:[]};c.rows.forEach(function(rw){if(rw.tick&&s[rw.id])out[rw.is].push(rw.id);});return out;}
function cardOf(el){var art=el&&el.closest('.td-card');return art?S.cards[+art.getAttribute('data-card')]||null:null;}

/* ---------- focus ---------- */
function focusKey(keys){for(var i=0;i<keys.length;i++){if(!keys[i])continue;var el=S.el&&S.el.querySelector('[data-focus-key="'+UI.cssq(keys[i])+'"]');
  if(el&&el.getClientRects().length&&UI.focus(el))return true;}return false;}
function neighbours(c){var a=S.cards[c.i+1],b=S.cards[c.i-1];return [a?'td:'+a.key:'',b?'td:'+b.key:'','td:clear'].filter(Boolean);}
/* before handing over to another part's flow (it reloads the page when it saves) */
function hint(c){try{sessionStorage.setItem(AT,JSON.stringify({card:'td:'+c.key,near:neighbours(c),t:Date.now()}));}catch(err){}}
function settle(){var h1=S.el.querySelector('h1.title'),ok=false;
  if(!S.settled){S.settled=true;ok=UI.refocus();
    if(!ok&&HINT&&Date.now()-(+HINT.t||0)<180000)ok=focusKey([HINT.card].concat(HINT.near||[]));
    HINT=null;}
  if(h1)h1.setAttribute('data-focus-key','title');
  if(!ok)ok=UI.refocus();
  if(!ok&&S.arg)target(S.arg);}
/* #tidy/<memory or problem id>: the card that names it */
function target(arg){var c=null;if(!arg||!S.el)return false;
  S.cards.some(function(x){if(x.ids.indexOf(arg)>=0||x.kind===arg){c=x;return true;}return false;});
  var art=c&&document.getElementById(c.dom);if(!art)return false;
  try{art.scrollIntoView({block:'center',behavior:UI.reduced()?'auto':'smooth'});}catch(err){art.scrollIntoView();}
  UI.focus(art,true);art.classList.remove('td-flash');void art.offsetWidth;art.classList.add('td-flash');return true;}
function show(r){if(!S.el||!document.contains(S.el)||r===S.drawn||S.busy)return;draw(r);settle();}

/* ---------- acting ---------- */
function nudge(c,msg){var b=document.getElementById(c.dom);b=b&&b.querySelector('.td-tick');if(b)b.focus();UI.toast(msg);}
function remove(c,b){var ids=b.hasAttribute('data-id')?[b.getAttribute('data-id')]:picked(c).ev;
  if(!ids.length){nudge(c,'Tick the memories to remove first.');return;}
  hint(c);UI.removeMemory(b.hasAttribute('data-id')?ids[0]:ids);}
function resolve(c,b){var ids=b.hasAttribute('data-id')?[b.getAttribute('data-id')]:picked(c).pr;
  if(!ids.length){nudge(c,'Tick the problems to mark as resolved first.');return;}
  hint(c);UI.resolve(b.hasAttribute('data-id')?ids[0]:ids);}
function all(c){var s=S.sel[c.key]||(S.sel[c.key]=dict()),t=tickable(c),on=picked(c),every=on.ev.length+on.pr.length===t.all;
  c.rows.forEach(function(rw){if(!rw.tick)return;if(every)delete s[rw.id];else s[rw.id]=true;});sync(c);}
/* "Keep both", "Leave it open", "Keep them", "Hide this": gone from this page, the focus to the next card */
function keep(c){var k=kept();c.f.forEach(function(f){var x=fkey(f);if(k.indexOf(x)<0)k.push(x);});setKept(k);
  var at=c.i;draw(S.drawn);UI.setCount('tidy',count(S.drawn));
  var nx=S.cards[at]||S.cards[at-1],el=nx&&document.getElementById(nx.dom);
  if(el)UI.focus(el);else focusKey(['td:clear']);UI.toast(c.keptMsg);}
function unkeep(){var r=S.drawn,n=r&&r.ok?r.findings.length-shown(r).length:0;setKept([]);draw(S.drawn);UI.setCount('tidy',count(S.drawn));
  var s=S.el.querySelector('.td-sum');if(s)UI.focus(s,true);UI.toast(n===1?'The hidden suggestion is back.':'The hidden suggestions are back.');}
/* the server's refusals name ids: say them in this page's words */
function sayRetire(msg){msg=String(msg||'');
  if(/already replaces/.test(msg))return 'The newer decision already replaces another one, so it cannot also replace this one. Nothing was changed.';
  if(/already replaced/.test(msg))return 'The older decision is already marked as replaced. Reload the page to see it. Nothing was changed.';
  if(/cannot replace/.test(msg))return 'These two decisions already point at each other, so one cannot replace the other. Nothing was changed.';
  if(/not a decision|No entry|not found|no event/i.test(msg))return 'One of these decisions is not in this project any more. Reload the page, then try again.';
  return /evt_/.test(msg)||!msg?'HiveMind could not mark it as replaced. Nothing was changed. Reload the page, then try again.':msg;}
function quoted(word,how,m){var k=UI.kind(m);
  return '<p class="td-ql"><span class="td-dl"><span class="td-qw">'+UI.mark(k.mark)+'<b>'+E(word)+'</b></span><span><span class="sr">, </span>'+E(UI.stamp(m.ts))+'</span>'+
    '<span><span class="sr">, </span>'+E(how)+'</span></span></p><blockquote class="quote">'+plain(m.text||'')+(m.cut?'\u2026':'')+'</blockquote>'+
    (m.cut?'<p class="td-qnote">'+UI.ic('info',{size:16})+'<span>Only its beginning is shown here.</span></p>':'');}
function retire(c){var o=c.older,n=c.newer;
  if(!UI.write){UI.toast('This page can only read. Open the dashboard from HiveMind again to make changes.',{error:true});return;}
  var keys=neighbours(c).concat(['title']);
  UI.confirm({title:'Use the newer decision?',icon:'decisions',tone:'accent',danger:false,permanent:true,
    html:'<div class="td-q">'+quoted('Older','kept as replaced',o)+quoted('Newer','stays in force',n)+'</div>',
    consequences:[{icon:'history',html:'The older one is kept as replaced.'},{icon:'info',html:'HiveMind gives Claude only the newer one from the next chat.'}],
    yes:'Use the newer one',no:'Cancel',
    action:function(){return UI.send('retire',{id:o.id,by:n.id}).then(function(r){
      if(!r||!r.ok)return {ok:false,error:sayRetire(r&&r.error)};
      UI.done('Marked the older decision as replaced.',keys);
      return new Promise(function(){});});}});}  /* the spinner stays until the page reloads */
/* "Check again" and "Try again": a fresh review; the cards stay (dimmed) while it runs */
function again(b){if(S.busy||!S.el)return;var body=bodyEl(),head=S.el.querySelector('.td-head [data-td="again"]'),inBody=!!(b&&body&&body.contains(b)),had=!!(S.drawn&&S.drawn.ok&&S.cards.length);
  S.busy=true;if(head){head.classList.add('td-spin');head.setAttribute('aria-disabled','true');head.querySelector('.bt').textContent='Checking\u2026';}
  if(had&&!inBody){body.classList.add('td-dim');body.setAttribute('aria-busy','true');body.inert=true;}
  else{body.innerHTML=waitHtml();if(inBody||document.activeElement===document.body)UI.focus(body.querySelector('.td-wait'),true);}
  UI.review(true).then(function(r){S.busy=false;
    if(head){head.classList.remove('td-spin');head.removeAttribute('aria-disabled');head.querySelector('.bt').textContent='Check again';}
    body.classList.remove('td-dim');body.removeAttribute('aria-busy');body.inert=false;
    if(!S.el||!document.contains(S.el))return;
    var moved=inBody||(document.activeElement&&body.contains(document.activeElement));
    draw(r);
    if(r&&r.ok){var k=shown(r).length;UI.toast(k?'Checked again: '+UI.pl(k,'suggestion')+'.':'Checked again: nothing to tidy.');}
    else UI.toast('The check did not finish.',{error:true});
    if(moved||!head){var t=bodyEl().querySelector('.td-sum,.td-clear,.td-err [data-td="again"]');if(t)UI.focus(t,true);}});}

function wire(el){
  el.addEventListener('click',function(ev){var b=ev.target.closest('[data-td]');if(!b||!el.contains(b))return;
    var a=b.getAttribute('data-td'),c=cardOf(b);
    if(b.getAttribute('aria-disabled')==='true'&&a==='again')return;
    if(a==='again'){again(b);return;}
    if(a==='more'){more(b);return;}
    if(S.busy)return;
    if(a==='unkeep'){unkeep();return;}
    if(!c)return;
    if(a==='retire')retire(c);
    else if(a==='edit'){hint(c);UI.editMemory(b.getAttribute('data-id'));}
    else if(a==='remove')remove(c,b);
    else if(a==='resolve')resolve(c,b);
    else if(a==='all')all(c);
    else if(a==='keep')keep(c);});
  el.addEventListener('change',function(ev){var t=ev.target;if(!t.classList||!t.classList.contains('td-tick'))return;var c=cardOf(t);if(!c)return;
    var s=S.sel[c.key]||(S.sel[c.key]=dict()),id=t.getAttribute('data-id');if(t.checked)s[id]=true;else delete s[id];sync(c);});
  el.addEventListener('toggle',function(ev){var d=ev.target;if(!d||d.tagName!=='DETAILS'||!d.getAttribute('data-slot'))return;
    var a=opened(),k=d.getAttribute('data-slot'),i=a.indexOf(k);if(d.open&&i<0)a.push(k);if(!d.open&&i>=0)a.splice(i,1);
    try{sessionStorage.setItem(OPEN,JSON.stringify(a));}catch(err){}
    if(d.open)measure();},true);}

var resizing=null;
window.addEventListener('resize',function(){clearTimeout(resizing);resizing=setTimeout(measure,150);});

UI.section({id:'tidy',label:'Tidy up',icon:'tidy',hashes:['review'],
  /* the count is the number of suggestions, after the review has run in the background */
  load:function(){return UI.review().then(function(r){return r&&r.ok?shown(r).length:'';});},
  render:function(el,arg){S.el=el;S.arg=arg||'';S.drawn=null;S.cards=[];
    el.innerHTML='<div class="td-head">'+UI.head({title:'Tidy up',lead:LEAD,
      actions:'<button type="button" class="btn" data-td="again">'+UI.ic('refresh')+'<span class="bt">Check again</span></button>'})+'</div><div class="td-body"></div>';
    wire(el);
    if(S.last){draw(S.last);if(S.arg)setTimeout(function(){target(S.arg);},0);return;}
    /* drawn late: the title takes the focus after a save only once the cards are in (settle) */
    var h1=el.querySelector('h1.title');if(h1)h1.removeAttribute('data-focus-key');
    bodyEl().innerHTML=waitHtml();
    UI.review().then(show);},
  update:function(el,arg){S.arg=arg||'';if(S.drawn)target(S.arg);}});
/* "Check again" asks for a fresh review: its count follows */
UI.listen('review',function(r){S.last=r;UI.setCount('tidy',count(r));show(r);});
})();
