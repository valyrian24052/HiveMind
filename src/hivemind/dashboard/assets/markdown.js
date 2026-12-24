/* Markdown, shared by the project pages of both views: purpose.md,
   plan.md and commit messages. The text is escaped first, so only the
   tags written here reach the page. Links show as text and images are
   never loaded. */
function inl(t){
  var codes=[];
  t=E(String(t==null?'':t).replace(/\u0000/g,'')).replace(/`([^`]+)`/g,function(_,c){codes.push('<code>'+c+'</code>');return '\u0000'+(codes.length-1)+'\u0000';});
  t=t.replace(/!?\[([^\]]*)\]\((?:[^()\s]|\([^()\s]*\))*\)/g,'$1')  /* an address may hold one pair of brackets */
    .replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>')
    .replace(/(^|[^\w])__([^_]+)__(?!\w)/g,'$1<strong>$2</strong>')  /* not inside a word: mcp__hivemind__read_across */
    .replace(/(^|[\s(])\*([^*\s][^*]*?)\*(?=[\s).,;:!?]|$)/g,'$1<em>$2</em>')
    .replace(/(^|[\s(])_([^_\s][^_]*?)_(?=[\s).,;:!?]|$)/g,'$1<em>$2</em>');
  return t.replace(/\u0000(\d+)\u0000/g,function(_,i){return codes[+i]||'';});
}
function mdTable(rows){
  var cells=rows.map(function(r){return r.trim().replace(/^\||\|$/g,'').split('|').map(function(c){return c.trim();});});
  var head=cells[0],body=cells.slice(1).filter(function(r){return !r.every(function(c){return /^:?-{2,}:?$/.test(c);});});
  return '<div class="tbl"><table><thead><tr>'+head.map(function(c){return '<th>'+inl(c)+'</th>';}).join('')+'</tr></thead><tbody>'+
    body.map(function(r){return '<tr>'+r.map(function(c){return '<td>'+inl(c)+'</td>';}).join('')+'</tr>';}).join('')+'</tbody></table></div>';
}
function md(src){
  var lines=String(src==null?'':src).replace(/\r\n?/g,'\n').split('\n'),out='',para=[],list=null,i=0,m;
  function flush(){if(para.length){out+='<p>'+inl(para.join(' '))+'</p>';para=[];}}
  function close(){if(list){out+='</'+list+'>';list=null;}}
  while(i<lines.length){
    var ln=lines[i];
    if(/^\s*(```|~~~)/.test(ln)){flush();close();var buf=[];i++;
      while(i<lines.length&&!/^\s*(```|~~~)/.test(lines[i])){buf.push(lines[i]);i++;}
      i++;out+='<pre>'+E(buf.join('\n'))+'</pre>';continue;}
    if(!ln.trim()){flush();close();i++;continue;}
    if((m=/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(ln))){flush();close();var lv=Math.min(4,m[1].length);
      out+='<h'+lv+'>'+inl(m[2])+'</h'+lv+'>';i++;continue;}
    if(/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(ln)){flush();close();out+='<hr/>';i++;continue;}
    if(/^\s*>/.test(ln)){flush();close();var qs=[];
      while(i<lines.length&&/^\s*>/.test(lines[i])){qs.push(lines[i].replace(/^\s*>\s?/,''));i++;}
      out+='<blockquote>'+inl(qs.join(' '))+'</blockquote>';continue;}
    if(/^\s*\|.*\|\s*$/.test(ln)){flush();close();var rows=[];
      while(i<lines.length&&/^\s*\|.*\|\s*$/.test(lines[i])){rows.push(lines[i]);i++;}
      out+=mdTable(rows);continue;}
    if((m=/^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(ln))){flush();var tag=/\d/.test(m[2])?'ol':'ul',num=parseInt(m[2],10);
      /* a numbered list broken by nested points carries on from its own number */
      if(list!==tag){close();out+='<'+tag+(tag==='ol'&&num>1?' start="'+num+'"':'')+'>';list=tag;}
      var pad=Math.min(4,Math.floor(m[1].length/2)),style=pad?' style="margin-left:'+(pad*18)+'px"':'',c=/^\[([ xX])\]\s+(.*)$/.exec(m[3]);
      if(c){var done=c[1]!==' ';out+='<li class="chk'+(done?' done':'')+'"'+style+'><span class="box" aria-hidden="true">'+(done?'✓':'')+
        '</span><span class="sr">'+(done?'done: ':'to do: ')+'</span>'+inl(c[2])+'</li>';}
      else out+='<li'+style+'>'+inl(m[3])+'</li>';
      i++;continue;}
    if(list&&/^\s{2,}\S/.test(ln)){out=out.replace(/<\/li>$/,' '+inl(ln.trim())+'</li>');i++;continue;}
    close();para.push(ln.trim());i++;
  }
  flush();close();return out;
}
