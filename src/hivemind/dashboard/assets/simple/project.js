/* The project page (SPEC D5, D6 and section 5). It runs last, when every
   section has registered with UI.section(): it puts them in order, draws the
   shell with their counts, shows one section at a time from the address
   (#problems/0003, and the developer view's names: #issues/0003), runs the
   background loads that give the late counts, and adds the search view and
   the keys. Memory text goes through E() or UI.text(). */
(function(){
  var D=UI.D,IDS=['overview','decisions','problems','plan','history','files','code','tidy'];
  function rank(id){var k=IDS.indexOf(id);return k<0?IDS.length:k;}
  function later(err){setTimeout(function(){throw err;});}
  var secs=UI.sections.filter(function(sc){try{return !sc.when||sc.when(D);}catch(err){later(err);return false;}})
    .sort(function(a,b){return rank(a.id)-rank(b.id);});
  var BY=dict(),ALIAS=dict();
  secs.forEach(function(sc){BY[sc.id]=sc;ALIAS[sc.id]=sc.id;});
  secs.forEach(function(sc){(sc.hashes||[]).forEach(function(h){if(!ALIAS[h])ALIAS[h]=sc.id;});});
  function countOf(sc){var c=sc.count;try{if(typeof c==='function')c=c(D);}catch(err){later(err);c='';}
    return typeof c==='number'?UI.n(c):(c==null?'':String(c));}
  secs.forEach(function(sc){UI.counts[sc.id]=countOf(sc);});
  UI.order=secs.map(function(sc){return sc.id;});

  /* ---------- search this project: words in every memory, problem, plan step and file name ---------- */
  function words(q){return String(q||'').toLowerCase().split(/\s+/).filter(Boolean);}
  function hit(text,ws){var t=String(text||'').toLowerCase();for(var i=0;i<ws.length;i++)if(t.indexOf(ws[i])<0)return false;return true;}
  function marked(text,ws,n){var s=String(text||'').replace(/\s+/g,' ').trim().replace(/(^|[^&\w#])#(\d{4})\b/g,function(m,pre,num){return pre+'Problem '+(+num);}),low=s.toLowerCase(),first=-1;n=n||220;
    ws.forEach(function(w){var k=low.indexOf(w);if(k>=0&&(first<0||k<first))first=k;});
    if(s.length>n&&first>80){var st=s.lastIndexOf(' ',first-50);s='\u2026'+s.slice(st>0?st:first-50);}
    s=UI.cut(s,n);
    var re=new RegExp('('+ws.map(function(w){return w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}).join('|')+')','ig');
    return s.split(re).map(function(part,i){return i%2?'<mark>'+E(part)+'</mark>':E(part);}).join('');}
  function row(markHtml,href,title,meta){return '<li><div class="row go"><span class="row-i">'+markHtml+'</span><div class="row-b"><a class="row-t" href="'+E(href)+'">'+title+'</a>'+
    (meta?'<div class="row-m">'+meta+'</div>':'')+'</div></div></li>';}
  function group(title,list,draw){if(!list.length)return '';var shown=list.slice(0,50);
    return '<section class="sec"><div class="sec-h"><h2>'+E(title)+'</h2><span class="c">'+UI.n(list.length)+'</span></div><ul class="rows">'+shown.map(draw).join('')+'</ul>'+
      (list.length>shown.length?'<p class="none">Showing '+UI.n(shown.length)+' of '+UI.n(list.length)+'. Add a word to narrow it down.</p>':'')+'</section>';}
  function where(ev,ws){return ev.loc&&!hit(ev.text,ws)?'<span>in '+marked(ev.loc,ws,80)+'</span>':'';}
  function plain(t){return String(t||'').replace(/`([^`]*)`/g,'$1').replace(/\*\*|__/g,'').replace(/!?\[([^\]]*)\]\([^)]*\)/g,'$1').trim();}
  function results(q){var ws=words(q);if(!ws.length)return null;
    var probs=(D.issues||[]).filter(function(it){return hit((it.title||'')+' '+(it.loc||''),ws);});
    var shownIssue=dict();probs.forEach(function(it){shownIssue[it.id]=1;});
    var kept=[],tries=[];(D.events||[]).forEach(function(ev){if(!hit([ev.text,ev.more,ev.loc].join(' '),ws))return;
      if(ev.type==='issue'&&ev.issue&&shownIssue[ev.issue])return;
      (ev.type==='decision'||ev.type==='note'||ev.type==='hypothesis'?kept:tries).push(ev);});
    kept.reverse();tries.reverse();
    var steps=[];String(D.plan||'').replace(/\r\n?/g,'\n').split('\n').forEach(function(ln){var m=UI.STEP.exec(ln),t;
      if(m)t=plain(m[2]);else t=plain(ln.replace(/^\s*(?:#{1,6}\s+|>\s*|(?:[-*+]|\d+[.)])\s+)/,''));
      if(t&&!/^[-*_=\s]+$/.test(t)&&hit(t,ws))steps.push({t:t,step:!!m,done:!!(m&&m[1]!==' ')});});
    var files=(D.files||[]).filter(function(fl){return hit(fl.path,ws);});
    var total=probs.length+kept.length+tries.length+steps.length+files.length;
    var html=group('Problems',probs,function(it){var open=it.status==='open';
        return row(UI.mark(open?'open':'resolved'),UI.href('problems',it.id),marked(it.title,ws),
          '<span>Problem '+E(String(+it.id||it.id))+'</span><span>'+(open?'Open':'Resolved')+'</span><span>Last activity '+UI.when(it.last)+'</span>');})+
      group('Decisions and notes',kept,function(ev){var k=UI.kind(ev);
        return row(UI.mark(k.mark),UI.href('decisions',ev.id),marked(ev.text,ws),'<span>'+E(k.word)+(k.replaced?' (replaced)':'')+'</span><span>'+UI.when(ev.ts,UI.dm(ev.ts))+'</span>'+
          (k.tag?'<span>'+E(k.tag)+'</span>':'')+where(ev,ws));})+
      group('Problems and what was tried',tries,function(ev){var k=UI.kind(ev),is=ev.issue&&UI.issue(ev.issue);
        return row(UI.mark(k.mark),is?UI.href('problems',is.id):UI.href('history',ev.id),marked(ev.text,ws),'<span>'+E(k.word)+'</span>'+
          (is?'<span>Problem '+E(String(+is.id||is.id))+'</span>':'')+'<span>'+UI.when(ev.ts,UI.dm(ev.ts))+'</span>'+where(ev,ws));})+
      group('Plan',steps,function(st){return row(st.step?UI.mark(st.done?'resolved':'todo'):UI.ic('plan'),'#plan',marked(st.t,ws),
          '<span>'+(st.step?(st.done?'Plan step, done':'Plan step, to do'):'In the plan')+'</span>');})+
      group('Files',files,function(fl){return row(UI.ic('file'),UI.href('files',fl.path),marked(UI.fileName(fl.path),ws),
          (UI.folderOf(fl.path)?'<span>in '+E(UI.folderOf(fl.path))+'</span>':'')+'<span>'+UI.pl(fl.n||0,'memory','memories')+'</span>');});
    return {total:total,html:html};}
  function runSearch(q,typed){var out=document.getElementById('q-out'),st=document.getElementById('q-status');if(!out)return;q=String(q||'');
    if(typed)UI.go('search',q.trim(),{replace:true,quiet:true});
    var r=results(q);
    if(!r){out.innerHTML='<p class="sec-sub">Type a word or two. Every memory, problem, plan step and file name in this project is searched.</p>';st.textContent='';return;}
    if(!r.total){out.innerHTML=UI.empty({icon:'search',title:'No results for \u201c'+q.trim()+'\u201d',
      text:'Nothing in this project\u2019s memory matches those words. Try fewer words, or another spelling.'});st.textContent='No results';return;}
    out.innerHTML=r.html;st.textContent=UI.pl(r.total,'result')+' for '+q.trim();}
  var SEARCH={id:'search',label:'Search this project',
    render:function(el,arg){
      el.innerHTML=UI.head({eyebrow:D.name,icon:'search',title:'Search this project',lead:'Find words in every memory, problem, plan step and file name.'})+
        '<div class="tools">'+UI.searchField({id:'q-all',label:'Search this project',placeholder:'Words to find',value:arg,grow:true})+'</div>'+
        '<p class="sr" role="status" id="q-status"></p><div id="q-out"></div>';
      var inp=el.querySelector('#q-all'),t=null;inp.setAttribute('data-autofocus','');
      inp.addEventListener('input',function(){clearTimeout(t);t=setTimeout(function(){runSearch(inp.value,true);},140);});
      runSearch(arg,false);},
    update:function(el,arg){var inp=el.querySelector('#q-all');if(inp&&inp.value.trim()!==arg)inp.value=arg;runSearch(arg,false);}};

  /* ---------- the shell ---------- */
  UI.shell({here:D.id,sections:secs.map(function(sc){return {id:sc.id,label:sc.label,count:UI.counts[sc.id]};}),
    primary:{label:'Add a decision or note',short:'Add',icon:'plus',onClick:function(){UI.addMemory();}}});

  /* ---------- one section at a time, from the address ---------- */
  var app=document.getElementById('app'),cur=null;
  function parse(){var h=location.hash.replace(/^#/,''),k=h.indexOf('/'),id=(k>=0?h.slice(0,k):h).toLowerCase(),arg=k>=0?h.slice(k+1):'';
    try{arg=decodeURIComponent(arg);}catch(err){}
    if(id==='search')return {id:'search',arg:arg,via:'search'};
    var real=ALIAS[id];if(!real)return {id:BY.overview?'overview':(secs[0]?secs[0].id:''),arg:'',via:id};
    return {id:real,arg:arg,via:id};}
  function show(force){var r=parse(),prev=UI.route;if(!r.id)return;
    if(!force&&prev&&prev.id===r.id&&prev.arg===r.arg&&prev.via===r.via)return;  /* #files and #map: one section, two ways in */
    r.same=!!(prev&&prev.id===r.id&&cur);r.first=!prev;UI.route=r;
    var sc=r.id==='search'?SEARCH:BY[r.id];
    if(r.same&&sc.update){try{sc.update(cur,r.arg,r);}catch(err){later(err);}UI.emit('route',r);return;}
    var el=document.createElement('section');el.className='view doc';el.id='view-'+r.id;el.setAttribute('aria-label',sc.label);
    app.innerHTML='';app.appendChild(el);cur=el;
    try{sc.render(el,r.arg,r);}catch(err){later(err);
      el.innerHTML=UI.head({title:sc.label})+UI.empty({icon:'warn',title:'This part could not be shown.',text:'Reload the page. If it happens again, the developer view shows the same memory.'});}
    UI.markSection(r.id);
    document.title=(r.id==='overview'?'':sc.label+' \u00b7 ')+UI.D.name+' \u00b7 HiveMind';
    if(!r.first){if(!r.same)window.scrollTo(0,0);UI.focus(el.querySelector('[data-autofocus]')||el.querySelector('h1')||el,true);}
    UI.refocus();
    UI.emit('route',r);}
  UI.start=function(){show(false);};
  window.addEventListener('hashchange',function(){show(false);});

  /* ---------- keys, search, Esc ---------- */
  if(secs.length)UI.keys.unshift({key:null,words:'Open a section, in the sidebar\u2019s order',show:secs.length>1?['1','to',String(Math.min(9,secs.length))]:['1'],help:true});
  secs.forEach(function(sc,i){if(i<9)UI.addKey(String(i+1),'Open '+sc.label,function(){UI.go(sc.id);},{help:false});});
  var list=UI.projects(),me=-1;list.forEach(function(pr,i){if(pr.id===D.id)me=i;});
  function hop(step){if(list.length<2||me<0)return;location.href=list[(me+step+list.length)%list.length].href;}
  UI.addKey('[','Previous project',function(){hop(-1);},{help:false});
  UI.addKey(']','Next project',function(){hop(1);},{help:false});
  if(list.length>1)UI.keys.push({key:null,words:'Previous or next project',show:['[','or',']'],help:true});
  UI.onEscape=function(){location.href='/';};
  UI.onSearch=function(){var f=cur&&cur.querySelector('[data-search]');if(f){f.focus();if(f.select)f.select();}else UI.go('search');};
  UI.onSearchAll=function(){if(UI.route&&UI.route.id==='search'){var f=document.getElementById('q-all');if(f){f.focus();f.select();}}else UI.go('search');};

  show(true);

  /* ---------- the late counts (Code history, Tidy up), after the first paint ---------- */
  setTimeout(function(){secs.forEach(function(sc){if(typeof sc.load!=='function')return;var p;
    try{p=sc.load(D);}catch(err){later(err);return;}
    Promise.resolve(p).then(function(t){if(t!=null)UI.setCount(sc.id,typeof t==='number'?UI.n(t):t);},function(){});});},150);
})();
