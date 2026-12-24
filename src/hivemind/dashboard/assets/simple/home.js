/* Home, "Claude's memory" (SPEC section 3): the first screen. The hero (the
   status sentence, the one big number, memories per month), this week across
   the projects, every project as one surface of rows, and the chats outside
   projects (show what one saved; move it into a project). This page has no
   markdown.js: memory text goes through E() or UI.text(). Classes start with
   .hm- (home.css). */
(function(){
var D=UI.D,A=D.agg||{},SER=D.series||{labels:[],values:[]};
UI.shell({here:null});

var GEN=(UI.date(D.generated)||new Date(UI.T0)).getTime(),WEEK=7*864e5;
function at(r){var d=UI.date(r&&r.last_ts);return d?d.getTime():0;}
var PS=(D.projects||[]).slice().sort(function(a,b){return at(b)-at(a);});
var CS=(D.scratch||[]).slice().sort(function(a,b){return at(b)-at(a);});
var BYNAME=dict(),BYID=dict();PS.forEach(function(pr){if(!(pr.name in BYNAME))BYNAME[pr.name]=pr;BYID[pr.id]=pr;});

/* ---------- small words ---------- */
function num(v){return +v||0;}
function lastWeek(b){return b&&b.length?num(b[b.length-1]):0;}
function sum(list){var t=0;(list||[]).forEach(function(v){t+=num(v);});return t;}
function and(list){return list.length<2?list.join(''):list.slice(0,-1).join(', ')+' and '+list[list.length-1];}
function line(s){return String(s==null?'':s).replace(/\*\*|`/g,'').replace(/\s+/g,' ').trim();}
function plain(s){return UI.text(String(s==null?'':s).replace(/\*\*|`/g,''));}
function hrefOf(pr){return pr.href||'/p/'+encodeURIComponent(pr.id);}
function monthName(s){var k=UI.MON.indexOf(String(s).slice(0,3));return k>=0?UI.MONTH[k]:String(s);}
/* after "Claude last worked on X": "3 hours ago", "yesterday", "12 days ago", then "in June" ("in June 2025") */
function relWords(ts){var r=UI.rel(ts),d=UI.date(ts);if(!d||/ago$|^just now$|^yesterday$/.test(r))return r;
  var n=UI.days(UI.T0,d);if(n>0&&n<=30)return UI.pl(n,'day')+' ago';
  return 'in '+UI.MONTH[d.getMonth()]+(d.getFullYear()!==UI.year?' '+d.getFullYear():'');}
function inWeek(ts){var d=UI.date(ts);if(!d)return false;var g=GEN-d.getTime();return g<WEEK&&g>-36e5;}
function problemNo(id){var s=String(id==null?'':id);return /^\d+$/.test(s)?String(+s):s;}
/* a chat: Claude Code's own title, else the day it started */
function untitled(ch){var n=line(ch.name);return !n||/^Scratch session\b/i.test(n);}
function chatTitle(ch){if(!untitled(ch))return line(ch.name);var d=UI.dm(ch.started||ch.last_ts);return d?'Untitled chat, started '+d:'Untitled chat';}
/* how a chat was left, judged like a project: by the kind of its last memory */
function chatState(ch){var f=(ch.feed||[])[0];return UI.state({events:ch.events,last_ts:ch.last_ts,session:{end_type:f&&f.type}});}
/* the project a chat was moved into: the server keeps the project's registry name (its id, or alias), the
   page shows the folder's name, so look for either and show the page's */
function chatProject(ch){var m=ch.merged_into;return m?BYNAME[m]||BYID[m]||null:null;}
function movedName(ch){var pr=chatProject(ch);return pr?String(pr.name):line(ch.merged_into);}
function movedLink(ch){var pr=chatProject(ch),nm='<span class="hm-mn">'+E(movedName(ch))+'</span>';return pr?'<a href="'+E(hrefOf(pr))+'">'+nm+'</a>':nm;}

/* ---------- the hero: status sentence on the left, the one big number on the right ---------- */
function monthTake(v,lab){var mx=Math.max.apply(null,v.concat([0])),n=v.length;
  if(!mx)return 'Nothing remembered in the last '+UI.pl(n,'month');
  var i=v.lastIndexOf(mx),ties=v.filter(function(x){return x===mx;}).length;
  if(i===n-1)return (ties>1?'This month ties the busiest: ':'This month is the busiest: ')+UI.pl(mx,'memory','memories');
  return 'Busiest month: '+monthName(lab[i])+', '+UI.pl(mx,'memory','memories');}
function hero(anim){
  var latest=null;PS.forEach(function(pr){if(!latest&&pr.last_ts)latest=pr;});
  var open=num(A.open),fixes=num(A.fixes),mem=num(A.events),inProjects=PS.filter(function(pr){return num(pr.open)>0;}).length;
  var chatMem=sum(CS.map(function(ch){return ch.events;})),any=mem>0||chatMem>0,today=new Date(UI.T0),chip,say;
  if(!any){chip='<span class="chip lg">'+UI.mark('new')+'Nothing yet</span>';
    say=PS.length?'Nothing remembered yet. When Claude works in a project, what it learns shows up here.':'Nothing remembered yet. Once HiveMind is set up in a project, what Claude learns there shows up here.';}
  else{chip=open?'<span class="chip chip-warn lg">'+UI.mark('open')+'Worth a look</span>':'<span class="chip chip-good lg">'+UI.mark('resolved')+'All good</span>';
    say=(open?'<b>'+UI.pl(open,'problem')+'</b> '+(open===1?'is':'are')+' still open, in '+UI.pl(inProjects,'project'):'<b>No problems</b> are open')+
      (fixes?' \u00b7 '+UI.n(fixes)+' resolved':'')+'.'+
      (latest?' Claude last worked on <a href="'+E(hrefOf(latest))+'">'+E(latest.name)+'</a> <span class="hm-nw">'+E(relWords(latest.last_ts))+'.</span>':'');}
  var newP=PS.filter(function(pr){return UI.isNew(pr.last_ts,'home');}).length,newC=CS.filter(function(ch){return UI.isNew(ch.last_ts,'home');}).length;
  var pill=newP||newC?'<p class="honey-pill hm-pill"><span class="newdot" aria-hidden="true"></span><span>'+
    E(and([newP?UI.pl(newP,'project'):'',newC?UI.pl(newC,'chat'):''].filter(Boolean)))+' changed since your last visit</span></p>':'';
  var v=(SER.values||[]).map(num),lab=SER.labels||[],shown=UI.n(mem);
  var side=any?'<div class="hm-side"><p class="hm-big"><span class="fs-hero hm-num" id="hm-total" style="min-width:'+shown.length+'ch">'+shown+'</span>'+
      '<span class="hm-big-u">'+(mem===1?'memory':'memories')+'</span></p>'+
    '<p class="hm-big-c">across '+UI.pl(PS.length,'project')+(chatMem?', plus '+UI.n(chatMem)+' in chats outside projects':'')+'</p>'+
    (v.length?UI.bars(v,{labels:lab,title:monthTake(v,lab),sub:'Memories per month, all projects',height:96,head:['Month','Memories'],cls:'hm-months',
      tip:function(i,x){return monthName(lab[i])+': '+UI.pl(x,'memory','memories');}}):'')+'</div>':'';
  return '<section class="hero hm-hero'+(anim?' hm-anim':'')+'" aria-labelledby="hm-title">'+UI.honeycomb()+
    '<div class="hm-hero-g'+(side?'':' hm-solo')+'">'+
      '<div class="hm-top">'+UI.logo(48)+'<p class="eyebrow hm-eyebrow"><span class="hm-dl"><span class="hm-date">'+E(UI.WD[today.getDay()]+' '+today.getDate()+' '+UI.MONTH[today.getMonth()])+'</span>'+
        '<span class="hm-kept">'+UI.ic('lock')+'Kept on this computer. HiveMind uploads nothing.</span></span></p></div>'+
      '<div class="hm-main"><h1 class="title hm-title" id="hm-title" tabindex="-1" data-focus-key="title">Claude\u2019s memory</h1>'+
        '<p class="lead hm-lead">What Claude remembers about each project. You\u2019re in control: read, change or remove anything.</p>'+
        '<div class="hm-status">'+chip+'<p class="sentence hm-sentence">'+say+'</p>'+pill+'</div></div>'+
      side+'</div></section>';}

/* ---------- this week across your projects (counts from band, kinds from the feed) ---------- */
var KINDS=[['decision','decision','decisions'],['fix','problem resolved','problems resolved'],['issue','new problem','new problems'],
  ['attempt','thing tried','things tried'],['note','note','notes'],['hypothesis','unconfirmed idea','unconfirmed ideas']];
function weekSay(r){
  var items=(r.feed||[]).filter(function(ev){return inWeek(ev.ts);}),n=Math.max(lastWeek(r.band),items.length),cnt=dict(),failed=0,parts=[];
  items.forEach(function(ev){cnt[ev.type]=(cnt[ev.type]||0)+1;if(ev.type==='attempt'&&ev.outcome==='failed')failed++;});
  KINDS.forEach(function(k,i){if(cnt[k[0]])parts.push({k:k[0],n:cnt[k[0]],one:k[1],many:k[2],i:i});});
  parts.sort(function(a,b){return b.n-a.n||a.i-b.i;});
  var more=parts.length>3||items.length<n;  /* the feed holds the newest 60: say "including" when it is cut */
  var said=parts.slice(0,3).map(function(x){var t=UI.pl(x.n,x.one,x.many);
    if(x.k==='attempt'&&failed)t+=failed>=x.n?' that didn\u2019t work':' ('+UI.n(failed)+' didn\u2019t work)';return t;});
  return UI.pl(n,'new memory','new memories')+(said.length?(more?', including ':': ')+and(said):'')+'.';}
function weekRange(){var b=new Date(GEN),a=new Date(GEN-6*864e5);
  if(a.getFullYear()!==b.getFullYear())return UI.long(a)+' \u2013 '+UI.long(b);
  if(a.getMonth()!==b.getMonth())return a.getDate()+' '+UI.MONTH[a.getMonth()]+' \u2013 '+b.getDate()+' '+UI.MONTH[b.getMonth()];
  return a.getDate()+'\u2013'+b.getDate()+' '+UI.MONTH[b.getMonth()];}
function week(){
  if(!PS.length&&!CS.length)return '';
  var act=PS.filter(function(pr){return lastWeek(pr.band)>0;}),quiet=PS.filter(function(pr){return !lastWeek(pr.band);});
  var chats=CS.filter(function(ch){return lastWeek(ch.band)>0;}),rows='';
  act.forEach(function(pr){var op=num(pr.open);
    rows+='<li class="hm-wk"><a class="hm-wk-n" href="'+E(hrefOf(pr))+'">'+E(pr.name)+'</a><p class="hm-wk-s">'+
      E(weekSay(pr)+' '+(op?UI.pl(op,'problem')+' still open.':'No open problems.'))+'</p></li>';});
  if(chats.length){var mem=sum(chats.map(function(ch){return lastWeek(ch.band);})),moved=chats.filter(function(ch){return ch.merged_into;}),op=sum(chats.map(function(ch){return ch.open;}));
    var t=UI.pl(chats.length,'chat')+' saved '+UI.pl(mem,'new memory','new memories')+'.';
    if(moved.length===1)t+=' 1 was moved into '+movedName(moved[0])+'.';else if(moved.length)t+=' '+UI.n(moved.length)+' were moved into projects.';
    if(op)t+=' '+UI.pl(op,'problem')+' still open.';
    rows+='<li class="hm-wk"><a class="hm-wk-n" href="#chats">Chats outside projects</a><p class="hm-wk-s">'+E(t)+'</p></li>';}
  if(rows&&quiet.length)rows+='<li class="hm-wk hm-wk-q"><span class="hm-wk-n">Quiet this week</span><p class="hm-wk-s">'+
    and(quiet.map(function(pr){return '<a href="'+E(hrefOf(pr))+'">'+E(pr.name)+'</a>';}))+'.</p></li>';
  return '<section class="sec hm-sec" aria-labelledby="hm-w-h"><div class="sec-h"><h2 id="hm-w-h">This week across your projects</h2><span class="c">'+E(weekRange())+'</span></div>'+
    (rows?'<ul class="hm-week">'+rows+'</ul>':'<p class="hm-quiet">Nothing new this week.</p>')+'</section>';}

/* ---------- projects: one surface of rows; the whole row opens the project ---------- */
function projRow(pr,i){
  var st=UI.state(pr),gs=UI.strength(pr.grade),b=pr.band||[],all=sum(b),wk=lastWeek(b),n=num(pr.events),op=num(pr.open),fx=num(pr.fixes);
  var act=all?UI.pl(wk,'memory','memories')+' this week, '+UI.n(all)+' in the last '+b.length+' weeks':'Nothing in the last '+b.length+' weeks';
  var purpose=line(pr.purpose);
  return '<li data-i="'+i+'"><div class="row go hm-row hm-prow">'+
    '<div class="hm-name"><a class="row-t hm-t" href="'+E(hrefOf(pr))+'" data-focus-key="p:'+E(pr.id)+'"><span class="hm-tn">'+E(pr.name)+'</span>'+
      (UI.isNew(pr.last_ts,'home')?' '+UI.newDot():'')+'</a>'+
      '<p class="hm-pp'+(purpose?'':' hm-none')+'"'+(purpose?' title="'+E(purpose)+'"':'')+'>'+(purpose?E(purpose):'No description yet')+'</p></div>'+
    '<div class="hm-st">'+UI.sw(st)+'<p class="hm-sub">Memory strength: '+E(gs.word)+'</p></div>'+
    '<div class="hm-act" data-tip="'+E(act)+'">'+UI.spark(b,{width:112,height:24})+'<span class="sr">Activity: '+E(act)+'.</span></div>'+
    /* stacked: one line of facts ("35 memories · 2 open problems, 3 resolved · Last active 6 hours ago"); a table: three cells */
    '<div class="hm-facts"><div class="hm-fi">'+
      '<p class="hm-n hm-mem"><span class="hm-v">'+UI.n(n)+'</span><span class="hm-l"> '+(n===1?'memory':'memories')+'</span></p>'+
      '<p class="hm-n hm-op"><span class="hm-v'+(op?'':' hm-zero')+'">'+(op?UI.mark('open'):'')+UI.n(op)+'</span><span class="hm-l"> open '+(op===1?'problem':'problems')+'</span>'+
        (fx?'<span class="hm-sep">, </span><span class="hm-sub">'+UI.n(fx)+' resolved</span>':'')+'</p>'+
      '<p class="hm-n hm-when">'+(pr.last_ts?'<span class="hm-l">Last active </span>'+UI.when(pr.last_ts):
        '<span class="hm-l">No activity yet</span><span class="hm-tv" aria-hidden="true">Not yet</span>')+'</p>'+
    '</div></div></div></li>';}
function projects(){
  var head='<div class="sec-h"><h2 id="hm-p-h">Projects</h2><span class="c" id="hm-p-c">'+UI.n(PS.length)+'</span>';
  if(!PS.length)return '<section class="sec hm-sec" id="projects" aria-labelledby="hm-p-h">'+head+'</div>'+
    UI.empty({icon:'folder',title:'No projects yet.',text:'Ask whoever set up HiveMind to add one.'})+'</section>';
  return '<section class="sec hm-sec" id="projects" aria-labelledby="hm-p-h">'+head+'<span class="sp"></span>'+
      UI.searchField({id:'hm-q',label:'Find a project or chat',placeholder:'Find a project or chat'})+'</div>'+
    '<div class="hm-table"><div class="hm-head" aria-hidden="true"><span>Project</span><span>Status</span><span class="hm-h-act">Activity</span>'+
      '<span class="hm-r">Memories</span><span class="hm-r">Open problems</span><span class="hm-r">Last active</span></div>'+
      '<ul class="rows hm-rows" id="hm-prows">'+PS.map(projRow).join('')+'</ul>'+
      '<p class="hm-nomatch" id="hm-p-none" hidden></p></div></section>';}

/* ---------- chats outside projects ---------- */
function chatRow(ch,i){
  var meta=[];
  if(!untitled(ch)&&ch.started)meta.push('Started '+UI.when(ch.started,UI.dm(ch.started)));
  meta.push(E(UI.pl(ch.events,'memory','memories')));
  if(num(ch.open))meta.push('<span class="hm-open">'+UI.mark('open')+E(UI.pl(ch.open,'open problem'))+'</span>');
  meta.push('Last active '+UI.when(ch.last_ts));
  return '<li data-i="'+i+'"><div class="row hm-row hm-crow">'+
    '<span class="tile hm-tile">'+UI.ic('chat')+'</span>'+
    '<div class="hm-cb"><p class="hm-t hm-ct"><span class="hm-tn">'+E(chatTitle(ch))+'</span>'+(UI.isNew(ch.last_ts,'home')?' '+UI.newDot():'')+'</p>'+
      '<p class="hm-meta"><span class="hm-mi">'+meta.map(function(m){return '<span>'+m+'</span>';}).join('')+'</span></p>'+
      (ch.merged_into?'<p class="hm-moved">'+UI.ic('move')+'<span>Moved into '+movedLink(ch)+'</span></p>':'')+'</div>'+
    '<div class="row-a hm-ca"><button type="button" class="btn" data-show="'+i+'" data-focus-key="c:'+E(ch.id)+'">'+UI.ic('eye')+'<span class="bt">Show memories</span></button>'+
      (ch.merged_into?'':'<button type="button" class="btn" data-move="'+i+'">'+UI.ic('move')+'<span class="bt">Move to a project\u2026</span></button>')+'</div>'+
    '</div></li>';}
function chats(){
  if(!CS.length)return '';
  /* the anchor /#chats is the heading itself: focusable, so the browser's own jump to it keeps the focus there */
  return '<section class="sec hm-sec" id="hm-chats" aria-labelledby="chats"><div class="sec-h"><h2 id="chats" tabindex="-1">Chats outside projects</h2>'+
      '<span class="c" id="hm-c-c">'+UI.n(CS.length)+'</span></div>'+
    '<p class="hm-c-x">What Claude learned in chats that weren\u2019t part of a project. It\u2019s kept apart from your projects.</p>'+
    '<details class="disc hm-what"><summary>'+UI.ic('right')+'What is this?</summary><div class="disc-b">'+
      '<p>Some chats with Claude aren\u2019t part of a project: a quick question, or work in a folder HiveMind doesn\u2019t know. '+
        'What Claude learns in them is still kept, in HiveMind\u2019s own folder on this computer, apart from every project.</p>'+
      '<p>Other chats outside projects can use these memories. In a project, Claude asks you before it reads them.</p>'+
      '<p>If a chat belongs to a project, move it there. Its memories are copied into that project, once.</p></div></details>'+
    '<div class="hm-ctable"><ul class="rows hm-rows hm-crows" id="hm-crows">'+CS.map(chatRow).join('')+'</ul>'+
      '<p class="hm-nomatch" id="hm-c-none" hidden></p></div></section>';}

/* ---------- a chat's memories, in the side panel ---------- */
function openIssues(feed){var fixed=dict(),out=[];
  feed.forEach(function(ev){if(ev.type==='fix'&&ev.issue)fixed[ev.issue]=1;});
  feed.forEach(function(ev){if(ev.type==='issue'&&ev.issue&&!fixed[ev.issue])out.push(ev);});return out;}
function span(a,b){var x=UI.date(a),y=UI.date(b);if(!x||!y)return '';if(y<x){var z=x;x=y;y=z;}
  return UI.days(y,x)===0?UI.dayHead(x)+', '+UI.time(x)+'\u2013'+UI.time(y):UI.stamp(x)+' \u2013 '+UI.stamp(y);}
function kindOf(ev){return UI.kind({type:ev.type,outcome:ev.outcome,by:ev.retired?'replaced':null});}
function timeline(feed){var out='',day='';
  feed.forEach(function(ev){var d=UI.date(ev.ts),k=d?UI.dayHead(d):'Undated',kd=kindOf(ev),meta=['<span>'+E(kd.word)+'</span>'];
    if(k!==day){if(day)out+='</ul>';out+='<h4 class="hm-day">'+E(k)+'</h4><ul class="hm-tl">';day=k;}
    if(ev.issue)meta.push('<span>Problem '+E(problemNo(ev.issue))+'</span>');
    if(ev.retired)meta.push('<span>Replaced</span>');
    if(d)meta.push('<span>'+UI.when(d,UI.time(d))+'</span>');
    if(ev.loc)meta.push('<span title="'+E(ev.loc)+'">in '+E(UI.fileName(ev.loc))+'</span>');
    out+='<li class="hm-ev"><span class="hm-ev-i">'+UI.mark(kd.mark)+'</span><div class="hm-ev-b"><p class="hm-ev-t">'+plain(ev.text)+'</p>'+
      '<p class="hm-ev-m dots">'+meta.join('')+'</p></div></li>';});
  return out+(day?'</ul>':'');}
function showChat(i){var ch=CS[i];if(!ch)return;
  var feed=ch.feed||[],first=feed[0],open=openIssues(feed),n=num(ch.events),then=false,h='';
  if(ch.merged_into)h+='<div class="callout accent hm-pn-moved">'+UI.ic('move')+'<p class="callout-t">Moved into '+movedLink(ch)+'</p>'+
    '<p class="callout-x">Its memories were copied into that project. This copy stays here, marked as moved.</p></div>';
  h+='<section class="hm-pn-s" aria-labelledby="hm-pn-1"><h3 class="hm-h3" id="hm-pn-1">Where it left off</h3><p class="hm-pn-st">'+UI.sw(chatState(ch))+'</p>';
  if(first){var kd=kindOf(first);
    h+='<div class="hm-pn-last"><span class="hm-ev-i">'+UI.mark(kd.mark)+'</span><div><p class="hm-pn-lt">'+plain(first.text)+'</p>'+
      '<p class="hm-ev-m dots"><span>'+E(kd.word)+'</span><span>'+UI.when(first.ts,UI.stamp(first.ts))+'</span></p></div></div>';}
  var when=span(ch.started,ch.last_ts);
  h+='<p class="hm-pn-m">'+(when?E('The chat: '+when+' \u00b7 '+UI.dur(ch.started,ch.last_ts)+' \u00b7 '):'')+E(UI.pl(n,'memory','memories')+' saved')+'</p>';
  if(num(ch.open))h+='<p class="hm-pn-open">'+UI.mark('open')+'<span>'+E(UI.pl(ch.open,'problem')+' still open')+
    (open.length?': '+open.slice(0,3).map(function(ev){return '\u201c'+E(UI.cut(line(ev.text),90))+'\u201d';}).join(', '):'.')+'</span></p>';
  h+='</section><section class="hm-pn-s" aria-labelledby="hm-pn-2"><div class="sec-h"><h3 class="hm-h3" id="hm-pn-2">What it saved</h3><span class="c">'+UI.n(n)+'</span></div>'+
    (feed.length?timeline(feed):'<p class="none">Nothing saved yet.</p>')+
    (n>feed.length?'<p class="none hm-older">'+E(UI.pl(n-feed.length,'older memory','older memories')+(n-feed.length===1?' is':' are')+' not shown.')+'</p>':'')+'</section>'+
    '<details class="disc hm-pn-d"><summary>'+UI.ic('right')+'Details</summary><div class="disc-b">'+UI.props([
      {icon:'calendar',label:'Started',html:ch.started?UI.when(ch.started,UI.full(ch.started)):'<span class="ink3">Not known</span>'},
      {icon:'clock',label:'Last active',html:ch.last_ts?UI.when(ch.last_ts,UI.full(ch.last_ts)):'<span class="ink3">Not yet</span>'},
      {icon:'layers',label:'Memories',html:E(UI.n(n))+(num(ch.open)?' <span class="ink3">\u00b7 '+E(UI.pl(ch.open,'open problem'))+'</span>':'')},
      {icon:'status',label:'Belongs to',html:ch.merged_into?E('Moved into '+movedName(ch)):'No project yet'},
      {icon:'folder',label:'Folder',html:ch.path?'<span class="hm-path">'+E(ch.path)+'</span><button type="button" class="btn sm" data-copy>'+UI.ic('copy')+'<span class="bt">Copy</span></button>':
        '<span class="ink3">None. It ran without a folder.</span>'}])+'</div></details>';
  UI.panel({eyebrow:'Chat outside projects',icon:'chat',title:chatTitle(ch),html:h,
    foot:'<button type="button" class="btn" data-close>Close</button>'+(ch.merged_into?'':'<button type="button" class="btn pri" data-pmove>'+UI.ic('move')+'<span class="bt">Move to a project\u2026</span></button>'),
    onOpen:function(ctl){
      var cp=ctl.el.querySelector('[data-copy]');if(cp)cp.addEventListener('click',function(){UI.copy(ch.path,cp);});
      var mv=ctl.el.querySelector('[data-pmove]');if(mv)mv.addEventListener('click',function(){then=true;ctl.close();});},
    onClose:function(){if(then)setTimeout(function(){moveChat(i);},0);}});}

/* ---------- move a chat into a project ---------- */
function moveChat(i){var ch=CS[i];if(!ch||ch.merged_into)return;
  if(!PS.length){UI.toast('There is no project to move it into yet.');return;}
  var list=PS.slice().sort(function(a,b){return String(a.name).localeCompare(String(b.name));}),names=dict(),n=num(ch.events);
  list.forEach(function(pr){names[pr.id]=String(pr.name);});
  function first(name){return 'Its '+UI.pl(n,'memory','memories')+' will be copied into '+(name||'the project you choose')+'.';}
  UI.dialog({title:'Move this chat to a project',icon:'move',
    fields:[{type:'html',html:'<blockquote class="quote hm-mv-q">'+E(chatTitle(ch))+'</blockquote>'},
      {name:'project',type:'radio',label:'Which project does it belong to?',options:list.map(function(pr){var pp=line(pr.purpose);
        return {value:pr.id,label:pr.name,hint:pp?UI.cut(pp,90):'No description yet'};})}],
    body:'<ul class="cons hm-mv-cons"><li>'+UI.ic('info')+'<span class="hm-mv-1">'+E(first(''))+'</span></li>'+
      '<li>'+UI.ic('info')+'<span>If the chat is still open, what it saves next goes there too.</span></li>'+
      '<li class="crit">'+UI.ic('warn')+'<span><b>This cannot be undone.</b></span></li></ul>',
    submit:function(v){return v.project&&names[v.project]?'Move to '+names[v.project]:'Move';},
    canSubmit:function(v){return !!v.project;},
    onOpen:function(c){c.el.classList.add('hm-mv');
      /* a choice is not typed text: Esc, Cancel and the backdrop close at once */
      c.tryClose=function(){if(!c.busyOn&&!c.closed)c.close(false);};},
    onChange:function(v,c){var s=c.el.querySelector('.hm-mv-1');if(s)s.textContent=first(names[v.project]);},
    onSubmit:function(v){var dest=names[v.project]||'';
      return UI.post('/api/scratch/'+encodeURIComponent(ch.session)+'/move',{project:v.project}).then(function(r){
        if(!r||!r.ok)return {ok:false,error:(r&&r.error)||'The chat was not moved. Try again.'};
        var m=/Moved ([\d,]+) item/.exec(String(r.message||'')),k=m?+m[1].replace(/,/g,''):n;
        UI.done('Moved '+UI.pl(k,'memory','memories')+' into '+(dest||r.project)+'.','c:'+ch.id);
        return false;});}});}

/* ---------- find a project or chat ---------- */
function hl(text,s){text=String(text);if(!s)return E(text);var low=text.toLowerCase();if(low.length!==text.length)return E(text);
  var out='',k=0,j;while((j=low.indexOf(s,k))>=0){out+=E(text.slice(k,j))+'<mark>'+E(text.slice(j,j+s.length))+'</mark>';k=j+s.length;}
  return out+E(text.slice(k));}
function edges(list){var vis=[].filter.call(list.children,function(li){return !li.hidden;});
  [].forEach.call(list.children,function(li){li.classList.remove('hm-last');});if(vis.length)vis[vis.length-1].classList.add('hm-last');return vis.length;}
function filter(q){var raw=String(q||'').trim(),s=raw.toLowerCase(),np=0,nc=0;
  var pl=document.getElementById('hm-prows'),cl=document.getElementById('hm-crows');
  if(pl)[].forEach.call(pl.children,function(li){var pr=PS[+li.getAttribute('data-i')],pp=line(pr.purpose);
    var hit=!s||(pr.name+' '+pp).toLowerCase().indexOf(s)>=0;li.hidden=!hit;if(!hit)return;np++;
    li.querySelector('.hm-tn').innerHTML=hl(pr.name,s);if(pp)li.querySelector('.hm-pp').innerHTML=hl(pp,s);});
  if(cl)[].forEach.call(cl.children,function(li){var ch=CS[+li.getAttribute('data-i')],t=chatTitle(ch);
    var mv=ch.merged_into?movedName(ch):'',hit=!s||(t+' '+mv).toLowerCase().indexOf(s)>=0;li.hidden=!hit;if(!hit)return;nc++;
    li.querySelector('.hm-tn').innerHTML=hl(t,s);var mn=li.querySelector('.hm-mn');if(mn)mn.innerHTML=hl(mv,s);});
  if(pl)edges(pl);if(cl)edges(cl);
  var tb=document.querySelector('.hm-table');if(tb)tb.classList.toggle('hm-empty',!np);
  var pc=document.getElementById('hm-p-c'),cc=document.getElementById('hm-c-c');
  if(pc)pc.textContent=s?UI.n(np)+' of '+UI.n(PS.length):UI.n(PS.length);
  if(cc)cc.textContent=s?UI.n(nc)+' of '+UI.n(CS.length):UI.n(CS.length);
  var pn=document.getElementById('hm-p-none'),cn=document.getElementById('hm-c-none'),quote='\u201c'+raw+'\u201d';
  if(pn){pn.hidden=!s||np>0;pn.textContent=!CS.length||!nc?'No project or chat matches '+quote+'.':'No project matches '+quote+'. '+(nc===1?'1 chat below does.':UI.n(nc)+' chats below do.');}
  if(cn){cn.hidden=!s||nc>0;cn.textContent='No chat matches '+quote+'.';}
  var live=document.getElementById('hm-live');
  if(live)live.textContent=s?(np||nc?and([np?UI.pl(np,'project'):'',nc?UI.pl(nc,'chat'):''].filter(Boolean))+(np+nc===1?' matches.':' match.'):'No project or chat matches.'):'';}

/* ---------- draw ---------- */
var anim=false;try{anim=!UI.reduced()&&num(A.events)>0&&sessionStorage.getItem('hm-counted:home-total')!=='1';}catch(err){}
var app=document.getElementById('app');
app.innerHTML='<div class="doc hm">'+hero(anim)+week()+projects()+chats()+'<p class="sr" id="hm-live" role="status" aria-live="polite"></p></div>';
if(document.getElementById('hm-prows'))edges(document.getElementById('hm-prows'));
if(document.getElementById('hm-crows'))edges(document.getElementById('hm-crows'));
UI.countUp(document.getElementById('hm-total'),'home-total');

/* "/" and the sidebar's Search find a project or chat; the help names it so */
UI.onSearch=UI.onSearchAll=function(){var f=document.getElementById('hm-q');if(!f){UI.toast('There is nothing to search yet.');return;}
  f.scrollIntoView({block:'center',behavior:UI.reduced()?'auto':'smooth'});UI.focus(f,true);try{f.select();}catch(err){}};
UI.keys.forEach(function(k){if(k.key==='/')k.words='Find a project or chat';});
var q=document.getElementById('hm-q');if(q)q.addEventListener('input',function(){filter(q.value);});

app.addEventListener('click',function(ev){var t=ev.target;if(!t.closest)return;
  var b=t.closest('[data-show]');if(b){showChat(+b.getAttribute('data-show'));return;}
  b=t.closest('[data-move]');if(b){moveChat(+b.getAttribute('data-move'));return;}
  if(t.closest('a,button,input,select,textarea,label,summary'))return;
  var sel=window.getSelection&&String(window.getSelection()||'');if(sel)return;
  var row=t.closest('.hm-crow');
  if(row){var sb=row.querySelector('[data-show]');if(sb){UI.focus(sb,true);showChat(+sb.getAttribute('data-show'));}return;}
  row=t.closest('.hm-prow');  /* the activity cell sits above the row's link (for its tooltip): it opens the project too */
  if(row&&ev.button===0&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey){var a=row.querySelector('a.row-t');if(a)location.href=a.getAttribute('href');}});

/* /#chats (the sidebar's "Chats outside projects"): scroll to the section and focus its heading */
function toChats(){var h=document.getElementById('chats');if(!h){UI.toast('There are no chats outside projects.');return;}
  h.scrollIntoView({block:'start'});UI.focus(h,true);}
window.addEventListener('hashchange',function(){if(location.hash==='#chats')toChats();});
document.addEventListener('click',function(ev){var a=ev.target.closest&&ev.target.closest('a[href="#chats"],a[href="/#chats"]');
  if(a&&location.hash==='#chats'&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey)setTimeout(toChats,0);});
/* opened at /#chats: go there now, and again once the page has loaded (what loads late can move the section) */
if(!UI.refocus()&&location.hash==='#chats'){toChats();
  if(document.readyState==='complete')setTimeout(toChats,0);else window.addEventListener('load',function(){setTimeout(toChats,0);});}
})();
