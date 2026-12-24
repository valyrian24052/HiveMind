/* HiveMind dashboard: one project's own page.
   DATA holds this project's memory only, plus the other projects' names for
   the switcher. Views: overview, timeline, issues, decisions and notes,
   files, map, plan and review. Everything is drawn here from DATA. The only
   requests go back to the same server (send): the review, and the changes a
   person makes to decisions, notes and issues. Each carries the secret the
   server put in DATA.write, and the page reloads once a change is made. */
var D=DATA,EV=D.events||[],C=D.counts||{},ISSUES=D.issues||[],FILES=D.files||[],MAP=D.map||{},NAV=D.nav||[];
var WRITE=D.write||'',API='/api'+(D.href||'')+'/';
var ISSUE_BY=dict(),FILE_BY=dict(),EV_BY_ID=dict();
ISSUES.forEach(function(x){ISSUE_BY[x.id]=x;});
FILES.forEach(function(f){FILE_BY[f.path]=f;});
EV.forEach(function(e){EV_BY_ID[e.id]=e;});
var SRC={git_post_commit:'from a git commit',git_post_revert:'from a git revert',git_post_merge:'from a git merge',
  churn_detector:'from file churn',ci_parser:'from a CI run'};
var VIEWS=[['overview','Overview'],['timeline','Timeline'],['issues','Issues'],['knowledge','Decisions & notes'],
  ['files','Files'],['map','Map'],['plan','Plan'],['review','Review']];
var OPEN_ISSUES=ISSUES.filter(function(x){return x.status==='open';});
var S={tab:'overview',
  tl:{off:dict(),src:'all',q:'',limit:150},
  is:{show:OPEN_ISSUES.length?'open':'all',q:'',open:dict(),sel:''},
  kn:{q:''},
  fi:{q:'',open:dict(),limit:150,sel:''},
  mp:{mode:'tree',q:''},
  rv:{state:'idle',data:null,err:'',sel:[]},
  gt:{repo:(D.git&&D.git[0]&&D.git[0].key)||'',state:'idle',data:null,err:'',limit:400,sel:'',open:false,jump:false}};
if((D.git||[]).length)VIEWS.push(['git','Git']);  /* only when the project has a repository */
var viewEl=document.getElementById('view');
/* Wide windows show issues and files as a list with the chosen one beside
   it; narrow windows open them in place. Same width as the CSS rule. */
var WIDE=window.matchMedia?window.matchMedia('(min-width:1101px)'):{matches:false};
function wide(){return !!WIDE.matches;}

/* small helpers */
function dateOf(ts){var d=new Date(ts);return isNaN(d)?null:d;}
function dayLabel(d){var o={weekday:'short',month:'short',day:'numeric'};if(d.getFullYear()!==new Date().getFullYear())o.year='numeric';
  return d.toLocaleDateString(undefined,o);}
function shortDate(ts){var d=dateOf(ts);if(!d)return '';var o={month:'short',day:'numeric'};
  if(d.getFullYear()!==new Date().getFullYear())o.year='numeric';return d.toLocaleDateString(undefined,o);}
function has(s,q){return String(s==null?'':s).toLowerCase().indexOf(q)>=0;}
function dot(c){return '<span class="sd" style="background:'+c+'"></span>';}
function cssq(s){return window.CSS&&CSS.escape?CSS.escape(s):String(s).replace(/["\\]/g,'\\$&');}
function backHref(){return '/#'+encodeURIComponent(D.id||D.name);}
function filterBox(id,label,value){return '<label class="filter"><span aria-hidden="true">&gt;</span><input id="'+id+'" data-filter="'+id+
  '" placeholder="'+E(label)+'" value="'+E(value)+'" autocomplete="off" spellcheck="false" aria-label="'+E(label)+'"/><kbd>/</kbd></label>';}
function seg(name,opts,cur,label){return '<div class="seg" role="group" aria-label="'+E(label)+'">'+opts.map(function(o){
  return '<button data-seg="'+name+'" data-v="'+o[0]+'" aria-pressed="'+(o[0]===cur)+'">'+E(o[1])+(o[2]!=null?'<span class="c">'+o[2]+'</span>':'')+'</button>';}).join('')+'</div>';}
function sec(title,extra,body,link){
  return '<div class="sec ps"><div class="lab-row"><div class="lab">'+title+(extra?' <span class="dim">&middot; '+extra+'</span>':'')+'</div>'+
    (link?'<button class="seclink" data-go="'+link[0]+'">'+E(link[1])+' &rarr;</button>':'')+'</div>'+body+'</div>';}
/* red: failed attempts · orange: issues or attempts · blue: other activity · grey: quiet */
function heatOf(s){if(!s||!s.n)return 'var(--neutral)';if(s.failed)return 'var(--crit)';if(s.friction)return 'var(--serious)';return 'var(--accent)';}
function legend(extra){return '<div class="legend"><span>'+dot('var(--crit)')+'failed attempts</span><span>'+dot('var(--serious)')+
  'issues</span><span>'+dot('var(--accent)')+'other activity</span><span>'+dot('var(--neutral)')+'nothing recorded</span>'+(extra||'')+'</div>';}

/* events, drawn the same way everywhere */
function stepType(e){
  if(e.type!=='attempt')return typeOf(e.type);
  if(e.outcome==='failed')return {c:'var(--serious)',g:'✕',l:'attempt · failed'};
  if(e.outcome==='worked')return {c:'var(--good)',g:'✓',l:'attempt · worked'};
  return {c:'var(--warn)',g:'↻',l:e.outcome?'attempt · '+e.outcome:'attempt',dk:1};
}
function evRow(e,o){
  var d=dateOf(e.ts),T=o.steps?stepType(e):typeOf(e.type),tag=[],meta=[];
  if(e.issue&&!o.noIssue)tag.push('<a class="ilink" href="#issues/'+E(encodeURIComponent(e.issue))+'" data-go="issues" data-arg="'+E(e.issue)+'">#'+E(e.issue)+'</a>');
  if(e.outcome&&!o.steps)tag.push(E(e.outcome));
  if(e.by)tag.push('superseded');
  if(e.auto)tag.push(E(SRC[e.src]||'recorded automatically'));
  if(e.loc)meta.push(E(e.loc));
  if(e.commit)meta.push('commit '+E(String(e.commit).slice(0,7)));
  return '<div class="ev'+(e.by?' retired':'')+'"><div class="ev-t">'+(d?hm(d):'')+'</div>'+
    '<div class="ev-g'+(T.dk?' dk':'')+(T.hollow?' hollow':'')+'" style="background:'+T.c+'" aria-hidden="true">'+T.g+'</div>'+
    '<div style="min-width:0"><div class="ev-k">'+E(T.l)+(tag.length?' <span class="m">· '+tag.join(' · ')+'</span>':'')+'</div>'+
    '<div class="ev-x">'+E(e.text)+'</div>'+(e.more?'<div class="ev-more">'+E(e.more)+'</div>':'')+
    (meta.length?'<div class="ev-m">'+meta.join(' · ')+'</div>':'')+'</div></div>';
}
function evList(items,o){
  o=o||{};var out='',key=null,prev=null;
  items.forEach(function(e){
    var d=dateOf(e.ts),k=d?d.toDateString():'undated';
    if(k!==key){key=k;prev=null;out+='<div class="day">'+E(d?dayLabel(d):'undated')+'</div>';}
    else if(o.gaps&&prev&&d){var h=Math.abs(prev-d)/36e5;if(h>=3)out+='<div class="gap">'+Math.round(h)+' h quiet</div>';}
    if(d)prev=d;
    out+=evRow(e,o);});
  return out;
}

/* header: who this project is, how it was left, how busy it has been */
function renderHero(){
  var st=leftState(C.events,D.last_ts,D.session&&D.session.end_type);
  document.getElementById('hero').innerHTML='<div class="d-row"><div style="min-width:0"><h1 class="d-name">'+E(D.name)+'</h1>'+
    '<div class="d-path" data-tip="'+E(D.path)+'">'+E(D.path)+'</div></div>'+
    '<div class="d-act"><span class="st">'+dot(st.c)+E(st.l)+'</span>'+
    '<span class="chip" data-tip="How much useful memory this project holds, A+ to F">grade '+E(D.score&&D.score.grade)+'</span></div></div>'+
    '<p class="d-purpose'+(D.purpose?'':' muted')+'">'+(D.purpose?E(D.purpose):
      'No purpose recorded yet. Write one or two sentences in <code>.hivemind/purpose.md</code>.')+'</p>';
}
function renderKpis(){
  var replaced=(C.decision||0)-(C.decisions||0);
  var k=[
    ['Events',E(fmt(C.events)),C.auto?C.auto+' recorded automatically':'decisions, fixes, notes, issues'],
    ['Open issues',(C.open?dot('var(--crit)'):'')+E(C.open||0),C.open?'no fix recorded yet':'nothing open'],
    ['Fixes',E(fmt(C.fix||0)),'confirmed'],
    ['Dead ends',E(fmt(C.failed||0)),'failed attempts on record'],
    ['Decisions',E(fmt(C.decisions||0)),'in force'+(replaced>0?', '+replaced+' replaced':'')]];
  document.getElementById('kpis').innerHTML=k.map(function(x){
    return '<div class="kpi"><div class="k">'+x[0]+'</div><div class="v">'+x[1]+'</div><div class="t">'+E(x[2])+'</div></div>';}).join('')+
    '<div class="chart"><div class="chart-h"><span class="k2">Events per week <span class="dim">&middot; last '+(D.band||[]).length+
    ' weeks</span></span><span class="k2 dim">last active '+E(ago(D.last_ts))+'</span></div><div id="mchart"></div></div>';
}
function weekly(){
  var el=document.getElementById('mchart');if(!el)return;
  var v=D.band||[],n=v.length;if(!n){el.innerHTML='';return;}
  var W=Math.max(220,el.clientWidth),H=96,B=18,T=18,gap=Math.max(1,Math.min(4,W/n*0.25)),bw=(W-gap*(n-1))/n;
  var mx=Math.max.apply(0,v.concat([1])),imax=v.indexOf(Math.max.apply(0,v));
  var s='<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Events per week, last '+n+' weeks">';
  v.forEach(function(x,i){
    var X=i*(bw+gap),h=x?Math.max(2,(H-B-T)*x/mx):0,Y=H-B-h,r=Math.min(2,bw/2,h);
    s+='<g data-tip="week to '+E(weekEnd(i,n))+' · '+plural(x,'event')+'"><rect x="'+X+'" y="0" width="'+bw+'" height="'+H+'" fill="transparent"/>';
    if(h)s+='<path d="M'+X+','+(H-B)+'V'+(Y+r)+'Q'+X+','+Y+' '+(X+r)+','+Y+'H'+(X+bw-r)+'Q'+(X+bw)+','+Y+' '+(X+bw)+','+(Y+r)+'V'+(H-B)+'Z" fill="var(--accent)"/>';
    if(x&&i===imax)s+='<text class="cap" x="'+(X+bw/2)+'" y="'+(Y-6)+'" text-anchor="middle">'+fmt(x)+'</text>';
    if(i===0)s+='<text class="ax" x="0" y="'+(H-3)+'" text-anchor="start">'+E(weekEnd(i,n))+'</text>';
    if(i===n-1)s+='<text class="ax" x="'+(X+bw)+'" y="'+(H-3)+'" text-anchor="end">this week</text>';
    s+='</g>';});
  s+='<line x1="0" x2="'+W+'" y1="'+(H-B)+'" y2="'+(H-B)+'" stroke="var(--axis)" stroke-width="1"/>';
  el.innerHTML=s+'</svg>';
}

/* overview: the state of things on one screen */
function issueLine(x){
  return '<button class="line" data-go="issues" data-arg="'+E(x.id)+'">'+dot(x.status==='open'?'var(--crit)':'var(--good)')+
    '<span class="iid">#'+E(x.id)+'</span><span class="ell">'+E(x.title)+'</span><span class="when">'+E(ago(x.last))+'</span></button>';
}
function fileName(path){var p=String(path),k=p.replace(/\/$/,'').lastIndexOf('/');
  return '<span class="dim">'+E(k>=0?p.slice(0,k+1):'')+'</span>'+E(k>=0?p.slice(k+1):p);}
function fileLine(f,max){
  return '<button class="line fl" data-go="files" data-arg="'+E(f.path)+'"><span class="fpath ell" data-tip="'+E(f.path)+'">'+fileName(f.path)+'</span>'+
    '<span class="bar"><i style="width:'+Math.max(4,Math.round(f.n/Math.max(1,max)*100))+'%;background:'+heatOf(f)+'"></i></span>'+
    '<span class="n">'+f.n+'</span></button>';
}
function planTodos(){var out=[];String(D.plan||'').split(/\r?\n/).forEach(function(l){
  var m=/^\s*(?:[-*+]|\d+[.)])\s+\[ \]\s+(.+)$/.exec(l);if(m&&stepWords(m[1]))out.push(m[1]);});return out;}
/* a step counts when words are left without bold and code marks (data.py's rule) */
function stepWords(s){return s.replace(/\*\*|`/g,'').trim();}
var GRADE=[['failed_knowledge','Failed attempts on record'],['decisions','Decisions'],['fixes','Fixes'],
  ['file_coverage','Files with history'],['general_coverage','Notes and other']];
function gradeRows(){var p=(D.score&&D.score.parts)||{};
  return GRADE.map(function(g){var v=Math.max(0,Math.min(20,+p[g[0]]||0));
    return '<div class="gr"><span>'+g[1]+'</span><span class="bar"><i style="width:'+Math.round(v/20*100)+'%;background:var(--accent)"></i></span>'+
      '<span class="n">'+(Math.round(v*10)/10)+'/20</span></div>';}).join('')+
    '<div class="meta" style="margin-top:8px">Recording failed attempts, decisions and fixes raises it.</div>';}
function kLine(e){var T=typeOf(e.type);
  return '<div class="line dl"><span class="k-g" style="color:'+T.c+'" aria-hidden="true">'+T.g+'</span><span class="ell" data-tip="'+E(e.text)+'">'+E(e.text)+
    '</span><span class="when">'+E(ago(e.ts))+'</span></div>';}
/* Four cards in two pairs on grids that add columns as the window widens:
   one column when narrow, two by two, then all four side by side. */
function vOverview(){
  var ses=D.session,a,b,c,d;
  if(ses&&ses.to){
    var st=leftState(C.events,D.last_ts,ses.end_type),t0=new Date(ses.from),t1=new Date(ses.to),m=Math.round((t1-t0)/6e4),
      dur=m<1?'under a minute':m<60?m+' min':(m/60).toFixed(1)+' h';
    a=sec('Where you left off','','<div class="left"><span class="st">'+dot(st.c)+E(st.l)+'</span><span class="meta">'+E(dayLabel(t0))+' · '+
      hm(t0)+'–'+hm(t1)+' · '+dur+' · '+plural(ses.n,'event')+'</span></div>'+(ses.end_text?'<div class="lastw">'+E(ses.end_text)+'</div>':''));
  } else {
    a=sec('Where you left off','','<div class="empty0">Nothing recorded yet. Work done in an AI session in this folder shows up here.</div>');
  }
  a+=sec('Open issues',OPEN_ISSUES.length?String(OPEN_ISSUES.length):'',OPEN_ISSUES.length?OPEN_ISSUES.slice(0,6).map(issueLine).join(''):
    '<div class="empty0">Nothing open: every issue has a fix after it.</div>',ISSUES.length?['issues','all issues']:null);
  var recent=EV.slice(-8).reverse();
  b=sec('Recent activity','',recent.length?'<div class="recent">'+evList(recent)+'</div>':'<div class="empty0">Nothing recorded yet.</div>',
    EV.length?['timeline','full timeline']:null);
  var dec=EV.filter(function(e){return e.type==='decision'&&!e.by;}).slice(-5).reverse(),
    notes=EV.filter(function(e){return e.type==='note'||e.type==='hypothesis';}).slice(-4).reverse();
  c=sec('Latest decisions','',dec.length?dec.map(kLine).join(''):'<div class="empty0">No decisions recorded yet.</div>',
    dec.length?['knowledge','all decisions and notes']:null)+
    sec('Latest notes','',notes.length?notes.map(kLine).join(''):'<div class="empty0">No notes recorded yet.</div>');
  var top=FILES.slice(0,6);
  d=sec('Busiest files','',top.length?top.map(function(f){return fileLine(f,top[0].n);}).join(''):
    '<div class="empty0">No file is named in memory yet.</div>',FILES.length?['files','all files']:null);
  var todos=planTodos();
  d+=sec('Plan',todos.length?todos.length+' unchecked':'',todos.length?'<ul class="todo">'+todos.slice(0,5).map(function(t){return '<li>'+inl(t)+'</li>';}).join('')+
    (todos.length>5?'<li class="more-li">+'+(todos.length-5)+' more</li>':'')+'</ul>':
    '<div class="empty0">'+(String(D.plan||'').trim()?'Nothing unchecked in plan.md.':'No plan written yet.')+'</div>',['plan','open plan']);
  d+=sec('Memory grade',E(D.score&&D.score.grade)+' · '+(+(D.score&&D.score.score)||0)+'/100',gradeRows(),WRITE?['review','review and tidy']:null);
  function card(x){return '<section class="panel"><div class="pbody">'+x+'</div></section>';}
  return '<div class="board"><div class="pair">'+card(a)+card(b)+'</div><div class="pair">'+card(c)+card(d)+'</div></div>';
}

/* timeline: every event, newest first */
function chip(t,n){var T=TYPE[t],off=!!S.tl.off[t];
  return '<button data-t="'+t+'" class="'+(off?'off':'')+'" aria-pressed="'+(!off)+'"><span class="sd" style="'+
    (T.hollow?'border:1.5px solid '+T.c+';background:transparent':'background:'+T.c)+'"></span>'+T.l+' '+n+'</button>';}
function vTimeline(){
  var types=dict();EV.forEach(function(e){types[e.type]=(types[e.type]||0)+1;});
  var chips=ORDER.filter(function(t){return types[t];}).map(function(t){return chip(t,types[t]);}).join('');
  return '<section class="panel"><div class="ph"><span class="lab">Timeline <span class="dim">&middot; newest first</span></span>'+
    filterBox('tq','filter events',S.tl.q)+'</div>'+(EV.length>1?'<div class="lanes" id="lanes"></div>':'')+
    '<div class="toolbar"><div class="tf" id="tf">'+chips+'</div>'+
    (C.auto?seg('src',[['all','everything'],['hand','by people and AI'],['auto','automatic']],S.tl.src,'Who recorded it'):'')+'</div>'+
    '<div class="pbody" id="list"></div></section>';
}
function tlItems(){var q=S.tl.q.trim().toLowerCase();
  return EV.filter(function(e){
    if(S.tl.off[e.type])return false;
    if(S.tl.src==='hand'&&e.auto)return false;
    if(S.tl.src==='auto'&&!e.auto)return false;
    return !q||has(e.text,q)||has(e.loc,q)||has(e.issue,q)||has(e.more,q);}).reverse();}
function tlList(){
  var items=tlItems(),shown=items.slice(0,S.tl.limit),rest=items.length-shown.length;
  /* newspaper columns on a wide window: read down, then across */
  var h=shown.length?'<div class="tlcols">'+evList(shown,{gaps:1})+'</div>':
    '<div class="empty" style="padding-left:0">'+(EV.length?'No event matches.':'Nothing recorded yet.')+'</div>';
  if(rest>0)h+='<button class="morebtn" data-more="tl">show '+Math.min(rest,500)+' more <span class="dim">· '+rest+' left</span></button>';
  if(C.shown<C.events)h+='<div class="more">'+plural(C.events-C.shown,'older event')+' not shown: this page carries the newest '+fmt(C.shown)+'.</div>';
  return h;
}
function drawLanes(){
  var el=document.getElementById('lanes');if(!el)return;
  var pts=[],t0=Infinity,t1=-Infinity;
  EV.forEach(function(e){var d=dateOf(e.ts);if(d){var t=+d;pts.push({e:e,t:t});if(t<t0)t0=t;if(t>t1)t1=t;}});
  if(pts.length<2){el.style.display='none';return;}
  var lanes=ORDER.filter(function(t){return pts.some(function(p){return p.e.type===t;});});
  var W=Math.max(320,el.clientWidth-28),L=96,R=12,RH=17,top=2,H=top+lanes.length*RH+22,span=Math.max(1,t1-t0);
  function x(t){return (L+(W-L-R)*(t-t0)/span).toFixed(1);}
  var s='<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Events over time, one row per type">';
  lanes.forEach(function(t,i){var y=top+i*RH+RH/2,T=TYPE[t];
    s+='<text class="lane-l" x="0" y="'+(y+3.5)+'">'+T.l+'</text><line x1="'+L+'" x2="'+(W-R)+'" y1="'+y+'" y2="'+y+'" stroke="var(--line)"/>';
    pts.forEach(function(p){if(p.e.type!==t)return;var e=p.e;
      s+='<circle cx="'+x(p.t)+'" cy="'+y+'" r="3.4" '+(T.hollow?'fill="var(--surface)" stroke="'+T.c+'" stroke-width="1.4"':'fill="'+T.c+'"')+
        ' data-tip="'+E(shortDate(e.ts)+' · '+T.l+' · '+String(e.text).slice(0,90))+'"'+
        (e.issue&&ISSUE_BY[e.issue]?' data-go="issues" data-arg="'+E(e.issue)+'" style="cursor:pointer"':'')+'/>';});});
  var yb=top+lanes.length*RH+3;
  s+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+yb+'" y2="'+yb+'" stroke="var(--axis)"/>';
  for(var k=0;k<5;k++){var tt=t0+span*k/4;
    s+='<text class="ax" x="'+x(tt)+'" y="'+(yb+14)+'" text-anchor="'+(k===0?'start':k===4?'end':'middle')+'">'+E(shortDate(new Date(tt).toISOString()))+'</text>';}
  el.innerHTML=s+'</svg>';
}

/* issues: what broke, what was tried, what fixed it */
function chain(x){
  return '<span class="chain"><span class="ch ch-i">issue</span>'+
    (x.tried?'<span class="arw">&rarr;</span><span class="ch ch-t">'+x.tried+' tried'+(x.failed?' · '+x.failed+' failed':'')+'</span>':'')+
    '<span class="arw">&rarr;</span>'+(x.status==='fixed'?'<span class="ch ch-f">fixed</span>':'<span class="ch ch-o">open</span>')+'</span>';}
/* A list with the chosen item beside it (wide), or the list alone (narrow). */
function split(list){return wide()?'<div class="main split">'+list+'<aside class="panel detail" id="side" aria-live="polite"></aside></div>':list;}
/* Wide windows always show one item: keep the choice while it is listed,
   otherwise take the first. */
function choose(st,keys){if(keys.indexOf(st.sel)<0)st.sel=keys.length?keys[0]:'';}
function headAttrs(kind,key,on,w){
  return ' data-toggle="'+kind+'" data-key="'+E(key)+'"'+(w?' aria-controls="side" aria-current="'+on+'"':' aria-expanded="'+on+'"');}
function vIssues(){
  var nFixed=ISSUES.length-OPEN_ISSUES.length;
  return split('<section class="panel"><div class="ph"><span class="lab">Issues <span class="dim">&middot; '+OPEN_ISSUES.length+' open &middot; '+nFixed+' fixed</span></span>'+
    filterBox('iq','filter issues',S.is.q)+'</div><div class="toolbar">'+
    seg('show',[['open','open',OPEN_ISSUES.length],['fixed','fixed',nFixed],['all','all',ISSUES.length]],S.is.show,'Show')+
    '<span class="hint">Each issue with what was tried and what fixed it.</span></div><div id="list"></div></section>');
}
function isItems(){
  var q=S.is.q.trim().toLowerCase();
  return ISSUES.filter(function(x){return (S.is.show==='all'||x.status===S.is.show)&&(!q||has(x.id,q)||has(x.title,q)||has(x.loc,q));});
}
function isList(){
  var items=isItems(),w=wide();
  if(w)choose(S.is,items.map(function(x){return x.id;}));
  if(!items.length)return '<div class="empty">'+(ISSUES.length?(S.is.q.trim()?'No issue matches.':'No '+E(S.is.show)+' issues.'):
    'No issues recorded yet. When your AI logs a problem, it shows up here with every attempt and the fix.')+'</div>';
  return items.map(function(x){var on=w?S.is.sel===x.id:!!S.is.open[x.id];
    return '<div class="item'+(on?' open':'')+'"><button class="head ihead"'+headAttrs('is',x.id,on,w)+'>'+
      dot(x.status==='open'?'var(--crit)':'var(--good)')+'<span class="iid">#'+E(x.id)+'</span>'+
      '<span class="ttl"><span class="ell">'+E(x.title)+'</span>'+(x.loc?'<span class="sub ell">'+E(x.loc)+'</span>':'')+'</span>'+
      chain(x)+'<span class="when">'+E(ago(x.last))+'</span></button>'+(on&&!w?'<div class="body">'+issueBody(x)+'</div>':'')+'</div>';}).join('');
}
function sideEmpty(text){return '<div class="d-top"><div class="empty0">'+E(text)+'</div></div>';}
function isSide(){
  var x=ISSUE_BY[S.is.sel];
  if(!x)return sideEmpty(ISSUES.length?'No issue to show.':'No issues recorded yet.');
  var when='opened '+shortDate(x.opened)+(x.status==='fixed'&&x.closed?' · fixed '+shortDate(x.closed):'')+' · last '+ago(x.last);
  return '<div class="d-top"><div class="d-row"><div style="min-width:0">'+
    '<div class="meta">'+dot(x.status==='open'?'var(--crit)':'var(--good)')+' #'+E(x.id)+' · '+E(when)+'</div>'+
    '<h2 class="side-t">'+E(x.title)+'</h2>'+(x.loc?'<div class="d-path" data-tip="'+E(x.loc)+'">'+E(x.loc)+'</div>':'')+
    '</div></div><div class="side-c">'+chain(x)+'</div></div><div class="d-body">'+issueBody(x)+'</div>';
}
function issueBody(x){
  var evs=x.events.map(function(i){return EV[i];}).filter(Boolean);
  var foot=x.failed?'<b class="t-crit">'+plural(x.failed,'approach','approaches')+' failed.</b> Your AI is warned before it tries '+(x.failed===1?'it':'them')+' again.':
    x.status==='fixed'?'<b class="t-good">Fixed.</b> The fix is in memory, so the next session starts from it.':
    '<b class="t-warn">Still open.</b> No fix recorded yet.';
  return evList(evs,{steps:1,noIssue:1})+'<div class="note">'+foot+'</div>';
}

/* decisions and notes: what was decided, and what to watch out for.
   Each can be edited or removed, and new ones added, from this page. */
function kItem(e){
  var T=typeOf(e.type),by=e.by&&EV_BY_ID[e.by],meta=[shortDate(e.ts)];
  if(e.loc)meta.push(e.loc);if(e.issue)meta.push('#'+e.issue);if(e.type==='hypothesis')meta.push('hypothesis');
  if(e.claude)meta.push("from Claude's memory");
  return '<div class="k-item'+(e.by?' retired':'')+'" data-eid="'+E(e.id)+'"><span class="k-g" style="color:'+T.c+'" aria-hidden="true">'+T.g+'</span><div style="min-width:0">'+
    '<div class="k-x">'+E(e.text)+'</div>'+(by?'<div class="k-by">replaced by: '+E(by.text)+'</div>':'')+
    (e.more&&!e.claude?'<div class="ev-more">'+E(e.more)+'</div>':'')+
    '<div class="k-foot"><span class="ev-m">'+meta.map(E).join(' · ')+'</span>'+entryActs(e)+'</div></div></div>';
}
/* edit and remove, on decisions and notes, wherever they are listed */
function entryActs(e){
  if(!WRITE||!EDITABLE[e.type])return '';
  return '<span class="acts"><button class="mini" data-act="edit" data-id="'+E(e.id)+'">edit</button>'+
    '<button class="mini" data-act="remove" data-id="'+E(e.id)+'">remove</button></span>';
}
var EDITABLE=dict();EDITABLE.decision=1;EDITABLE.note=1;EDITABLE.hypothesis=1;
function liveDecisions(){return EV.filter(function(e){return e.type==='decision'&&!e.by;}).reverse();}
function vKnowledge(){
  return '<section class="panel"><div class="ph"><span class="lab">Decisions &amp; notes</span>'+filterBox('kq','filter decisions and notes',S.kn.q)+
    '</div><div id="list"></div></section>';
}
function addBtn(type){return WRITE?'<button class="mini add" data-act="add" data-type="'+type+'">+ add '+type+'</button>':'';}
function knList(){
  var q=S.kn.q.trim().toLowerCase();
  function hit(e){return !q||has(e.text,q)||has(e.loc,q)||has(e.more,q);}
  var dec=EV.filter(function(e){return e.type==='decision'&&hit(e);}).reverse();
  var cur=dec.filter(function(e){return !e.by;}),old=dec.filter(function(e){return e.by;});
  var notes=EV.filter(function(e){return (e.type==='note'||e.type==='hypothesis')&&hit(e);}).reverse();
  var none=q?'Nothing matches.':'';
  function items(list){return '<div class="kn-items">'+list.map(kItem).join('')+'</div>';}
  return '<div class="cols"><div class="col" data-col="decision"><div class="lab-row col-h"><div class="lab">Decisions <span class="dim">&middot; '+cur.length+' in force</span></div>'+addBtn('decision')+'</div>'+
    (cur.length?items(cur):'<div class="empty0">'+(none||'No decisions recorded yet.')+'</div>')+
    (old.length?'<details class="old"><summary>'+plural(old.length,'replaced decision')+'</summary>'+items(old)+'</details>':'')+
    '</div><div class="col" data-col="note"><div class="lab-row col-h"><div class="lab">Notes <span class="dim">&middot; gotchas and setup details</span></div>'+addBtn('note')+'</div>'+
    (notes.length?items(notes):'<div class="empty0">'+(none||'No notes recorded yet.')+'</div>')+'</div></div>';
}

/* Forms for adding and editing. A change goes to the server (send); once it
   is made the page reloads on the same tab and says what was done. */
function send(action,body){
  return fetch(API+action,{method:'POST',credentials:'same-origin',cache:'no-store',
    headers:{'Content-Type':'application/json','X-HiveMind-Token':WRITE},body:JSON.stringify(body||{})})
    .then(function(r){return r.json().catch(function(){return {ok:false,error:'The dashboard answered '+r.status+'.'};});},
      function(){return {ok:false,error:'The dashboard is not running any more. Start it again with hm dashboard, then reload this page.'};});
}
function changed(msg){try{sessionStorage.setItem('hm-flash',msg);}catch(e){}location.reload();}
function entryForm(o){
  var dec=o.type==='decision',cur=o.mode==='add'&&dec?liveDecisions():[];
  return '<form class="kform" data-mode="'+o.mode+'" data-type="'+o.type+'"'+(o.id?' data-id="'+E(o.id)+'"':'')+'>'+
    '<textarea name="text" rows="3" aria-label="'+(dec?'The decision':'The note')+'" placeholder="'+
      (dec?'What was decided, and why':'The gotcha or setup detail worth keeping')+'">'+E(o.text||'')+'</textarea>'+
    (o.mode==='add'?'<input name="location" autocomplete="off" spellcheck="false" aria-label="Where it applies" placeholder="where it applies: a file or folder (optional)"/>':'')+
    (cur.length?'<label class="kf-row">replaces <select name="supersedes"><option value="">nothing</option>'+cur.map(function(d){
      var t=String(d.text);return '<option value="'+E(d.id)+'">'+E(t.length>90?t.slice(0,87)+'...':t)+'</option>';}).join('')+'</select></label>':'')+
    (o.mode==='edit'&&dec&&!o.retired?'<label class="kf-row"><input type="checkbox" name="keep_old"/> keep the old wording in the history, as a replaced decision</label>':'')+
    (o.claude?'<div class="kf-hint">This note came from Claude\'s memory. The change is made here; its file in Claude\'s memory keeps its own wording.</div>':'')+
    '<div class="kf-bar"><button type="submit" class="btn pri">save</button><button type="button" class="btn" data-act="cancel">cancel</button>'+
    '<span class="kf-hint">ctrl+enter saves &middot; esc cancels</span></div><div class="kf-err" role="alert"></div></form>';
}
function openForm(holder,html,before){
  closeForms();
  var w=document.createElement('div');w.className='kwrap';w.innerHTML=html;
  if(before)holder.insertBefore(w,before);else holder.appendChild(w);
  var t=w.querySelector('textarea');if(t){t.focus();t.setSelectionRange(t.value.length,t.value.length);}
}
function closeForms(){[].slice.call(viewEl.querySelectorAll('.kwrap')).forEach(function(w){w.remove();});
  [].slice.call(viewEl.querySelectorAll('.editing,.removing')).forEach(function(x){x.classList.remove('editing','removing');});}
/* The entry a button belongs to: the same one can be listed twice (in two
   review findings), so it is found from the button, not by its id. */
function entryOf(btn){
  var item=btn.closest('[data-eid]'),id=item&&item.getAttribute('data-eid');
  var e=id&&(EV_BY_ID[id]||(S.rv.data&&S.rv.data.entries[id]));
  return e?{e:e,id:id,item:item}:null;
}
function startEdit(btn){
  var x=entryOf(btn);if(!x)return;
  openForm(x.item.lastElementChild,entryForm({mode:'edit',type:x.e.type,id:x.id,text:x.e.text,retired:!!x.e.by,claude:!!x.e.claude}),null);
  x.item.classList.add('editing');
}
function startAdd(type){
  var col=viewEl.querySelector('[data-col="'+type+'"]');if(!col)return;
  openForm(col,entryForm({mode:'add',type:type}),col.children[1]||null);
}
function startRemove(btn){
  var x=entryOf(btn);if(!x)return;
  var e=x.e,id=x.id,item=x.item,warn=[];
  if(e.supersedes){var o=EV_BY_ID[e.supersedes];warn.push('The decision it replaced'+(o?' ("'+String(o.text).slice(0,80)+'")':'')+' is in force again.');}
  if(e.claude)warn.push("Its file in Claude's memory is deleted too, so Claude does not bring it back.");
  openForm(item.lastElementChild,'<div class="kconfirm" role="group" aria-label="Remove this '+E(e.type)+'"><span>Remove this '+E(e.type)+
    ' for good? It cannot be undone.</span>'+(warn.length?'<span class="kf-hint">'+E(warn.join(' '))+'</span>':'')+
    '<div class="kf-bar"><button type="button" class="btn danger" data-act="remove-yes" data-id="'+E(id)+'">remove</button>'+
    '<button type="button" class="btn" data-act="cancel">keep it</button></div><div class="kf-err" role="alert"></div></div>',null);
  item.classList.add('removing');
  var b=item.querySelector('[data-act="remove-yes"]');if(b)b.focus();
}
function busy(el,on){[].slice.call(el.querySelectorAll('button')).forEach(function(b){b.disabled=on;});}
function fail(el,msg){var x=el.querySelector('.kf-err');if(x)x.textContent=msg;busy(el,false);}
function submitForm(f){
  var mode=f.getAttribute('data-mode'),type=f.getAttribute('data-type'),text=f.elements.text.value.trim();
  if(!text){fail(f,'Write the text first.');f.elements.text.focus();return;}
  var body={text:text},action='add';
  if(mode==='add'){body.type=type;if(f.elements.location)body.location=f.elements.location.value.trim();
    if(f.elements.supersedes&&f.elements.supersedes.value)body.supersedes=f.elements.supersedes.value;}
  else{action='edit';body.id=f.getAttribute('data-id');if(f.elements.keep_old&&f.elements.keep_old.checked)body.keep_old=true;}
  busy(f,true);
  send(action,body).then(function(r){if(r.ok)changed(r.message);else fail(f,r.error||'Not saved.');});
}

/* files: every file memory names, with its history */
function fileCounts(f){var c=f.c||{},out=[];
  if(c.issue)out.push(plural(c.issue,'issue'));if(f.failed)out.push(f.failed+' failed');
  if(c.attempt&&c.attempt>f.failed)out.push((c.attempt-f.failed)+' other '+(c.attempt-f.failed===1?'attempt':'attempts'));
  if(c.fix)out.push(plural(c.fix,'fix','fixes'));if(c.decision)out.push(plural(c.decision,'decision'));if(c.note)out.push(plural(c.note,'note'));
  return out.join(' · ');}
function vFiles(){
  return split('<section class="panel"><div class="ph"><span class="lab">Files <span class="dim">&middot; '+FILES.length+' named in memory</span></span>'+
    filterBox('fq','filter files',S.fi.q)+'</div><div id="list"></div>'+legend()+'</section>');
}
function fiList(){
  var q=S.fi.q.trim().toLowerCase(),items=FILES.filter(function(f){return !q||has(f.path,q);}),w=wide();
  var max=Math.max.apply(0,items.map(function(f){return f.n;}).concat([1])),shown=items.slice(0,S.fi.limit),rest=items.length-shown.length;
  if(w)choose(S.fi,shown.map(function(f){return f.path;}));
  if(!items.length)return '<div class="empty">'+(FILES.length?'No file matches.':
    'No file is named in memory yet. When an issue, fix or note names a file, it shows up here with its history.')+'</div>';
  return shown.map(function(f){var on=w?S.fi.sel===f.path:!!S.fi.open[f.path];
    return '<div class="item'+(on?' open':'')+'"><button class="head fhead"'+headAttrs('fi',f.path,on,w)+'>'+
      '<span class="fpath ell" data-tip="'+E(f.path)+'">'+fileName(f.path)+'</span>'+
      '<span class="fbar"><span class="bar"><i style="width:'+Math.max(4,Math.round(f.n/max*100))+'%;background:'+heatOf(f)+'"></i></span></span>'+
      '<span class="fc ell">'+E(fileCounts(f))+'</span><span class="n">'+f.n+'</span><span class="when">'+E(ago(f.last))+'</span></button>'+
      (on&&!w?'<div class="body">'+dossier(f)+'</div>':'')+'</div>';}).join('')+
    (rest>0?'<button class="morebtn list-more" data-more="fi">show '+Math.min(rest,300)+' more <span class="dim">· '+rest+' left</span></button>':'');
}
function fiSide(){
  var f=FILE_BY[S.fi.sel];
  if(!f)return sideEmpty(FILES.length?'No file to show.':'No file is named in memory yet.');
  var counts=fileCounts(f);
  return '<div class="d-top"><div class="meta">'+dot(heatOf(f))+' '+E(plural(f.n,'event'))+' · last '+E(ago(f.last))+'</div>'+
    '<h2 class="side-t fpath">'+fileName(f.path)+'</h2>'+(counts?'<div class="d-path">'+E(counts)+'</div>':'')+
    '</div><div class="d-body">'+dossier(f)+'</div>';
}
function dossier(f){
  var evs=f.events.map(function(i){return EV[i];}).filter(Boolean),c=f.c||{},warn=[];
  if(f.failed)warn.push(plural(f.failed,'approach','approaches')+' already failed here.');
  if(c.issue)warn.push(plural(c.issue,'issue')+' opened against it.');
  if(c.note)warn.push(plural(c.note,'note')+' recorded.');
  return (warn.length?'<div class="warnbox"><b>Before you change this file:</b> '+warn.join(' ')+' Your AI gets this warning before it edits the file.</div>':'')+
    evList(evs,{steps:1});
}

/* map: the project's files, where the trouble was, and the code map's overview */
var TREE=null;
function mapPaths(){return (MAP.files&&MAP.files.length)?MAP.files:FILES.map(function(f){return f.path;});}
function tree(){
  if(TREE)return TREE;
  function node(name,path){return {name:name,path:path,dirs:dict(),files:[],n:0,ev:0,failed:0,friction:0};}
  var rootNode=node('','');
  mapPaths().forEach(function(p){
    p=String(p);var isDir=p.slice(-1)==='/',parts=p.split('/').filter(Boolean);if(!parts.length)return;
    var cur=rootNode,acc='',last=isDir?parts.length:parts.length-1;
    for(var i=0;i<last;i++){acc+=parts[i]+'/';cur=cur.dirs[parts[i]]||(cur.dirs[parts[i]]=node(parts[i],acc));}
    if(!isDir)cur.files.push({name:parts[parts.length-1],path:p});});
  (function sum(d){
    d.files.forEach(function(f){var s=FILE_BY[f.path];d.n++;if(s){d.ev+=s.n;d.failed+=s.failed;d.friction+=s.friction;}});
    Object.keys(d.dirs).forEach(function(k){var c=d.dirs[k];sum(c);d.n+=c.n;d.ev+=c.ev;d.failed+=c.failed;d.friction+=c.friction;});
  })(rootNode);
  TREE=rootNode;return TREE;
}
function byName(a,b){var x=a.toLowerCase(),y=b.toLowerCase();return x<y?-1:x>y?1:0;}
function badge(n,heat){return '<span class="hb" style="background:'+heat+'">'+n+'</span>';}
function mark(d,q){var any=false;
  d.files.forEach(function(f){f.hit=f.path.toLowerCase().indexOf(q)>=0;if(f.hit)any=true;});
  Object.keys(d.dirs).forEach(function(k){if(mark(d.dirs[k],q))any=true;});d.hit=any;return any;}
function treeHtml(d,depth,q,openAll){
  var h='';
  Object.keys(d.dirs).sort(byName).forEach(function(k){var c=d.dirs[k];if(q&&!c.hit)return;
    var open=q||openAll||depth===0||(c.ev>0&&depth<3);
    h+='<details'+(open?' open':'')+'><summary><span class="tn">'+E(c.name)+'/</span><span class="dim">'+c.n+'</span>'+
      (c.ev?badge(c.ev,heatOf({n:c.ev,failed:c.failed,friction:c.friction})):'')+'</summary><div class="kids">'+treeHtml(c,depth+1,q,openAll)+'</div></details>';});
  d.files.slice().sort(function(a,b){return byName(a.name,b.name);}).forEach(function(f){if(q&&!f.hit)return;var s=FILE_BY[f.path];
    h+=s?'<div class="tfile hot" role="button" tabindex="0" data-file="'+E(f.path)+'" data-tip="'+
        E(f.path+' · '+plural(s.n,'event')+(s.failed?' · '+s.failed+' failed':''))+'"><span class="tn">'+E(f.name)+'</span>'+badge(s.n,heatOf(s))+'</div>':
      '<div class="tfile"><span class="tn">'+E(f.name)+'</span></div>';});
  return h;
}
function vMap(){
  var n=(MAP.files||[]).length,links=(MAP.links||[]).length;
  var what=MAP.source==='structure'?plural(n,'file')+(links?' · '+plural(links,'import'):''):
    FILES.length?plural(FILES.length,'file')+' named in memory':'no code map yet';
  var left='<section class="panel"><div class="ph"><span class="lab">Structure <span class="dim">&middot; '+E(what)+'</span></span><span class="sp"></span>'+
    seg('mode',[['tree','tree'],['graph','graph']],S.mp.mode,'Map view')+'</div>'+
    (S.mp.mode==='tree'&&mapPaths().length?'<div class="toolbar">'+filterBox('mq','filter files',S.mp.q)+'</div>':'')+
    '<div id="list" class="'+(S.mp.mode==='graph'?'graphbox':'treebox')+'"></div>'+
    legend(S.mp.mode==='graph'&&links?'<span>blue lines: imports</span>':'')+'</section>';
  var right='<section class="panel"><div class="ph"><span class="lab">Code map <span class="dim">&middot; .hivemind/code_map.json'+(MAP.generated?' &middot; '+E(String(MAP.generated).slice(0,16).replace('T',' '))+' UTC':'')+'</span></span></div>'+
    '<div class="pbody">'+(String(MAP.overview||'').trim()?'<pre class="mapov">'+E(MAP.overview)+'</pre>':'<p class="empty0">No code map yet. It is built the first time Claude asks about the code, or run <code>hm map --build</code> in the project folder.</p>')+'</div></section>';
  return '<div class="grid2">'+left+right+'</div>';
}
function mpList(){
  if(S.mp.mode==='graph')return '';
  var t=tree();
  if(!t.n)return '<div class="empty0" style="padding:8px 0">No code map yet. Run <code>hm map --build</code> in the project folder to list its files here.</div>';
  var q=S.mp.q.trim().toLowerCase();
  if(q&&!mark(t,q))return '<div class="empty0" style="padding:8px 0">No file matches.</div>';
  return treeHtml(t,0,q,t.n<=80);
}
/* the graph: the busiest files, their folders and the imports between them,
   placed by a small force layout (no library) */
function graphModel(){
  var paths=mapPaths(),files=MAP.files||[],deg=dict();
  (MAP.links||[]).forEach(function(l){var a=files[l[0]],b=files[l[1]];if(a!=null&&b!=null){deg[a]=(deg[a]||0)+1;deg[b]=(deg[b]||0)+1;}});
  var scored=paths.filter(function(p){return String(p).slice(-1)!=='/';}).map(function(p){var s=FILE_BY[p];
    return {p:String(p),v:(s?s.n*3+s.failed*5:0)+(deg[p]||0)};});
  var pick=scored.filter(function(x){return x.v>0;}).sort(function(a,b){return b.v-a.v||byName(a.p,b.p);}).slice(0,56);
  if(!pick.length)pick=scored.slice(0,40);
  var nodes=[{id:'',kind:'r',label:D.name}],at=dict(),links=[],dirs=dict();at['']=0;
  pick.forEach(function(x){var k=x.p.lastIndexOf('/');if(k>=0)dirs[x.p.slice(0,k+1)]=1;});
  var dirList=Object.keys(dirs).sort();
  dirList.forEach(function(d){at[d]=nodes.length;nodes.push({id:d,kind:'d',label:d.slice(0,-1).split('/').pop()+'/'});});
  dirList.forEach(function(d){var p=d.slice(0,-1),parent=0;
    while(p.lastIndexOf('/')>=0){p=p.slice(0,p.lastIndexOf('/'));if(at[p+'/']!=null){parent=at[p+'/'];break;}}
    links.push({s:at[d],t:parent,w:1});});
  pick.forEach(function(x){var k=x.p.lastIndexOf('/'),d=k>=0?x.p.slice(0,k+1):'',i=nodes.length;at[x.p]=i;
    nodes.push({id:x.p,kind:'f',label:x.p.slice(k+1),s:FILE_BY[x.p]});links.push({s:i,t:d?at[d]:0,w:1});});
  (MAP.links||[]).forEach(function(l){var a=at[files[l[0]]],b=at[files[l[1]]];
    if(a!=null&&b!=null&&nodes[a].kind==='f'&&nodes[b].kind==='f')links.push({s:a,t:b,w:0.3,imp:1});});
  return {nodes:nodes,links:links};
}
function layout(N,L,W,H){
  var n=N.length,k=Math.sqrt(W*H/n)*0.7,temp=Math.min(W,H)/6,i,j;
  N.forEach(function(v,i){var a=i*2.39996,r=Math.sqrt((i+0.5)/n)*Math.min(W,H)*0.45;v.x=W/2+r*Math.cos(a);v.y=H/2+r*Math.sin(a);});
  for(var it=0;it<300;it++){
    for(i=0;i<n;i++){N[i].dx=0;N[i].dy=0;}
    for(i=0;i<n;i++)for(j=i+1;j<n;j++){var a=N[i],b=N[j],dx=a.x-b.x,dy=a.y-b.y,d2=dx*dx+dy*dy||0.01,f=k*k/d2;
      a.dx+=dx*f;a.dy+=dy*f;b.dx-=dx*f;b.dy-=dy*f;}
    L.forEach(function(l){var a=N[l.s],b=N[l.t],dx=a.x-b.x,dy=a.y-b.y,d=Math.sqrt(dx*dx+dy*dy)||0.01,f=d/k*l.w;
      a.dx-=dx*f;a.dy-=dy*f;b.dx+=dx*f;b.dy+=dy*f;});
    for(i=0;i<n;i++){var v=N[i];v.dx+=(W/2-v.x)*0.04;v.dy+=(H/2-v.y)*0.04;
      var m=Math.sqrt(v.dx*v.dx+v.dy*v.dy)||0.01,s=Math.min(m,temp)/m;v.x+=v.dx*s;v.y+=v.dy*s;}
    temp*=0.985;
  }
  var x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity;
  N.forEach(function(v){x0=Math.min(x0,v.x);x1=Math.max(x1,v.x);y0=Math.min(y0,v.y);y1=Math.max(y1,v.y);});
  var pad=24,right=110,sx=(W-pad-right)/Math.max(1,x1-x0),sy=(H-2*pad)/Math.max(1,y1-y0);
  N.forEach(function(v){v.x=pad+(v.x-x0)*sx;v.y=pad+(v.y-y0)*sy;});
}
function drawGraph(){
  var el=document.getElementById('list');if(!el||S.mp.mode!=='graph')return;
  var g=graphModel();
  if(g.nodes.length<2){el.innerHTML='<div class="empty0" style="padding:8px 4px">Nothing to draw yet. Run <code>hm map --build</code> in the project folder, or record work against files.</div>';return;}
  var W=Math.max(320,el.clientWidth-20),H=Math.max(360,Math.min(760,Math.round(W*0.62)));
  layout(g.nodes,g.links,W,H);
  var named=dict();g.nodes.filter(function(v){return v.kind==='f'&&v.s;}).sort(function(a,b){return b.s.n-a.s.n;}).slice(0,14)
    .forEach(function(v){named[v.id]=1;});
  var s='<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="The busiest files, their folders and the imports between them">';
  g.links.forEach(function(l){var a=g.nodes[l.s],b=g.nodes[l.t];
    s+='<line class="gl'+(l.imp?' imp':'')+'" x1="'+a.x.toFixed(1)+'" y1="'+a.y.toFixed(1)+'" x2="'+b.x.toFixed(1)+'" y2="'+b.y.toFixed(1)+'"/>';});
  g.nodes.forEach(function(v){var x=v.x.toFixed(1),y=v.y.toFixed(1);
    if(v.kind==='r')s+='<circle class="gn r" cx="'+x+'" cy="'+y+'" r="6" data-tip="'+E(D.name)+'"/><text class="gt dir" x="'+(v.x+10).toFixed(1)+'" y="'+(v.y+4).toFixed(1)+'">'+E(D.name)+'</text>';
    else if(v.kind==='d')s+='<rect class="gn d" x="'+(v.x-3.5).toFixed(1)+'" y="'+(v.y-3.5).toFixed(1)+'" width="7" height="7" rx="1.5" data-tip="'+E(v.id)+'"/>'+
      '<text class="gt dir" x="'+(v.x+7).toFixed(1)+'" y="'+(v.y+3.5).toFixed(1)+'">'+E(v.label)+'</text>';
    else{var st=v.s,r=st?Math.min(11,3.5+Math.sqrt(st.n)*1.6):3;
      s+='<circle class="gn'+(st?' f':'')+'" cx="'+x+'" cy="'+y+'" r="'+r.toFixed(1)+'" fill="'+heatOf(st)+'"'+(st?' data-file="'+E(v.id)+'"':'')+
        ' data-tip="'+E(v.id+(st?' · '+plural(st.n,'event')+(st.failed?' · '+st.failed+' failed':''):' · nothing recorded'))+'"/>';
      if(named[v.id])s+='<text class="gt" x="'+(v.x+r+4).toFixed(1)+'" y="'+(v.y+3.5).toFixed(1)+'">'+E(v.label)+'</text>';}});
  el.innerHTML=s+'</svg>';
}

/* plan: .hivemind/plan.md as written, in three lanes: what is being done
   now, what comes next, and what is shipped or decided against. Each `##`
   section goes to a lane by its heading. */
function boxes(text){var o=0,d=0;String(text).split(/\r?\n/).forEach(function(l){
  var m=/^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.+)$/.exec(l);if(m&&stepWords(m[2])){if(m[1]===' ')o++;else d++;}});return {open:o,done:d};}
function boxCount(b){return b.open+b.done?b.open+' open &middot; '+b.done+' done':'';}
function vPlan(){
  var text=String(D.plan||''),b=boxes(text);
  var head='<section class="panel"><div class="ph"><span class="lab">Plan <span class="dim">&middot; .hivemind/plan.md'+
    (b.open+b.done?' &middot; '+boxCount(b):'')+'</span></span></div>';
  if(!text.trim())return head+'<div class="pbody"><p class="empty0">No plan written yet. Ask your AI to start one: it keeps .hivemind/plan.md.</p></div></section>';
  var lanes=planLanes(text);
  if(!lanes)return head+'<div class="pbody md flow">'+mdSections(text)+'</div></section>';
  return head+(lanes.pre.trim()?'<div class="plan-pre md">'+md(lanes.pre)+'</div>':'')+'<div class="plan-lanes">'+
    lanes.cols.map(function(c){return '<div class="lane md">'+c.map(function(s){var n=boxCount(boxes(s.body));
      return '<div class="psec"><h2>'+inl(s.title)+(n?' <span class="cnt">'+n+'</span>':'')+'</h2>'+md(s.body)+'</div>';}).join('')+'</div>';}).join('')+
    '</div></section>';
}
/* Which lane a heading belongs to. Read in this order, so "Not planned" is
   not taken for "planned". A heading that names none stays in the lane of
   the section before it; the first goes to Now. */
var LANE_WORDS=[
  ['dropped',/\b(not planned|won'?t do|will not|dropped|out of scope|rejected|cancell?ed|parked|abandoned|declined)\b/],
  ['done',/\b(shipped|done|completed?|finished|released|delivered|history|changelog|archived?)\b/],
  ['now',/\b(now|current(ly)?|in progress|doing|active|this (week|sprint|month)|today|wip|focus)\b/],
  ['next',/\b(next|later|soon|backlog|to ?do|planned|upcoming|ideas?|future|roadmap|someday|maybe|queue|proposals?)\b/]];
function laneOf(title){
  var t=String(title).toLowerCase().replace(/[`*_]/g,'');
  for(var i=0;i<LANE_WORDS.length;i++)if(LANE_WORDS[i][1].test(t))return LANE_WORDS[i][0];
  return '';
}
/* {pre, cols}: the text before the first `##` heading, and the sections in
   three columns: now; next; done, then dropped. Null when the headings fill
   fewer than two columns, so a plan written another way keeps the flow. */
function planLanes(src){
  var pre=[],secs=[],cur=null,fence=false;
  String(src).replace(/\r\n?/g,'\n').split('\n').forEach(function(l){
    if(/^\s*(```|~~~)/.test(l))fence=!fence;
    var m=!fence&&/^\s{0,3}##\s+(.*?)\s*#*\s*$/.exec(l);
    if(m){cur={title:m[1],body:[]};secs.push(cur);return;}
    (cur?cur.body:pre).push(l);});
  var prev='now',cols=[[],[],[]],at={now:0,next:1,done:2,dropped:2},dropped=[];
  secs.forEach(function(s){s.body=s.body.join('\n');s.lane=laneOf(s.title)||prev;prev=s.lane;
    if(s.lane==='dropped')dropped.push(s);else cols[at[s.lane]].push(s);});
  cols[2]=cols[2].concat(dropped);
  if(cols.filter(function(c){return c.length;}).length<2)return null;
  return {pre:pre.join('\n'),cols:cols};
}
/* A plan without lane headings, in columns on a wide window: one block per
   heading, so a short section stays in one column instead of breaking. */
function mdSections(src){
  var out=[],cur=[],fence=false;
  String(src).replace(/\r\n?/g,'\n').split('\n').forEach(function(l){
    if(/^\s*(```|~~~)/.test(l))fence=!fence;
    else if(!fence&&/^\s{0,3}#{1,3}\s/.test(l)&&cur.join('').trim()){out.push(cur);cur=[];}
    cur.push(l);});
  out.push(cur);
  return out.map(function(s){return '<div class="mdsec'+(s.length>30?' long':'')+'">'+md(s.join('\n'))+'</div>';}).join('');
}

/* review: what `hm review` finds (repeats, possible conflicts, out-of-date
   entries, an overfull summary), each with its entries to tick and act on.
   The server works it out after the page has loaded: it can take seconds. */
var RV_KINDS=[['conflict','Possible conflicts'],['repeat','Repeats'],['stale','Out of date'],['size','Summary too long']];
function loadReview(fresh){
  if(!WRITE||S.rv.state==='loading')return;
  S.rv.state='loading';S.rv.err='';if(S.tab==='review')refreshList();
  send('review',fresh?{fresh:true}:{}).then(function(r){
    if(r.ok&&r.findings){S.rv.data=r;S.rv.state='done';
      S.rv.sel=r.findings.map(function(f){var d=dict();(f.act||[]).forEach(function(i){d[i]=true;});return d;});}
    else{S.rv.state='error';S.rv.err=r.error||'The review did not finish.';}
    var a=document.activeElement,id=a&&a.id;renderTabs();
    if(id&&id.indexOf('tab-')===0){var t=document.getElementById(id);if(t)t.focus();}
    if(S.tab==='review')refreshList();
  });
}
function vReview(){
  return '<section class="panel"><div class="ph"><span class="lab">Review <span class="dim">&middot; repeats, possible conflicts and out-of-date entries'+
    (S.rv.data?' &middot; '+plural(S.rv.data.findings.length,'thing')+' to tidy':'')+'</span></span><span class="sp"></span>'+
    (WRITE?'<button class="mini" data-rv="again">review again</button>':'')+'</div><div id="list" class="pbody rv"></div></section>';
}
function rvList(){
  var R=S.rv;
  if(!WRITE)return '<div class="empty0">Open this page from <code>hm dashboard</code> to review its memory.</div>';
  if(R.state==='error')return '<div class="empty0 t-crit">'+E(R.err)+'</div>';
  if(!R.data)return '<div class="empty0 rv-wait">Reviewing this project\'s memory&hellip;</div>';
  var F=R.data.findings;
  if(!F.length)return '<div class="empty0">Nothing to tidy: no repeats, possible conflicts, out-of-date entries or overfull summary sections.</div>';
  return RV_KINDS.map(function(kd){
    var cards=[];F.forEach(function(f,k){if(f.kind===kd[0])cards.push(rvCard(f,k));});
    return cards.length?'<div class="rv-group"><div class="lab">'+kd[1]+' <span class="dim">&middot; '+cards.length+'</span></div>'+cards.join('')+'</div>':'';}).join('');
}
function rvParts(f){
  var R=S.rv.data,out={entries:[],issues:[],removable:0,closable:0};
  f.ids.forEach(function(ref){
    if(R.entries[ref]){out.entries.push(ref);if(EDITABLE[R.entries[ref].type])out.removable++;}
    else if(R.issues[ref]){out.issues.push(ref);if(R.issues[ref].status==='open')out.closable++;}});
  return out;
}
/* The two decisions of a possible conflict, older first, when one may
   simply replace the other. */
function rvPair(f){
  if(f.kind!=='conflict'||f.ids.length!==2)return null;
  var R=S.rv.data,a=R.entries[f.ids[0]],b=R.entries[f.ids[1]];
  if(!a||!b||a.type!=='decision'||b.type!=='decision'||a.by||b.by)return null;
  if(a.ts>b.ts){var c=a;a=b;b=c;}
  return b.supersedes?null:[a,b];
}
function rvHint(f,p){
  if(f.kind==='conflict')return rvPair(f)?'If the newer one replaces the older, mark it so. If both hold, leave them.':
    'If one replaces another, remove or edit it. If they all hold, leave them.';
  if(f.kind==='repeat')return p.issues.length?'#'+E(f.keep)+' stays open; the others are ticked to close as duplicates.':
    'The one marked keep stays; the others are ticked for removal. Change the ticks if you like.';
  if(f.kind==='stale')return p.entries.length?'If the file moved, edit the entry to name its new place. Otherwise remove it'+(p.issues.length?', or close the issue.':'.'):
    'Close what is fixed or no longer matters. Leave the rest open.';
  if(f.kind==='size'&&p.entries.length)return 'Every session starts without these. Remove the ones that no longer hold.';
  return inl(f.action);
}
function rvRow(f,k,ref){
  var R=S.rv.data,e=R.entries[ref],x=R.issues[ref],on=!!S.rv.sel[k][ref],keep=f.keep===ref;
  var pick=function(label){return '<input type="checkbox" data-pick="'+k+'" data-ref="'+E(ref)+'"'+(on?' checked':'')+' aria-label="'+E(label)+'"/>';};
  if(e){var T=typeOf(e.type),meta=[e.type,shortDate(e.ts)];if(e.loc)meta.push(e.loc);if(e.by)meta.push('replaced');
    return '<div class="rv-row k-item'+(e.by?' retired':'')+'" data-eid="'+E(ref)+'"><span class="rv-c">'+(EDITABLE[e.type]?pick('Select this '+e.type):'')+'</span>'+
      '<span class="k-g" style="color:'+T.c+'" aria-hidden="true">'+T.g+'</span><div style="min-width:0">'+
      '<div class="k-x">'+(keep?'<span class="keep">keep</span>':'')+E(e.text)+'</div>'+
      '<div class="k-foot"><span class="ev-m">'+meta.map(E).join(' · ')+'</span>'+entryActs(e)+'</div></div></div>';}
  var open=x.status==='open';
  return '<div class="rv-row k-item"><span class="rv-c">'+(open?pick('Select issue #'+x.id):'')+'</span>'+
    '<span class="k-g" style="color:'+(open?'var(--crit)':'var(--good)')+'" aria-hidden="true">!</span><div style="min-width:0">'+
    '<div class="k-x">'+(keep?'<span class="keep">keep</span>':'')+E(x.title)+'</div><div class="k-foot"><span class="ev-m">'+
    '<a class="ilink" href="#issues/'+E(encodeURIComponent(x.id))+'" data-go="issues" data-arg="'+E(x.id)+'">#'+E(x.id)+'</a> · '+
    (open?'open':'fixed')+' · last '+E(ago(x.last))+(x.loc?' · '+E(x.loc):'')+'</span></div></div></div>';
}
function rvCard(f,k){
  var p=rvParts(f),rows=p.entries.concat(p.issues).map(function(ref){return rvRow(f,k,ref);}).join('');
  if(!rows&&f.entries.length)rows='<ul class="rv-plain">'+f.entries.map(function(t){return '<li>'+E(t)+'</li>';}).join('')+'</ul>';
  var acts='',pair=rvPair(f);
  if(pair)acts+='<button class="btn" data-rv="retire" data-k="'+k+'">the newer replaces the older</button>';
  if(p.removable)acts+='<button class="btn danger" data-rv="forget" data-k="'+k+'"></button>';
  if(p.closable)acts+='<input class="rv-why" aria-label="Why they are closed" value="'+E(f.kind==='repeat'&&f.keep?'Duplicate of #'+f.keep:'No longer applies')+'"/>'+
    '<button class="btn" data-rv="close" data-k="'+k+'"></button>';
  return '<div class="rv-card" data-k="'+k+'"><div class="rv-h">'+E(f.headline)+'</div><div class="rv-hint">'+rvHint(f,p)+'</div>'+rows+
    (acts?'<div class="kf-bar rv-acts">'+acts+'</div>':'')+'<div class="kf-err" role="alert"></div></div>';
}
function rvPicked(k){
  var R=S.rv.data,sel=S.rv.sel[k],out={entries:[],issues:[]};
  R.findings[k].ids.forEach(function(ref){if(!sel[ref])return;
    if(R.entries[ref]&&EDITABLE[R.entries[ref].type])out.entries.push(ref);
    else if(R.issues[ref]&&R.issues[ref].status==='open')out.issues.push(ref);});
  return out;
}
/* The buttons say how many entries they act on, and wait for a tick. */
function rvButtons(){
  [].slice.call(viewEl.querySelectorAll('.rv-card')).forEach(function(card){
    var k=+card.getAttribute('data-k'),p=rvPicked(k),b;
    if((b=card.querySelector('[data-rv="forget"]'))){b.disabled=!p.entries.length;b.textContent=p.entries.length?'remove '+plural(p.entries.length,'selected entry','selected entries'):'remove selected';}
    if((b=card.querySelector('[data-rv="close"]'))){b.disabled=!p.issues.length;b.textContent=p.issues.length?'close '+plural(p.issues.length,'selected issue'):'close selected';}});
}
function rvAction(el){
  var a=el.getAttribute('data-rv');
  if(a==='again'){loadReview(true);return;}
  var card=el.closest('.rv-card'),k=+el.getAttribute('data-k'),f=S.rv.data&&S.rv.data.findings[k];
  if(!card||!f)return;
  var p=rvPicked(k),done=function(r){if(r.ok)changed(r.message);else fail(card,r.error||'Not done.');};
  if(a==='retire'){var pair=rvPair(f);if(!pair)return;busy(card,true);send('retire',{id:pair[0].id,by:pair[1].id}).then(done);}
  else if(a==='close'){var why=card.querySelector('.rv-why');if(!p.issues.length)return;
    if(!why.value.trim()){fail(card,'Say why they are closed.');why.focus();return;}
    busy(card,true);send('close',{issues:p.issues,text:why.value.trim()}).then(done);}
  else if(a==='forget'){if(!p.entries.length)return;
    var bar=card.querySelector('.rv-acts');
    bar.innerHTML='<span>Remove '+plural(p.entries.length,'entry','entries')+' for good? It cannot be undone.</span>'+
      '<button class="btn danger" data-rv="forget-yes" data-k="'+k+'">remove</button><button class="btn" data-rv="forget-no" data-k="'+k+'">keep them</button>';
    bar.querySelector('[data-rv="forget-yes"]').focus();}
  else if(a==='forget-yes'){busy(card,true);send('forget',{ids:p.entries}).then(done);}
  else if(a==='forget-no'){refreshList();}
}

/* git: the project's commit history as a graph, when it has a repository
   (D.git lists them). Read from the server when the tab is first opened:
   the newest commits on every branch, tag and remote. Lanes are laid out
   here, one colour each; a commit sits in its branch's lane, a merge draws
   in the lane it joins, and a branch leaves its lane where it starts. */
var GIT=D.git||[],LANE_C=['var(--accent)','var(--good)','var(--warn)','#b07cf0','var(--serious)','#2bb3b1','var(--crit)','var(--neutral)'];
function loadGit(){
  if(!WRITE||!GIT.length||S.gt.state==='loading')return;
  S.gt.state='loading';S.gt.err='';if(S.tab==='git'&&!S.gt.data)refreshList();
  send('git',{repo:S.gt.repo,limit:S.gt.limit}).then(function(r){
    if(r.ok&&r.commits){gitIndex(r);S.gt.data=r;S.gt.state='done';}else{S.gt.state='error';S.gt.err=r.error||'The history could not be read.';}
    if(S.tab!=='git')return;
    render();
    if(S.gt.jump){S.gt.jump=false;var b=viewEl.querySelector('#list .gc.on');if(b)b.scrollIntoView({block:'center'});}
  });
}
/* each commit by its hash, and the commits shown that come after it */
function gitIndex(d){
  var by=dict(),kids=dict();
  d.commits.forEach(function(c){by[c.h]=c;});
  d.commits.forEach(function(c){c.p.forEach(function(p){if(by[p])(kids[p]=kids[p]||[]).push(c.h);});});
  d.by=by;d.kids=kids;
}
function vGit(){
  if(S.gt.state==='idle')setTimeout(loadGit,0);
  var d=S.gt.data,what=d?(d.total>d.commits.length?'newest '+fmt(d.commits.length)+' of '+fmt(d.total)+' commits':plural(d.commits.length,'commit'))+
    (d.head?' &middot; on '+E(d.head):''):'history';
  return '<div class="main split gsplit"><section class="panel"><div class="ph"><span class="lab">Git <span class="dim">&middot; '+what+'</span></span><span class="sp"></span>'+
    (GIT.length>1?'<div class="seg" role="group" aria-label="Repository">'+GIT.map(function(g){return '<button data-seg="repo" data-v="'+E(g.key)+
      '" aria-pressed="'+(g.key===S.gt.repo)+'">'+E(g.name)+'</button>';}).join('')+'</div>':'')+
    '</div><div id="list" class="gitbox"></div></section>'+
    '<aside class="panel detail gdetail" id="side" aria-live="polite" aria-label="The chosen commit"></aside></div>';
}
/* Rows of lanes: for each commit, its lane, the lanes that come in from
   above, the lanes that merge into it, and the lanes going down to its
   parents. A lane freed by a merge is used again, so the graph stays narrow. */
function gitLayout(cs){
  var at=dict(),lanes=[],rows=[],width=1;
  cs.forEach(function(c,i){at[c.h]=i;});
  cs.forEach(function(c){
    var inc=lanes.slice(),col=lanes.indexOf(c.h),top=col>=0,into=[],out=[],j,k,q;
    if(col<0){col=lanes.indexOf(null);if(col<0){col=lanes.length;lanes.push(null);}}
    for(j=0;j<lanes.length;j++)if(j!==col&&lanes[j]===c.h){into.push(j);lanes[j]=null;}
    var ps=c.p.filter(function(p){return at[p]!==undefined;});
    lanes[col]=ps.length?ps[0]:null;if(ps.length)out.push(col);
    for(k=1;k<ps.length;k++){q=lanes.indexOf(ps[k]);
      if(q<0){q=lanes.indexOf(null);if(q<0){q=lanes.length;lanes.push(null);}lanes[q]=ps[k];}
      out.push(q);}
    while(lanes.length&&lanes[lanes.length-1]===null)lanes.pop();
    width=Math.max(width,inc.length,lanes.length,col+1);
    rows.push({c:c,col:col,top:top,inc:inc,into:into,out:out,cut:c.p.length>ps.length});
  });
  return {rows:rows,width:width};
}
function refBadge(r){var k=r[0]==='head'||r[0]==='tag'||r[0]==='branch'||r[0]==='remote'?r[0]:'branch';
  return '<span class="rb rb-'+k+'"'+(k==='head'?' data-tip="checked out"':k==='remote'?' data-tip="remote branch"':'')+'>'+(k==='tag'?'tag ':'')+E(r[1])+'</span>';}
function gtList(){
  var G=S.gt,pad=' style="padding:14px 18px"';
  if(!WRITE)return '<div class="empty0"'+pad+'>Open this page from <code>hm dashboard</code> to see its history.</div>';
  if(G.state==='error')return '<div class="empty0 t-crit"'+pad+'>'+E(G.err)+'</div>';
  if(!G.data)return '<div class="empty0 rv-wait"'+pad+'>Reading the history&hellip;</div>';
  var cs=G.data.commits;
  if(!cs.length)return '<div class="empty0"'+pad+'>No commits yet.</div>';
  gtChoose();
  var L=gitLayout(cs),RH=26,LW=14,X0=12,W=X0*2+L.width*LW,mark=wide()||G.open;
  function x(j){return X0+j*LW+LW/2;}
  function col(j){return LANE_C[j%LANE_C.length];}
  function line(a,y1,b,y2,c,dash){
    var d=a===b?'M'+x(a)+' '+y1+'V'+y2:'M'+x(a)+' '+y1+'C'+x(a)+' '+(y1+y2)/2+' '+x(b)+' '+(y1+y2)/2+' '+x(b)+' '+y2;
    return '<path d="'+d+'" stroke="'+c+'"'+(dash?' stroke-dasharray="2 3"':'')+'/>';}
  var lines='',dots='',rows='';
  L.rows.forEach(function(r,i){
    var y0=i*RH,ym=y0+RH/2,y1=y0+RH,c=r.c,merge=c.p.length>1,head=r.c.r.some(function(x){return x[0]==='head';});
    r.inc.forEach(function(h,j){if(h!==null&&j!==r.col&&r.into.indexOf(j)<0)lines+=line(j,y0,j,y1,col(j));});
    if(r.top)lines+=line(r.col,y0,r.col,ym,col(r.col));
    r.into.forEach(function(j){lines+=line(j,y0,r.col,ym,col(j));});
    r.out.forEach(function(q){lines+=line(r.col,ym,q,y1,col(q===r.col?r.col:q));});
    if(r.cut&&r.out.indexOf(r.col)<0)lines+=line(r.col,ym,r.col,y1,col(r.col),1);
    dots+=head?'<circle cx="'+x(r.col)+'" cy="'+ym+'" r="6.5" fill="none" stroke="'+col(r.col)+'" stroke-width="1.5"/>':'';
    dots+='<circle class="gn-d" cx="'+x(r.col)+'" cy="'+ym+'" r="'+(merge?3.6:4.2)+'" fill="'+(merge?'var(--surface)':col(r.col))+'" stroke="'+col(r.col)+'" stroke-width="'+(merge?2:1)+'"/>';
    var on=mark&&c.h===G.sel;
    rows+='<button type="button" class="gc'+(merge?' gmerge':'')+(on?' on':'')+'" style="padding-left:'+W+'px" data-toggle="gt" data-key="'+E(c.h)+
      '" aria-controls="side" aria-current="'+on+'">'+
      '<span class="gsub ell">'+c.r.map(refBadge).join('')+'<span class="gs">'+E(c.s)+'</span></span>'+
      '<span class="when">'+E(shortDate(c.t))+'</span></button>';
  });
  var H=L.rows.length*RH,more=G.data.total>cs.length&&G.limit<4000;
  return '<svg class="gsvg" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" aria-hidden="true"><g fill="none" stroke-width="2" stroke-linecap="round">'+lines+'</g>'+dots+'</svg>'+
    '<div aria-label="Commits, newest first">'+rows+'</div>'+
    (more?'<button class="morebtn list-more" data-gitmore="1">show '+fmt(Math.min(400,G.data.total-cs.length))+' more <span class="dim">&middot; '+
      fmt(G.data.total-cs.length)+' older</span></button>':'');
}
/* The commit shown beside the graph: the one clicked, else the checked-out
   one, else the newest. */
function gtChoose(){
  var G=S.gt,d=G.data;if(!d||!d.commits.length||d.by[G.sel])return;
  var head=d.commits.filter(function(c){return c.r.some(function(r){return r[0]==='head';});})[0];
  G.sel=(head||d.commits[0]).h;
}
/* A commit message's closing block of "Key: value" lines (Co-Authored-By,
   Signed-off-by and the like) is shown apart from the description. */
function gitMessage(b){
  var paras=String(b||'').replace(/\r/g,'').replace(/\s+$/,'').split(/\n[ \t]*\n/),tr=[];
  var last=(paras[paras.length-1]||'').split('\n');
  if(paras.length&&last[0]&&last.every(function(l){return /^[A-Za-z][A-Za-z0-9-]*: \S/.test(l);})){
    tr=last.map(function(l){var i=l.indexOf(': ');return [l.slice(0,i),l.slice(i+2)];});paras.pop();}
  return {text:paras.join('\n\n').replace(/^\s+/,''),trailers:tr};
}
function gtSide(){
  var G=S.gt,d=G.data,c=d&&d.by&&d.by[G.sel],w=wide();
  if(!w&&!G.open)return '';
  if(!c)return w?sideEmpty(!WRITE||G.state==='error'?'No commit to show.':d?'No commits yet.':'Reading the history\u2026'):'';
  var dt=dateOf(c.t),merge=c.p.length>1,msg=gitMessage(c.b);
  function link(h){var x=d.by[h];
    return x?'<button type="button" class="gref" data-gtsel="'+E(h)+'" data-tip="'+E(x.s)+'">'+E(h.slice(0,7))+'</button>':
      '<span class="gref gold" data-tip="older than the commits shown">'+E(h.slice(0,7))+'</span>';}
  var kids=d.kids[c.h]||[];
  return '<div class="d-top"><div class="d-row"><div style="min-width:0;flex:1">'+
    '<div class="meta">'+E(c.h.slice(0,10))+(merge?' &middot; merge':'')+' &middot; '+E(ago(c.t))+'</div>'+
    '<h2 class="side-t">'+E(c.s)+'</h2>'+
    (c.r.length?'<div class="g-refs">'+c.r.map(refBadge).join('')+'</div>':'')+
    '<div class="g-who">'+E(c.a)+(dt?' &middot; '+E(dt.toLocaleString()):'')+'</div></div>'+
    (w?'':'<button type="button" class="mini" data-gtclose="1" aria-label="Close" data-tip="close (Esc)">&times;</button>')+'</div>'+
    '<div class="side-c g-links">'+
      (c.p.length?'<span class="lab2">'+(c.p.length>1?'parents':'parent')+'</span>'+c.p.map(link).join(''):'<span class="lab2">first commit</span>')+
      (kids.length?'<span class="lab2">followed by</span>'+kids.map(link).join(''):'')+
      '<span class="sp"></span><button type="button" class="mini" data-gtcopy="'+E(c.h)+'">copy hash</button></div></div>'+
    '<div class="d-body">'+(msg.text?'<div class="md gmsg">'+md(msg.text)+'</div>':'<div class="empty0 gnone">No description: this commit has only its subject line.</div>')+
      (msg.trailers.length?'<dl class="gtrail">'+msg.trailers.map(function(t){return '<dt>'+E(t[0])+'</dt><dd>'+E(t[1])+'</dd>';}).join('')+'</dl>':'')+
    '</div>';
}
/* choose a commit: mark its row and show it beside the graph */
function gtSelect(h,focus){
  var G=S.gt;if(!G.data||!G.data.by[h])return;
  G.sel=h;G.open=true;
  try{history.replaceState(null,'','#git/'+h);}catch(e){}
  gtMark(focus);refreshSide();
}
function gtMark(focus){
  var G=S.gt,on=wide()||G.open;
  [].forEach.call(viewEl.querySelectorAll('#list .gc.on'),function(b){b.classList.remove('on');b.setAttribute('aria-current','false');});
  var b=viewEl.querySelector('#list .gc[data-key="'+cssq(G.sel)+'"]');if(!b)return;
  if(on){b.classList.add('on');b.setAttribute('aria-current','true');}
  if(focus)b.focus({preventScroll:true});
  var r=b.getBoundingClientRect();if(r.top<0||r.bottom>window.innerHeight)b.scrollIntoView({block:'nearest'});
}
function gtClose(){S.gt.open=false;refreshSide();gtMark(true);}

/* views and moving between them */
var VIEW=dict(),LIST=dict(),SIDE=dict();
VIEW.overview=vOverview;VIEW.timeline=vTimeline;VIEW.issues=vIssues;VIEW.knowledge=vKnowledge;
VIEW.files=vFiles;VIEW.map=vMap;VIEW.plan=vPlan;VIEW.review=vReview;VIEW.git=vGit;
LIST.timeline=tlList;LIST.issues=isList;LIST.knowledge=knList;LIST.files=fiList;LIST.map=mpList;LIST.review=rvList;LIST.git=gtList;
SIDE.issues=isSide;SIDE.files=fiSide;SIDE.git=gtSide;
function tabCount(k){
  if(k==='timeline')return C.events||0;
  if(k==='issues')return ISSUES.length;
  if(k==='knowledge')return (C.decisions||0)+(C.note||0)+(C.hypothesis||0);
  if(k==='files')return FILES.length;
  if(k==='plan')return planTodos().length||'';
  if(k==='review')return S.rv.data?S.rv.data.findings.length:'';
  if(k==='git')return S.gt.data?S.gt.data.total:'';
  return '';
}
function renderTabs(){
  document.getElementById('tabs').innerHTML=VIEWS.map(function(v,i){var on=v[0]===S.tab,c=tabCount(v[0]);
    return '<button class="tab" role="tab" id="tab-'+v[0]+'" data-tab="'+v[0]+'" aria-selected="'+on+'" aria-controls="view" tabindex="'+(on?0:-1)+'">'+
      (v[0]==='issues'&&OPEN_ISSUES.length?dot('var(--crit)'):'')+E(v[1])+(c!==''?'<span class="c">'+fmt(c)+'</span>':'')+'<kbd>'+(i+1)+'</kbd></button>';}).join('');
  viewEl.setAttribute('aria-labelledby','tab-'+S.tab);
}
function refreshList(){
  var el=document.getElementById('list');
  if(el&&LIST[S.tab])el.innerHTML=LIST[S.tab]();
  refreshSide();
  if(S.tab==='map'&&S.mp.mode==='graph')drawGraph();
  if(S.tab==='review')rvButtons();
}
var sideKey=null;
function refreshSide(){
  var side=document.getElementById('side');if(!side||!SIDE[S.tab])return;
  var key=S.tab+'\u0000'+(S.tab==='issues'?S.is.sel:S.tab==='git'?S.gt.sel:S.fi.sel),body;
  side.innerHTML=SIDE[S.tab]();
  if(key!==sideKey&&(body=side.querySelector('.d-body')))body.scrollTop=0;
  sideKey=key;
}
function render(){
  var a=document.activeElement,keep=null;
  if(a&&viewEl.contains(a)){
    if(a.hasAttribute('data-seg'))keep='[data-seg="'+a.getAttribute('data-seg')+'"][data-v="'+a.getAttribute('data-v')+'"]';
    else if(a.hasAttribute('data-filter'))keep='#'+a.id;}
  renderTabs();
  viewEl.innerHTML=VIEW[S.tab]();
  refreshList();
  if(S.tab==='timeline')drawLanes();
  if(keep){var b=viewEl.querySelector(keep);if(b)b.focus({preventScroll:true});}
}
function go(tab,arg){
  if(!VIEW[tab])tab='overview';
  S.tab=tab;arg=arg||'';
  if(tab==='issues'&&arg&&ISSUE_BY[arg]){S.is.open[arg]=true;S.is.sel=arg;S.is.q='';if(S.is.show!=='all'&&ISSUE_BY[arg].status!==S.is.show)S.is.show='all';}
  if(tab==='files'&&arg&&FILE_BY[arg]){S.fi.open[arg]=true;S.fi.sel=arg;S.fi.q='';S.fi.limit=Math.max(S.fi.limit,FILES.indexOf(FILE_BY[arg])+1);}
  if(tab==='git'&&/^[0-9a-f]{7,64}$/.test(arg)){S.gt.sel=arg;S.gt.open=true;S.gt.jump=!S.gt.data;}
  try{history.replaceState(null,'','#'+tab+(arg?'/'+encodeURIComponent(arg):''));}catch(e){}
  render();
  var target=null;
  if(arg&&(tab==='issues'||tab==='files'))target=viewEl.querySelector('[data-toggle="'+(tab==='issues'?'is':'fi')+'"][data-key="'+cssq(arg)+'"]');
  var tabs=document.getElementById('tabs');
  if(target&&!wide()){target.scrollIntoView({block:'start'});target.focus({preventScroll:true});return;}
  if(tabs.getBoundingClientRect().top<0)tabs.scrollIntoView({block:'start'});
  if(target){var r=target.getBoundingClientRect();if(r.top<0||r.bottom>window.innerHeight)target.scrollIntoView({block:'center'});
    target.focus({preventScroll:true});}
}
/* A click on an issue or file: wide windows show it beside the list,
   narrow ones open it in place. */
function toggle(kind,key){
  if(kind==='gt'){gtSelect(key,true);return;}
  var st=kind==='is'?S.is:S.fi;
  if(wide()){st.sel=key;try{history.replaceState(null,'','#'+S.tab+'/'+encodeURIComponent(key));}catch(e){}}
  else st.open[key]=!st.open[key];
  refreshList();
  var b=viewEl.querySelector('[data-toggle="'+kind+'"][data-key="'+cssq(key)+'"]');if(b)b.focus({preventScroll:true});
}
/* Up and down arrows move between issues or files; on a wide window the
   one beside the list follows. */
function step(head,dir){
  var all=[].slice.call(viewEl.querySelectorAll('#list [data-toggle]')),k=all.indexOf(head),next=all[k+dir];
  if(!next)return;
  if(wide()||(next.getAttribute('data-toggle')==='gt'&&S.gt.open))toggle(next.getAttribute('data-toggle'),next.getAttribute('data-key'));else next.focus();
  var b=viewEl.querySelector('#list [data-toggle][data-key="'+cssq(next.getAttribute('data-key'))+'"]');
  if(b)b.scrollIntoView({block:'nearest'});
}
function setSeg(name,v){
  if(name==='show')S.is.show=v;
  else if(name==='src'){S.tl.src=v;S.tl.limit=150;}
  else if(name==='mode')S.mp.mode=v;
  else if(name==='repo'){if(v===S.gt.repo)return;S.gt.repo=v;S.gt.data=null;S.gt.state='idle';S.gt.limit=400;}
  render();
}
document.getElementById('tabs').addEventListener('click',function(e){var b=e.target.closest('[data-tab]');if(b)go(b.getAttribute('data-tab'));});
document.getElementById('tabs').addEventListener('keydown',function(e){
  if(e.key!=='ArrowRight'&&e.key!=='ArrowLeft')return;
  var k=VIEWS.map(function(v){return v[0];}).indexOf(S.tab),n=VIEWS.length;
  go(VIEWS[(k+(e.key==='ArrowRight'?1:n-1))%n][0]);var t=document.getElementById('tab-'+S.tab);if(t)t.focus();e.preventDefault();});
viewEl.addEventListener('click',function(e){
  var t=e.target,el;
  if((el=t.closest('[data-act]'))){var a=el.getAttribute('data-act');
    if(a==='edit')startEdit(el);
    else if(a==='remove')startRemove(el);
    else if(a==='add')startAdd(el.getAttribute('data-type'));
    else if(a==='cancel')closeForms();
    else if(a==='remove-yes'){var box=el.closest('.kconfirm');busy(box,true);
      send('forget',{ids:[el.getAttribute('data-id')]}).then(function(r){if(r.ok)changed(r.message);else fail(box,r.error||'Not removed.');});}
    return;}
  if((el=t.closest('[data-rv]'))){rvAction(el);return;}
  if((el=t.closest('[data-go]'))){e.preventDefault();go(el.getAttribute('data-go'),el.getAttribute('data-arg')||'');return;}
  if((el=t.closest('[data-toggle]'))){toggle(el.getAttribute('data-toggle'),el.getAttribute('data-key'));return;}
  if((el=t.closest('[data-seg]'))){setSeg(el.getAttribute('data-seg'),el.getAttribute('data-v'));return;}
  if((el=t.closest('[data-gtsel]'))){gtSelect(el.getAttribute('data-gtsel'),false);return;}
  if((el=t.closest('[data-gtclose]'))){gtClose();return;}
  if((el=t.closest('[data-gtcopy]'))){var cb=el,h=cb.getAttribute('data-gtcopy');
    (navigator.clipboard?navigator.clipboard.writeText(h):Promise.reject()).then(function(){cb.textContent='copied';},function(){cb.textContent=h;})
      .then(function(){setTimeout(function(){if(cb.isConnected)cb.textContent='copy hash';},1600);});return;}
  if((el=t.closest('[data-gitmore]'))){S.gt.limit=Math.min(4000,S.gt.limit+400);loadGit();el.disabled=true;return;}
  if((el=t.closest('[data-more]'))){var w=el.getAttribute('data-more');if(w==='tl')S.tl.limit+=500;else S.fi.limit+=300;refreshList();return;}
  if((el=t.closest('#tf [data-t]'))){var ty=el.getAttribute('data-t');S.tl.off[ty]=!S.tl.off[ty];
    el.classList.toggle('off',!!S.tl.off[ty]);el.setAttribute('aria-pressed',String(!S.tl.off[ty]));S.tl.limit=150;refreshList();return;}
  if((el=t.closest('[data-file]'))&&FILE_BY[el.getAttribute('data-file')]){go('files',el.getAttribute('data-file'));}
});
viewEl.addEventListener('submit',function(e){
  if(e.target.classList&&e.target.classList.contains('kform')){e.preventDefault();submitForm(e.target);}
});
viewEl.addEventListener('change',function(e){
  var t=e.target,k=t.getAttribute&&t.getAttribute('data-pick');
  if(k!==null&&k!==undefined&&S.rv.sel[+k]){S.rv.sel[+k][t.getAttribute('data-ref')]=t.checked;rvButtons();}
});
viewEl.addEventListener('keydown',function(e){
  var t=e.target;
  /* in a form: ctrl+enter saves; esc (anywhere while one is open) cancels */
  var f=t.closest&&t.closest('.kform');
  if(f&&e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();submitForm(f);return;}
  if(e.key==='Escape'&&viewEl.querySelector('.kwrap')){e.preventDefault();e.stopPropagation();closeForms();return;}
  if((e.key==='Enter'||e.key===' ')&&t.matches&&t.matches('.tfile[data-file]')){e.preventDefault();go('files',t.getAttribute('data-file'));}
  else if((e.key==='ArrowDown'||e.key==='ArrowUp')&&t.matches&&t.matches('#list [data-toggle]')){e.preventDefault();step(t,e.key==='ArrowDown'?1:-1);}
});
viewEl.addEventListener('input',function(e){
  var id=e.target.getAttribute&&e.target.getAttribute('data-filter'),v=e.target.value;if(!id)return;
  if(id==='tq'){S.tl.q=v;S.tl.limit=150;}else if(id==='iq')S.is.q=v;else if(id==='kq')S.kn.q=v;
  else if(id==='fq'){S.fi.q=v;S.fi.limit=150;}else if(id==='mq')S.mp.q=v;
  refreshList();
});
document.addEventListener('keydown',function(e){
  var tag=e.target&&e.target.tagName;
  if(tag==='INPUT'&&e.target.type==='checkbox')tag='BUTTON';  /* a review tick is no text box */
  if(tag==='INPUT'||tag==='SELECT'||tag==='TEXTAREA'){
    if(e.key==='Escape'&&tag==='INPUT'){e.target.value='';e.target.dispatchEvent(new Event('input',{bubbles:true}));e.target.blur();}
    return;}
  if(e.ctrlKey||e.metaKey||e.altKey)return;
  if((tag==='BUTTON'||tag==='A'||tag==='SUMMARY')&&(e.key==='Enter'||e.key===' '))return;
  if(viewEl.querySelector('.kwrap')){  /* a form is open: esc closes it; keys that would leave it wait */
    if(e.key==='Escape')closeForms();
    if(e.key!=='t')return;}
  var n=+e.key;
  if(n>=1&&n<=VIEWS.length){go(VIEWS[n-1][0]);}
  else if(e.key==='Escape'&&S.tab==='git'&&S.gt.open&&!wide()){gtClose();}
  else if(e.key==='Escape'){location.href=backHref();}
  else if(e.key==='/'){var i=viewEl.querySelector('input[data-filter]');if(i){e.preventDefault();i.focus();}}
  else if(e.key==='['||e.key===']'){var k=-1,m=NAV.length;NAV.forEach(function(p,j){if(p.href===D.href)k=j;});
    if(k>=0&&m>1)location.href=NAV[(k+(e.key===']'?1:m-1))%m].href+'#'+S.tab;}
  else if(e.key==='r'){location.reload();}
  else if(e.key==='t'){document.getElementById('theme').click();}
  else if(e.key==='v'){setView('simple');}
});

/* what the last change did, said once after the page reloads */
function flash(){
  var m='';try{m=sessionStorage.getItem('hm-flash')||'';sessionStorage.removeItem('hm-flash');}catch(e){}
  if(!m)return;
  var t=document.createElement('div');t.className='toast';t.setAttribute('role','status');t.textContent=m;document.body.appendChild(t);
  setTimeout(function(){t.classList.add('out');},4500);setTimeout(function(){t.remove();},5200);
}

/* the switcher, the way back, and the first view */
(function(){
  var pick=document.getElementById('pick');
  if(NAV.length<2)pick.style.display='none';
  else{pick.innerHTML=NAV.map(function(p){return '<option value="'+E(p.href)+'"'+(p.href===D.href?' selected':'')+'>'+E(p.name)+'</option>';}).join('');
    pick.addEventListener('change',function(){location.href=pick.value+'#'+S.tab;});}
  document.getElementById('back').href=backHref();
  document.getElementById('up').href=backHref();
  document.getElementById('home').href=backHref();
  document.title=D.name+' · HiveMind';
  var kv=document.getElementById('keys-views');if(kv)kv.textContent='1–'+VIEWS.length+' views';
  renderHero();renderKpis();weekly();
  var h='';try{h=decodeURIComponent(location.hash.slice(1));}catch(e){}
  var k=h.indexOf('/'),tab=k>=0?h.slice(0,k):h,arg=k>=0?h.slice(k+1):'';
  if(VIEW[tab])go(tab,arg);else render();
  loadReview();  /* in the background: the tab shows its count when it is done */
  flash();
  var rz;window.addEventListener('resize',function(){cancelAnimationFrame(rz);rz=requestAnimationFrame(function(){
    weekly();if(S.tab==='timeline')drawLanes();if(S.tab==='map'&&S.mp.mode==='graph')drawGraph();});});
  /* crossing the wide/narrow line swaps list-beside-detail for open-in-place */
  function relayout(){if(SIDE[S.tab])render();}
  if(WIDE.addEventListener)WIDE.addEventListener('change',relayout);else if(WIDE.addListener)WIDE.addListener(relayout);
})();
