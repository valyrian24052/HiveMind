/* History (SPEC D12): everything Claude remembers about the project, told as
   a story. A search and two filters (Show, Recorded by) scope everything
   below them: the weekly bars, then the story itself, in month chapters with
   day labels, quiet stretches between days and runs of automatic entries
   folded into one line, 150 memories at a time. Each entry links to where it
   can be changed (#decisions/<id>, #problems/<id>); #history/<event id>
   scrolls to one entry and focuses it. The DOM is built once per filter
   change, never per keystroke. Memory text goes through UI.text() or E().
   Classes start with .hi-. */
(function(){
  var PAGE=150,WEEK=7*864e5,LONG=140;
  var KINDS=[['all','Everything'],['decision','Decisions'],['problem','Problems and tries'],['note','Notes'],['idea','Unconfirmed ideas']];
  var BYS=[['any','Anyone'],['people','People and Claude'],['auto','Added automatically']];
  var UNIT={all:['memory','memories'],decision:['decision','decisions'],problem:['memory','memories'],note:['note','notes'],idea:['unconfirmed idea','unconfirmed ideas']};
  var WHAT={all:'Memories',decision:'Decisions',problem:'Problems and tries',note:'Notes',idea:'Unconfirmed ideas'};
  var MANY={git_post_commit:'from saved code changes',churn_detector:'from file activity',ci_parser:'from test runs',git_post_merge:'from merges',git_post_revert:'from undos'};
  var KEY='hm-history:'+(UI.D.id||''),S={kind:'all',by:'any',q:'',limit:PAGE,open:dict(),full:dict(),xo:dict()},M=null,FILES=null,first=true;
  try{var kept=JSON.parse(sessionStorage.getItem(KEY)||'null');
    if(kept&&typeof kept==='object'){if(pick(KINDS,kept.kind))S.kind=kept.kind;if(pick(BYS,kept.by))S.by=kept.by;if(typeof kept.q==='string')S.q=kept.q.slice(0,200);}}catch(err){}
  function pick(list,v){for(var i=0;i<list.length;i++)if(list[i][0]===v)return true;return false;}
  function save(){try{sessionStorage.setItem(KEY,JSON.stringify({kind:S.kind,by:S.by,q:S.q}));}catch(err){}}

  /* ---------- what each memory is, worked out once ---------- */
  function group(ev){var t=ev.type;return t==='decision'?'decision':t==='issue'||t==='attempt'||t==='fix'?'problem':t==='note'?'note':t==='hypothesis'?'idea':'other';}
  /* the words shown for a memory: automatic entries lose their developer prefixes ("Commit:") */
  function shown(ev){var t=String(ev.text==null?'':ev.text);
    if(ev.src&&/^git_/.test(ev.src))t=t.replace(/^Commit:\s*/i,'');
    if(ev.src==='churn_detector')t=t.replace(/^High churn detected:\s*/i,'Edited often: ');
    return t;}
  function num(id){var s=String(id==null?'':id).replace(/^#/,'');return /^\d+$/.test(s)?String(+s):s;}
  function meta(){if(M)return M;var evs=UI.D.events||[];M=[];
    for(var i=0;i<evs.length;i++){var ev=evs[i]||{},d=UI.date(ev.ts),k=UI.kind(ev);
      M.push({g:group(ev),a:!!(ev.auto||ev.src),d:d,t:d?d.getTime():0,
        dk:d?d.getFullYear()+'-'+d.getMonth()+'-'+d.getDate():'',mk:d?d.getFullYear()+'-'+d.getMonth():'',
        h:[ev.text,shown(ev),ev.more,ev.loc,(ev.files||[]).join(' '),k.word,k.tag,UI.source(ev.src),ev.issue?'problem '+num(ev.issue):'',
          ev.type==='issue'?'problem found':'',ev.by?'replaced':''].join(' ').toLowerCase()});}
    return M;}
  function words(q){return String(q||'').toLowerCase().split(/\s+/).filter(Boolean);}
  function hit(h,ws){for(var i=0;i<ws.length;i++)if(h.indexOf(ws[i])<0)return false;return true;}
  function plain(){return S.kind==='all'&&S.by==='any'&&!S.q;}
  function autoAny(){var m=meta();for(var i=0;i<m.length;i++)if(m[i].a)return true;return false;}

  /* the filtered memories, newest first, with the counts for both filters and each month */
  function run(){var m=meta(),ws=words(S.q),list=[],kc={all:0,decision:0,problem:0,note:0,idea:0},bc={any:0,people:0,auto:0},mon=dict();
    for(var i=m.length-1;i>=0;i--){var x=m[i];if(ws.length&&!hit(x.h,ws))continue;
      var pk=S.kind==='all'||x.g===S.kind,pb=S.by==='any'||(S.by==='auto'?x.a:!x.a);
      if(pb){kc.all++;if(kc[x.g]!=null)kc[x.g]++;}
      if(pk){bc.any++;bc[x.a?'auto':'people']++;}
      if(pk&&pb){list.push(i);var c=mon[x.mk]||(mon[x.mk]={n:0,decision:0,issue:0,attempt:0,fix:0,note:0,hypothesis:0,auto:0});c.n++;
        var t=(UI.D.events[i]||{}).type;if(x.a)c.auto++;else if(c[t]!=null)c[t]++;}}
    return {list:list,kc:kc,bc:bc,mon:mon};}

  /* memories per week over the band's weeks (32), counted from when the page was read, as the server does */
  function weeks(list){var b=UI.D.band||[],n=b.length||32,out=[],g=UI.date(UI.D.generated)||new Date(UI.T0),gt=g.getTime();
    if(plain()&&b.length)return b.slice();
    for(var i=0;i<n;i++)out.push(0);
    list.forEach(function(ix){var t=M[ix].t;if(!t)return;var k=Math.floor((gt-t)/WEEK);if(k>=0&&k<n)out[n-1-k]++;});
    return out;}
  /* the takeaway: the busiest week, or (when no week had more than one) how many and the latest */
  function take(vals,u){var n=vals.length,mx=Math.max.apply(null,vals.concat([0])),tot=0,last=-1;
    vals.forEach(function(v,i){tot+=v;if(v)last=i;});
    if(!mx)return 'No '+u[1]+' in the last '+UI.pl(n,'week');
    if(mx>1)return UI.bandTake(vals,u);
    var when=last===n-1?'this week':'in the week to '+UI.weekTo(last,n);
    return UI.pl(tot,u[0],u[1])+' in the last '+UI.pl(n,'week')+(tot===1?', ':', the latest ')+when;}
  function chart(vals){var n=vals.length,u=UNIT[S.kind]||UNIT.all,mx=Math.max.apply(null,vals.concat([0]));
    var what=WHAT[S.kind]||WHAT.all;if(S.by==='people')what+=' recorded by people and Claude';else if(S.by==='auto')what+=' added automatically';
    if(S.q)what+=' matching \u201c'+S.q+'\u201d';
    return UI.bars(vals,{title:take(vals,u),sub:what+', per week, last '+UI.pl(n,'week'),
      labels:vals.map(function(v,i){return UI.weekTo(i,n);}),unit:u,height:64,head:['Week to',u[1].charAt(0).toUpperCase()+u[1].slice(1)],
      tip:function(i,v){return 'Week to '+UI.weekTo(i,n)+': '+UI.pl(v,u[0],u[1]);},
      ticks:function(i){return i===0?'Week to '+UI.weekTo(0,n):i===n-1?'This week':null;},
      zeroNote:'Weeks with nothing recorded are left out.'});}

  /* ---------- the story ---------- */
  function and(parts){return parts.length<2?parts.join(''):parts.slice(0,-1).join(', ')+' and '+parts[parts.length-1];}
  function recap(c){var p=[];
    if(c.decision)p.push(UI.pl(c.decision,'decision'));if(c.issue)p.push(UI.pl(c.issue,'problem found','problems found'));
    if(c.attempt)p.push(UI.pl(c.attempt,'try','tries'));if(c.fix)p.push(UI.pl(c.fix,'problem resolved','problems resolved'));
    if(c.note)p.push(UI.pl(c.note,'note'));if(c.hypothesis)p.push(UI.pl(c.hypothesis,'unconfirmed idea'));
    if(c.auto)p.push(UI.n(c.auto)+' added automatically');
    if(p.length===1)return c.auto?UI.pl(c.n,'memory','memories')+' added automatically':p[0];
    return UI.pl(c.n,'memory','memories')+(p.length?': '+and(p):'');}
  function quiet(days){return (days===1?'1 day':UI.gap(days*864e5))+' quiet';}
  function gap(days,top){return '<div class="hi-gap'+(top?' hi-gap0':'')+'"><span>'+E(quiet(days))+'</span></div>';}
  function monthHead(x,c){var d=x.d;
    return '<section class="hi-mon"><div class="hi-mh"><h2>'+(d?E(UI.MONTH[d.getMonth()])+' <span>'+d.getFullYear()+'</span>':'Date unknown')+'</h2>'+
      (c?'<p class="hi-rc">'+E(recap(c))+'</p>':'')+'</div>';}
  function dayHead(x){var d=x.d,n=d?UI.days(UI.T0,d):-1,sub=n===0||n===1?UI.WD[d.getDay()]+' '+d.getDate()+' '+UI.MON[d.getMonth()]:'';
    return '<div class="hi-day"><h3 class="hi-dh'+(n===0?' hi-today':'')+'"><span class="hi-d1">'+E(d?UI.dayHead(d):'Date unknown')+'</span>'+
      (sub?'<span class="sr">, </span><span class="hi-d2">'+E(sub)+'</span>':'')+'</h3><ol class="hi-es">';}
  function filesMap(){if(!FILES){FILES=dict();(UI.D.files||[]).forEach(function(fl){if(fl&&fl.path)FILES[fl.path]=1;});}return FILES;}
  function norm(p){return String(p||'').replace(/\\/g,'/').replace(/^\.\//,'').replace(/:\d+(?::\d+)?$/,'');}
  function place(p){var n=norm(p);return filesMap()[n]?'<a href="'+E(UI.href('files',n))+'">'+E(p)+'</a>':E(p);}
  /* where an entry is changed: decisions, notes and ideas in Decisions & notes; the rest in its problem */
  function home(ev,is){
    if(ev.type==='decision'||ev.type==='note'||ev.type==='hypothesis'){var w=ev.type==='decision'?'decision':ev.type==='note'?'note':'unconfirmed idea';
      return {href:UI.href('decisions',ev.id),tip:'Open in Decisions & notes',sr:'open this '+w+' in Decisions & notes'};}
    if(is)return {href:UI.href('problems',is.id),tip:'Open Problem '+num(is.id),sr:'open Problem '+num(is.id)};
    return {href:UI.href('history',ev.id),tip:'A link to this memory',sr:'a link to this memory',self:true};}
  function details(ev){var rows=[],loc=ev.loc?norm(ev.loc):'';
    if(ev.loc)rows.push(['Where it applies',place(ev.loc)]);
    var fl=(ev.files||[]).filter(function(p){return norm(p)!==loc;});
    if(fl.length)rows.push([ev.loc?'Other files':'Files',fl.map(place).join(', ')]);
    if(ev.commit)rows.push(['Saved change','<span class="hi-hash">'+E(String(ev.commit).slice(0,12))+'</span><button type="button" class="btn sm hi-copy" data-copy="'+E(ev.commit)+'">'+
      UI.ic('copy')+'<span class="bt">Copy</span></button>']);
    if(ev.claude&&ev.more)rows.push(['Claude\u2019s own note',UI.text(ev.more)]);
    if(!rows.length)return '';
    return '<dl class="hi-dl">'+rows.map(function(rw){return '<div><dt>'+E(rw[0])+'</dt><dd>'+rw[1]+'</dd></div>';}).join('')+'</dl>';}
  /* a disclosure at the end of the quiet line: its button there, what it shows under the line */
  function tg(id,key,word,body){var on=!!S.xo[key];
    return {btn:'<button type="button" class="hi-tg" aria-expanded="'+on+'" aria-controls="'+id+'" data-xo="'+E(key)+'">'+E(word)+UI.ic('right',{size:14})+'</button>',
      box:'<div class="hi-xb" id="'+id+'"'+(on?'':' hidden')+'>'+body+'</div>'};}
  /* search hits, marked in the text between the tags (never inside a tag or an entity) */
  function marks(html){var ws=words(S.q);if(!ws.length)return html;
    var re=new RegExp('('+ws.map(function(w){return E(w).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}).join('|')+')','gi');
    return html.split(/(<[^>]*>|&[#\w]+;)/).map(function(part){
      if(!part||part.charAt(0)==='<'||(part.charAt(0)==='&'&&part.charAt(part.length-1)===';'))return part;
      return part.replace(re,'<mark>$1</mark>');}).join('');}
  function rel(ev){var by=ev.by?UI.ev(ev.by):null,old=ev.supersedes?UI.ev(ev.supersedes):null,h='';
    if(by)h+='<p class="row-x hi-rel">Replaced on '+E(UI.dm(by.ts))+' by <a href="'+E(UI.href('history',by.id))+'">\u201c'+E(UI.cut(shown(by),90))+'\u201d</a></p>';
    if(old)h+='<p class="row-x hi-rel">Replaces the decision of '+E(UI.dm(old.ts))+': <a href="'+E(UI.href('history',old.id))+'">\u201c'+E(UI.cut(shown(old),90))+'\u201d</a></p>';
    return h;}
  /* one memory: the text first, then a quiet line of what it is, then the disclosures */
  function entry(ev,x,o){o=o||{};var k=UI.kind(ev),is=ev.issue?UI.issue(ev.issue):null,go=home(ev,is),id=String(ev.id||'');
    var clamp=!S.q&&!S.full[id]&&shown(ev).length>LONG,tone=k.k==='decision'?'neutral':k.tone||'neutral';
    var by=ev.by?UI.ev(ev.by):null,src=x.a?(o.inRun?UI.source(ev.src)||'added automatically':'Added automatically'+(UI.SOURCE[ev.src]?', '+UI.SOURCE[ev.src]:'')):'';
    var m='<a class="hi-go" href="'+E(go.href)+'" data-focus-key="ev:'+E(id)+'" data-tip="'+E(go.tip)+'"'+(go.self?' data-self':'')+'>'+
        (x.d?'<time datetime="'+E(x.d.toISOString())+'">'+E(UI.time(x.d))+'</time>':'Memory')+'<span class="sr"> \u00b7 '+E(go.sr)+'</span></a>'+
      '<span class="sw sw-'+E(tone)+'">'+E(ev.type==='issue'?'Problem found':k.word)+'</span>'+
      (is?'<a href="'+E(UI.href('problems',is.id))+'" data-tip="'+E(UI.cut(is.title,80))+'">Problem '+E(num(is.id))+'</a>':ev.issue?'<span>Problem '+E(num(ev.issue))+'</span>':'')+
      (k.replaced&&!by?'<span>Replaced</span>':'')+(src?'<span>'+E(src)+'</span>':'')+(ev.claude?'<span>'+E(k.tag)+'</span>':'');
    var uid=UI.uid('hi-x'),dl=details(ev),more=ev.more&&!ev.claude?tg(uid+'n',id+':n','Extra notes','<div class="hi-xn">'+marks(UI.text(ev.more,{br:true}))+'</div>'):null,
      det=dl?tg(uid+'d',id+':d','Details',dl):null;
    return '<li class="hi-e'+(k.replaced?' hi-old':'')+(o.cls||'')+'"'+(o.attrs||'')+'><span class="hi-mk">'+UI.mark(k.mark)+'</span><div class="hi-b">'+
      '<p class="hi-t'+(clamp?' hi-clamp':'')+'">'+(UI.isNew(ev.ts)?UI.newDot():'')+marks(UI.text(shown(ev),{br:true}))+'</p>'+
      (clamp?'<button type="button" class="link hi-all" aria-expanded="false">Show all</button>':'')+
      '<div class="hi-m dots">'+m+(more?'<span>'+more.btn+'</span>':'')+(det?'<span>'+det.btn+'</span>':'')+'</div>'+(more?more.box:'')+(det?det.box:'')+rel(ev)+'</div></li>';}
  /* a run of automatic entries on one day, folded into one line ("4 added automatically · Show") */
  function fold(run){var evs=UI.D.events,fid=UI.uid('hi-f'),open=false,src=dict(),ids=[],rows='';
    run.forEach(function(ix,j){var ev=evs[ix];if(S.open[ev.id])open=true;src[ev.src||'']=1;ids.push(fid+'-'+j);});
    var ks=Object.keys(src),from=ks.length===1&&MANY[ks[0]]?MANY[ks[0]]:'';
    run.forEach(function(ix,j){rows+=entry(evs[ix],M[ix],{inRun:true,cls:' hi-in-run',attrs:' id="'+ids[j]+'" data-run="'+fid+'"'+(open?'':' hidden')});});
    return '<li class="hi-fold"><span class="hi-mk">'+UI.ic('auto',{size:16})+'</span><div class="hi-b"><p class="hi-ft dots"><span class="hi-fw">'+E(UI.n(run.length))+' added automatically</span>'+
      (from?'<span>'+E(from)+'</span>':'')+'<span><button type="button" class="link hi-fb" aria-expanded="'+open+'" aria-controls="'+ids.join(' ')+'" data-run="'+fid+'">'+
      UI.ic(open?'up':'down')+'<span class="bt">'+(open?'Hide':'Show')+'</span><span class="sr"> the '+E(UI.n(run.length))+' memories added automatically</span></button></span></p></div></li>'+rows;}
  function story(r){var list=r.list,m=M,evs=UI.D.events,C=UI.D.counts||{},h='',curM=null,curD=null,prev=null,count=0,i=0,dayOpen=false,monOpen=false,anim=0;
    var folds=!S.q&&S.by!=='auto';
    function closeDay(){if(dayOpen){h+='</ol></div>';dayOpen=false;}}
    function closeMon(){closeDay();if(monOpen){h+='</section>';monOpen=false;}}
    /* nothing new for a while: the story starts with the quiet stretch */
    if(plain()&&m[list[0]].d){var nd=UI.days(UI.T0,m[list[0]].d);if(nd>=3)h+=gap(nd-1,true);}
    while(i<list.length&&count<S.limit){var ix=list[i],x=m[ix],run=[ix];
      if(folds&&x.a){var j=i+1;while(j<list.length&&m[list[j]].a&&m[list[j]].dk===x.dk){run.push(list[j]);j++;}}
      if(x.mk!==curM){closeMon();if(prev&&x.d){var dd=UI.days(prev,x.d);if(dd>=3)h+=gap(dd-1);}
        h+=monthHead(x,r.mon[x.mk]);monOpen=true;curM=x.mk;curD=null;}
      else if(x.dk!==curD&&prev&&x.d){var dd2=UI.days(prev,x.d);if(dd2>=3){closeDay();h+=gap(dd2-1);}}
      if(x.dk!==curD){closeDay();h+=dayHead(x);dayOpen=true;curD=x.dk;}
      else if(prev&&x.t&&prev.getTime()-x.t>=3*36e5)h+='<li class="hi-q"><span>'+E(UI.gap(prev.getTime()-x.t))+' quiet</span></li>';
      if(run.length>1)h+=fold(run);
      else h+=entry(evs[ix],x,first&&anim<8?{cls:' hi-r',attrs:' style="animation-delay:'+(anim++*40)+'ms"'}:null);
      count+=run.length;i+=run.length;prev=m[run[run.length-1]].d||prev;}
    closeMon();
    if(i<list.length)h+='<div class="hi-end hi-more"><span class="hi-mk"><span class="hi-node"></span></span><div class="hi-eb"><button type="button" class="btn" id="hi-more">'+UI.ic('down')+
      '<span class="bt">Show '+UI.n(Math.min(PAGE,list.length-count))+' more</span></button><span class="hi-left">Showing '+UI.n(count)+' of '+UI.n(list.length)+'</span></div></div>';
    else if((C.shown||0)<(C.events||0)){var left=C.events-C.shown;
      h+='<div class="hi-end hi-older"><span class="hi-mk"><span class="hi-node"></span></span><p class="hi-eb">'+E(UI.pl(left,'older memory','older memories')+(left===1?' is':' are')+
        ' not shown. This page carries the newest '+UI.n(C.shown)+'.')+'</p></div>';}
    else{var o0=evs.length?UI.date(evs[0].ts):null;
      h+='<div class="hi-end"><span class="hi-mk"><span class="hi-flag">'+UI.ic('flag',{size:14})+'</span></span><p class="hi-eb"><b>The story begins</b>'+(o0?' \u00b7 '+E(UI.long(o0)):'')+'</p></div>';}
    return h;}

  /* ---------- drawing and redrawing ---------- */
  function tools(){var r=run(),auto=autoAny();if(!auto&&S.by!=='any')S.by='any';
    function seg(name,label,opts,val,counts){return '<div class="hi-f"><span class="hi-fl" aria-hidden="true">'+E(label)+'</span>'+
      UI.segmented({name:name,label:label,style:'chips',value:val,options:opts.map(function(op){return {value:op[0],label:op[1],count:UI.n(counts[op[0]]||0)};})})+'</div>';}
    return '<div class="hi-tools">'+UI.searchField({id:'hi-q',label:'Search history',placeholder:'Search history',value:S.q,grow:true})+
      seg('hi-kind','Show',KINDS,S.kind,r.kc)+(auto?seg('hi-by','Recorded by',BYS,S.by,r.bc):'')+'</div>';}
  function counts(el,name,c){[].forEach.call(el.querySelectorAll('[data-seg="'+name+'"] [role=radio]'),function(b){var s=b.querySelector('.c');if(s)s.textContent=UI.n(c[b.getAttribute('data-value')]||0);});}
  function sync(el){[['hi-kind',S.kind],['hi-by',S.by]].forEach(function(g){
      [].forEach.call(el.querySelectorAll('[data-seg="'+g[0]+'"] [role=radio]'),function(b){var on=b.getAttribute('data-value')===g[1];b.setAttribute('aria-checked',String(on));b.tabIndex=on?0:-1;});});
    var q=el.querySelector('#hi-q');if(q&&q.value.trim()!==S.q)q.value=S.q;}
  function draw(el){var r=run(),total=(UI.D.events||[]).length,n=r.list.length;
    counts(el,'hi-kind',r.kc);counts(el,'hi-by',r.bc);
    /* nothing matches: the empty state says so, so the empty bars and the count step aside */
    var ch=el.querySelector('#hi-chart');if(ch){var was=!!ch.querySelector('details[open]');ch.innerHTML=n?chart(weeks(r.list)):'';ch.hidden=!n;if(was){var dt=ch.querySelector('details');if(dt)dt.open=true;}}
    var st=el.querySelector('#hi-n');if(st){st.textContent=n?(n===total?UI.pl(n,'memory','memories'):UI.n(n)+' of '+UI.pl(total,'memory','memories'))+', newest first.':'No memories match.';st.classList.toggle('sr',!n);}
    var sv=el.querySelector('#hi-story');
    sv.innerHTML=n?story(r):UI.empty({icon:'search',title:'Nothing matches these filters.',text:'Try fewer words, or another filter.',
      actions:'<button type="button" class="btn" data-hi-reset>'+UI.ic('refresh')+'<span class="bt">Show everything</span></button>'});
    sv.classList.toggle('hi-none',!n);
    if(first){first=false;setTimeout(function(){[].forEach.call(sv.querySelectorAll('.hi-r'),function(li){li.classList.remove('hi-r');li.removeAttribute('style');});},1200);}
    fit(sv);}
  /* long texts are cut at four lines; the cut (and "Show all") stays only where it hides something */
  function fit(root){var c=[].filter.call(root.querySelectorAll('.hi-clamp'),function(p){return p.getClientRects().length;});
    var loose=c.filter(function(p){return p.scrollHeight-p.clientHeight<2;});
    loose.forEach(function(p){p.classList.remove('hi-clamp');var b=p.nextElementSibling;if(b&&b.classList.contains('hi-all'))b.remove();});}
  function reset(){S.kind='all';S.by='any';S.q='';S.limit=PAGE;save();}
  /* make one memory show: filters that hide it are cleared, enough pages shown, its run unfolded */
  function prep(id){var ev=UI.ev(id);if(!ev)return false;var m=meta(),ix=ev.i!=null&&UI.D.events[ev.i]===ev?ev.i:(UI.D.events||[]).indexOf(ev),x=m[ix];if(!x)return false;
    var pk=S.kind==='all'||x.g===S.kind,pb=S.by==='any'||(S.by==='auto'?x.a:!x.a);
    if(!(pk&&pb&&(!S.q||hit(x.h,words(S.q)))))reset();
    var pos=run().list.indexOf(ix);if(pos>=S.limit)S.limit=Math.ceil((pos+1)/PAGE)*PAGE;
    S.open[ev.id]=1;return true;}
  function land(el,id){var a=el.querySelector('[data-focus-key="'+UI.cssq('ev:'+id)+'"]');if(!a||!a.getClientRects().length)return;
    var li=a.closest('.hi-e');li.scrollIntoView({block:'center'});UI.focus(a,true);
    li.classList.remove('hi-hit');void li.offsetWidth;li.classList.add('hi-hit');clearTimeout(li._hit);li._hit=setTimeout(function(){li.classList.remove('hi-hit');},2600);}
  function missing(){setTimeout(function(){UI.toast('That memory could not be found. It may have been removed.');},300);}
  function toggleRun(el,b){var id=b.getAttribute('data-run'),on=b.getAttribute('aria-expanded')!=='true',rows=el.querySelectorAll('li[data-run="'+UI.cssq(id)+'"]');
    [].forEach.call(rows,function(li){li.hidden=!on;var a=li.querySelector('.hi-go');var k=a&&a.getAttribute('data-focus-key');if(k){if(on)S.open[k.slice(3)]=1;else delete S.open[k.slice(3)];}});
    b.setAttribute('aria-expanded',String(on));b.innerHTML=UI.ic(on?'up':'down')+'<span class="bt">'+(on?'Hide':'Show')+'</span><span class="sr"> the '+UI.n(rows.length)+' memories added automatically</span>';
    if(on)fit(el.querySelector('#hi-story'));}
  /* leaving History through an entry: the address becomes #history/<id> first, so Back comes back to it */
  function leave(a){var k=a.getAttribute('data-focus-key')||'';if(k.indexOf('ev:')===0)UI.go('history',k.slice(3),{replace:true,quiet:true});}
  function wire(el){
    el.addEventListener('ui:segmented',function(ev){var d=ev.detail||{};
      if(d.name==='hi-kind')S.kind=d.value;else if(d.name==='hi-by')S.by=d.value;else return;
      S.limit=PAGE;save();draw(el);});
    var q=el.querySelector('#hi-q'),t=null;
    if(q)q.addEventListener('input',function(){clearTimeout(t);t=setTimeout(function(){var v=q.value.trim().slice(0,200);if(v===S.q)return;S.q=v;S.limit=PAGE;save();draw(el);},160);});
    el.addEventListener('click',function(ev){var tg=ev.target,b;if(!tg.closest)return;
      if((b=tg.closest('#hi-more'))){var stops='#hi-story .hi-e:not([hidden]) .hi-go, #hi-story .hi-fb',before=el.querySelectorAll(stops).length;S.limit+=PAGE;draw(el);
        var next=el.querySelectorAll(stops)[before];if(next)UI.focus(next);return;}
      if((b=tg.closest('[data-hi-reset]'))){reset();sync(el);draw(el);var on=el.querySelector('[data-seg="hi-kind"] [aria-checked=true]');if(on)on.focus();return;}
      if((b=tg.closest('[data-hi-add]'))){UI.addMemory();return;}
      if((b=tg.closest('.hi-fb'))){toggleRun(el,b);return;}
      if((b=tg.closest('.hi-tg'))){var box=document.getElementById(b.getAttribute('aria-controls')),xo=b.getAttribute('aria-expanded')!=='true',xk=b.getAttribute('data-xo');
        b.setAttribute('aria-expanded',String(xo));if(box)box.hidden=!xo;if(xo)S.xo[xk]=1;else delete S.xo[xk];return;}
      if((b=tg.closest('.hi-all'))){var p=b.previousElementSibling,open=b.getAttribute('aria-expanded')!=='true',li=b.closest('.hi-e'),a0=li&&li.querySelector('.hi-go');
        p.classList.toggle('hi-clamp',!open);b.setAttribute('aria-expanded',String(open));b.textContent=open?'Show less':'Show all';
        var k0=a0&&a0.getAttribute('data-focus-key');if(k0){if(open)S.full[k0.slice(3)]=1;else delete S.full[k0.slice(3)];}return;}
      if((b=tg.closest('.hi-copy'))){UI.copy(b.getAttribute('data-copy'),b);return;}
      if((b=tg.closest('a.hi-go'))){if(b.hasAttribute('data-self')){ev.preventDefault();var sid=(b.getAttribute('data-focus-key')||'').slice(3);
          UI.go('history',sid,{replace:true,quiet:true});land(el,sid);return;}
        leave(b);return;}
      /* any other link out of an entry (its problem, a file) also leaves the address on the entry first */
      var out=tg.closest('a');if(out){var hr=out.getAttribute('href')||'',own=out.closest('.hi-e');
        if(own&&hr.charAt(0)==='#'&&!/^#history(\/|$)/.test(hr)){var g=own.querySelector('a.hi-go');if(g)leave(g);}return;}
      if(tg.closest('button,summary,details,input,label,select,textarea'))return;
      /* a click anywhere else on an entry opens it, unless text was being selected */
      var li2=tg.closest('.hi-e');if(!li2)return;var sel=window.getSelection?String(window.getSelection()):'';if(sel)return;
      var a=li2.querySelector('a.hi-go');if(a)a.click();});}

  UI.section({id:'history',label:'History',icon:'history',hashes:['timeline'],
    /* every memory */
    count:function(D){return (D.counts||{}).events||0;},
    render:function(el,arg,route){var D=UI.D,evs=D.events||[];
      var head=UI.head({title:'History',lead:'Everything Claude remembers about this project'+(evs.length?', day by day, newest first.':'.')});
      if(!evs.length){el.innerHTML=head+UI.empty({icon:'history',title:'Nothing remembered yet.',
          text:'When you work with Claude in this project, what it learns shows up here, day by day.',
          actions:'<button type="button" class="btn" data-hi-add>'+UI.ic('plus')+'<span class="bt">Add a decision or note</span></button>'});
        wire(el);if(arg)missing();return;}
      var found=arg?prep(arg):false;if(arg)first=false;
      el.innerHTML=head+tools()+'<div class="hi-chart" id="hi-chart"></div><p class="hi-n" id="hi-n" role="status"></p><div class="hi-story" id="hi-story"></div>';
      wire(el);draw(el);
      if(arg&&!found)missing();
      if(found){var a=el.querySelector('[data-focus-key="'+UI.cssq('ev:'+arg)+'"]');if(a)a.setAttribute('data-autofocus','');
        setTimeout(function(){if(a)a.removeAttribute('data-autofocus');land(el,arg);},0);}},
    update:function(el,arg){if(!el.querySelector('#hi-story')){this.render(el,arg);return;}
      if(!arg)return;
      var kind=S.kind,by=S.by,q=S.q,limit=S.limit,a=el.querySelector('[data-focus-key="'+UI.cssq('ev:'+arg)+'"]'),hidden=a&&!a.getClientRects().length;
      if(!prep(arg)){missing();return;}
      if(kind!==S.kind||by!==S.by||q!==S.q||limit!==S.limit||!a||hidden){sync(el);draw(el);}
      land(el,arg);}});
})();
