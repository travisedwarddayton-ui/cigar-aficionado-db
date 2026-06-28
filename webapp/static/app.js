const $ = (s, r=document) => r.querySelector(s);
const api = (u) => fetch(u).then(r => r.json());
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
function debounce(fn,ms){let t;return(...a)=>{clearTimeout(t);t=setTimeout(()=>fn(...a),ms);};}

const FACET_DEFS = [
  ["brand","Brand"],["origin","Country of Origin"],
  ["wrapper_region","Wrapper Region"],["wrapper_type","Wrapper Type"],["filler_region","Filler Region"],
];

const state = {
  view:"feed",
  feed:{items:[], cursor:null, newest:null, brand:null, loading:false, done:false, stash:[]},
  q:"", sort:"score_desc", min_score:0, filters:{}, facets:null, expanded:{},
};

/* ───────────── FEED ───────────── */
function fmtWhen(p){ return p.posted_at || (p.ingested_at ? "just ingested" : ""); }

function renderBody(text){
  const lines = String(text||"").split("\n");
  return lines.map(l => l.trim().startsWith("Quote from:")
    ? `<span class="quote">${esc(l)}</span>` : esc(l)).join("\n");
}

function aiBlock(p){
  if(p.prof_name){
    const row=(k,v)=> v?`<div class="ai-row"><span class="ai-k">${k}</span><span class="ai-v">${esc(v)}</span></div>`:"";
    const rating=[p.prof_rating,p.prof_year?"’"+String(p.prof_year).slice(2):""].filter(Boolean).join(" ");
    return `<div class="aisum">
      <div class="ai-head"><span class="ai-tag">✨ AI</span><b>${esc(p.prof_name)}</b>
        ${p.prof_rating?`<span class="ai-rating">${esc(rating)}</span>`:""}</div>
      <div class="ai-grid">
        ${row("Type",p.prof_type)}
        ${row("Wrapper",p.prof_wrapper)}
        ${row("Binder",p.prof_binder)}
        ${row("Filler",p.prof_filler)}
        ${row("Price",p.prof_price)}
      </div>
      ${p.prof_notes?`<div class="ai-notes">“${esc(p.prof_notes)}”</div>`:""}
    </div>`;
  }
  if(p.ai_summary) return `<div class="aisum"><span class="ai-tag">✨ AI</span> ${esc(p.ai_summary)}</div>`;
  return "";
}

function postCard(p, fresh){
  const brands = (p.brands||[]).filter(Boolean);
  const ctx = [p.board, p.thread, p.location].filter(Boolean).map(esc).join(" · ");
  const long = (p.text||"").length > 600;
  // product anchor: explicit Cigar field (social) shown as a tag; brand chips are filterable
  const cigarTag = p.cigar_hint ? `<span class="pchip cigar"${p.smoked_id!=null?` data-id="${p.smoked_id}"`:""} title="${p.smoked_id!=null?'matched in our database — view product':'tagged cigar'}">🚬 ${esc(p.cigar_hint)}</span>` : "";
  const brandChips = brands.map(b=>`<span class="pchip" data-brand="${esc(b)}">${esc(b)}</span>`).join("");
  const img = p.image ? `<div class="photo"><img loading="lazy" src="/media/${esc(p.image)}" alt=""></div>` : "";
  const likes = (p.likes!=null && p.likes!=="") ? `<span class="when">♥ ${esc(p.likes)}</span>` : "";
  const bodyHtml = (p.text||"").trim() ? `<div class="body${long?' clamp':''}">${renderBody(p.text)}</div>${long?`<div class="expand" data-expand>show more ▾</div>`:""}` : "";
  return `<div class="post${fresh?" fresh":""}" data-key="${esc(p.key)}">
    <div class="top">
      <span class="src ${p.source==='cigarscanner-social'?'social':''}">${p.source==='cigarscanner-social'?'social':'forum'}</span>
      <span class="who">${esc(p.author||'anon')}</span>
      ${ctx?`<span class="ctx">· ${ctx}</span>`:""}
      ${likes}
    </div>
    ${img}
    ${bodyHtml}
    <div class="foot">${cigarTag}${brandChips}<button class="cbtn" data-ctoggle="${esc(p.key)}">💬 Comment</button></div>
    ${aiBlock(p)}
    <div class="cdrop" data-cd="${esc(p.key)}" hidden></div>
  </div>`;
}

async function loadFeed(reset){
  const f = state.feed;
  if (f.loading || (f.done && !reset)) return;
  f.loading = true;
  if (reset){ f.items=[]; f.cursor=null; f.done=false; $("#feedlist").innerHTML=""; }
  $("#feedmore").textContent = "loading…";
  const p = new URLSearchParams({limit:25});
  if (f.cursor) p.set("before", f.cursor);
  if (f.brand) p.set("brand", f.brand);
  const items = await api("/api/feed?"+p);
  if (reset && items.length && !f.brand) f.newest = items[0].ingested_at;
  f.items.push(...items);
  $("#feedlist").insertAdjacentHTML("beforeend", items.map(x=>postCard(x,false)).join(""));
  if (items.length) f.cursor = items[items.length-1].ingested_at;
  if (items.length < 25) f.done = true;
  $("#feedmore").textContent = f.done ? (f.items.length?"— end of feed —":"No posts yet. The ingestion loop will fill this as the crawler reaches threads.") : "";
  f.loading = false;
}

async function pollNew(){
  const f = state.feed;
  if (state.view!=="feed" || f.brand || !f.newest) return;
  const d = await api("/api/feed/since?after="+encodeURIComponent(f.newest));
  if (d.count>0){
    f.stash = d.items;
    $("#newpill").style.display="block";
    $("#newpill").textContent = `▲ ${d.count} new post${d.count>1?'s':''}`;
  }
}
function applyNew(){
  const f = state.feed;
  if (!f.stash.length) return;
  $("#feedlist").insertAdjacentHTML("afterbegin", f.stash.map(x=>postCard(x,true)).join(""));
  f.items.unshift(...f.stash);
  f.newest = f.stash[0].ingested_at;
  f.stash = [];
  $("#newpill").style.display="none";
  window.scrollTo({top:0,behavior:"smooth"});
}

function filterFeedByBrand(brand){
  const f = state.feed; f.brand = brand;
  $("#newpill").style.display="none";
  if (brand){
    $("#feedfilter").style.display="flex";
    $("#feedfilter").innerHTML = `posts mentioning <b>${esc(brand)}</b>
      <span class="clr" data-viewcigars="${esc(brand)}">view cigars →</span>
      <span class="clr" data-clearfeed>clear ✕</span>`;
  } else { $("#feedfilter").style.display="none"; }
  loadFeed(true);
}

/* ───────────── BROWSE (product DB) ───────────── */
function qs(){
  const p=new URLSearchParams();
  if(state.q)p.set("q",state.q); if(state.sort)p.set("sort",state.sort);
  if(state.min_score)p.set("min_score",state.min_score);
  for(const[k,v]of Object.entries(state.filters))if(v)p.set(k,v);
  return p.toString();
}
function renderFacets(){
  const f=state.facets; if(!f)return;
  $("#facets").innerHTML=FACET_DEFS.map(([key,label])=>{
    const opts=f[key]||[], exp=state.expanded[key], show=exp?opts:opts.slice(0,8);
    const rows=show.map(o=>`<div class="opt ${state.filters[key]===o.name?'on':''}" data-fk="${key}" data-fv="${esc(o.name)}"><span>${esc(o.name)}</span><span class="n">${o.n}</span></div>`).join("");
    const more=opts.length>8?`<div class="more" data-exp="${key}">${exp?"− less":"+ "+(opts.length-8)+" more"}</div>`:"";
    return `<div class="facet"><h3>${label}</h3>${rows}${more}</div>`;
  }).join("");
}
async function loadGrid(){
  const d=await api("/api/cigars?"+qs());
  $("#count").textContent=d.total.toLocaleString()+" cigars";
  $("#grid").innerHTML=d.items.length?d.items.map(card).join(""):`<div class="empty">No cigars match these filters.</div>`;
  $("#activechips").innerHTML=Object.entries(state.filters).filter(([,v])=>v).map(([k,v])=>`<span class="chip-x" data-clear="${k}">${esc(v)} ✕</span>`).join("");
}
function card(c){
  const meta=[c.vitola,c.ring_gauge?c.ring_gauge+" RG":null,c.issue_date?String(c.issue_date).slice(0,4):null].filter(Boolean).join(" · ");
  return `<div class="card" data-id="${c.ca_id}">${c.score!=null?`<div class="score">${c.score}</div>`:""}<div class="nm">${esc(c.name)}</div><div class="meta">${esc(meta)}</div>${c.price_usd!=null?`<div class="price">$${c.price_usd}</div>`:""}</div>`;
}

async function openDetail(id){
  const d=await api("/api/cigar/"+id); const ing=d.ingredients;
  const chip=(v,cls)=>`<span class="chip ${cls}">${esc(v)}</span>`;
  const slot=(lbl,regs,types)=>`<div class="slot"><div class="lbl">${lbl}</div><div class="chips">${(regs||[]).map(r=>chip(r,"region")).join("")}${(types||[]).map(t=>chip(t,"leaf")).join("")}${(!regs?.length&&!types?.length)?'<span class="chip">—</span>':""}</div></div>`;
  $("#drawer").innerHTML=`<button class="close" data-close>×</button>
    <div class="marca">${d.brand?esc(d.brand.name):"—"}${d.brand&&!d.brand.curated?'<span class="honest">inferred</span>':""}</div>
    <h2>${esc(d.name)}</h2>
    <div class="sub">${[d.vitola,d.ring_gauge?d.ring_gauge+" ring gauge":null,d.price_usd!=null?"$"+d.price_usd:null,d.issue_date,d.score!=null?"CA "+d.score:null].filter(Boolean).join("  ·  ")}</div>
    <div class="sectit">Ingredients — exploded</div>
    <div class="bom">${slot("Wrapper",ing.wrapper_region,ing.wrapper_type)}${slot("Binder",ing.binder_region,ing.binder_type)}${slot("Filler",ing.filler_region,[])}${slot("Origin",ing.origin,[])}</div>
    ${d.tasting_note?`<div class="note">${esc(d.tasting_note)}</div>`:""}
    ${d.brand?`<button class="btn ghost" data-feedbrand="${esc(d.brand.name)}">See what people say about ${esc(d.brand.name)} →</button>`:""}
    <button class="btn" data-add="${d.ca_id}">＋ Add to humidor</button>
    <div class="sectit">Similar cigars <span class="honest">Qwen-4096 vector</span></div>
    ${d.similar.map(s=>`<div class="sim" data-id="${s.ca_id}"><span>${esc(s.name)}</span><span class="d">${s.score!=null?"CA "+s.score+"  ":""}·  ${(1-s.dist).toFixed(3)}</span></div>`).join("")||'<div class="sub">no neighbours</div>'}`;
  $("#drawerbg").classList.add("show"); $("#drawer").classList.add("show");
}
function closeDrawer(){ $("#drawerbg").classList.remove("show"); $("#drawer").classList.remove("show"); }

function cdrop(key){ return document.querySelector('.cdrop[data-cd="'+key+'"]'); }

function renderComments(cms){
  if(!cms.length) return '<div class="sub">No comments yet — be the first.</div>';
  return cms.map(c=>`<div class="cmt"><div class="cmt-h"><b>${esc(c.author||"me")}</b>
    <span>${esc((c.ts||"").slice(0,16).replace("T"," "))}</span></div>
    <div>${esc(c.text)}</div></div>`).join("");
}

function commentSection(key,cms){
  return `<div class="clist">${renderComments(cms)}</div>
    <div class="cbox">
      <textarea placeholder="Add a comment… (folds into this post's embedding next cycle)"></textarea>
      <button class="btn" data-comment="${esc(key)}">Comment</button>
    </div>`;
}

async function toggleComments(key){
  const box=cdrop(key); if(!box) return;
  if(box.hasAttribute("hidden")){
    if(!box.dataset.loaded){
      const d=await api("/api/comments?key="+encodeURIComponent(key));
      box.innerHTML=commentSection(key,d.comments||[]);
      box.dataset.loaded="1";
    }
    box.removeAttribute("hidden");
  } else box.setAttribute("hidden","");
}

async function submitComment(key){
  const box=cdrop(key); const ta=box.querySelector("textarea");
  const text=(ta.value||"").trim(); if(!text) return;
  const btn=box.querySelector("[data-comment]"); btn.disabled=true; btn.textContent="Saving…";
  await fetch("/api/comment",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({key,text})});
  ta.value="";
  const d=await api("/api/comments?key="+encodeURIComponent(key));
  box.querySelector(".clist").innerHTML=renderComments(d.comments||[]);
  btn.disabled=false; btn.textContent="Comment";
}

async function loadHumidor(){
  const items=await api("/api/humidor");
  $("#humcount").textContent=items.length+" in your humidor";
  $("#humgrid").innerHTML=items.length?items.map(c=>`<div class="card" data-id="${c.ca_id}">${c.score!=null?`<div class="score">${c.score}</div>`:""}<div class="nm">${esc(c.name)}</div><div class="meta">qty ${c.qty||1}${c.note?" · "+esc(c.note):""}</div><button class="btn ghost" style="margin-top:8px" data-rm="${c.ca_id}">Remove</button></div>`).join(""):`<div class="empty">Your humidor is empty.</div>`;
}

/* ───────────── view switching ───────────── */
function setView(v){
  state.view=v;
  document.querySelectorAll(".tabs button").forEach(b=>b.classList.toggle("active",b.dataset.view===v));
  for(const id of ["feedview","browseview","humidorview"]) $("#"+id).style.display = (id===v+"view")?"":"none";
  if(v==="feed" && !state.feed.items.length) loadFeed(true);
  if(v==="browse" && !state.facets){ initBrowse(); }
  if(v==="humidor") loadHumidor();
}

async function initBrowse(){ state.facets=await api("/api/facets"); renderFacets(); loadGrid(); }

/* ───────────── events ───────────── */
document.addEventListener("click", async (e)=>{
  const t=e.target;
  if(t.closest("[data-close]")||t.id==="drawerbg") return closeDrawer();
  if(t.id==="newpill") return applyNew();
  if(t.dataset.expand){ const b=t.previousElementSibling; b.classList.remove("clamp"); t.remove(); return; }
  if(t.dataset.brand){ setView("feed"); filterFeedByBrand(t.dataset.brand); return; }
  if(t.dataset.clearfeed){ filterFeedByBrand(null); return; }
  if(t.dataset.viewcigars){ closeDrawer(); state.filters={brand:t.dataset.viewcigars}; setView("browse"); renderFacets(); loadGrid(); return; }
  if(t.dataset.feedbrand){ closeDrawer(); setView("feed"); filterFeedByBrand(t.dataset.feedbrand); return; }
  // browse facet/chips
  const opt=t.closest(".opt"); if(opt){ const k=opt.dataset.fk; state.filters[k]=state.filters[k]===opt.dataset.fv?null:opt.dataset.fv; renderFacets(); loadGrid(); return; }
  if(t.dataset.exp){ state.expanded[t.dataset.exp]=!state.expanded[t.dataset.exp]; renderFacets(); return; }
  if(t.dataset.clear){ state.filters[t.dataset.clear]=null; renderFacets(); loadGrid(); return; }
  if(t.dataset.ctoggle){ return toggleComments(t.dataset.ctoggle); }
  const sim=t.closest(".sim"); if(sim) return openDetail(sim.dataset.id);
  const pc=t.closest(".pchip.cigar[data-id]"); if(pc) return openDetail(pc.dataset.id);
  // clicking a post no longer opens a drawer (comments live inline)
  if(t.dataset.comment){ return submitComment(t.dataset.comment); }
  if(t.dataset.add){ await fetch("/api/humidor",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({ca_id:+t.dataset.add})}); t.textContent="✓ Added"; t.disabled=true; return; }
  if(t.dataset.rm){ await fetch("/api/humidor/"+t.dataset.rm,{method:"DELETE"}); return loadHumidor(); }
  const card=t.closest(".card"); if(card) return openDetail(card.dataset.id);
});

$("#q").addEventListener("input",debounce(e=>{ state.q=e.target.value.trim(); if(state.view!=="browse")setView("browse"); loadGrid(); },300));
$("#sort").addEventListener("change",e=>{ state.sort=e.target.value; loadGrid(); });
$("#minscore").addEventListener("input",e=>{ state.min_score=+e.target.value; $("#minscoreval").textContent=e.target.value; loadGrid(); });
document.querySelectorAll(".tabs button").forEach(b=>b.addEventListener("click",()=>setView(b.dataset.view)));

// infinite scroll for the feed
window.addEventListener("scroll",()=>{
  if(state.view!=="feed") return;
  if(window.innerHeight+window.scrollY >= document.body.offsetHeight-600) loadFeed(false);
});
// live new-posts loop
setInterval(pollNew, 15000);

setView("feed");
