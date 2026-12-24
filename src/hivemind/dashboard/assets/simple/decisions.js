/* Decisions & notes (SPEC D9): the choices Claude follows and the notes worth
   remembering, newest first in three groups (decisions in force, notes,
   replaced decisions), with search, filter chips, Edit… and Remove… on every
   row, and a detail panel per memory (#decisions/<event id>). It also owns the
   add, edit and remove flows every part calls: UI.addMemory, UI.editMemory and
   UI.removeMemory (demo API.md section 15). Only decisions, notes and
   unconfirmed ideas live here: the only kinds the server lets the page change.
   Memory text goes through E() or UI.text(). This part's classes start .dn-. */
(function(){
var KEEP={decision:1,note:1,hypothesis:1};
var S={q:'',f:'all'},FLAG=null,here=null,pane=null,timer=null,ADDED=null,FILES=null;

/* ---------- reading the memory ---------- */
function mems(){return (UI.D.events||[]).filter(function(m){return KEEP[m.type];});}
function at(ts){var d=UI.date(ts);return d?d.getTime():0;}
function newest(a,b){return at(b.ts)-at(a.ts)||(b.i||0)-(a.i||0);}
function inForce(){return mems().filter(function(m){return m.type==='decision'&&!m.by;}).sort(newest);}
function gone(m){return m.type==='decision'&&!!m.by;}
function what(m){return m.type==='decision'?'decision':m.type==='hypothesis'?'unconfirmed idea':'note';}
function heading(m){if(m.type==='decision')return m.by?'Replaced decision':'Decision in force';return UI.kind(m).word;}
function norm(s){return String(s==null?'':s).replace(/\r\n?/g,'\n').trim();}
/* the server sends a decision, note or idea whole up to 4,000 characters; a longer one comes shortened,
   marked cut (data.py _event_row), and the server will not change it in place */
function cut(m){return !!m.cut;}
/* "3 hours ago", "Yesterday" within a week, then "12 Dec" (the year when it is not this one) */
function day(ts){var d=UI.date(ts);if(!d)return '';var w=UI.days(UI.T0,d)<7?UI.rel(d):UI.dm(d);return w.charAt(0).toUpperCase()+w.slice(1);}
function num(id){var n=+String(id).replace(/\D/g,'');return n?String(n):String(id);}
function words(q){return String(q||'').toLowerCase().split(/\s+/).filter(Boolean).sort(function(a,b){return b.length-a.length;});}
function hay(m){return [String(m.text||'').replace(/#(\d{1,6})\b/g,function(x,n){return 'problem '+(+n);}),m.loc||'',m.more||'',
  m.issue?'problem '+num(m.issue):''].join(' ').toLowerCase();}
function hit(m,ws){if(!ws.length)return true;var h=hay(m);for(var i=0;i<ws.length;i++)if(h.indexOf(ws[i])<0)return false;return true;}
/* row text sits inside the row's own link, so its "Problem 3" words carry no link of their own */
function plain(s){return UI.text(s).replace(/<a\b[^>]*>|<\/a>/g,'');}
/* search words marked in escaped HTML: only text between tags and entities is touched */
function lit(html,ws){if(!ws.length)return html;
  var re=new RegExp('('+ws.map(function(w){return E(w).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}).join('|')+')','gi');
  return html.split(/(<[^>]*>|&[#\w]+;)/).map(function(part,i){return i%2?part:part.replace(re,'<mark>$1</mark>');}).join('');}
function known(m){if(!FILES){FILES=dict();(UI.D.files||[]).forEach(function(fl){FILES[fl.path]=1;});}
  var c=[m.loc].concat(m.files||[]);for(var i=0;i<c.length;i++)if(c[i]&&FILES[c[i]])return c[i];return '';}
/* the decisions that count again when these go: each one a removed decision replaced, unless
   it goes too or something that stays still replaces it (memory_control.plan_forget) */
function revived(list){var out=[],rm=dict(),still=dict();list.forEach(function(m){rm[m.id]=1;});
  (UI.D.events||[]).forEach(function(x){if(!rm[x.id]&&x.supersedes)still[x.supersedes]=1;});
  list.forEach(function(m){var o=m.supersedes&&UI.ev(m.supersedes);if(o&&!rm[o.id]&&!still[o.id]&&out.indexOf(o)<0)out.push(o);});
  return out;}

/* ---------- small pieces ---------- */
function tag(icon,word){return '<span class="tag">'+UI.ic(icon,{size:14})+E(word)+'</span>';}
/* an unconfirmed idea says so; then where it came from, in core's words (UI.kind(ev).tag) */
function tags(m){var k=UI.kind(m),out='';
  if(m.type==='hypothesis')out+=tag('idea',k.word);
  if(k.tag)out+=tag(m.claude?'book':'auto',k.tag);
  return out;}
function locBit(loc){var dir=/[\\/]$/.test(loc);
  return '<span class="dn-loc" data-tip="'+E(loc)+'">'+UI.ic(dir?'folder':'file',{size:14})+'<span>'+E(UI.fileName(loc)||loc)+'</span></span>';}
function probLink(id){var it=UI.issue(id),w='Problem '+num(id);
  return it?'<a href="'+E(UI.href('problems',it.id))+'">'+E(w)+'</a>':'<span>'+E(w)+'</span>';}
function acts(m){if(!UI.write||!KEEP[m.type])return '';var t=E(UI.cut(m.text,60)),id=E(m.id);
  return '<div class="row-a dn-a"><button type="button" class="btn quiet" data-dn-act="edit" data-id="'+id+'" aria-label="Edit: '+t+'">'+UI.ic('edit')+'<span class="bt">Edit\u2026</span></button>'+
    '<button type="button" class="btn quiet" data-dn-act="remove" data-id="'+id+'" aria-label="Remove: '+t+'">'+UI.ic('trash')+'<span class="bt">Remove\u2026</span></button></div>';}
var rowN=0;
function row(m,ws){var k=UI.kind(m),id=String(m.id),old=gone(m),nb=old?UI.ev(m.by):null,tid='dn-t'+(++rowN);
  return '<li><div class="row go dn-row'+(old?' old':'')+'" data-dn="'+E(id)+'"><span class="row-i">'+UI.mark(k.mark)+'</span><div class="row-b">'+
    '<a class="row-t clamp dn-t" id="'+tid+'" href="'+E(UI.href('decisions',id))+'" data-focus-key="'+E(ADDED===id?'dn:added':'ev:'+id)+'">'+
      (UI.isNew(m.ts)?UI.newDot():'')+lit(plain(m.text),ws)+(cut(m)?'\u2026':'')+'</a>'+
    '<button type="button" class="link dn-more" data-dn-act="more" aria-expanded="false" aria-controls="'+tid+'" hidden>Show all</button>'+
    '<div class="row-m dots"><span>'+UI.when(m.ts,day(m.ts))+'</span>'+(m.loc?locBit(m.loc):'')+(m.issue?probLink(m.issue):'')+tags(m)+'</div>'+
    (old?'<p class="row-x dn-by">Replaced by: '+(nb?'<a href="'+E(UI.href('decisions',nb.id))+'">\u201c'+E(UI.cut(nb.text,110))+'\u201d</a>':'a newer decision')+'</p>':'')+
    '<p class="dn-flag" hidden></p></div>'+acts(m)+'</div></li>';}
function list(items,ws){return '<ul class="rows dn-rows">'+items.map(function(m){return row(m,ws);}).join('')+'</ul>';}
/* one group: heading with its count, a line on what it holds, the rows (or a quiet line) */
function grp(key,title,sub,items,ws,none){if(!items.length&&(ws.length||!none))return '';
  return '<section class="sec dn-g" aria-labelledby="dn-h-'+key+'"><div class="sec-h"><h2 id="dn-h-'+key+'">'+E(title)+'</h2><span class="c">'+UI.n(items.length)+'</span></div>'+
    (sub?'<p class="sec-sub">'+E(sub)+'</p>':'')+(items.length?list(items,ws):'<p class="none">'+E(none)+'</p>')+'</section>';}
function oldKey(){return 'hm-dn-old:'+(UI.D.id||'');}
function oldOpen(){try{return sessionStorage.getItem(oldKey())==='1';}catch(err){return false;}}
function oldGrp(items,ws){if(!items.length)return '';
  return '<section class="sec dn-g"><details class="disc dn-old"'+(ws.length||oldOpen()?' open':'')+'><summary>'+
    '<h2 id="dn-h-old">Replaced decisions</h2><span class="c">'+UI.n(items.length)+'</span>'+UI.ic('right')+'</summary><div class="disc-b">'+
    '<p class="sec-sub">Kept as history. Claude follows the newer decision instead.</p>'+list(items,ws)+'</div></details></section>';}

/* ---------- the section ---------- */
var SUB={live:'Claude sees these when a chat starts, if its briefing has room.',
  notes:'Gotchas, setup details and ideas worth remembering.',
  idea:'Hunches Claude has not checked yet.',claude:'Notes Claude saved in its own memory. HiveMind keeps them with this project.'};
function draw(typed){if(!here||!document.contains(here))return;var out=here.querySelector('#dn-out');if(!out)return;
  var ws=words(S.q),live=[],notes=[],old=[];rowN=0;
  mems().forEach(function(m){if(!hit(m,ws))return;if(m.type==='decision')(m.by?old:live).push(m);else notes.push(m);});
  live.sort(newest);notes.sort(newest);old.sort(newest);
  var c={all:live.length+notes.length,decision:live.length,note:0,idea:0,claude:0};
  notes.forEach(function(m){c.note++;if(m.type==='hypothesis')c.idea++;});
  live.concat(notes).forEach(function(m){if(m.claude)c.claude++;});
  [].forEach.call(here.querySelectorAll('[data-seg="dn-show"] [role=radio]'),function(b){var el=b.querySelector('.c');if(el)el.textContent=UI.n(c[b.getAttribute('data-value')]||0);});
  var f=S.f,html='',n=0,o=0,pick;
  if(f==='decision'){html=grp('live','Decisions in force',SUB.live,live,ws,'No decisions in force. When a choice is made, it shows up here.')+oldGrp(old,ws);n=live.length;o=old.length;}
  else if(f==='note'){html=grp('notes','Notes',SUB.notes,notes,ws,'No notes yet. Gotchas and setup details show up here.');n=notes.length;}
  else if(f==='idea'){pick=notes.filter(function(m){return m.type==='hypothesis';});html=grp('ideas','Unconfirmed ideas',SUB.idea,pick,ws,'No unconfirmed ideas.');n=pick.length;}
  else if(f==='claude'){pick=live.concat(notes,old).filter(function(m){return m.claude;}).sort(newest);html=grp('claude','From Claude\u2019s own notes',SUB.claude,pick,ws,'Nothing from Claude\u2019s own notes.');n=pick.length;}
  else{html=grp('live','Decisions in force',SUB.live,live,ws,'No decisions in force. When a choice is made, it shows up here.')+
    grp('notes','Notes',SUB.notes,notes,ws,'No notes yet. Gotchas and setup details show up here.')+oldGrp(old,ws);n=live.length+notes.length;o=old.length;}
  if(ws.length&&!n&&!o)html=UI.empty({icon:'search',title:'No decision or note matches \u201c'+S.q.trim()+'\u201d',text:'Try fewer words, or another spelling.',
    actions:'<button type="button" class="btn" data-dn-act="clear">'+UI.ic('x')+'<span class="bt">Clear the search</span></button>'});
  out.innerHTML=html;
  if(typed){var st=here.querySelector('#dn-st');if(st)st.textContent=!ws.length?'':
    (n?UI.pl(n,'memory','memories')+(n===1?' matches':' match'):'No memory matches')+(o?', and '+UI.pl(o,'replaced decision'):'');}
  measure(out);paint();}
/* "Show all" only where the three-line clamp hides something */
function measure(scope){if(!scope)return;[].forEach.call(scope.querySelectorAll('.dn-t'),function(t){var b=t.parentNode.querySelector('.dn-more');
  if(!b||b.getAttribute('aria-expanded')==='true'||!t.getClientRects().length)return;b.hidden=!(t.scrollHeight>t.clientHeight+2);});}
function more(b){var t=document.getElementById(b.getAttribute('aria-controls')),on=b.getAttribute('aria-expanded')!=='true';if(!t)return;
  t.classList.toggle('clamp',!on);b.setAttribute('aria-expanded',String(on));b.textContent=on?'Show less':'Show all';}
function wire(el){
  el.addEventListener('click',function(ev){var b=ev.target.closest&&ev.target.closest('[data-dn-act]');if(!b||!el.contains(b))return;
    var a=b.getAttribute('data-dn-act'),id=b.getAttribute('data-id');
    if(a==='edit')UI.editMemory(id);else if(a==='remove')UI.removeMemory(id);else if(a==='more')more(b);
    else if(a==='add')UI.addMemory({type:b.getAttribute('data-type')});
    else if(a==='clear'){S.q='';var q=el.querySelector('#dn-q');if(q){q.value='';q.focus();}draw(true);}});
  el.addEventListener('input',function(ev){if(ev.target.id!=='dn-q')return;var v=ev.target.value;clearTimeout(timer);timer=setTimeout(function(){S.q=v;draw(true);},120);});
  el.addEventListener('ui:segmented',function(ev){if(!ev.detail||ev.detail.name!=='dn-show')return;S.f=ev.detail.value;draw(false);});
  /* the replaced group remembers being opened or closed by hand (a search opens it without that) */
  el.addEventListener('toggle',function(ev){var d=ev.target;if(!d.classList||!d.classList.contains('dn-old'))return;measure(d);
    if(words(S.q).length)return;try{if(d.open)sessionStorage.setItem(oldKey(),'1');else sessionStorage.removeItem(oldKey());}catch(err){}},true);}
function render(el,arg){here=el;ADDED=recall();
  /* the pill counts what arrived since the last visit, not the memory just added here */
  var all=mems(),fresh=all.filter(function(m){return UI.isNew(m.ts)&&m.id!==ADDED;}).length;
  var head=UI.head({title:'Decisions & notes',lead:'The choices Claude follows and the things worth remembering. Add, change or remove any of them.',
    actions:fresh?'<span class="honey-pill"><span class="newdot" aria-hidden="true"></span>'+E(UI.pl(fresh,'new memory','new memories'))+' since your last visit</span>':''});
  if(!all.length){el.innerHTML=head+UI.empty({icon:'decisions',title:'No decisions or notes yet',
      text:'When Claude makes a choice or learns something worth keeping in this project, it shows up here. You can add one yourself too.',
      actions:UI.write?'<button type="button" class="btn" data-dn-act="add" data-type="decision">'+UI.ic('plus')+'<span class="bt">Add a decision</span></button>'+
        '<button type="button" class="btn" data-dn-act="add" data-type="note">'+UI.ic('plus')+'<span class="bt">Add a note</span></button>':''});
    wire(el);if(arg)later(arg);return;}
  var tot={idea:0,claude:0};all.forEach(function(m){if(gone(m))return;if(m.type==='hypothesis')tot.idea++;if(m.claude)tot.claude++;});
  var chips=[{value:'all',label:'All'},{value:'decision',label:'Decisions'},{value:'note',label:'Notes'}];
  if(tot.idea)chips.push({value:'idea',label:'Unconfirmed ideas'});
  if(tot.claude)chips.push({value:'claude',label:'From Claude\u2019s own notes'});
  chips.forEach(function(o){o.count='0';});
  if(!chips.some(function(o){return o.value===S.f;}))S.f='all';
  el.innerHTML=head+'<div class="tools dn-tools">'+UI.searchField({id:'dn-q',label:'Find a decision or note',value:S.q,grow:true})+'</div>'+
    '<div class="dn-show">'+UI.segmented({name:'dn-show',label:'Show',style:'chips',value:S.f,options:chips})+'</div>'+
    (UI.write?'':'<p class="none dn-ro">This page can only read. Open the dashboard from HiveMind again to make changes.</p>')+
    '<p class="sr" role="status" id="dn-st"></p><div class="dn-out" id="dn-out"></div>';
  wire(el);draw(false);
  UI.review().then(function(r){FLAG=conflicts(r);paint();});
  if(arg)later(arg);}
/* the panel opens once the page has drawn and put its focus */
function later(arg){setTimeout(function(){if(UI.route&&UI.route.id==='decisions'&&UI.route.arg===arg)peek(arg);},0);}
var rt=null;window.addEventListener('resize',function(){clearTimeout(rt);rt=setTimeout(function(){if(here&&document.contains(here))measure(here);},150);});

/* ---------- "Might disagree": decisions named together in a review finding of kind 'conflict' ---------- */
function conflicts(r){var map=dict();if(!r||!r.ok)return map;
  (r.findings||[]).forEach(function(fd){if(fd.kind!=='conflict')return;var ids=fd.ids||[];
    ids.forEach(function(id){var o=map[id]||(map[id]=[]);ids.forEach(function(x){if(x!==id&&o.indexOf(x)<0)o.push(x);});});});
  return map;}
function flagged(id){var m=UI.ev(id);return !!(FLAG&&FLAG[id]&&m&&!gone(m));}
function paint(){if(!FLAG)return;
  if(here&&document.contains(here))[].forEach.call(here.querySelectorAll('.dn-row[data-dn]'),function(r){var id=r.getAttribute('data-dn'),p=r.querySelector('.dn-flag');if(!p)return;
    var on=flagged(id);p.hidden=!on;if(on&&!p.firstChild)p.innerHTML='<span class="dn-flag-t">'+UI.mark('issue')+'Might disagree with another decision</span><a href="#tidy">Review in Tidy up</a>';});
  if(mine()){var box=pane.el.querySelector('[data-dn-pflag]');if(box&&!box.firstChild&&flagged(pane.dnId))box.innerHTML=pflag(pane.dnId);}}
UI.listen('review',function(r){FLAG=conflicts(r);paint();});

/* ---------- the detail panel ---------- */
function where(m){var loc=String(m.loc),dir=UI.folderOf(loc),k=known(m),nm=E(UI.fileName(loc)||loc);
  return (k?'<a href="'+E(UI.href('files',k))+'">'+nm+'</a>':'<span>'+nm+'</span>')+(dir?'<span class="ink3">in '+E(dir)+'</span>':'');}
function probHtml(id){var it=UI.issue(id);return probLink(id)+(it?'<span class="ink3">'+E(UI.cut(it.title,80))+'</span>':'');}
function mini(x){var k=UI.kind(x);
  return '<ul class="rows dn-mini"><li><div class="row go'+(gone(x)?' old':'')+'"><span class="row-i">'+UI.mark(k.mark)+'</span><div class="row-b">'+
    '<a class="row-t clamp" href="'+E(UI.href('decisions',x.id))+'">'+plain(x.text)+'</a><div class="row-m dots"><span>'+E(heading(x))+'</span><span>'+UI.when(x.ts,day(x.ts))+'</span></div></div></div></li></ul>';}
function pflag(id){var others=(FLAG&&FLAG[id])||[];
  return '<div class="callout warn dn-pc">'+UI.ic('warn')+'<p class="callout-t">Might disagree with another decision</p><div class="callout-x">'+
    '<p>Tidy up shows them side by side, so you can say which one holds.</p>'+
    '<ul class="dn-others">'+others.map(function(o){var x=UI.ev(o);return x?'<li><a href="'+E(UI.href('decisions',x.id))+'">\u201c'+E(UI.cut(x.text,110))+'\u201d</a></li>':'';}).join('')+'</ul>'+
    '<a class="link" href="#tidy">Review in Tidy up'+UI.ic('arrow',{cls:'go'})+'</a></div></div>';}
function tech(m){var rows=[{label:'Memory ID',html:'<code>'+E(m.id)+'</code><button type="button" class="btn sm" data-dn-act="copy" data-id="'+E(m.id)+'">'+UI.ic('copy')+'<span class="bt">Copy</span></button>'}];
  if(m.claude&&m.more)rows.push({label:'Its file in Claude\u2019s own notes',html:'<code>'+E(String(m.more).replace(/^Imported from [^:]*:\s*/,''))+'</code>'});
  if(m.commit)rows.push({label:'Saved code change',html:'<code>'+E(m.commit)+'</code>'});
  if(m.files&&m.files.length)rows.push({label:m.files.length>1?'Files':'File',html:m.files.map(function(p){return '<code>'+E(p)+'</code>';}).join('')});
  return '<details class="disc dn-tech"><summary>'+UI.ic('right')+'Technical details</summary><div class="disc-b">'+UI.props(rows)+'</div></details>';}
function sheet(m){var dec=m.type==='decision',nb=m.by?UI.ev(m.by):null,ob=m.supersedes?UI.ev(m.supersedes):null,rows=[];
  var h='<div class="dn-p"><p class="dn-ptext">'+(UI.isNew(m.ts)?UI.newDot():'')+UI.text(m.text,{br:true})+(cut(m)?'\u2026':'')+'</p>'+
    (cut(m)?'<p class="dn-pcut">'+UI.ic('info',{size:16})+'<span>This memory is too long to show here in full: this is its beginning.</span></p>':'')+
    '<div class="dn-pflag" data-dn-pflag></div>';
  if(dec)rows.push({icon:'status',label:'Status',html:m.by?UI.sw({mark:'dia-o',word:'Replaced',tone:'neutral'})+'<span class="ink3">Claude follows the newer decision</span>':
    UI.sw({mark:'dia',word:'In force',tone:'accent'})+'<span class="ink3">Claude follows it</span>'});
  else if(m.type==='hypothesis')rows.push({icon:'status',label:'Status',html:UI.sw({mark:'idea',word:'Not confirmed yet',tone:'neutral'})});
  rows.push({icon:m.loc&&/[\\/]$/.test(m.loc)?'folder':'file',label:'Where it applies',html:m.loc?where(m):'<span class="ink3">The whole project</span>'});
  if(m.issue)rows.push({icon:'problems',label:'Problem',html:probHtml(m.issue)});
  rows.push({icon:'calendar',label:dec?'Decided':'Added',html:UI.when(m.ts,UI.long(m.ts)+', '+UI.time(m.ts))});
  if(nb)rows.push({icon:'history',label:'Replaced',html:UI.when(nb.ts,UI.long(nb.ts))});
  if(m.claude)rows.push({icon:'book',label:'Came from',html:'Claude\u2019s own notes'});
  else if(m.auto||m.src)rows.push({icon:'auto',label:'Came from',html:E('Added automatically'+(m.src?', '+UI.source(m.src):''))});
  h+=UI.props(rows);
  if(m.more&&!m.claude)h+='<section class="dn-ps"><h3>Extra notes</h3><p class="dn-pmore">'+UI.text(m.more,{br:true})+'</p></section>';
  if(ob)h+='<section class="dn-ps"><h3>Replaces</h3>'+mini(ob)+'</section>';
  if(nb)h+='<section class="dn-ps"><h3>Replaced by</h3>'+mini(nb)+'</section>';
  if(!KEEP[m.type])h+='<p class="none dn-ps">Only decisions, notes and unconfirmed ideas can be changed here.</p>';
  return h+tech(m)+'</div>';}
function foot(m){if(!UI.write||!KEEP[m.type])return '';var id=E(m.id);
  return '<button type="button" class="btn dn-rm" data-dn-act="remove" data-id="'+id+'">'+UI.ic('trash')+'<span class="bt">Remove\u2026</span></button>'+
    '<button type="button" class="btn" data-dn-act="edit" data-id="'+id+'">'+UI.ic('edit')+'<span class="bt">Edit\u2026</span></button>';}
function peek(id){var m=UI.ev(id);
  if(!m){UI.toast('That memory is not in this project any more.',{error:true});UI.go('decisions','',{replace:true,quiet:true});return;}
  pane=UI.panel({title:heading(m),html:sheet(m),foot:foot(m),wide:String(m.text||'').length>600,onOpen:paneOpen,onClose:paneClose});
  pane.dnId=m.id;paint();}
function paneOpen(ctl){if(ctl.el.dnWired)return;ctl.el.dnWired=true;
  ctl.el.addEventListener('click',function(ev){var t=ev.target;if(!t.closest)return;var b=t.closest('[data-dn-act]');
    if(b){var a=b.getAttribute('data-dn-act'),id=b.getAttribute('data-id');
      if(a==='edit')UI.editMemory(id);else if(a==='remove')UI.removeMemory(id);else if(a==='copy')UI.copy(id,b);return;}
    /* a link to somewhere else closes the panel first, so focus lands on the place it opens */
    var l=t.closest('a[href^="#"]');if(l&&!/^#decisions\//.test(l.getAttribute('href'))&&pane)pane.close();});}
/* the panel is this part's while it shows a memory (another part can reuse the one panel) */
function mine(){return !!(pane&&pane.el&&pane.el.open&&pane.opts&&pane.opts.onClose===paneClose);}
function paneClose(){var id=pane&&pane.dnId;pane=null;
  if(/^#decisions\//.test(location.hash))UI.go('decisions','',{replace:true,quiet:true});
  if(!id||!here||!document.contains(here))return;
  var t=here.querySelector('[data-dn="'+UI.cssq(id)+'"] .dn-t');if(t&&t.getClientRects().length)UI.focus(t);}

UI.section({id:'decisions',label:'Decisions & notes',icon:'decisions',hashes:['knowledge'],
  /* decisions in force + notes + unconfirmed ideas, as the developer view counts them */
  count:function(D){var c=D.counts||{};return (c.decisions||0)+(c.note||0)+(c.hypothesis||0);},
  render:render,
  update:function(el,arg){here=el;if(arg)peek(arg);else if(mine())pane.close();}});
/* leaving the section closes its panel */
UI.listen('route',function(r){if(mine()&&r&&(r.id!=='decisions'||!r.arg))pane.close();});

/* ---------- after a save: the toast in plain words, the focus, the address ---------- */
/* the browser keeps no memory words: the memory just saved is found again after the reload by a
   fingerprint of its words (32-bit FNV-1a over the normalized text, in base 36) */
function sig(str){var h=0x811c9dc5;str=norm(str);
  for(var i=0;i<str.length;i++){h^=str.charCodeAt(i);h=(h+(h<<1)+(h<<4)+(h<<7)+(h<<8)+(h<<24))>>>0;}
  return h.toString(36);}
function remember(type,text){try{sessionStorage.setItem('hm-dn-added',JSON.stringify({type:type,sig:sig(text),at:Date.now()}));}catch(err){}}
/* the memory just added (or saved as a new decision): the newest of its kind with that fingerprint,
   else the newest of its kind (the server can change the words, taking out a secret) */
function recall(){var o=null;try{o=JSON.parse(sessionStorage.getItem('hm-dn-added')||'null');sessionStorage.removeItem('hm-dn-added');}catch(err){}
  if(!o||Date.now()-(+o.at||0)>60000)return ADDED;
  var mine=mems().filter(function(m){return m.type===o.type;}).sort(newest);
  for(var i=0;i<mine.length;i++)if(o.sig&&sig(mine[i].text)===o.sig)return mine[i].id;
  return mine[0]?mine[0].id:null;}
/* after a save the page reloads, and the browser then puts back the old scroll position, which can hide what
   has the focus (a new memory sits at the top of its group): once loaded, bring it into view, in any section */
function saved(){try{sessionStorage.setItem('hm-dn-saved',String(Date.now()));}catch(err){}}
function reveal(){var a=document.activeElement,app=document.getElementById('app');if(!a||!app||!app.contains(a))return;
  var b=a.getBoundingClientRect();if(b.top<72||b.bottom>innerHeight-24)a.scrollIntoView({block:'center'});}
(function afterSave(){var t=0;try{t=+sessionStorage.getItem('hm-dn-saved')||0;sessionStorage.removeItem('hm-dn-saved');}catch(err){}
  if(!t||Date.now()-t>60000)return;
  function go(){setTimeout(reveal,60);setTimeout(reveal,400);}
  if(document.readyState==='complete')go();else window.addEventListener('load',go);})();
/* the panel's address goes, so the page comes back to the list with the item focused */
function leave(){if(/^#decisions\//.test(location.hash))UI.go('decisions','',{replace:true,quiet:true});}
/* after a removal: the next row in the same list, else the one before, else the title
   (the row just added carries dn:added only until the page reloads) */
function lasting(k){return k==='dn:added'&&ADDED?'ev:'+ADDED:k;}
function nextKeys(list){var rm=dict(),keys=[];list.forEach(function(m){rm['ev:'+m.id]=1;if(m.id===ADDED)rm['dn:added']=1;});
  var app=document.getElementById('app'),first=null;
  if(app)[].some.call(app.querySelectorAll('[data-focus-key]'),function(el){if(rm[el.getAttribute('data-focus-key')]&&el.getClientRects().length){first=el;return true;}return false;});
  if(first){var box=first.closest('ul,ol')||app,all=[].slice.call(box.querySelectorAll('[data-focus-key]')),lo=-1,hi=-1;
    all.forEach(function(el,i){if(rm[el.getAttribute('data-focus-key')]){if(lo<0)lo=i;hi=i;}});
    for(var a=hi+1;a<all.length;a++){var k=all[a].getAttribute('data-focus-key');if(!rm[k]&&k!=='title'){keys.push(lasting(k));break;}}
    for(var b=lo-1;b>=0;b--){var k2=all[b].getAttribute('data-focus-key');if(!rm[k2]&&k2!=='title'){keys.push(lasting(k2));break;}}}
  keys.push('title');return keys;}
function sayAdd(msg,type){return /replace/i.test(String(msg||''))?'Decision added. The one it replaces is kept, marked as replaced.':type==='note'?'Note added.':'Decision added.';}
function sayEdit(msg){msg=String(msg||'');var m=/(\d+) secrets?/.exec(msg);
  if(/^Nothing changed/.test(msg))return 'Nothing changed: the text is the same.';
  if(/new decision/i.test(msg))return 'Saved as a new decision. The old one is kept, marked as replaced.';
  if(m)return 'Change saved. HiveMind took out '+UI.pl(+m[1],'secret')+(+m[1]===1?' (a password, key or similar).':' (passwords, keys or similar).');
  return 'Change saved.';}
function sayForget(msg,list){msg=String(msg||'');var one=list.length===1,m=/(\d+) decisions? they replaced/.exec(msg),out=one?UI.kind(list[0]).word+' removed.':UI.n(list.length)+' memories removed.';
  if(m)out+=one?' The decision it replaced counts again.':(+m[1]===1?' 1 decision they replaced counts again.':' '+UI.n(+m[1])+' decisions they replaced count again.');
  if(/Claude.s memory/.test(msg))out+=one?' Its note in Claude\u2019s own notes was deleted too.':' What came from Claude\u2019s own notes was deleted there too.';
  return out;}
function readOnly(){UI.toast('This page can only read. Open the dashboard from HiveMind again to make changes.',{error:true});}
/* keep the button busy until the page reloads */
function wait(){return new Promise(function(){});}

/* ---------- UI.addMemory({type, text, loc, supersedes}): a decision or a note ---------- */
function shape(ctl,fields){var v=ctl.values(),rep=ctl.form.querySelector('[data-field="supersedes"]'),t=ctl.field('text');
  if(rep)rep.hidden=v.type!=='decision';if(!t)return;
  fields[1].required=v.type==='decision'?'Write the decision first.':v.type==='note'?'Write the note first.':'Write the decision or note first.';
  var lab=ctl.form.querySelector('label[for="'+UI.cssq(t.id)+'"]');
  if(lab)lab.textContent=v.type==='decision'?'The decision':v.type==='note'?'The note':'The decision or note';
  t.placeholder=v.type==='decision'?'What was decided, and why':v.type==='note'?'What is worth remembering, and where it matters':'';}
UI.addMemory=function(opts){opts=opts||{};if(!UI.write){readOnly();return;}
  var type=opts.type==='decision'||opts.type==='note'?opts.type:'',live=inForce(),rep=opts.supersedes?UI.ev(opts.supersedes):null;
  if(rep&&(rep.type!=='decision'||rep.by))rep=null;if(rep)type='decision';
  var fields=[{name:'type',type:'radio',label:'What are you adding?',columns:2,value:type,required:'Choose a decision or a note.',
      options:[{value:'decision',label:'Decision',hint:'A choice Claude should follow'},{value:'note',label:'Note',hint:'Something worth remembering: a gotcha, a setup detail'}]},
    {name:'text',label:'The decision or note',required:'Write the decision or note first.',rows:4,value:opts.text||'',
      hint:'Short and specific works best. Never include passwords or personal details.'},
    {name:'loc',type:'text',label:'Where it applies',optional:true,hint:'A file or folder, if it is about one.',value:opts.loc||opts.location||''}];
  if(live.length)fields.push({name:'supersedes',type:'select',label:'Replaces',optional:true,placeholder:'Nothing: it is a new decision',
    hint:'The decision it replaces is kept as history, marked as replaced.',value:rep?rep.id:'',
    options:live.map(function(m){return {value:m.id,label:UI.cut(m.text,60)};})});
  UI.dialog({title:'Add a decision or note',icon:'plus',fields:fields,
    submit:function(v){return v.type==='decision'?'Add decision':v.type==='note'?'Add note':'Add';},
    note:'Claude sees it when a chat starts, if its briefing has room.',
    onOpen:function(ctl){ctl.el.classList.add('dn-dlg');shape(ctl,fields);if(type)UI.focus(ctl.field('text'),true);},
    onChange:function(v,ctl){shape(ctl,fields);},
    onSubmit:function(v){var body={type:v.type,text:v.text};if(v.loc)body.location=v.loc;if(v.type==='decision'&&v.supersedes)body.supersedes=v.supersedes;
      return UI.send('add',body).then(function(r){if(!r||!r.ok)return r||{ok:false};
        remember(v.type,v.text);saved();UI.go('decisions','',{replace:true,quiet:true});UI.done(sayAdd(r.message,v.type),['dn:added','title']);return wait();});}});};

/* ---------- UI.editMemory(id): new wording, or (a decision in force) a new decision ---------- */
UI.editMemory=function(id){var m=UI.ev(id);
  if(!m){UI.toast('That memory is not in this project any more. Reload the page, then try again.',{error:true});return;}
  if(!KEEP[m.type]){UI.toast('Only decisions, notes and unconfirmed ideas can be changed here.',{error:true});return;}
  if(!UI.write){readOnly();return;}
  var w=what(m),live=m.type==='decision'&&!m.by,whole=!cut(m),orig=norm(m.text),len=String(m.text||'').length,fields=[];
  /* too long to show whole: saving in place would cut it short (the server refuses), so only a decision in
     force can change, as a new decision that keeps the old one whole */
  if(!whole&&!live){UI.toast('This '+w+' is too long to change on this page, which shows only its beginning. A developer can change it with hm edit.',{error:true});return;}
  if(!whole)fields.push({type:'html',html:'<div class="callout warn dn-cut">'+UI.ic('warn')+'<p class="callout-t">Only the beginning of this decision is shown here</p>'+
    '<p class="callout-x">It is too long to change in place. What you write is saved as a new decision, and the old one is kept whole, marked as replaced.</p></div>'});
  fields.push({name:'text',label:'The '+w,required:'Write the '+w+' first, or remove it instead.',value:m.text,
    rows:Math.min(12,Math.max(4,Math.ceil(len/(len>400?80:60)))),hint:live?'':'The old wording is not kept.'});
  if(live&&whole)fields.push({name:'how',type:'radio',label:'What changed?',required:'Choose what changed.',
    options:[{value:'wording',label:'Only the wording',hint:'Fix a typo or a detail. The old wording is not kept.'},
      {value:'decision',label:'The decision itself',hint:'Saved as a new decision. The old one is kept, marked as replaced.'}]});
  UI.dialog({title:'Edit '+w,icon:'edit',fields:fields,wide:len>400,
    body:m.claude?'<p class="dn-note">'+UI.ic('book',{size:16})+'<span>This note came from Claude\u2019s own notes. Your change is kept here until Claude rewrites its own copy.</span></p>':'',
    onOpen:function(ctl){ctl.el.classList.add('dn-dlg');},
    submit:function(v){return v.how==='decision'||!whole?'Save as a new decision':'Save changes';},
    canSubmit:function(v){return v.text!==orig&&(!live||!whole||!!v.how);},
    note:'Claude sees the change when a chat starts, if its briefing has room.',
    onSubmit:function(v){var keep=live&&(v.how==='decision'||!whole),body={id:m.id,text:v.text};if(keep)body.keep_old=true;
      return UI.send('edit',body).then(function(r){if(!r||!r.ok)return r||{ok:false};
        if(keep)remember('decision',v.text);saved();leave();
        UI.done(sayEdit(r.message),keep?['dn:added','ev:'+m.id,'title']:['ev:'+m.id,'title']);return wait();});}});};

/* ---------- UI.removeMemory(ids): for good, every consequence named ---------- */
UI.removeMemory=function(ids){var want=[].concat(ids==null?[]:ids).map(String),seen=dict(),list=[],lost=0;
  want.forEach(function(id){if(seen[id])return;seen[id]=1;var m=UI.ev(id);if(m)list.push(m);else lost++;});
  if(lost||!list.length){UI.toast(list.length?'Some of these memories are not in this project any more. Reload the page, then try again.':
    'That memory is not in this project any more. Reload the page, then try again.',{error:true});return;}
  if(list.some(function(m){return !KEEP[m.type];})){UI.toast('Only decisions, notes and unconfirmed ideas can be removed here.',{error:true});return;}
  if(!UI.write){readOnly();return;}
  var one=list.length===1,m0=list[0],cons=[],claude=list.filter(function(m){return m.claude;}).length;
  revived(list).forEach(function(o){cons.push({icon:'history',html:(one?'The decision it replaced will count again: ':'This decision will count again: ')+'\u201c'+E(UI.cut(o.text,140))+'\u201d'});});
  if(claude)cons.push({icon:'book',html:one?'Its note in Claude\u2019s own notes is deleted too.':claude===1?'The one from Claude\u2019s own notes is deleted there too.':
    'The '+UI.n(claude)+' from Claude\u2019s own notes are deleted there too.'});
  cons.push({icon:'info',html:one?'HiveMind will no longer give it to Claude.':'HiveMind will no longer give them to Claude.'});
  var o={title:one?'Remove this '+what(m0)+' for good?':'Remove '+UI.n(list.length)+' memories for good?',icon:'trash',consequences:cons,
    yes:'Remove for good',no:one?'Keep it':'Keep them',
    action:function(){var keys=nextKeys(list);
      return UI.send('forget',{ids:list.map(function(m){return m.id;})}).then(function(r){if(!r||!r.ok)return r||{ok:false};
        saved();leave();UI.done(sayForget(r.message,list),keys);return wait();});}};
  var note='<p class="dn-qnote">'+UI.ic('info',{size:16})+'<span>Only its beginning is shown here. All of it is removed.</span></p>';
  function quote(m){return '<blockquote class="quote">'+E(m.text)+'\u2026</blockquote>'+note;}
  if(one){if(cut(m0))o.html=quote(m0);else o.quote=m0.text;}
  else o.html=list.map(function(m){var k=UI.kind(m);return '<p class="dn-qk">'+UI.mark(k.mark)+'<span>'+E(heading(m))+' \u00b7 '+E(UI.dm(m.ts))+'</span></p>'+
    (cut(m)?quote(m):'<blockquote class="quote">'+E(m.text)+'</blockquote>');}).join('');
  if(one&&m0.type==='decision'&&!m0.by)o.alt={label:'Replace it instead',onClick:function(){UI.addMemory({type:'decision',supersedes:m0.id});}};
  UI.confirm(o);};
})();
