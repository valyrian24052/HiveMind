/* HiveMind dashboard: the list of every registered project, and below it,
   in a panel of its own, the scratch memory of sessions outside any project.
   A scratch session can be moved into a project from its side panel. */
var A=DATA.agg,P=DATA.projects.slice();
function when(p){return p.last_ts?new Date(p.last_ts).getTime():0;}
P.sort(function(a,b){return when(b)-when(a);});
var SC=(DATA.scratch||[]).slice().sort(function(a,b){return when(b)-when(a);});
var NP=P.length;P=P.concat(SC);  /* rows 0..NP-1 are projects (#rows), the rest scratch (#srows) */

/* stat strip: projects only; the list's header counts the scratch sessions */
(function(){
  var PR=P.slice(0,NP);
  var latest=PR.filter(function(p){return p.last_ts;})[0];
  var needy=PR.filter(function(p){return p.open>0;}).length;
  var k=[
    ['Projects',E(A.projects),'registered on this machine'],
    ['Events',E(fmt(A.events)),'decisions, fixes, notes, issues'],
    ['Fixes',E(fmt(A.fixes)),'confirmed'],
    ['Open issues',(A.open?'<span class="sd" style="background:var(--crit)"></span>':'')+E(A.open),
      A.open?'in '+needy+' project'+(needy===1?'':'s'):'nothing open'],
    ['Last active',E(latest?ago(latest.last_ts):'—'),latest?latest.name:'no activity yet']];
  document.getElementById('kpis').innerHTML=k.map(function(x){
    return '<div class="kpi"><div class="k">'+x[0]+'</div><div class="v">'+x[1]+'</div><div class="t">'+E(x[2])+'</div></div>';}).join('')+
    '<div class="chart"><div class="chart-h"><span class="k2">Events per month <span class="dim">&middot; all projects</span></span>'+
    '<button class="linkbtn" id="mtoggle" aria-pressed="false">table</button></div><div id="mchart"></div></div>';
})();

/* events per month: one series, so one colour and no legend */
var monthTable=false;
function monthly(){
  var el=document.getElementById('mchart'),v=DATA.series.values,lab=DATA.series.labels,n=v.length;
  if(monthTable){el.innerHTML='<table class="mtable">'+v.map(function(x,i){return '<tr><td>'+E(lab[i])+'</td><td>'+x+'</td></tr>';}).join('')+'</table>';return;}
  var W=Math.max(220,el.clientWidth),H=96,B=18,T=18,gap=Math.max(4,Math.min(12,W/n*0.3)),bw=(W-gap*(n-1))/n;
  var mx=Math.max.apply(0,v.concat([1])),imax=v.indexOf(Math.max.apply(0,v)),ilast=n-1;
  var s='<svg width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Events per month, all projects">';
  v.forEach(function(x,i){
    var X=i*(bw+gap),h=x?Math.max(3,(H-B-T)*x/mx):0,Y=H-B-h,r=Math.min(4,bw/2,h);
    s+='<g data-tip="'+E(lab[i])+' · '+x+' event'+(x===1?'':'s')+'"><rect x="'+X+'" y="0" width="'+bw+'" height="'+H+'" fill="transparent"/>';
    if(h)s+='<path d="M'+X+','+(H-B)+'V'+(Y+r)+'Q'+X+','+Y+' '+(X+r)+','+Y+'H'+(X+bw-r)+'Q'+(X+bw)+','+Y+' '+(X+bw)+','+(Y+r)+'V'+(H-B)+'Z" fill="var(--accent)"/>';
    if(x&&(i===imax||i===ilast))s+='<text class="cap" x="'+(X+bw/2)+'" y="'+(Y-6)+'" text-anchor="middle">'+fmt(x)+'</text>';
    s+='<text class="ax" x="'+(X+bw/2)+'" y="'+(H-3)+'" text-anchor="middle">'+E(lab[i])+'</text></g>';});
  s+='<line x1="0" x2="'+W+'" y1="'+(H-B)+'" y2="'+(H-B)+'" stroke="var(--axis)" stroke-width="1"/>';
  el.innerHTML=s+'</svg>';
}
document.getElementById('mtoggle').onclick=function(){monthTable=!monthTable;this.textContent=monthTable?'chart':'table';
  this.setAttribute('aria-pressed',String(monthTable));monthly();};

function state(p){return leftState(p.events,p.last_ts,p.session&&p.session.end_type);}
function band(p){
  var b=p.band||[],mx=Math.max.apply(0,b.concat([1]));
  return '<div class="band">'+b.map(function(v,i){var a=v?(0.28+0.72*v/mx):0;
    return '<i data-tip="week to '+weekEnd(i,b.length)+' · '+v+' event'+(v===1?'':'s')+'"'+
      (v?' style="background:rgba(var(--heat),'+a.toFixed(2)+')"':'')+'></i>';}).join('')+'</div>';
}

/* project list */
var sel=0,q='',off={};
var qi=document.getElementById('q');
function visible(){var s=q.trim().toLowerCase();var out=[];
  P.forEach(function(p,i){if(!s||(p.name+' '+(p.purpose||'')).toLowerCase().indexOf(s)>=0)out.push(i);});return out;}
function day(ts){var d=new Date(ts);return isNaN(d)?'':d.toLocaleDateString(undefined,{month:'short',day:'numeric'});}
function lastPart(path){return String(path||'').split(/[\\/]/).filter(Boolean).pop()||'';}
/* a project's second line is its purpose; a scratch session's, when and where it ran */
function subline(p){
  if(p.scratch)return '<span class="dim">started '+E(day(p.started))+(p.merged_into?' · moved into '+E(p.merged_into):p.path?' · '+E(lastPart(p.path)):'')+'</span>';
  return p.purpose?E(p.purpose):'<span class="dim">no purpose recorded</span>';}
/* one row; a scratch session's has no activity band and no fixes column */
function row(i){var p=P[i],st=state(p),on=i===sel,sc=!!p.scratch;
  return '<div class="row'+(on?' on':'')+(sc?' scratch':'')+'" data-i="'+i+'" role="option" aria-selected="'+on+'" tabindex="'+(on?0:-1)+'">'+
    '<div style="min-width:0"><div class="nm"><span class="sd" style="background:'+st.c+'" data-tip="'+E(st.l)+'"></span><span class="ell">'+E(p.name)+'</span></div>'+
    '<div class="pp">'+subline(p)+'</div></div>'+
    (sc?'':'<div class="c-band">'+band(p)+'</div>')+
    '<div class="n'+(p.events?'':' z')+'">'+fmt(p.events)+'</div>'+
    (sc?'':'<div class="n c-fix'+(p.fixes?'':' z')+'">'+p.fixes+'</div>')+
    '<div class="n'+(p.open?'':' z')+'">'+(p.open?'<span class="sd" style="background:var(--crit)"></span>':'')+p.open+'</div>'+
    '<div class="when">'+ago(p.last_ts)+'</div></div>';}
function renderRows(){
  var vis=visible(),vp=vis.filter(function(i){return i<NP;}),vs=vis.filter(function(i){return i>=NP;});
  document.getElementById('count').textContent='· '+vp.length+(vp.length!==NP?' of '+NP:'');
  document.getElementById('scount').textContent='· '+plural(vs.length,'session')+(vs.length!==SC.length?' of '+SC.length:'');
  document.getElementById('spanel').hidden=!SC.length;
  if(vis.length&&vis.indexOf(sel)<0)sel=vis[0];
  document.getElementById('rows').innerHTML=vp.length?vp.map(row).join(''):
    '<div class="empty">'+(NP?'No project matches “'+E(q)+'”.':'No projects registered yet.')+'</div>';
  document.getElementById('srows').innerHTML=vs.length?vs.map(row).join(''):
    '<div class="empty">No scratch session matches “'+E(q)+'”.</div>';
  renderDetail(vis.length>0);
}

/* the selected project: purpose, where it was left, and one mixed timeline */
function feed(p){
  var items=(p.feed||[]).filter(function(e){return !off[e.type];});
  if(!items.length)return '<div class="empty" style="padding-left:0">'+((p.feed||[]).length?'All event types are hidden.':'Nothing recorded yet.')+'</div>';
  var out='',day='',year=new Date().getFullYear();
  items.forEach(function(e){
    var d=new Date(e.ts),dk=d.toDateString(),T=TYPE[e.type]||{c:'var(--neutral)',g:'·',l:e.type};
    if(dk!==day){day=dk;var o={weekday:'short',month:'short',day:'numeric'};if(d.getFullYear()!==year)o.year='numeric';
      out+='<div class="day">'+E(d.toLocaleDateString(undefined,o))+'</div>';}
    var tag=[];if(e.issue)tag.push('#'+E(e.issue));if(e.outcome)tag.push(E(e.outcome));if(e.retired)tag.push('superseded');
    out+='<div class="ev'+(e.retired?' retired':'')+'"><div class="ev-t">'+hm(d)+'</div>'+
      '<div class="ev-g'+(T.dk?' dk':'')+(T.hollow?' hollow':'')+'" style="background:'+T.c+'" aria-hidden="true">'+T.g+'</div>'+
      '<div style="min-width:0"><div class="ev-k">'+E(T.l)+(tag.length?' <span class="m">· '+tag.join(' · ')+'</span>':'')+'</div>'+
      '<div class="ev-x">'+E(e.text)+'</div>'+(e.loc?'<div class="ev-m">'+E(e.loc)+'</div>':'')+'</div></div>';});
  var older=p.events-(p.feed||[]).length;
  if(older>0)out+='<div class="more">'+older+' older event'+(older===1?'':'s')+(p.href?' · <a href="'+E(p.href+'#timeline')+'">full timeline ↗</a>':'')+'</div>';
  return out;
}
function renderDetail(any){
  var el=document.getElementById('detail'),p=P[sel];
  if(!any||!p){el.innerHTML='<div class="empty">'+(P.length?'No project selected.':'No projects registered yet.')+'</div>';return;}
  var st=state(p),S=p.session,h='';
  h+='<div class="d-top"><div class="d-row"><div style="min-width:0"><div class="d-name">'+E(p.name)+'</div><div class="d-path" data-tip="'+E(p.path)+'">'+E(p.path)+'</div></div>'+
    '<div class="d-act">'+(p.scratch?'<span class="chip" data-tip="Kept by a Claude Code session outside any project">scratch</span>':
      '<span class="chip" data-tip="HiveMind memory grade, A+ to F">grade '+E(p.grade)+'</span>')+
    (p.href?'<a class="btn" id="open" href="'+E(p.href)+'" aria-keyshortcuts="o Enter" title="Open this project: issues, decisions, files, map and plan (o or Enter)">open ↗<kbd>o</kbd></a>':'')+'</div></div>'+
    (p.scratch?'<p class="d-purpose muted">Scratch memory: generic work saved by a Claude Code session that had no project'+
      (p.started?', started '+E(new Date(p.started).toLocaleString(undefined,{weekday:'short',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})):'')+
      '. It is kept in HiveMind’s own folder, apart from every project’s memory.'+
      (p.merged_into?' These items were copied into <b>'+E(p.merged_into)+'</b> when it was chosen for this session.':'')+'</p>'+moveBox(p)+'</div>':
    '<p class="d-purpose'+(p.purpose?'':' muted')+'">'+(p.purpose?E(p.purpose):
      'No purpose recorded yet. Write one or two sentences in <code>.hivemind/purpose.md</code>.')+'</p></div>');
  h+='<div class="d-body"><div class="d-a">';
  if(S&&S.to){
    var t0=new Date(S.from),t1=new Date(S.to),m=Math.round((t1-t0)/6e4),dur=m<1?'under a minute':m<60?m+' min':(m/60).toFixed(1)+' h';
    h+='<div class="sec"><div class="lab">Where you left off</div><div class="left">'+
      '<span class="st"><span class="sd" style="background:'+st.c+'"></span>'+E(st.l)+'</span>'+
      '<span class="meta">'+E(t0.toLocaleDateString(undefined,{weekday:'short',month:'short',day:'numeric'}))+' · '+hm(t0)+'–'+hm(t1)+
      ' · '+dur+' · '+S.n+' event'+(S.n===1?'':'s')+'</span></div>'+
      (S.end_text?'<div class="lastw">'+E(S.end_text)+'</div>':'')+
      '<div class="meta" style="margin-top:9px">'+(p.open?'<span class="sd" style="background:var(--crit);margin-right:6px"></span>'+p.open+' open issue'+(p.open===1?'':'s')+', no fix recorded yet':'Nothing open: every issue has a fix after it.')+'</div></div>';
  }
  if(p.todo_n){
    h+='<div class="sec"><div class="lab">Plan <span class="dim">&middot; '+p.todo_n+' unchecked</span></div><ul class="todo">'+
      p.todos.map(function(t){return '<li>'+E(t)+'</li>';}).join('')+
      (p.todo_n>p.todos.length?'<li class="more-li">+'+(p.todo_n-p.todos.length)+' more in plan.md</li>':'')+'</ul></div>';
  }
  h+='</div><div class="d-b">';
  var types={};(p.feed||[]).forEach(function(e){types[e.type]=(types[e.type]||0)+1;});
  var chips=ORDER.filter(function(t){return types[t];}).map(function(t){var T=TYPE[t];
    return '<button data-t="'+t+'" class="'+(off[t]?'off':'')+'" aria-pressed="'+(!off[t])+'"><span class="sd" style="'+
      (T.hollow?'border:1.5px solid '+T.c+';background:transparent':'background:'+T.c)+'"></span>'+T.l+' '+types[t]+'</button>';}).join('');
  h+='<div class="sec"><div class="lab-row"><div class="lab">Timeline <span class="dim">&middot; newest first</span></div><div class="tf" id="tf">'+chips+'</div></div>'+
    '<div id="feed">'+feed(p)+'</div></div>';
  el.innerHTML=h+'</div></div>';
}

/* moving a scratch session into a project, from its side panel */
function moveBox(p){
  if(!p.scratch||p.merged_into||!DATA.write||!NP||!p.session)return '';
  var projects=P.slice(0,NP).sort(function(a,b){return a.name.localeCompare(b.name);});
  return '<form class="move" id="move" data-s="'+E(p.session)+'"><div class="lab">Belongs to a project?</div>'+
    '<div class="mv-row"><select name="project" aria-label="The project to move it into"><option value="">choose a project</option>'+
    projects.map(function(x){return '<option value="'+E(x.id)+'">'+E(x.name)+'</option>';}).join('')+'</select>'+
    '<button class="btn pri" type="submit" disabled>move</button></div>'+
    '<div class="mv-note">Copies its '+plural(p.events,'item')+' into that project, once; this copy stays here, marked. '+
    'If the chat is still open, what it saves next goes to the project too.</div>'+
    '<div class="kf-err" role="alert"></div></form>';}
function moveScratch(f){
  var pick=f.elements.project,btn=f.querySelector('button'),err=f.querySelector('.kf-err');
  if(!pick.value)return;
  btn.disabled=true;err.textContent='';
  fetch('/api/scratch/'+encodeURIComponent(f.getAttribute('data-s'))+'/move',{method:'POST',credentials:'same-origin',cache:'no-store',
    headers:{'Content-Type':'application/json','X-HiveMind-Token':DATA.write},body:JSON.stringify({project:pick.value})})
    .then(function(r){return r.json().catch(function(){return {ok:false,error:'The dashboard answered '+r.status+'.'};});},
      function(){return {ok:false,error:'The dashboard is not running any more. Start it again with hm dashboard, then reload this page.'};})
    .then(function(r){
      if(r.ok){try{sessionStorage.setItem('hm-flash',r.message);}catch(e){}location.reload();return;}
      err.textContent=r.error||'Not moved.';btn.disabled=false;});
}
/* what the last move did, once, after the page reloads */
function flash(){
  var m='';try{m=sessionStorage.getItem('hm-flash')||'';sessionStorage.removeItem('hm-flash');}catch(e){}
  if(!m)return;
  var t=document.createElement('div');t.className='toast';t.setAttribute('role','status');t.textContent=m;document.body.appendChild(t);
  setTimeout(function(){t.classList.add('out');},4500);setTimeout(function(){t.remove();},5200);
}

/* interaction */
function select(i,focus){
  sel=i;try{history.replaceState(null,'','#'+encodeURIComponent(P[i].id||P[i].name));}catch(e){}
  renderRows();
  var r=document.querySelector('.row.on');
  if(r){if(focus)r.focus({preventScroll:true});if(r.scrollIntoView)r.scrollIntoView({block:'nearest'});}
}
/* the selected project's page, if the filter still shows it */
function openProject(){var p=P[sel];if(p&&p.href&&visible().indexOf(sel)>=0)location.href=p.href;}
['rows','srows'].forEach(function(id){var el=document.getElementById(id);
  el.addEventListener('click',function(e){var r=e.target.closest('.row');if(r)select(+r.getAttribute('data-i'),true);});
  el.addEventListener('dblclick',function(e){if(e.target.closest('.row'))openProject();});});
document.getElementById('detail').addEventListener('change',function(e){
  var f=e.target.closest('#move');if(!f)return;var o=f.elements.project,b=f.querySelector('button');
  b.disabled=!o.value;b.textContent=o.value?'move into '+o.options[o.selectedIndex].text:'move';});
document.getElementById('detail').addEventListener('submit',function(e){
  var f=e.target.closest('#move');if(!f)return;e.preventDefault();moveScratch(f);});
document.getElementById('detail').addEventListener('click',function(e){
  var b=e.target.closest('#tf button');if(!b)return;var t=b.getAttribute('data-t');off[t]=!off[t];
  b.classList.toggle('off',!!off[t]);b.setAttribute('aria-pressed',String(!off[t]));
  document.getElementById('feed').innerHTML=feed(P[sel]);});
qi.addEventListener('input',function(){q=qi.value;renderRows();});
/* Keys work wherever focus is, except in a text box. o or Enter opens the
   selected project. A button or link reached with Tab keeps Enter for
   itself; one that was only clicked does not, so after clicking a filter
   chip Enter still opens the project instead of toggling the chip again. */
var clicked=false;
document.addEventListener('pointerdown',function(){clicked=true;},true);
function typing(t){var tag=t&&t.tagName;return tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||!!(t&&t.isContentEditable);}
document.addEventListener('keydown',function(e){
  var t=e.target,tag=t&&t.tagName;
  if(e.key==='Tab')clicked=false;
  if(typing(t)){
    if(t!==qi)return;
    if(e.key==='Escape'){qi.value='';q='';renderRows();qi.blur();}
    else if(e.key==='ArrowDown'||e.key==='Enter'){e.preventDefault();qi.blur();var r=document.querySelector('.row.on');if(r)r.focus();}
    return;}
  if(e.ctrlKey||e.metaKey||e.altKey)return;
  if((tag==='BUTTON'||tag==='A')&&(e.key===' '||(e.key==='Enter'&&!clicked)))return;
  var vis=visible(),k=vis.indexOf(sel);
  if(e.key==='/'){e.preventDefault();qi.focus();}
  else if(e.key==='ArrowDown'||e.key==='j'){e.preventDefault();if(k<vis.length-1)select(vis[k+1],true);}
  else if(e.key==='ArrowUp'||e.key==='k'){e.preventDefault();if(k>0)select(vis[k-1],true);}
  else if(e.key==='Enter'||e.key==='o'){e.preventDefault();openProject();}
  else if(e.key==='r'){location.reload();}
  else if(e.key==='t'){document.getElementById('theme').click();}
  else if(e.key==='v'){setView('simple');}
});

var rz;window.addEventListener('resize',function(){cancelAnimationFrame(rz);rz=requestAnimationFrame(monthly);});

/* start on the project named in the URL, else the most recently active */
(function(){var h='';try{h=decodeURIComponent(location.hash.slice(1));}catch(e){}
  var by=function(f){var k=-1;P.forEach(function(p,i){if(k<0&&p[f]===h)k=i;});return k;};
  var at=h?(by('id')>=0?by('id'):by('name')):-1;if(at>=0)sel=at;
  renderRows();monthly();flash();})();
