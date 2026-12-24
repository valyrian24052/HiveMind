/* Files (SPEC D13): where in the project things happened, and where they went
   wrong. One search over three views: Most worked-on (the ten files the memory
   mentions most, as bars, then every other file), Areas (the project's folders,
   from its file list and the files the memory names) and About this project
   (.hivemind/purpose.md). A file opens in a side panel (#files/<path>): its counts in
   words, its last activity, the warning Claude gets before it edits it, its
   memories, and what it uses and what uses it. The developer view's #map opens
   Areas. Memory text and paths only reach the page through E(), md() or hl(). */
(function(){
var PAGE=150,TOP=10,FOLD=6,CAP=400,SHOWN=12;
/* what stays while the page is open: the view, the words searched, how far the
   list goes, folders opened or closed by hand, and the open panel */
var S={tab:'top',q:'',limit:PAGE,open:dict(),all:dict(),pan:null,path:null,go:null,quiet:false,leaving:false};
var X=null,T=null;

/* ---------- the data, indexed once ---------- */
function idx(){if(X&&X.D===UI.D)return X;var D=UI.D,files=D.files||[],map=D.map||{},mf=map.files||[],by=dict(),inMap=dict(),uses=dict(),usedBy=dict();
  files.forEach(function(fl){by[fl.path]=fl;});
  mf.forEach(function(path,k){inMap[path]=k;});
  function link(to,a,b){var l=to[a]||(to[a]=[]);if(l.indexOf(b)<0)l.push(b);}
  (map.links||[]).forEach(function(l){var a=l&&mf[l[0]],b=l&&mf[l[1]];if(a==null||b==null||a===b)return;link(uses,a,b);link(usedBy,b,a);});
  T=null;X={D:D,files:files,by:by,map:map,mapFiles:mf,inMap:inMap,uses:uses,usedBy:usedBy,links:(map.links||[]).length};return X;}

/* trouble: something didn't work there (red ×), or problems and tries (amber !) */
function trouble(fl){if(!fl)return null;
  if(fl.failed)return {k:2,mark:'failed',tone:'crit',word:'A lot of trouble'};
  if(fl.friction)return {k:1,mark:'issue',tone:'warn',word:'Some trouble'};
  return null;}
function isDir(path){return /[\\\/]$/.test(String(path||''));}
function nameOf(path){return UI.fileName(path)||String(path||'');}
/* the quiet second line: the folder a file is in, or "Folder in src" */
function whereOf(path){var fo=UI.folderOf(path);return isDir(path)?'Folder'+(fo?' in '+fo:''):fo;}
function byName(a,b){a=String(a).toLowerCase();b=String(b).toLowerCase();return a<b?-1:a>b?1:0;}
function andList(a){return a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];}
function mems(n){return UI.pl(n,'memory','memories');}

/* ---------- search: every word must be in the path; matches are marked ---------- */
function words(q){return String(q||'').toLowerCase().split(/\s+/).filter(Boolean);}
function hits(text,ws){var low=String(text||'').toLowerCase();for(var k=0;k<ws.length;k++)if(low.indexOf(ws[k])<0)return false;return true;}
function rx(ws){return new RegExp('('+ws.map(function(w){return w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}).join('|')+')','ig');}
function hl(text,ws){text=String(text==null?'':text);if(!ws||!ws.length)return E(text);
  return text.split(rx(ws)).map(function(part,k){return k%2?'<mark>'+E(part)+'</mark>':E(part);}).join('');}

/* ---------- words ---------- */
/* "2 problems, 1 resolved, 3 things tried (3 didn't work), 2 decisions and 4 notes" */
function countWords(fl){var n=fl.c||{},out=[];
  if(n.issue)out.push(UI.pl(n.issue,'problem'));
  if(n.fix)out.push(n.issue?UI.n(n.fix)+' resolved':UI.pl(n.fix,'problem')+' resolved');
  if(n.attempt)out.push(UI.pl(n.attempt,'thing tried','things tried')+(fl.failed?' ('+UI.n(fl.failed)+' didn\u2019t work)':''));
  if(n.decision)out.push(UI.pl(n.decision,'decision'));
  if(n.note)out.push(UI.pl(n.note,'note'));
  if(n.hypothesis)out.push(UI.pl(n.hypothesis,'unconfirmed idea'));
  return andList(out);}
/* the page's one-sentence status */
function lead(){var all=idx().files,n=all.length,bad=0,some=0;
  if(!n)return 'Where in the project Claude worked, and where things went wrong.';
  all.forEach(function(fl){if(fl.failed)bad++;else if(fl.friction)some++;});
  var s='Claude\u2019s memory mentions '+UI.pl(n,'file')+'.';
  if(bad)return s+' Something didn\u2019t work in '+(bad===n?(n===1?'it':'all of them'):UI.n(bad)+' of them')+(some?', and '+UI.n(some)+' more had some trouble.':'.');
  if(some)return s+' '+(some===n?(n===1?'It':'All of them'):UI.n(some))+' had some trouble, but nothing failed.';
  return s+(n===1?' It had no trouble.':' None had trouble.');}
function legend(){return '<p class="fi-legend"><span>'+UI.mark('failed')+'A lot of trouble: something didn\u2019t work there</span>'+
  '<span>'+UI.mark('issue')+'Some trouble: problems, or things tried</span></p>';}
function noMatch(q,what){return UI.empty({icon:'search',title:'No '+what+' matches \u201c'+String(q).trim()+'\u201d',text:'Try part of the name, or another spelling.'});}
function noFiles(){return UI.empty({icon:'files',title:'No files yet.',text:'When Claude works on files in this project, they show up here.'});}

/* ---------- Most worked-on: the top ten as bars ---------- */
function grows(){if(UI.reduced())return false;var key='hm-fi-grow:'+(UI.D.id||'');
  try{if(sessionStorage.getItem(key))return false;sessionStorage.setItem(key,'1');}catch(err){return false;}return true;}
/* a path as a sentence names it: "model.py", or "the data folder" ("The" first) */
function called(path,first){return isDir(path)?(first?'The ':'the ')+nameOf(path)+' folder':nameOf(path);}
function cap1(s){return s.charAt(0).toUpperCase()+s.slice(1);}
function chart(top){var mx=1,ties=[];top.forEach(function(fl){if(fl.n>mx)mx=fl.n;});
  top.forEach(function(fl){if(fl.n===mx)ties.push(fl);});
  var title=ties.length===1?called(ties[0].path,true)+' comes up most, in '+mems(mx):
    ties.length===2?called(ties[0].path,true)+' and '+called(ties[1].path)+' come up most, in '+mems(mx)+' each':
    UI.n(ties.length)+' files come up most, in '+mems(mx)+' each';
  var rows=top.map(function(fl,k){var tr=trouble(fl),wh=whereOf(fl.path),nm=nameOf(fl.path),fresh=UI.isNew(fl.last);
    var label=nm+(wh?', '+(isDir(fl.path)?wh.charAt(0).toLowerCase()+wh.slice(1):'in '+wh):'')+', '+mems(fl.n)+(tr?', '+tr.word:'')+(fresh?', new since your last visit':'');
    return '<li><a class="fi-br" href="'+E(UI.href('files',fl.path))+'" data-fi-path="'+E(fl.path)+'" aria-label="'+E(label)+'" style="--i:'+k+'">'+
      '<span class="fi-bl"><span class="fi-bn">'+E(nm)+(fresh?' '+UI.newDot():'')+'</span>'+(wh?'<span class="fi-bf">'+E(wh)+'</span>':'')+'</span>'+
      '<span class="fi-bp" data-tip="'+E(fl.path+' \u00b7 '+mems(fl.n))+'"><span class="fi-bb" style="--w:'+(Math.round(fl.n/mx*1000)/1000)+'"></span>'+
        '<span class="fi-bv">'+UI.n(fl.n)+'</span></span>'+
      '<span class="fi-bt">'+(tr?UI.sw(tr):'')+'</span></a></li>';}).join('');
  var table='<details class="disc nums"><summary>'+UI.ic('right')+'Show the numbers</summary><div class="tbl-w"><table class="tbl">'+
    '<thead><tr><th scope="col">File</th><th scope="col" class="n">Memories</th><th scope="col">Trouble</th></tr></thead><tbody>'+
    top.map(function(fl){var tr=trouble(fl),wh=whereOf(fl.path);
      return '<tr><td>'+E(nameOf(fl.path))+(wh?' <span class="ink3">'+E(wh)+'</span>':'')+'</td><td class="n">'+UI.n(fl.n)+'</td><td>'+(tr?E(tr.word):'None')+'</td></tr>';}).join('')+
    '</tbody></table></div></details>';
  return '<figure class="fi-chart'+(grows()?' grow':'')+'"><figcaption><p class="chart-t">'+E(title)+'</p>'+
    '<p class="chart-s">Each bar counts the memories that mention the file. Open one to see what happened there.</p></figcaption>'+
    '<ol class="fi-bars">'+rows+'</ol>'+legend()+table+'</figure>';}

/* ---------- a list of files, 150 at a time ---------- */
function fileRow(fl,ws){var tr=trouble(fl),wh=whereOf(fl.path);
  return '<li><div class="row go fi-row"><span class="row-i">'+UI.ic(isDir(fl.path)?'folder':'file')+'</span><div class="row-b">'+
    '<a class="row-t" href="'+E(UI.href('files',fl.path))+'" data-fi-path="'+E(fl.path)+'">'+hl(nameOf(fl.path),ws)+(UI.isNew(fl.last)?' '+UI.newDot():'')+'</a>'+
    '<div class="row-m dots">'+(wh?'<span class="fi-wh">'+hl(wh,ws)+'</span>':'')+'<span>'+mems(fl.n)+'</span><span>Last activity '+UI.when(fl.last)+'</span></div></div>'+
    '<span class="fi-lt">'+(tr?UI.sw(tr):'')+'</span></div></li>';}
function fileList(list,ws){var shown=list.slice(0,S.limit),left=list.length-shown.length;
  return '<ul class="rows fi-list">'+shown.map(function(fl){return fileRow(fl,ws);}).join('')+'</ul>'+
    (left>0?'<div class="fi-more"><button type="button" class="btn" data-fi-more>'+UI.ic('down')+'<span class="bt">Show '+UI.n(Math.min(PAGE,left))+' more</span></button>'+
      '<span class="none">Showing '+UI.n(shown.length)+' of '+UI.n(list.length)+'</span></div>':'');}
function drawTop(ws){var all=idx().files;
  if(!all.length)return {html:noFiles()};
  if(ws.length){var found=all.filter(function(fl){return hits(fl.path,ws);});
    return {n:found.length,html:found.length?'<h2 class="sr">Files that match</h2>'+fileList(found,ws):noMatch(S.q,'file')};}
  var top=all.slice(0,TOP),rest=all.slice(TOP);
  return {html:'<h2 class="sr">Most worked-on</h2>'+(top.length>1?chart(top):fileList(top,ws))+
    (rest.length?'<section class="sec fi-rest"><div class="sec-h"><h2>Every other file</h2><span class="c">'+UI.n(rest.length)+'</span></div>'+fileList(rest,ws)+'</section>':'')};}

/* ---------- Areas: the folders, from the project's file list and the memory ---------- */
function tree(){var X0=idx();if(T)return T;var seen=dict(),byPath=dict();
  function node(name,path,depth){return {name:name,path:path,depth:depth,dirs:dict(),files:[],self:null,leaves:0,n:0,direct:0,failed:0,friction:0};}
  var top=node('','',-1);
  function add(path){path=String(path||'');if(!path||seen[path])return;seen[path]=1;
    var dir=isDir(path),parts=path.split(/[\\\/]+/).filter(function(x){return x&&x!=='.';}),at=top,acc='',last=dir?parts.length:parts.length-1;if(!parts.length)return;
    for(var k=0;k<last;k++){acc+=parts[k]+'/';at=at.dirs[parts[k]]||(at.dirs[parts[k]]=byPath[acc]=node(parts[k],acc,k));}
    if(dir)at.self=X0.by[path]||at.self;else at.files.push({name:parts[parts.length-1],path:path,fl:X0.by[path]||null});}
  X0.mapFiles.forEach(add);X0.files.forEach(function(fl){add(fl.path);});
  /* memories counted once per folder, even when one names several files in it */
  function sum(dn){var ev=dict(),own=dict();
    function take(fl,to){if(fl)(fl.events||[]).forEach(function(k){to[k]=1;ev[k]=1;});}
    take(dn.self,own);
    dn.files.forEach(function(lf){dn.leaves++;take(lf.fl,own);});
    Object.keys(dn.dirs).forEach(function(k){var sub=dn.dirs[k],inner=sum(sub);dn.leaves+=sub.leaves;for(var j in inner)ev[j]=1;});
    for(var k in ev){dn.n++;var one=UI.ev(+k);if(one&&(one.type==='issue'||one.type==='attempt')){dn.friction++;if(one.type==='attempt'&&one.outcome==='failed')dn.failed++;}}
    dn.direct=Object.keys(own).length;return ev;}
  sum(top);
  T={top:top,byPath:byPath};return T;}
/* where the work happened: from the top, step into the folder holding most of the
   memories while one does; when none does, the folder with the most. Returns
   {dn, most} (most: it holds more than half of the memories) or null. */
function busiest(){var top=tree().top,at=top;
  function biggest(dn){var best=null;Object.keys(dn.dirs).forEach(function(k){var sub=dn.dirs[k];if(sub.n&&(!best||sub.n>best.n))best=sub;});return best;}
  for(;;){var b=biggest(at);if(!b||b.n*2<=top.n)break;at=b;}
  if(at!==top)return {dn:at,most:true};
  var b0=biggest(top);return b0?{dn:b0,most:false}:null;}
function dirName(dn){return dn.name==='~'?'Home folder (~)':dn.name;}
function isOpen(dn){if(S.open[dn.path]!=null)return S.open[dn.path];return tree().top.leaves<=40||(dn.n>0&&dn.depth<3);}
function dirTrouble(dn){return dn.failed?{mark:'failed',word:'Something didn\u2019t work in here'}:dn.friction?{mark:'issue',word:'Some trouble in here'}:null;}
function stats(n,tr,folder){return '<span class="fi-ns"><span class="fi-nn">'+(n?mems(n):'')+'</span><span class="fi-nt">'+
  (tr?(folder?'<span class="fi-tm" data-tip="'+E(tr.word)+'">'+UI.mark(tr.mark,{label:tr.word})+'</span>':UI.sw(tr)):'')+'</span></span>';}
function dirHtml(dn,ws,cap){var open=ws.length?true:isOpen(dn),inside=open?kids(dn,ws,cap):'';
  return '<li class="fi-d"><details data-fi-dir="'+E(dn.path)+'"'+(open?' open':'')+'><summary class="fi-node fi-dn">'+UI.ic('right',{size:16,cls:'fi-chev'})+
    UI.ic('folder',{cls:'fi-ic'})+'<span class="fi-nm">'+hl(dirName(dn),ws)+'</span><span class="fi-nc">'+UI.pl(dn.leaves,'file')+'</span>'+stats(dn.n,dirTrouble(dn),true)+
    '</summary><ul'+(open?'':' data-fi-lazy')+'>'+inside+'</ul></details></li>';}
function fileHtml(lf,ws){var fl=lf.fl,tr=trouble(fl),inner='<span class="fi-sp"></span>'+UI.ic('file',{cls:'fi-ic'})+
    '<span class="fi-nm">'+hl(lf.name,ws)+(fl&&UI.isNew(fl.last)?' '+UI.newDot():'')+'</span>'+stats(fl?fl.n:0,tr,false);
  return '<li class="fi-f">'+(fl?'<a class="fi-node fi-fn" href="'+E(UI.href('files',lf.path))+'" data-fi-path="'+E(lf.path)+'">'+inner+'</a>':
    '<span class="fi-node fi-fq">'+inner+'</span>')+'</li>';}
function selfHtml(dn){var fl=dn.self;
  return '<li class="fi-f"><a class="fi-node fi-fn fi-self" href="'+E(UI.href('files',fl.path))+'" data-fi-path="'+E(fl.path)+'"><span class="fi-sp"></span>'+
    UI.ic('folder',{cls:'fi-ic'})+'<span class="fi-nm">The folder as a whole</span>'+stats(fl.n,trouble(fl),false)+'</a></li>';}
/* what a folder holds: its own memories, its folders, then its files (quiet ones folded away
   when there are many and some files have memories) */
function kids(dn,ws,cap){var h='',dirs=Object.keys(dn.dirs).sort(byName),files=dn.files.slice().sort(function(a,b){return byName(a.name,b.name);});
  cap=cap||{left:Infinity,cut:0};
  if(dn.self&&(!ws.length||dn.selfHit))h+=selfHtml(dn);
  dirs.forEach(function(k){var sub=dn.dirs[k];if(!ws.length||sub.hit)h+=dirHtml(sub,ws,cap);});
  if(ws.length){files.forEach(function(lf){if(!lf.hit)return;if(cap.left<=0){cap.cut++;return;}cap.left--;h+=fileHtml(lf,ws);});return h;}
  var busy=files.filter(function(lf){return lf.fl;}),quiet=files.filter(function(lf){return !lf.fl;});
  if(busy.length&&quiet.length>=FOLD){
    h+=busy.map(function(lf){return fileHtml(lf,ws);}).join('')+
      '<li class="fi-f"><details class="fi-fold"><summary class="fi-node">'+UI.ic('right',{size:16,cls:'fi-chev'})+'<span class="fi-nm">'+UI.pl(quiet.length,'more file')+'</span>'+
      '<span class="fi-nc">nothing remembered</span></summary><ul>'+quiet.map(function(lf){return fileHtml(lf,ws);}).join('')+'</ul></details></li>';}
  else h+=files.map(function(lf){return fileHtml(lf,ws);}).join('');
  return h;}
function markHits(dn,ws){var any=false;
  dn.files.forEach(function(lf){lf.hit=hits(lf.path,ws);if(lf.hit)any=true;});
  dn.selfHit=!!(dn.self&&hits(dn.self.path,ws));if(dn.selfHit)any=true;
  Object.keys(dn.dirs).forEach(function(k){if(markHits(dn.dirs[k],ws))any=true;});
  dn.hit=any;return any;}
function countHits(dn){var n=0;dn.files.forEach(function(lf){if(lf.hit)n++;});if(dn.selfHit)n++;
  Object.keys(dn.dirs).forEach(function(k){n+=countHits(dn.dirs[k]);});return n;}
function drawAreas(ws){var tr=tree(),X0=idx(),src=X0.map.source;
  if(!tr.top.leaves&&!tr.top.self&&!Object.keys(tr.top.dirs).length)return {html:noFiles()};
  var where=src==='structure'?'The project\u2019s folders and files, as HiveMind last listed them'+(X0.map.generated?' on '+UI.short(X0.map.generated):'')+', with every file Claude\u2019s memory mentions.':
    src==='map'?'The files named in this project\u2019s description, with every file Claude\u2019s memory mentions.':
    'The files Claude\u2019s memory mentions, by folder. The full list of the project\u2019s files is not set up yet.';
  var h='<h2 class="sr">Areas</h2>';
  if(ws.length){if(!markHits(tr.top,ws))return {n:0,html:noMatch(S.q,'file')};
    var cap={left:CAP,cut:0},n=countHits(tr.top),body=kids(tr.top,ws,cap);
    return {n:n,html:h+'<ul class="fi-tree">'+body+'</ul>'+(cap.cut?'<p class="none fi-cut">Showing the first '+UI.n(CAP)+' matches. Add a word to narrow it down.</p>':'')};}
  var b=busiest(),take='';
  if(b){var dn=b.dn,nm=dn.name==='~'?'your home folder (~)':'the '+dn.name+' folder',of=UI.n(dn.n)+' of '+mems(tr.top.n);
    take=(b.most?'Most of the work happened in '+nm+': '+of+'.':cap1(nm)+' comes up most: '+of+'.')+
      (dn.failed?' Something didn\u2019t work there.':dn.friction?' It had some trouble.':'');}
  return {html:h+'<div class="fi-head">'+(take?'<p class="chart-t">'+E(take)+'</p>':'')+'<p class="chart-s">'+E(where)+' Numbers count the memories in each.</p></div>'+
    legend()+'<ul class="fi-tree">'+kids(tr.top,ws)+'</ul>'};}

/* ---------- About this project: .hivemind/purpose.md ---------- */
function aboutText(){var t=String(idx().map.text||'').replace(/\r\n?/g,'\n').replace(/^\s*#\s[^\n]*(\n|$)/,'');
  var real=t.split('\n').filter(function(ln){var s=ln.trim();
    return s&&!/^#{1,6}(\s|$)/.test(s)&&!/^status:\s*not created yet/i.test(s)&&!/^not described yet\.?$/i.test(s);});
  return real.length?t.trim():'';}
/* a path the description names as code opens that file, when the memory has it */
function linkPaths(html){var known=dict();idx().files.forEach(function(fl){known[E(fl.path)]=fl.path;});
  return html.replace(/<code>([^<]*)<\/code>/g,function(m,inner){var path=known[inner.replace(/^\.\//,'')];
    return path!=null?'<a class="fi-code" href="'+E(UI.href('files',path))+'" data-fi-path="'+E(path)+'">'+m+'</a>':m;});}
function aboutBody(t){return '<div class="prose fi-about">'+linkPaths(md(t))+'</div>'+
  '<p class="fi-note">'+UI.ic('info')+'<span>Claude keeps this description. To change it, ask Claude.</span></p>';}
function drawAbout(){var t=aboutText(),h='<h2 class="sr">About this project</h2>';
  if(!t)return {html:h+UI.empty({icon:'book',title:'No description yet.',text:'Ask Claude to describe this project.'}),none:true};
  return {html:h+aboutBody(t),about:true};}
/* find in the description: the words are marked where they appear */
function markText(el,ws){if(!el||!ws.length)return 0;var re=rx(ws),n=0,list=[],walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT,null),node;
  while((node=walk.nextNode()))list.push(node);
  list.forEach(function(tn){var s=tn.nodeValue,k=0,m,frag=null;re.lastIndex=0;
    while((m=re.exec(s))){if(!m[0]){re.lastIndex++;continue;}frag=frag||document.createDocumentFragment();
      if(m.index>k)frag.appendChild(document.createTextNode(s.slice(k,m.index)));
      var mk=document.createElement('mark');mk.textContent=m[0];frag.appendChild(mk);n++;k=m.index+m[0].length;}
    if(!frag)return;if(k<s.length)frag.appendChild(document.createTextNode(s.slice(k)));tn.parentNode.replaceChild(frag,tn);});
  return n;}

/* ---------- drawing the chosen view ---------- */
function draw(el){var body=el.querySelector('#fi-body'),st=el.querySelector('#fi-status');if(!body)return;
  var ws=words(S.q),q=S.q.trim(),r=S.tab==='areas'?drawAreas(ws):S.tab==='about'?drawAbout():drawTop(ws),say='';
  body.innerHTML=r.html;
  if(r.about&&ws.length){var n=markText(body.querySelector('.fi-about'),ws);say=n?'Found '+UI.pl(n,'time')+' in the description.':'\u201c'+q+'\u201d is not in the description.';}
  else if(r.none&&ws.length)say='There is no description to search yet.';
  else if(ws.length&&r.n!=null)say=(r.n?(r.n===1?'1 file matches':UI.n(r.n)+' files match'):'No file matches')+' \u201c'+q+'\u201d.';
  if(st){st.textContent=say;st.classList.toggle('sr',!r.about&&ws.length>0&&!r.n);}}
function rowFor(path){var all=document.querySelectorAll('#view-files [data-fi-path="'+UI.cssq(path)+'"]');
  for(var k=0;k<all.length;k++)if(all[k].getClientRects().length)return all[k];return null;}
function wire(el){var inp=el.querySelector('#fi-q'),timer=null;
  if(inp)inp.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(function(){if(S.q===inp.value)return;S.q=inp.value;S.limit=PAGE;draw(el);},120);});
  el.addEventListener('ui:segmented',function(ev){if(!ev.detail||ev.detail.name!=='fi-tab')return;S.tab=ev.detail.value;S.limit=PAGE;draw(el);});
  el.addEventListener('click',function(ev){var more=ev.target.closest&&ev.target.closest('[data-fi-more]');if(!more)return;
    var from=el.querySelectorAll('.fi-list .row-t').length;S.limit+=PAGE;draw(el);
    var next=el.querySelectorAll('.fi-list .row-t')[from];if(next)UI.focus(next);});
  /* a folder opened for the first time draws what it holds; what was opened by hand stays */
  el.addEventListener('toggle',function(ev){var dt=ev.target;if(!dt||!dt.matches||!dt.matches('details[data-fi-dir]'))return;
    var path=dt.getAttribute('data-fi-dir'),dn=tree().byPath[path];if(!words(S.q).length)S.open[path]=dt.open;
    var ul=dt.querySelector(':scope>ul[data-fi-lazy]');if(dt.open&&ul&&dn){ul.removeAttribute('data-fi-lazy');ul.innerHTML=kids(dn,[]);}},true);}

/* ---------- one file, in the side panel ---------- */
function memRow(ev){var kd=UI.kind(ev),is=ev.issue&&UI.issue(ev.issue),kept=ev.type==='decision'||ev.type==='note'||ev.type==='hypothesis';
  var href=kept?UI.href('decisions',ev.id):is?UI.href('problems',is.id):UI.href('history',ev.id),num=is?'Problem '+(+is.id||is.id):'';
  var meta=ev.type==='issue'&&is?[num,is.status==='fixed'?'Resolved':'Open']:[kd.word+(kd.replaced?' (replaced)':'')].concat(is?[num]:[]);
  return '<li><div class="row go'+(kd.replaced?' old':'')+'"><span class="row-i">'+UI.mark(kd.mark)+'</span><div class="row-b">'+
    '<a class="row-t clamp" href="'+E(href)+'" data-focus-key="ev:'+E(ev.id)+'">'+UI.text(UI.cut(ev.text,280)).replace(/<a\b[^>]*>|<\/a>/g,'')+(UI.isNew(ev.ts)?' '+UI.newDot():'')+'</a>'+
    '<div class="row-m">'+meta.map(function(w){return '<span>'+E(w)+'</span>';}).join('')+
    '<span>'+UI.when(ev.ts,UI.dm(ev.ts))+'</span>'+(kd.tag?'<span>'+E(kd.tag)+'</span>':'')+'</div></div></div></li>';}
function names(list,none){if(!list.length)return '<span class="ink3">'+E(none)+'</span>';
  var X0=idx(),same=dict(),sorted=list.slice().sort(function(a,b){return byName(nameOf(a),nameOf(b));});
  sorted.forEach(function(path){var nm=nameOf(path);same[nm]=(same[nm]||0)+1;});
  var parts=sorted.map(function(path){var nm=nameOf(path),fo=UI.folderOf(path),txt=nm+(same[nm]>1&&fo?' in '+fo:'');
    return X0.by[path]?'<a href="'+E(UI.href('files',path))+'" data-fi-path="'+E(path)+'">'+E(txt)+'</a>':E(txt);});
  if(parts.length>8)parts=parts.slice(0,7).concat([UI.n(parts.length-7)+' more files']);
  return '<span>'+andList(parts)+'</span>';}
function panelHtml(path){var X0=idx(),fl=X0.by[path],dir=isDir(path),it=dir?'folder':'file',h='';
  if(fl){var cw=countWords(fl),tr=trouble(fl);
    var one=cw&&!/,| and /.test(cw)&&parseInt(cw,10)===fl.n;
    h+=UI.props([{icon:'history',label:'Memories',html:one?'<span>'+E(cw)+'</span>':'<span>'+E(mems(fl.n))+'</span>'+(cw?'<span class="fi-cw">'+E(cw)+'</span>':'')},
      {icon:'clock',label:'Last activity',html:UI.when(fl.last,UI.stamp(fl.last))},
      tr?{icon:'status',label:'Trouble',html:UI.sw(tr)}:null]);
    if(fl.failed&&!dir)h+='<div class="callout warn fi-warn">'+UI.ic('warn')+'<p class="callout-t">Before Claude changes this file</p>'+
      '<p class="callout-x">'+E(UI.pl(fl.failed,'approach','approaches')+' already failed here. Claude is warned before it edits this file.')+'</p></div>';
    var evs=(fl.events||[]).map(function(k){return UI.ev(k);}).filter(Boolean).reverse(),lim=S.all[path]?evs.length:SHOWN;
    h+='<section class="fi-ps"><h3 class="fi-ph">What Claude remembers<span class="c">'+UI.n(evs.length)+'</span></h3>'+
      '<ul class="rows">'+evs.slice(0,lim).map(memRow).join('')+'</ul>'+
      (evs.length>lim?'<button type="button" class="btn sm fi-all" data-fi-all>Show all '+UI.n(evs.length)+'</button>':'')+'</section>';}
  else h+='<p class="fi-none">Claude\u2019s memory doesn\u2019t mention this '+it+' yet.</p>';
  if(!dir&&X0.links&&X0.inMap[path]!=null)h+='<section class="fi-ps"><h3 class="fi-ph">How it connects</h3>'+
    UI.props([{icon:'arrow',label:'Uses',html:names(X0.uses[path]||[],'No other file')},{icon:'back',label:'Used by',html:names(X0.usedBy[path]||[],'No other file')}])+'</section>';
  h+='<details class="disc fi-tech"><summary>'+UI.ic('right')+'Technical details</summary><div class="disc-b">'+
    UI.props([{label:'Full path',html:'<code class="fi-path">'+E(path)+'</code><button type="button" class="btn sm" data-fi-copy>'+UI.ic('copy')+'<span class="bt">Copy</span></button>'}])+
    '</div></details>';
  return '<div class="fi-pn">'+h+'</div>';}
function openFile(path){var fo=UI.folderOf(path),dir=isDir(path),nm=nameOf(path);S.path=path;
  S.pan=UI.panel({icon:dir?'folder':'file',eyebrow:dir?'Folder'+(fo?' in '+fo:''):fo?'In '+fo:'In the project\u2019s main folder',title:nm,html:panelHtml(path),
    foot:'<button type="button" class="btn" data-fi-add aria-label="'+E('Add a decision or note about '+nm)+'">'+UI.ic('plus')+'<span class="bt">Add a decision or note</span></button>',
    onOpen:wirePanel,onClose:closed});}
function wirePanel(ctl){var d=ctl.el;if(d.__fi)return;d.__fi=true;
  d.addEventListener('click',function(ev){if(!d.querySelector('.fi-pn')||!S.path)return;var t=ev.target,b;
    if((b=t.closest('[data-fi-copy]'))){UI.copy(S.path,b);return;}
    if(t.closest('[data-fi-add]')){UI.addMemory({loc:S.path});return;}
    if(t.closest('[data-fi-all]')){var from=d.querySelectorAll('.fi-pn .row-t').length;S.all[S.path]=1;
      d.querySelector('.fi-pn').outerHTML=panelHtml(S.path);var next=d.querySelectorAll('.fi-pn .row-t')[from];if(next)UI.focus(next);return;}
    /* a link to another part closes the panel first; another file opens in it */
    var a=t.closest('a[href^="#"]');if(!a||ev.ctrlKey||ev.metaKey||ev.shiftKey||ev.altKey||ev.button)return;
    var href=a.getAttribute('href');if(/^#files\//i.test(href))return;
    ev.preventDefault();S.go=href;ctl.close();});}
function closed(){var path=S.path,go=S.go;S.pan=null;S.path=null;S.go=null;
  if(go){location.hash=go;return;}
  if(S.leaving){S.leaving=false;var h1=document.querySelector('#app h1');if(h1)UI.focus(h1,true);return;}
  if(S.quiet)S.quiet=false;else UI.go('files','',{replace:true,quiet:true});
  var at=document.activeElement;if(!at||at===document.body||at.id==='main'){var row=path&&rowFor(path),h=document.querySelector('#view-files h1');
    if(row)UI.focus(row);else if(h)UI.focus(h,true);}}
/* the address left Files while the panel was open (Back, a key): the panel goes too */
UI.listen('route',function(r){if(S.pan&&r&&r.id!=='files'){S.leaving=true;S.pan.close();}});

UI.section({id:'files',label:'Files',icon:'files',hashes:['map'],
  /* the number of files the memory names */
  count:function(D){return (D.files||[]).length;},
  render:function(el,arg,route){if(route&&route.via==='map')S.tab='areas';
    var X0=idx(),any=X0.files.length||X0.mapFiles.length,h=UI.head({title:'Files',lead:lead()});
    /* nothing named yet: one calm empty state, and the description when there is one */
    if(!any){var about=aboutText();el.innerHTML=h+noFiles()+(about?'<section class="sec fi-alone"><div class="sec-h"><h2>About this project</h2></div>'+aboutBody(about)+'</section>':'');
      if(arg)openFile(arg);return;}
    el.innerHTML=h+'<div class="tools fi-tools">'+UI.segmented({name:'fi-tab',label:'Show',value:S.tab,
        options:[{value:'top',label:'Most worked-on'},{value:'areas',label:'Areas'},{value:'about',label:'About this project'}]})+
      '<span class="sp"></span>'+UI.searchField({id:'fi-q',label:'Find a file',placeholder:'Find a file',value:S.q})+'</div>'+
      '<p class="fi-status" id="fi-status" role="status"></p><div class="fi-body" id="fi-body"></div>';
    draw(el);wire(el);
    if(arg)openFile(arg);},
  /* another file, or back to the list; #map from here picks Areas */
  update:function(el,arg,route){var b=route&&route.via==='map'&&el.querySelector('[data-seg="fi-tab"] [data-value="areas"]');if(b)UI.segPick(b);
    if(arg)openFile(arg);else if(S.pan){S.quiet=true;S.pan.close();}}});
})();
