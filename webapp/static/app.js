const $ = (s, r=document) => r.querySelector(s);
const api = (u) => fetch(u).then(r => r.json());
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
function debounce(fn,ms){let t;return(...a)=>{clearTimeout(t);t=setTimeout(()=>fn(...a),ms);};}

const FACET_DEFS = [
  ["brand","Brand"],["origin","Origin"],["wrapper","Wrapper"],
  ["strength","Strength"],["vitola","Vitola"],
];

const state = {
  view:"feed",
  feed:{items:[], cursor:null, newest:null, brand:null, loading:false, done:false, stash:[]},
  q:"", sort:"rating", min_score:0, filters:{}, facets:null, expanded:{},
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
  const murl=(f)=> (p.source==='user'?'/uploads/':'/media/')+encodeURIComponent(f);
  let img="";
  if(p.media_type==='video' && p.video){
    img=`<div class="photo"><video controls preload="metadata"${p.poster?` poster="${murl(p.poster)}"`:""} src="${murl(p.video)}"></video></div>`;
  } else if(p.image){
    img=`<div class="photo"><img loading="lazy" src="${murl(p.image)}" alt=""></div>`;
  }
  const likes = (p.likes!=null && p.likes!=="") ? `<span class="when">♥ ${esc(p.likes)}</span>` : "";
  const bodyHtml = (p.text||"").trim() ? `<div class="body${long?' clamp':''}">${renderBody(p.text)}</div>${long?`<div class="expand" data-expand>show more ▾</div>`:""}` : "";
  return `<div class="post${fresh?" fresh":""}" data-key="${esc(p.key)}">
    <div class="top">
      <span class="src ${p.source==='cigarscanner-social'?'social':p.source==='user'?'mine':''}">${p.source==='cigarscanner-social'?'social':p.source==='user'?'you':'forum'}</span>
      <span class="who">${esc(p.author||'anon')}</span>
      ${ctx?`<span class="ctx">· ${ctx}</span>`:""}
      ${p.liked?`<span class="likedbadge">♥ saved</span>`:""}
      ${likes}
    </div>
    ${img}
    ${bodyHtml}
    <div class="foot">${cigarTag}${brandChips}<button class="cbtn" data-ctoggle="${esc(p.key)}">💬 Comment</button></div>
    ${aiBlock(p)}
    <div class="cdrop" data-cd="${esc(p.key)}" hidden></div>
  </div>`;
}

// Visual product feed — only cigars with an image + a vLLM-refined caption,
// straight from the cigarscanner master catalog.
function csPostCard(c){
  const murl = (c.source==='user'?'/uploads/':'/media/')+encodeURIComponent(c.image||"");
  const flav=(c.flavors||[]).map(x=>`<span class="pchip">${esc(x)}</span>`).join("");
  // RICH technical facts pulled from the taxonomy (not a caption)
  const facts=[c.brand,c.origin,c.strength,c.wrapper,c.vitola,
               c.ring_gauge?c.ring_gauge+" RG":null].filter(Boolean)
              .map(esc).join(" · ");
  const ratings=[
    (c.rating&&c.rating>0)?`★ ${esc(c.rating)}${c.rating_count?` (${esc(c.rating_count)})`:""}`:"",
    c.ca_score?`<span class="ca">CA ${esc(c.ca_score)}</span>`:"",
    c.price!=null?`$${esc(c.price)}`:"",
  ].filter(Boolean).join("  ·  ");
  return `<div class="post cs" data-csid="${c.id}" data-key="cs:${c.id}">
    <div class="top"><span class="src social">smoked</span>
      <span class="who">${esc(c.author||'someone')}</span>
      ${c.nposts>1?`<span class="when">+${c.nposts-1} more posted this</span>`:""}</div>
    ${(c.image||c.product_img)?`<div class="photo"><img loading="lazy" src="${c.image?murl:c.product_img}" alt=""></div>`:""}
    <div class="csprod">
      <div class="csprodtext">
        <div class="csname serif">${esc(c.name)}</div>
        <div class="csfacts">${facts}</div>
        ${ratings?`<div class="csrate">${ratings}</div>`:""}
      </div>
    </div>
    ${(c.text||"").trim()?`<div class="body">${esc(c.text)}</div>`:""}
    <div class="foot">${flav}</div>
  </div>`;
}

async function loadFeed(reset){
  const f = state.feed;
  if (f.loading || (f.done && !reset)) return;
  f.loading = true;
  if (reset){ f.items=[]; f.offset=0; f.done=false; $("#feedlist").innerHTML=""; }
  $("#feedmore").textContent = "loading…";
  const d = await api("/api/cs/feed?offset="+(f.offset||0)+"&limit=20");
  const items = d.items || [];
  f.items.push(...items);
  $("#feedlist").insertAdjacentHTML("beforeend", items.map(csPostCard).join(""));
  f.offset = (f.offset||0) + items.length;
  if (items.length < 20) f.done = true;
  $("#feedmore").textContent = f.done
    ? (f.items.length ? "— end of feed —"
       : "No vision-captioned cigars yet — the vLLM pass is still running.")
    : "";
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
  const d=await api("/api/cs/browse?"+qs());
  $("#count").textContent=(d.total||0).toLocaleString()+" cigars";
  $("#grid").innerHTML=d.items.length?d.items.map(csCard).join(""):`<div class="empty">No cigars match these filters.</div>`;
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
    <div class="sectit">Similar cigars</div>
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
  const d=await api("/api/cs/humidor");
  $("#humcount").textContent=(d.count||0)+" in your humidor";
  $("#humgrid").innerHTML=d.items.length
    ? d.items.map(c=>csCard(c,`<button class="btn ghost" style="margin:8px" data-csrm="${c.id}">Remove</button>`)).join("")
    : `<div class="empty">Your humidor is empty. Add cigars from any detail page.</div>`;
}

/* ───────────── view switching ───────────── */
function setView(v){
  state.view=v;
  document.querySelectorAll(".tabs button").forEach(b=>b.classList.toggle("active",b.dataset.view===v));
  for(const id of ["feedview","browseview","flavorsview","humidorview"]) $("#"+id).style.display = (id===v+"view")?"":"none";
  if(v==="feed" && !state.feed.items.length) loadFeed(true);
  if(v==="browse" && !state.facets){ initBrowse(); }
  if(v==="flavors" && !state.wheelLoaded) loadWheel();
  if(v==="humidor") loadHumidor();
}

async function initBrowse(){ state.facets=await api("/api/cs/facets"); renderFacets(); loadGrid(); }

/* ───────────── FLAVORS (cigarscanner taxonomy graph) ───────────── */
async function loadWheel(){
  state.wheelLoaded=true;
  const d=await api("/api/cs/flavorwheel");
  $("#wheel").innerHTML=d.families.map(f=>`
    <div class="fam" style="--fc:${f.color}">
      <button class="fam-h" data-family="${esc(f.family)}">${esc(f.family)}<span class="fam-all">view all ›</span></button>
      <div class="fam-notes">${f.notes.map(n=>
        `<button class="fnote" data-flavor="${esc(n.name)}">${esc(n.name)}<span class="fn-n">${n.n}</span></button>`
      ).join("")}</div>
    </div>`).join("");
}
async function selectFamily(fam){
  document.querySelectorAll(".fnote").forEach(b=>b.classList.remove("on"));
  document.querySelectorAll(".fam-h").forEach(b=>b.classList.toggle("on",b.dataset.family===fam));
  $("#flavresult").innerHTML=`<div class="sub" style="padding:8px 2px">loading “${esc(fam)}” cigars…</div>`;
  const d=await api("/api/cs/flavorfamily?family="+encodeURIComponent(fam));
  $("#flavresult").innerHTML=`<div class="count">${d.count} cigars in “${esc(fam)}”</div>
    <div class="grid">${d.items.map(csCard).join("")}</div>`;
}
async function selectFlavor(note){
  document.querySelectorAll(".fnote").forEach(b=>b.classList.toggle("on",b.dataset.flavor===note));
  $("#flavresult").innerHTML=`<div class="sub" style="padding:8px 2px">loading “${esc(note)}” cigars…</div>`;
  const d=await api("/api/cs/flavor/"+encodeURIComponent(note));
  $("#flavresult").innerHTML=`<div class="count">${d.count} cigars tasting of “${esc(note)}”</div>
    <div class="grid">${d.items.map(csCard).join("")}</div>`;
}
function csCard(c, extra=""){
  const img=c.img?`<div class="cs-thumb"><img loading="lazy" src="${c.img}" alt=""></div>`
                  :`<div class="cs-thumb noimg">🚬</div>`;
  const meta=[c.brand,c.strength].filter(Boolean).map(esc).join(" · ");
  return `<div class="card cs" data-csid="${c.id}">${img}<div class="nm">${esc(c.name)}</div>
    <div class="meta">${meta}</div>${extra}</div>`;
}

// generic spider chart for arbitrary axes (community-sentiment radar: 6 review aspects, 0-100)
function spiderSVG(items, color){
  const AX=items.map(i=>i.axis); const N=AX.length; if(!N) return "";
  const map=Object.fromEntries(items.map(i=>[i.axis,i.value/100]));
  const cx=120,cy=108,R=74,col=color||"#c9a35a";
  const pt=(i,r)=>{const a=-Math.PI/2+i*2*Math.PI/N;return[cx+r*Math.cos(a),cy+r*Math.sin(a)];};
  let rings="";for(const f of [0.34,0.67,1]){rings+=`<polygon class="rk" points="${AX.map((_,i)=>pt(i,R*f).join(",")).join(" ")}"/>`;}
  const spokes=AX.map((_,i)=>{const[x,y]=pt(i,R);return`<line class="rk" x1="${cx}" y1="${cy}" x2="${x}" y2="${y}"/>`;}).join("");
  const val=a=>Math.max(0.12,map[a]||0.12);
  const poly=AX.map((a,i)=>pt(i,R*val(a)).join(",")).join(" ");
  const dots=AX.map((a,i)=>{const[x,y]=pt(i,R*val(a));return`<circle cx="${x}" cy="${y}" r="3.4" fill="${col}"/>`;}).join("");
  const labels=AX.map((a,i)=>{const[x,y]=pt(i,R+13);return`<text x="${x}" y="${y}" class="rl" fill="#9a8053" text-anchor="${x<cx-6?'end':x>cx+6?'start':'middle'}">${a}</text>`;}).join("");
  return `<svg viewBox="-26 0 292 214" class="radar"><style>.rfill2{fill:${col}22;stroke:${col};stroke-width:2}</style>${rings}${spokes}<polygon class="rfill2" points="${poly}"/>${dots}${labels}</svg>`;
}
function radarSVG(radar){
  // 7 flavor families on fixed axes -> spider chart
  const AX=["Sweet/Dessert","Nutty","Spice","Earth/Wood","Coffee/Roast","Floral/Citrus","Barrel"];
  const map=Object.fromEntries((radar||[]).map(r=>[r.family,r]));
  const cx=120,cy=108,R=74,N=AX.length;
  const pt=(i,r)=>{const a=-Math.PI/2+i*2*Math.PI/N;return[cx+r*Math.cos(a),cy+r*Math.sin(a)];};
  let rings="";
  for(const f of [0.34,0.67,1]){rings+=`<polygon class="rk" points="${AX.map((_,i)=>pt(i,R*f).join(",")).join(" ")}"/>`;}
  const spokes=AX.map((_,i)=>{const[x,y]=pt(i,R);return`<line class="rk" x1="${cx}" y1="${cy}" x2="${x}" y2="${y}"/>`;}).join("");
  // small floor so the shape always reads (never collapses to a spike at center)
  const val=f=>map[f]?Math.max(0.18,map[f].value):0.08;
  const poly=AX.map((f,i)=>pt(i,R*val(f)).join(",")).join(" ");
  const labels=AX.map((f,i)=>{const[x,y]=pt(i,R+13);const c=map[f]?map[f].color:"#6b5b44";
    return`<text x="${x}" y="${y}" class="rl" fill="${map[f]?c:'#6b5b44'}" text-anchor="${x<cx-6?'end':x>cx+6?'start':'middle'}">${f.split('/')[0]}</text>`;}).join("");
  const dots=AX.map((f,i)=>{if(!map[f])return"";const[x,y]=pt(i,R*Math.max(0.18,map[f].value));
    return`<circle cx="${x}" cy="${y}" r="3.4" fill="${map[f].color}"/>`;}).join("");
  return `<svg viewBox="-26 0 292 214" class="radar">${rings}${spokes}
    <polygon class="rfill" points="${poly}"/>${dots}${labels}</svg>`;
}

async function openCsDetail(pid){
  $("#drawer").innerHTML=`<div class="sub" style="padding:30px">loading…</div>`;
  $("#drawerbg").classList.add("show"); $("#drawer").classList.add("show");
  const d=await api("/api/cs/cigar/"+pid);
  const chip=(v,cls)=> v?`<span class="chip ${cls||''}">${esc(v)}</span>`:"";
  const hero=(d.images&&d.images.length)
    ? `<div class="cs-gallery">${d.images.map(im=>`<img loading="lazy" src="${im.url}" alt="">`).join("")}</div>`
    : "";
  const sub=[d.vitola,d.ring_gauge?d.ring_gauge+" ring":null,d.price!=null?"$"+d.price:null,
             d.rating!=null&&d.rating>0?"★ "+d.rating:null,d.ca_rating?"CA "+d.ca_rating:null].filter(Boolean).join("  ·  ");
  const top=(d.flavors||[]).slice(0,8).map(f=>`<span class="chip leaf" title="${esc(f.family)} · weight ${(f.weight||0).toFixed(2)}">${esc(f.note)}</span>`).join("");
  $("#drawer").innerHTML=`<button class="close" data-close>×</button>
    <div class="marca">${esc(d.brand||"—")}</div>
    <h2>${esc(d.name)}</h2>
    <div class="sub">${sub}</div>
    <button class="btn ${d.in_humidor?'ghost':''}" data-cshum="${d.id}" data-in="${d.in_humidor?1:0}">${d.in_humidor?'✓ In humidor — remove':'＋ Add to humidor'}</button>
    ${hero}
    ${d.radar&&d.radar.length?`<div class="sectit">Flavor profile <span class="honest">community tasting notes</span></div>
      <div class="radarwrap">${radarSVG(d.radar)}</div>`:""}
    ${top?`<div class="chips" style="margin:4px 0 8px">${top}</div>`:""}
    <div class="sectit">Taxonomy</div>
    <div class="bom">
      <div class="slot"><div class="lbl">Origin</div><div class="chips">${chip(d.origin,"region")||'<span class="chip">—</span>'}</div></div>
      <div class="slot"><div class="lbl">Wrapper</div><div class="chips">${chip(d.wrapper,"leaf")||'<span class="chip">—</span>'}</div></div>
      <div class="slot"><div class="lbl">Shade</div><div class="chips">${chip(d.shade)||'<span class="chip">—</span>'}</div></div>
      <div class="slot"><div class="lbl">Strength</div><div class="chips">${chip(d.strength)||'<span class="chip">—</span>'}</div></div>
    </div>
    ${d.vision?`<div class="sectit">Seen in photos${d.vision.photo_verified?' <span class="verified">📷 band verified</span>':''}</div>
      <div class="chips">${[].concat(
        (d.vision.types||[]).map(x=>`<span class="chip">${esc(x)}</span>`),
        (d.vision.colors||[]).map(x=>`<span class="chip region">${esc(x)} band</span>`),
        (d.vision.motifs||[]).map(x=>`<span class="chip leaf">${esc(x)}</span>`)
      ).join("")||'<span class="chip">—</span>'}</div>`:""}
    ${d.analytics?`<div class="sectit">Community Sentiment <span class="honest">${(d.analytics.n_comments||0).toLocaleString()} reviews</span></div>
      <div class="radarwrap">${spiderSVG(d.analytics.radar,"#b9863f")}</div>
      <div class="csentline"><span class="bigscore">${esc(d.analytics.overall)}</span><span class="sub">/100 overall</span></div>
      ${d.analytics.consensus?`<div class="consensus">${esc(d.analytics.consensus)}</div>`:""}`:""}
    ${(d.commentary&&d.commentary.themes&&d.commentary.themes.length)?`<div class="sectit">Cigars Daily themes <span class="honest">${esc(d.commentary.n_videos||0)} videos · YouTube</span></div>
      <div class="chips" style="margin:2px 0 8px">${d.commentary.themes.map(t=>`<span class="chip leaf" title="${esc(t.summary||'')}">${esc(t.label||'')}${t.n?` ·${t.n}`:''}</span>`).join("")}</div>`:""}
    <div class="sectit">Similar cigars</div>
    <div class="simrow">${(d.similar||[]).map(s=>`
      <div class="simc" data-csid="${s.id}">
        ${s.img?`<img loading="lazy" src="${s.img}" alt="">`:`<div class="noimg">🚬</div>`}
        <div class="simnm">${esc(s.name)}</div>
        <div class="d">${(1-s.dist).toFixed(3)}</div>
      </div>`).join("")||'<div class="sub">no neighbours</div>'}</div>`;
}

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
  const famh=t.closest("[data-family]"); if(famh){ return selectFamily(famh.dataset.family); }
  if(t.dataset.flavor){ return selectFlavor(t.dataset.flavor); }
  if(t.dataset.csrm){ await fetch("/api/cs/humidor/"+t.dataset.csrm,{method:"DELETE"}); return loadHumidor(); }
  if(t.dataset.cshum){ const id=t.dataset.cshum, inh=t.dataset.in==="1";
    if(inh) await fetch("/api/cs/humidor/"+id,{method:"DELETE"});
    else await fetch("/api/cs/humidor",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({id:+id})});
    t.dataset.in=inh?"0":"1"; t.classList.toggle("ghost",!inh);
    t.textContent=inh?"＋ Add to humidor":"✓ In humidor — remove"; return; }
  const csc=t.closest("[data-csid]"); if(csc) return openCsDetail(csc.dataset.csid);
  const sim=t.closest(".sim"); if(sim) return openDetail(sim.dataset.id);
  const pc=t.closest(".pchip.cigar[data-id]"); if(pc) return openDetail(pc.dataset.id);
  // clicking a post no longer opens a drawer (comments live inline)
  if(t.dataset.comment){ return submitComment(t.dataset.comment); }
  if(t.dataset.add){ await fetch("/api/humidor",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({ca_id:+t.dataset.add})}); t.textContent="✓ Added"; t.disabled=true; return; }
  if(t.dataset.rm){ await fetch("/api/humidor/"+t.dataset.rm,{method:"DELETE"}); return loadHumidor(); }
  const card=t.closest(".card"); if(card) return openDetail(card.dataset.id);
});

const _sr=$("#searchresults");
function hideSearch(){ _sr.style.display="none"; _sr.innerHTML=""; }
$("#q").addEventListener("input",debounce(async e=>{
  const q=e.target.value.trim();
  if(q.length<2){ hideSearch(); return; }
  let d; try{ d=await api("/api/search?q="+encodeURIComponent(q)); }catch(_){ return; }
  if(!d.items||!d.items.length){ _sr.innerHTML=`<div class="sr-empty">No cigars match “${esc(q)}”.</div>`; _sr.style.display="block"; return; }
  _sr.innerHTML=`${d.semantic?'<div class="sr-mode">semantic + name match</div>':'<div class="sr-mode">name match</div>'}`+
    d.items.map(c=>`<div class="sr-item" data-csid="${c.id}">
      ${c.img?`<img loading="lazy" src="${c.img}" alt="">`:`<div class="sr-noimg">🚬</div>`}
      <div class="sr-txt"><div class="sr-name">${esc(c.name)}</div>
        <div class="sr-meta">${[c.brand,c.ca_score?'CA '+c.ca_score:'',c.sentiment?'♥ '+c.sentiment:''].filter(Boolean).map(esc).join(' · ')}</div></div>
    </div>`).join("");
  _sr.style.display="block";
},300));
$("#q").addEventListener("keydown",e=>{ if(e.key==="Escape"){ e.target.value=""; hideSearch(); }});
document.addEventListener("click",e=>{ if(!e.target.closest(".search")) hideSearch(); });
// clicking a result uses the global [data-csid] handler (openCsDetail); just close the dropdown after
_sr.addEventListener("click",()=>{ setTimeout(hideSearch,30); $("#q").value=""; });
$("#sort").addEventListener("change",e=>{ state.sort=e.target.value; loadGrid(); });
document.querySelectorAll(".tabs button").forEach(b=>b.addEventListener("click",()=>{ if(b.dataset.view) setView(b.dataset.view); }));

// infinite scroll for the feed
window.addEventListener("scroll",()=>{
  if(state.view!=="feed") return;
  if(window.innerHeight+window.scrollY >= document.body.offsetHeight-600) loadFeed(false);
});
// live new-posts loop
setInterval(pollNew, 15000);

/* ─────────── composer (create post: upload / record) ─────────── */
const composer={file:null,stream:null,recorder:null,chunks:[]};
function openComposer(){ $("#composerbg").classList.add("show"); $("#composer").classList.add("show"); }
function closeComposer(){
  stopCam(); composer.file=null;
  $("#composerbg").classList.remove("show"); $("#composer").classList.remove("show");
  $("#cap").value=""; $("#preview").innerHTML=""; $("#postBtn").disabled=true;
}
function setMedia(file){
  composer.file=file; $("#postBtn").disabled=!file;
  const url=URL.createObjectURL(file);
  $("#preview").innerHTML = file.type.startsWith("video")
    ? `<video src="${url}" controls></video>` : `<img src="${url}">`;
}
function stopCam(){
  if(composer.stream){ composer.stream.getTracks().forEach(t=>t.stop()); composer.stream=null; }
  $("#recArea").style.display="none";
}
async function startCam(){
  try{
    composer.stream=await navigator.mediaDevices.getUserMedia({video:true,audio:true});
    $("#livecam").srcObject=composer.stream;
    $("#recArea").style.display="block";
    $("#recToggle").textContent="● Start recording"; $("#recToggle").classList.remove("rec");
  }catch(e){ alert("Camera/mic unavailable: "+e.message); }
}
function toggleRecord(){
  if(!composer.stream) return;
  const t=$("#recToggle");
  if(composer.recorder && composer.recorder.state==="recording"){ composer.recorder.stop(); return; }
  composer.chunks=[];
  const mime = MediaRecorder.isTypeSupported("video/webm") ? "video/webm" : "";
  const rec=new MediaRecorder(composer.stream, mime?{mimeType:mime}:undefined);
  composer.recorder=rec;
  rec.ondataavailable=e=>{ if(e.data && e.data.size) composer.chunks.push(e.data); };
  rec.onstop=()=>{ const blob=new Blob(composer.chunks,{type:"video/webm"});
    stopCam(); setMedia(new File([blob],"recording.webm",{type:"video/webm"})); };
  rec.start();
  t.textContent="■ Stop"; t.classList.add("rec");
}
async function submitPost(){
  if(!composer.file) return;
  const btn=$("#postBtn"); btn.disabled=true; btn.textContent="Posting…";
  const fd=new FormData(); fd.append("text",$("#cap").value.trim()); fd.append("file",composer.file);
  try{ await fetch("/api/post",{method:"POST",body:fd}); }
  catch(e){ alert("Post failed: "+e.message); btn.textContent="Post"; btn.disabled=false; return; }
  btn.textContent="Post"; closeComposer();
  state.feed.items=[]; state.feed.cursor=null; state.feed.done=false; state.feed.newest=null;
  setView("feed"); loadFeed(true);
}
$("#createBtn").addEventListener("click",openComposer);
$("#composerbg").addEventListener("click",closeComposer);
document.querySelector("[data-cclose]").addEventListener("click",closeComposer);
$("#fileIn").addEventListener("change",e=>{ if(e.target.files[0]) setMedia(e.target.files[0]); });
$("#recBtn").addEventListener("click",startCam);
$("#recToggle").addEventListener("click",toggleRecord);
$("#postBtn").addEventListener("click",submitPost);

/* ─────────── mobile swipe deck — full-screen cards, swipe to dismiss ───────────
   right = like/save (green) → /api/like ;  left = pass.  Vertical drags fall through
   to native scroll/snap so the deck still pages one card at a time. */
async function likePost(key){
  if(!key || key.startsWith("cs:")) return;   // product posts have no forum like
  try{ await fetch("/api/like",{method:"POST",headers:{"content-type":"application/json"},
       body:JSON.stringify({key})}); }catch(e){ /* optimistic — UI already moved on */ }
}
function dropCard(el){
  const key=el.dataset.key;
  el.remove();
  const i=state.feed.items.findIndex(p=>p.key===key);
  if(i>=0) state.feed.items.splice(i,1);
}
(function initSwipe(){
  const list=$("#feedlist"); if(!list) return;
  let card=null, x0=0, y0=0, dir=null, w=0;
  list.addEventListener("touchstart",e=>{
    if(e.touches.length!==1) return;
    const c=e.target.closest(".post"); if(!c) return;
    card=c; dir=null; x0=e.touches[0].clientX; y0=e.touches[0].clientY;
    w=c.offsetWidth||window.innerWidth; card.style.transition="none";
  },{passive:true});
  list.addEventListener("touchmove",e=>{
    if(!card) return;
    const dx=e.touches[0].clientX-x0, dy=e.touches[0].clientY-y0;
    if(dir===null){
      if(Math.abs(dx)<8 && Math.abs(dy)<8) return;
      dir = Math.abs(dx)>Math.abs(dy)*1.2 ? "h" : "v";
    }
    if(dir!=="h"){ card=null; return; }          // vertical → native scroll/snap
    e.preventDefault();
    card.style.transform=`translateX(${dx}px) rotate(${dx*0.04}deg)`;
    card.style.opacity=String(1-Math.min(Math.abs(dx)/(w*1.3),0.55));
    card.classList.toggle("swipe-like", dx>28);
    card.classList.toggle("swipe-pass", dx<-28);
  },{passive:false});
  function settle(e){
    if(!card){ return; }
    const c=card; card=null;
    if(dir!=="h"){ return; }
    const dx=(e.changedTouches?e.changedTouches[0].clientX:x0)-x0;
    const thresh=Math.max(90, w*0.28);
    if(Math.abs(dx)>thresh){
      const right=dx>0;
      if(right) likePost(c.dataset.key);
      c.style.transition="transform .28s ease, opacity .28s ease";
      c.style.transform=`translateX(${right?120:-120}vw) rotate(${right?12:-12}deg)`;
      c.style.opacity="0";
      setTimeout(()=>dropCard(c), 280);
    } else {                                       // not far enough → snap back
      c.style.transition="transform .22s ease, opacity .22s ease";
      c.style.transform=""; c.style.opacity="";
      c.classList.remove("swipe-like","swipe-pass");
    }
  }
  list.addEventListener("touchend",settle);
  list.addEventListener("touchcancel",settle);
})();

setView("feed");
