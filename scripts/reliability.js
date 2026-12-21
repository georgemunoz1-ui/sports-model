function reliability(g,R){
 const league = g.league;
 const e = R && Object.prototype.hasOwnProperty.call(R,league) ? R[league] : null;
 const intro = '<p class="muted">Dec 20 archive · '+esc(league)+' · Preferred side with a pre-start forecast, both prices and a decisive result. Several model versions contributed. This game is excluded.</p>';
 if (!e) return intro+'<p>No qualifying history for this league. Other leagues are excluded.</p>';
 function bar(x,color) {
   if (x==null || !Number.isFinite(x)) return '—';
   return '<span style="display:inline-block;min-width:3.7em">'+pct(x)+'</span><span aria-hidden="true" style="display:inline-block;width:clamp(34px,6vw,90px);background:#acb7c744;border-radius:4px;overflow:hidden;vertical-align:middle"><span style="display:block;height:7px;background:'+color+';width:'+100*x+'%"></span></span>';
 }
 function row(title,b) {
   return '<tr><td>'+esc(title)+'</td><td>'+(b.n?b.wins+' / '+b.n:'No rows')+'</td><td>'+bar(b.mean_p,'#6286d9')+'</td><td>'+bar(b.rate,'#149c92')+'</td></tr>';
 }
 const markets = [['ML','Moneyline'],['ATS','Spread'],['OU','Total']];
 function table(rows){
   return '<div style="overflow-x:auto"><table style="width:100%;white-space:nowrap"><thead><tr><th>Group</th><th>Won / n</th><th>Mean forecast</th><th>Hit rate</th></tr></thead><tbody>'+rows+'</tbody></table></div>';
 }
 const summary=markets.map(([k,title])=>{
   const b=(e[k]||[]).find(b=>b.band==='60+');
   return b?row(title+' ≥60%',b):'';
 }).join('');
 const detail=markets.map(([k,title])=>(e[k]||[]).filter(b=>b.band!=='60+').map(b=>row(title+' '+(b.band==='70+'?'≥70%':b.band+'%'),b)).join('')).join('');
 return intro+table(summary)+'<details><summary>All confidence bands</summary>'+table(detail)+'</details><p class="muted">Each market counts games separately. The ≥60% summary combines the upper two bands. Small samples can swing sharply.</p>';
}
