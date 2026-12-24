/* Code history (SPEC D14): the project's saved code changes (git commits), told
   for people who have never used git. The history is read when the section
   opens (UI.git: the newest 400; "Show more" adds 400, up to 4,000). A sentence
   says how many changes were saved and when; the changes follow by month and
   day: title, time, who ("With Sam Lee" for co-authors), milestones, "Current",
   the line of work when it is not the main one, and "Joined 'x' into the main
   version" for merges. A change opens in a side panel (#code/<id>, and the
   developer view's #git/<id>): its whole message, when and who, what it comes
   after and what followed it, and its ID under "Technical details". A side
   column says who saved changes, lists the milestones and explains the words.
   Everything git gives (titles, messages, names) goes through E() or md().
   Classes start with .ch-. */
(function(){
  var STEP=400,MAX=4000,V=null,MAINS=dict(),KIND=dict();
  MAINS.main=1;MAINS.master=1;
  [['feat','New feature'],['fix','Fix'],['docs','Documentation'],['perf','Speed'],['refactor','Clean-up'],['test','Tests'],['tests','Tests'],
   ['chore','Upkeep'],['style','Formatting'],['build','Build setup'],['ci','Build setup']].forEach(function(k){KIND[k[0]]=k[1];});
  /* the words of "Words used here"; `when` keeps a word to the projects that show it */
  var WORDS=[
    {icon:'commit',w:'Change',x:'One saved step in the code, with a short note on what it does.',dev:'\u201ccommit\u201d'},
    {icon:'flag',w:'Main version',x:'The agreed version of the code that the rest builds on.',dev:'\u201cmain branch\u201d or \u201cmaster\u201d'},
    {icon:'branch',w:'Line of work',x:'Changes kept apart from the main version while they are tried out.',dev:'\u201cbranch\u201d'},
    {icon:'merge',w:'Joined',x:'A line of work added into another, usually into the main version.',dev:'\u201cmerge\u201d'},
    {icon:'tag',w:'Milestone',x:'A name pinned to one change, often a release such as v1.0.',dev:'\u201ctag\u201d'},
    {icon:'monitor',w:'Current',x:'The change this computer has open now.',dev:'\u201cHEAD\u201d or \u201cchecked out\u201d'},
    {icon:'layers',w:'Shared copy',x:'A line of work as kept on a shared server, so others can get it.',dev:'\u201cremote branch\u201d',when:'remote'},
    {icon:'folder',w:'Code folder',x:'A folder whose changes are kept with their own history.',dev:'\u201crepository\u201d',when:'repos'},
    {icon:'info',w:'Change ID',x:'The code\u2019s own label for a change, under Technical details.',dev:'\u201ccommit hash\u201d'}];

  /* ---------- words ---------- */
  /* a capital for words that start with a plain word ("open shortcut"), not a command ("hm setup") */
  function cap(s){s=String(s||'');var w=(/^\S+/.exec(s)||[''])[0].replace(/[,.;:!?)]+$/,'');
    return /^[a-z][a-z-]{2,}$/.test(w)?s.charAt(0).toUpperCase()+s.slice(1):s;}
  function qt(s){return '\u2018'+s+'\u2019';}
  /* "A", "A and B", "A, B and C", "A, B and 3 others" (plain text: escape it) */
  function names(a,all){a=a.slice();if(!all&&a.length>3)a=a.slice(0,2).concat([UI.pl(a.length-2,'other')]);
    return a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];}
  /* a shared copy's line of work: "origin/feature/x" is "feature/x" */
  function strip(remote){var s=String(remote||''),k=s.indexOf('/');return k>0?s.slice(k+1):s;}
  /* "#0002", when HiveMind knows that problem, reads "Problem 2" (in html, a link to it) */
  function probs(s,html){return String(s).replace(/(^|[^&\w#])#(0\d{3})\b/g,function(m,pre,num){var it=UI.issue(num);if(!it)return m;
    return pre+(html?'<a href="'+E(UI.href('problems',it.id))+'">Problem '+(+num)+'</a>':'Problem '+(+num));});}
  /* "2 days ago", "yesterday", "on 12 Dec 2026" */
  function relWords(ts){var r=UI.rel(ts);return /ago$|^yesterday$|^just now$/.test(r)?r:'on '+r;}
  /* a line of work's name, escaped, that breaks after a "/" before it breaks at a "-"
     ("feature/" over "holiday-effects", not "feature/holiday-" over "effects") */
  function brk(s){return String(s).split(/(\s+)/).map(function(w){var p=w.split('/');if(p.length<2)return E(w);
    return p.map(function(x,i){return x||i<p.length-1?'<span class="ch-seg">'+E(x+(i<p.length-1?'/':''))+'</span>':'';}).join('<wbr>');}).join('');}
  /* a message as markdown; underscores inside a word ("mcp__hivemind__read_across") stay as
     written, where md() alone would make the middle bold */
  function mdMsg(t){return md(String(t).replace(/\uE000/g,'').replace(/([A-Za-z0-9])(_{2,})(?=[A-Za-z0-9])/g,function(m,a,u){
    return a+u.replace(/_/g,'\uE000');})).replace(/\uE000/g,'_');}
  function initials(n){var w=String(n||'?').trim().split(/\s+/);return ((w[0]||'?').charAt(0)+(w.length>1?w[1].charAt(0):'')).toUpperCase();}
  function stamp(c){var d=UI.date(c.t);return d?d.getTime():0;}
  function repoName(key){var g=(UI.D.git||[]).filter(function(x){return x.key===key;})[0];return g?g.name:key;}

  /* ---------- what git gives, read ---------- */
  /* a message's closing "Key: value" lines (Co-Authored-By, Signed-off-by …) apart from its words */
  function message(b){var paras=String(b||'').replace(/\r/g,'').replace(/\s+$/,'').split(/\n[ \t]*\n/),tr=[],co=[];
    var last=(paras[paras.length-1]||'').split('\n');
    if(paras.length&&last[0]&&last.every(function(l){return /^[A-Za-z][A-Za-z0-9-]*: \S/.test(l);})){
      tr=last.map(function(l){var i=l.indexOf(': ');return [l.slice(0,i),l.slice(i+2).trim()];});paras.pop();}
    tr.forEach(function(t){if(/^co-authored-by$/i.test(t[0])){var n=t[1].replace(/\s*<[^>]*>\s*$/,'').trim();if(n&&co.indexOf(n)<0)co.push(n);}});
    return {text:paras.join('\n\n').replace(/^\s+/,''),tr:tr,co:co};}
  /* what a merge's subject says: {from, into, rest, pr}, from "Merge branch 'x' into y", "Merge pull
     request #4 from me/x", "Merge x: words" or "Merge x (words) into y" */
  function mergeOf(s,known){var m,o={from:'',into:'',rest:'',pr:false};s=String(s||'');
    if((m=/^Merge (?:remote-tracking )?branch(?:es)? '([^']+)'(?: of \S+)?(?: into '?([^'\s]+)'?)?(.*)$/i.exec(s))){
      o.from=/remote-tracking/i.test(s)?strip(m[1]):m[1];o.into=m[2]||'';o.rest=m[3];}
    else if((m=/^Merge pull request #\d+ from [^\s\/]+\/(\S+)(.*)$/i.exec(s))){o.from=m[1];o.rest=m[2];o.pr=true;}
    else if((m=/^Merge ([^\s:'"()]+)(.*)$/.exec(s))&&(/[-\/_.\d]/.test(m[1])||MAINS[m[1]]||known[m[1]])){
      var r=m[2],k=/ into '?([^'\s]+)'?\s*$/.exec(r);o.from=m[1];if(k){o.into=k[1];r=r.slice(0,k.index);}o.rest=r;}
    o.rest=o.rest.replace(/^\s*[:\u2013\u2014-]\s*/,'').trim().replace(/^\((.*)\)$/,'$1').trim();
    return o;}
  function isMain(name,ix){return !!name&&(name===ix.mainName||MAINS[name]===1);}
  /* one change in plain words: {title, kind, join, text, tr, co, line, cur, tags, merge} */
  function about(c,ix){var s=String(c.s||''),msg=message(c.b),m;
    var f={title:s,kind:'',join:'',text:msg.text,tr:msg.tr,co:msg.co,line:ix.line[c.h],cur:false,tags:[],merge:c.p.length>1};
    c.r.forEach(function(r){if(r[0]==='head')f.cur=true;else if(r[0]==='tag')f.tags.push(r[1]);});
    if(f.merge){
      /* where it joined: what the subject says, else this change's own line (git leaves "into main" out) */
      var g=mergeOf(s,ix.known),here=f.line,into=g.into||(typeof here==='string'?here:'');
      var toMain=g.into?isMain(g.into,ix):!here,place=toMain?'the main version':qt(into);
      f.join=!g.from?'Joined another line of work into '+place:
        isMain(g.from,ix)?(toMain?'Joined the shared copy of the main version':'Joined the main version into '+place):
        'Joined '+qt(g.from)+' into '+place;
      var rest=g.rest;
      if(!rest&&g.pr){var ps=f.text.split(/\n[ \t]*\n/),first=(ps[0]||'').trim();
        if(first&&first.indexOf('\n')<0&&first.length<=120){rest=first;f.text=ps.slice(1).join('\n\n').trim();}}
      f.title=rest?cap(rest):f.join;}
    else if((m=/^(\w+)(\([^)]*\))?!?:\s*(.+)$/.exec(s))&&KIND[m[1].toLowerCase()]){f.kind=KIND[m[1].toLowerCase()];f.title=cap(m[3]);}
    else if((m=/^Revert "(.+)"\s*$/.exec(s))){f.kind='Undo';f.title='Undid \u201c'+m[1]+'\u201d';}
    f.title=probs(f.title.replace(/\*\*|`/g,'').replace(/\s+/g,' ').trim(),false)||'A change with no title';
    return f;}
  /* the history, indexed: each change by its ID, what followed it, its line of work (walked down
     first parents from each named line and from each merge's other side), who saved what */
  function index(d){var cs=(d.commits||[]).filter(function(c){return c&&c.h;}),by=dict(),kids=dict(),known=dict(),tip=dict(),headC=null;
    cs.forEach(function(c){c.p=c.p||[];c.r=c.r||[];by[c.h]=c;});
    cs.forEach(function(c){c.p.forEach(function(p){if(by[p])(kids[p]||(kids[p]=[])).push(c.h);});
      c.r.forEach(function(r){if(r[0]==='head'&&!headC)headC=c;
        if((r[0]==='head'&&r[1]!=='HEAD')||r[0]==='branch'){known[r[1]]=1;if(!tip[r[1]])tip[r[1]]=c;}});});
    cs.forEach(function(c){c.r.forEach(function(r){if(r[0]!=='remote')return;var n=strip(r[1]);known[n]=1;if(!tip[n])tip[n]=c;});});
    var mainName=tip.main?'main':tip.master?'master':(d.head&&tip[d.head]?d.head:'');
    var mainTip=mainName?tip[mainName]:(headC||cs[0]||null),line=dict();
    var ix={cs:cs,by:by,kids:kids,known:known,tip:tip,mainName:mainName,mainTip:mainTip,headC:headC,line:line,info:dict(),
      who:dict(),helped:dict(),tags:[],remote:false};
    function walk(h,name){for(var n=0;h&&by[h]&&!(h in line)&&n<=MAX;n++){line[h]=name;h=by[h].p[0];}}
    if(mainTip)walk(mainTip.h,'');
    cs.forEach(function(c){c.r.forEach(function(r){if(r[0]==='remote')ix.remote=true;if(r[0]==='tag'||r[1]==='HEAD')return;
      var n=r[0]==='remote'?strip(r[1]):r[1];if(n&&!isMain(n,ix))walk(c.h,n);});});
    cs.forEach(function(c){if(c.p.length<2)return;var from=mergeOf(c.s,known).from;
      for(var k=1;k<c.p.length;k++)walk(c.p[k],from?(isMain(from,ix)?'':from):null);});
    /* lines of work that the main version does not hold yet */
    var anc=dict(),st=mainTip?[mainTip.h]:[];
    while(st.length){var h=st.pop();if(anc[h]||!by[h])continue;anc[h]=1;by[h].p.forEach(function(p){if(!anc[p])st.push(p);});}
    ix.apart=mainTip?Object.keys(tip).filter(function(n){return !isMain(n,ix)&&!anc[tip[n].h];}):[];
    cs.forEach(function(c){var f=ix.info[c.h]=about(c,ix),a=c.a||'Someone';ix.who[a]=(ix.who[a]||0)+1;
      f.co.forEach(function(n){ix.helped[n]=(ix.helped[n]||0)+1;});f.tags.forEach(function(t){ix.tags.push({name:t,c:c});});});
    ix.authors=Object.keys(ix.who).sort(function(a,b){return ix.who[b]-ix.who[a]||(a<b?-1:1);});
    ix.sorted=cs.slice().sort(function(a,b){return stamp(b)-stamp(a);});
    return ix;}
  /* a change by its ID, or by the start of it ("4f2a9c1"), as other parts and old links write it */
  function find(h,ix){h=String(h||'').trim().toLowerCase();if(!h||!ix)return null;if(ix.by[h])return ix.by[h];
    if(!/^[0-9a-f]{4,40}$/.test(h))return null;
    for(var i=0;i<ix.cs.length;i++)if(ix.cs[i].h.indexOf(h)===0)return ix.cs[i];return null;}

  /* ---------- HTML ---------- */
  function node(f){return f.merge?'<span class="ch-node merge'+(f.cur?' cur':'')+'">'+UI.ic('merge',{size:16})+'</span>':
    '<span class="ch-node'+(f.cur?' cur':'')+'"></span>';}
  function chips(f){return (f.cur?UI.chip('accent','Current','monitor'):'')+f.tags.map(function(t){return UI.chip('honey','Milestone '+t,'tag');}).join('');}
  function hasLine(f){return typeof f.line==='string'&&f.line!=='';}
  function tag(icon,words){return '<span class="tag">'+UI.ic(icon)+'<span>'+brk(words)+'</span></span>';}
  /* title; who (and when, on narrow windows); then marks: Current, milestones, joined, line of work */
  function row(c,ix){var f=ix.info[c.h],t=UI.when(c.t,UI.time(c.t)),meta=[],ch=chips(f);
    if(f.kind)meta.push('<span>'+E(f.kind)+'</span>');
    meta.push('<span>'+E(c.a||'Someone')+'</span>');
    if(f.co.length)meta.push('<span>With '+E(names(f.co))+'</span>');
    meta.push('<span class="ch-tn">'+t+'</span>');
    if(f.merge&&f.title!==f.join)ch+=tag('merge',f.join);
    if(hasLine(f))ch+=tag('branch','Line of work: '+f.line);
    return '<li><div class="row go ch-row'+(f.cur?' ch-cur':'')+'"><span class="row-i">'+node(f)+'</span><div class="row-b">'+
      '<a class="row-t clamp" href="'+E(UI.href('code',c.h))+'" data-h="'+E(c.h)+'">'+(UI.isNew(c.t)?UI.newDot()+' ':'')+E(f.title)+'</a>'+
      '<div class="row-m ch-meta"><span class="ch-mi">'+meta.join('')+'</span></div>'+(ch?'<div class="ch-chips">'+ch+'</div>':'')+'</div>'+
      '<span class="ch-time">'+t+'</span></div></li>';}
  function monthOf(c){var d=UI.date(c.t);return d?d.getFullYear()+'-'+d.getMonth():'?';}
  /* "Friday" over "18 Dec"; "Today" over "20 Dec" */
  function dayLabel(d){if(!d)return '<span class="wd">Date not known</span>';var h=UI.dayHead(d),k=h.indexOf(' ');
    return k<0?'<span class="wd">'+E(h)+'</span> <span class="dm">'+E(UI.dm(d))+'</span>':
      '<span class="wd">'+E(h.slice(0,k))+'</span> <span class="dm">'+E(h.slice(k+1))+'</span>';}
  function listHTML(ix){var out='',mk=null,dk=null,inDay=false,inMonth=false,n=dict(),i=0;
    ix.sorted.forEach(function(c){var m=monthOf(c);n[m]=(n[m]||0)+1;});
    ix.sorted.forEach(function(c){var d=UI.date(c.t),m=monthOf(c),k=d?String(UI.day0(d).getTime()):'?';
      if(m!==mk){if(inDay)out+='</ul></div>';if(inMonth)out+='</section>';mk=m;dk=null;inDay=false;inMonth=true;i++;
        out+='<section class="ch-month" aria-labelledby="ch-m'+i+'"><div class="ch-mh"><h2 id="ch-m'+i+'">'+
          E(d?UI.MONTH[d.getMonth()]+' '+d.getFullYear():'Date not known')+'</h2><span class="c">'+E(UI.pl(n[m],'change'))+'</span></div>';}
      if(k!==dk){if(inDay)out+='</ul></div>';dk=k;inDay=true;out+='<div class="ch-day"><h3 class="ch-dh">'+dayLabel(d)+'</h3><ul class="rows ch-rows">';}
      out+=row(c,ix);});
    if(inDay)out+='</ul></div>';if(inMonth)out+='</section>';
    return '<div class="ch-list">'+out+'</div>';}
  function summaryHTML(v){var ix=v.ix,shown=ix.cs.length,total=Math.max(+v.data.total||0,shown),newest=ix.sorted[0],oldest=ix.sorted[shown-1];
    var s='<p class="sentence ch-sent"><b><span class="ch-num">'+E(UI.n(total))+'</span> '+(total===1?'change':'changes')+'</b> saved'+
      (total===1?' ':', the latest ')+UI.when(newest.t,relWords(newest.t))+'.</p>';
    var who=ix.authors,w=total>shown?'The newest '+UI.n(shown)+' were saved by '+names(who)+'.':shown===1?'Saved by '+names(who)+'.':
      (who.length===1?'All saved by ':'Saved by ')+names(who)+' since '+UI.long(oldest.t)+'.';
    var cur='';
    if(ix.headC){var hr=ix.headC.r.filter(function(r){return r[0]==='head';})[0],hn=hr?hr[1]:'HEAD';
      cur=hn==='HEAD'?' This computer has the change '+qt(ix.info[ix.headC.h].title)+' open.':
        isMain(hn,ix)?' This computer has the main version open.':' This computer has the '+qt(hn)+' line of work open.';}
    var ap=ix.apart.length===1?' '+qt(ix.apart[0])+' is not joined into the main version yet.':
      ix.apart.length>1?' '+UI.pl(ix.apart.length,'line of work','lines of work')+' are not joined into the main version yet.':'';
    s+='<p class="ch-sum">'+E(w+cur+ap)+'</p>';
    var nn=ix.cs.filter(function(c){return UI.isNew(c.t);}).length;
    if(nn)s+='<p class="honey-pill ch-new"><span class="newdot" aria-hidden="true"></span>'+E(UI.pl(nn,'change')+' saved since your last visit')+'</p>';
    return s;}
  function moreHTML(v){var shown=v.ix.cs.length,total=Math.max(+v.data.total||0,shown),oldest=v.ix.sorted[shown-1];
    if(total<=shown)return '<p class="ch-end">'+UI.ic('flag')+'<span>The code history begins \u00b7 '+E(UI.long(oldest.t))+'</span></p>';
    if(v.limit>=MAX)return '<p class="ch-end">'+UI.ic('info')+'<span>The newest '+E(UI.n(shown))+' of '+E(UI.pl(total,'change'))+' are shown. Older ones are left out here.</span></p>';
    return '<div class="ch-more"><button type="button" class="btn" data-ch-more>'+UI.ic('down')+'<span class="bt">Show '+E(UI.n(Math.min(STEP,total-shown)))+' more</span></button>'+
      '<p class="ch-mx">Showing the newest '+E(UI.n(shown))+' of '+E(UI.n(total))+'.</p></div>';}
  function asideHTML(v){var ix=v.ix,partial=(+v.data.total||0)>ix.cs.length,people=[];
    ix.authors.forEach(function(a){var hp=ix.helped[a]||0;people.push({n:a,t:UI.pl(ix.who[a],'change')+(hp?' \u00b7 helped with '+UI.n(hp)+' more':'')});});
    Object.keys(ix.helped).filter(function(a){return !ix.who[a];}).sort(function(a,b){return ix.helped[b]-ix.helped[a];})
      .forEach(function(a){people.push({n:a,t:'Helped with '+UI.pl(ix.helped[a],'change')});});
    var h='<aside class="ch-side" aria-label="About this code history"><section class="ch-blk" aria-labelledby="ch-who"><h2 id="ch-who">Who saved changes</h2>'+
      (partial?'<p class="ch-note">In the newest '+E(UI.n(ix.cs.length))+'</p>':'')+'<ul class="ch-people">'+people.slice(0,8).map(function(p){
        return '<li><span class="ch-av" aria-hidden="true">'+E(initials(p.n))+'</span><span class="ch-pw"><span class="ch-pn">'+E(p.n)+'</span><span class="ch-pc">'+E(p.t)+'</span></span></li>';}).join('')+
      (people.length>8?'<li class="ch-pmore">'+E('And '+UI.pl(people.length-8,'other'))+'</li>':'')+'</ul></section>';
    if(ix.tags.length)h+='<section class="ch-blk" aria-labelledby="ch-ms"><h2 id="ch-ms">Milestones</h2><ul class="ch-miles">'+ix.tags.slice(0,12).map(function(t){
        return '<li><button type="button" class="ch-mile" data-ch-go="'+E(t.c.h)+'">'+UI.ic('tag')+'<span class="ch-mn">'+E(t.name)+'</span><span class="ch-md">'+E(UI.short(t.c.t))+'</span></button></li>';}).join('')+
      '</ul>'+(ix.tags.length>12?'<p class="ch-note">'+E('And '+UI.pl(ix.tags.length-12,'older milestone'))+'</p>':'')+'</section>';
    var many=(UI.D.git||[]).length>1;
    h+='<section class="ch-blk ch-gw" aria-labelledby="ch-wd"><h2 id="ch-wd">Words used here</h2><dl class="ch-gl">'+WORDS.filter(function(w){
        return !w.when||(w.when==='remote'?ix.remote:many);}).map(function(w){
        return '<div><dt>'+UI.ic(w.icon)+'<span>'+E(w.w)+'</span></dt><dd>'+E(w.x)+' <span class="ch-dev">Developers say '+E(w.dev)+'.</span></dd></div>';}).join('')+'</dl></section>';
    return h+'</aside>';}
  function contentHTML(v){var ix=v.ix;
    if(!ix.cs.length)return UI.empty({icon:'code',title:'No changes saved yet.',text:'When someone saves a change to this project\u2019s code, it shows up here, newest first.'});
    return '<div class="ch-lay"><div class="ch-main">'+summaryHTML(v)+'<div class="ch-miss" id="ch-miss"></div>'+listHTML(ix)+moreHTML(v)+'</div>'+asideHTML(v)+'</div>';}
  function errorHTML(r){var text=UI.write?(r&&r.error)||'Something went wrong while it was read.':
      'This page was opened without HiveMind behind it. Open the dashboard from HiveMind again to see the code history.';
    return '<div class="ch-err" role="alert">'+UI.empty({icon:'warn',title:'The code history could not be read.',text:text,
      actions:UI.write?'<button type="button" class="btn" data-ch-retry>'+UI.ic('refresh')+'<span class="bt">Try again</span></button>':''})+'</div>';}

  /* ---------- the panel: one change ---------- */
  function relItem(h,ix,both){var c=ix.by[h];
    if(!c)return '<li><div class="ch-ri ch-gone"><span class="ch-node"></span><span class="ch-rb"><span class="ch-rt">An older change, not among those shown</span>'+
      '<span class="ch-rm">\u201cShow more\u201d at the end of the list goes further back.</span></span></div></li>';
    var f=ix.info[h],m=[E(UI.short(c.t)),E(c.a||'Someone')];
    if(hasLine(f))m.push('Line of work: '+brk(f.line));else if(both&&f.line==='')m.push('Main version');
    return '<li><button type="button" class="ch-ri" data-ch-go="'+E(h)+'">'+node(f)+'<span class="ch-rb"><span class="ch-rt">'+E(UI.cut(f.title,110))+'</span>'+
      '<span class="ch-rm">'+m.join(' \u00b7 ')+'</span></span>'+UI.ic('right')+'</button></li>';}
  function relHTML(title,hs,none,ix,note){var both=hs.some(function(h){var f=ix.info[h];return f&&hasLine(f);});
    return '<section class="ch-rel"><h3 class="ch-rh">'+E(title)+'</h3>'+(note?'<p class="ch-rn">'+E(note)+'</p>':'')+
      (hs.length?'<ul class="ch-rl">'+hs.map(function(h){return relItem(h,ix,both);}).join('')+'</ul>':'<p class="none">'+E(none)+'</p>')+'</section>';}
  function dl(term,html){return '<div><dt>'+E(term)+'</dt><dd>'+html+'</dd></div>';}
  function detailHTML(c,v){var ix=v.ix,f=ix.info[c.h],ch=chips(f),kids=ix.kids[c.h]||[],h='';
    if(ch)h+='<div class="ch-pchips">'+ch+'</div>';
    h+=f.text?'<div class="prose ch-msg">'+probs(mdMsg(f.text),true)+'</div>':'<p class="none ch-nomsg">No description: the title says it all.</p>';
    var props=[{icon:'calendar',label:'Saved',html:UI.when(c.t,UI.full(c.t))},{icon:'user',label:'By',html:E(c.a||'Someone')}];
    if(f.co.length)props.push({icon:'user',label:'With',html:E(names(f.co,true))});
    if(typeof f.line==='string')props.push({icon:'branch',label:'Line of work',html:f.line?'<span>'+brk(f.line)+'</span>':'The main version'});
    if(f.merge&&f.title!==f.join)props.push({icon:'merge',label:'Joined',html:E(f.join.replace(/^Joined /,'').replace(/^./,function(x){return x.toUpperCase();}))});
    h+='<div class="ch-props">'+UI.props(props)+'</div>';
    h+=relHTML('Comes after',c.p,'Nothing: this is the first change.',ix,f.merge?'A joining change comes after the two it joins.':'');
    h+=relHTML('Followed by',kids,hasLine(f)?'Nothing yet: it is the latest change in its line of work.':
      f.line===''?'Nothing yet: it is the latest change in the main version.':'Nothing yet.',ix,'');
    var refs=c.r.map(function(r){var w=r[0]==='head'?(r[1]==='HEAD'?'open on this computer, on no line of work':'the line of work open on this computer'):
      r[0]==='tag'?'milestone':r[0]==='remote'?'shared copy':'line of work';return '<span class="ch-ref"><code>'+E(r[1])+'</code> '+E(w)+'</span>';});
    h+='<details class="disc ch-tech"><summary>'+UI.ic('right')+'Technical details</summary><div class="disc-b"><dl class="ch-dl">'+
      dl('Change ID','<code class="ch-id">'+E(c.h)+'</code><button type="button" class="btn sm" data-ch-copy="'+E(c.h)+'" aria-label="Copy the change ID">'+
        UI.ic('copy')+'<span class="bt">Copy</span></button>')+
      dl(c.p.length>1?'Comes after (IDs)':'Comes after (ID)',c.p.length?c.p.map(function(p){return '<code>'+E(p.slice(0,12))+'</code>';}).join(' '):'None: this is the first change')+
      (refs.length?dl('Names here',refs.join('')):'')+
      (String(c.s||'')!==f.title?dl('Title as written',E(c.s)):'')+
      (f.tr.length?dl('Notes at the end of the message',f.tr.map(function(t){return E(t[0]+': '+t[1]);}).join('<br/>')):'')+
      ((UI.D.git||[]).length>1?dl('Code folder',E(repoName(v.repo))):'')+
      '</dl></div></details>';
    return h;}
  function rowLink(h){return V&&h?V.el.querySelector('a[data-h="'+UI.cssq(h)+'"]'):null;}
  /* the row of the change open in the panel stands out under it */
  function mark(h){var v=V;if(!v)return;var o=v.el.querySelector('.ch-row.on'),a=rowLink(h),r=a&&a.closest('.ch-row');
    if(o&&o!==r)o.classList.remove('on');if(r)r.classList.add('on');}
  /* open one change in the side panel (or show it in the open one); o.focusRow: the panel gives
     the focus back to that change's row (a link followed from elsewhere) */
  function show(h,o){o=o||{};var v=V,c=v&&find(h,v.ix);if(!c)return false;var f=v.ix.info[c.h],fresh=!(UI._panel&&UI._panel.el.open);
    if(fresh){var a=o.focusRow&&rowLink(c.h);if(a)UI.focus(a);v.first=c.h;}
    v.open=c.h;mark(c.h);
    UI.go('code',c.h,{replace:true,quiet:true});
    UI.panel({eyebrow:f.merge?'Lines of work joined':'Saved change',icon:'code',title:f.title,html:detailHTML(c,v),onOpen:wire,onClose:closed});
    return true;}
  function wire(ctl){var d=ctl.el;if(d._ch)return;d._ch=1;
    d.addEventListener('click',function(ev){var t=ev.target,b;if(!t.closest)return;
      if((b=t.closest('[data-ch-go]'))){ev.preventDefault();show(b.getAttribute('data-ch-go'));return;}
      if((b=t.closest('[data-ch-copy]'))){UI.copy(b.getAttribute('data-ch-copy'),b);return;}
      /* a link to another section ("Problem 2"): close first, then the address moves on */
      if((b=t.closest('a[href^="#"]'))&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey)ctl.close();});}
  function closed(){var v=V,h=v&&v.open;if(!v)return;v.open=null;mark(null);
    if(UI.route&&UI.route.id==='code'&&/^#(code|git)(\/|$)/i.test(location.hash))UI.go('code','',{replace:true,quiet:true});
    /* moved to another change inside the panel: the focus goes to that change's row */
    if(h&&h!==v.first&&UI.route&&UI.route.id==='code'){var a=rowLink(h);if(a)UI.focus(a);}}
  /* a change named in the address: open it, or say it is not among those shown */
  function openArg(arg){var v=V;if(!v||!v.ix)return;var c=find(arg,v.ix),box=v.el.querySelector('#ch-miss');
    if(c){v.pend=null;if(box)box.innerHTML='';show(c.h,{focusRow:true});return;}
    v.pend=arg;if(!box)return;var more=(+v.data.total||0)>v.ix.cs.length&&v.limit<MAX;
    box.innerHTML='<div class="callout accent" role="status">'+UI.ic('info')+'<p class="callout-t">The change you followed a link to is not among the '+
      E(UI.n(v.ix.cs.length))+' shown.</p><p class="callout-x">'+(more?'It may be older: \u201cShow more\u201d at the end of the list goes further back.':
      'It may come from a line of work that is no longer kept, or from another copy of this project.')+'</p></div>';}

  /* ---------- reading and drawing ---------- */
  function body(html,rise){var v=V;v.out.innerHTML=html;if(rise&&v.out.firstElementChild&&!UI.reduced())v.out.firstElementChild.classList.add('rise');}
  function paint(r,keep){var v=V;
    if(!r||!r.ok){v.data=null;v.ix=null;body(errorHTML(r),false);return;}
    v.data=r;v.ix=index(r);
    var repos=UI.D.git||[];if(repos[0]&&v.repo===repos[0].key)UI.setCount('code',UI.n(r.total!=null?r.total:v.ix.cs.length));
    body(contentHTML(v),!keep);
    if(!keep){var num=v.out.querySelector('.ch-num');if(num)UI.countUp(num,'code:'+UI.D.id+':'+v.repo);}}
  function start(fresh){var v=V,t=++v.token;v.data=null;v.ix=null;
    /* the button that asked ("Try again") goes with the old content: the focus waits on the title */
    if(v.out.contains(document.activeElement))UI.focus(v.el.querySelector('h1'),true);
    body(UI.loading('Reading the code history\u2026'),false);
    function done(r){if(v!==V||t!==v.token)return;paint(r,false);UI.refocus();if(v.pend&&v.ix)openArg(v.pend);}
    UI.git({repo:v.repo,limit:v.limit,fresh:!!fresh}).then(done,function(){done({ok:false});});}
  function more(btn){var v=V;if(!v||!v.data||btn.getAttribute('aria-disabled')==='true')return;
    var lim=Math.min(MAX,v.limit+STEP),t=v.token,before=dict(),shown=v.ix.cs.length;v.ix.cs.forEach(function(c){before[c.h]=1;});
    btn.classList.add('busy');btn.setAttribute('aria-disabled','true');
    function done(r){if(v!==V||t!==v.token)return;
      /* UI.git keeps what it read, a failure too: the next try reads afresh */
      if(!r||!r.ok){v.failed=lim;btn.classList.remove('busy');btn.removeAttribute('aria-disabled');
        UI.toast('More of the code history could not be read. '+((r&&r.error)||'Try again in a moment.'),{error:true});return;}
      v.failed=0;v.limit=lim;paint(r,true);
      var first=null;v.ix.sorted.some(function(c){if(!before[c.h]){first=c;return true;}return false;});
      var live=v.el.querySelector('#ch-live');if(live)live.textContent=UI.pl(v.ix.cs.length-shown,'more change')+' shown.';
      var a=first&&rowLink(first.h);
      if(a)UI.focus(a);else UI.focus(v.el.querySelector('[data-ch-more]')||v.el.querySelector('h1'),true);
      if(v.pend)openArg(v.pend);}
    UI.git({repo:v.repo,limit:lim,fresh:v.failed===lim}).then(done,function(){done({ok:false});});}
  function render(el,arg){var repos=UI.D.git||[];
    V={el:el,repo:(repos[0]&&repos[0].key)||'',limit:STEP,data:null,ix:null,pend:arg||null,open:null,first:null,token:0};
    var pick=repos.length>1?'<div class="ch-pick"><span class="ch-pick-l" aria-hidden="true">Code folder</span>'+UI.segmented({name:'ch-repo',label:'Code folder',style:'chips',
      options:repos.map(function(g){return {value:g.key,label:g.name};}),value:V.repo})+'</div>':'';
    el.innerHTML=UI.head({title:'Code history',lead:'Every change saved to this project\u2019s code, newest first. HiveMind only reads it.',actions:pick})+
      '<p class="sr" role="status" id="ch-live"></p><div class="ch-out"></div>';
    V.out=el.querySelector('.ch-out');
    el.addEventListener('click',function(ev){var t=ev.target,b;if(!t.closest)return;
      if((b=t.closest('a[data-h]'))&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey&&!ev.altKey&&ev.button===0){ev.preventDefault();show(b.getAttribute('data-h'));return;}
      if((b=t.closest('[data-ch-go]'))){show(b.getAttribute('data-ch-go'));return;}
      if((b=t.closest('[data-ch-more]'))){more(b);return;}
      if(t.closest('[data-ch-retry]'))start(true);});
    el.addEventListener('ui:segmented',function(ev){var dt=ev.detail||{};if(dt.name!=='ch-repo'||!V||V.el!==el)return;V.repo=dt.value;V.limit=STEP;V.failed=0;start(false);});
    start(false);}
  /* leaving the section (the browser's Back) with a change open closes its panel */
  UI.listen('route',function(r){if(!r||r.id==='code'||!V)return;var v=V;V=null;
    if(v.open&&UI._panel&&UI._panel.el.open){UI._panel.close();
      setTimeout(function(){var t=document.querySelector('#app h1');if(t&&!document.querySelector('dialog[open]'))UI.focus(t,true);},60);}});

  UI.section({id:'code',label:'Code history',icon:'code',hashes:['git'],
    /* only when the project has a git repository */
    when:function(D){return !!(D.git&&D.git.length);},
    /* the count comes after the code history has been read, in the background */
    load:function(){return UI.git().then(function(r){return r&&r.ok?(r.total!=null?r.total:(r.commits||[]).length):'';});},
    render:render,
    update:function(el,arg){var v=V;if(!v||v.el!==el){render(el,arg);return;}
      if(arg){var c=find(arg,v.ix);if(c&&c.h===v.open)return;if(v.ix)openArg(arg);else v.pend=arg;}
      else{v.pend=null;var box=el.querySelector('#ch-miss');if(box)box.innerHTML='';if(v.open&&UI._panel&&UI._panel.el.open)UI._panel.close();}}});
})();
