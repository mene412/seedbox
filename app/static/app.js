const $ = (s, root=document) => root.querySelector(s);
const $$ = (s, root=document) => [...root.querySelectorAll(s)];
const labels = {inbox:"Inbox",to_read:"To Read",library:"Libreria",discarded:"Scartati"};
const subtitles = {inbox:"Libri e articoli che hai incontrato e vuoi tenere a mente.",to_read:"I contenuti che hai deciso di leggere.",library:"Il tuo archivio delle letture completate.",discarded:"I contenuti che hai deciso di non leggere."};
const statusByPath={"/":"inbox","/inbox":"inbox","/to-read":"to_read","/library":"library","/discarded":"discarded"};
const columnDefinitions=[
  {key:"type",label:"Tipo"},{key:"title",label:"Titolo"},{key:"author",label:"Autore"},
  {key:"status",label:"Sezione"},{key:"source",label:"Sito / blog",only:"article"},
  {key:"url",label:"URL",only:"article"},{key:"isbn",label:"ISBN",only:"book"},
  {key:"publisher",label:"Editore",only:"book"},{key:"publication_year",label:"Anno",only:"book"},
  {key:"categories",label:"Categorie"},{key:"priority",label:"Priorità"},
  {key:"suggested_by",label:"Consigliato da"},{key:"context",label:"Contesto"},
  {key:"why_interested",label:"Perché mi interessa"},{key:"notes",label:"Note"},
  {key:"completed_at",label:"Completato il",only:"book"},{key:"rating",label:"Voto",only:"book"}
];
const defaultColumns=["type","title","author","source","isbn","status"];
const columnStorageKey="seedbox-visible-columns-v1";
function readVisibleColumns(){
  try{const saved=JSON.parse(localStorage.getItem(columnStorageKey));if(Array.isArray(saved)){const valid=saved.filter(key=>columnDefinitions.some(c=>c.key===key));return [...new Set(["title",...valid])]}}catch{}
  return [...defaultColumns];
}
let visibleColumns=readVisibleColumns();
let currentStatus=statusByPath[window.location.pathname]||"inbox", currentCategory=0, typeFilter="all", books=[], categories=[], editingBook=null, searchOpen=false, booksRequest=0, countsRequest=0;

async function api(url, options={}) {
  const opts={credentials:"same-origin",...options,headers:{...(options.headers||{})}};
  if(opts.body && typeof opts.body!=="string"){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(opts.body);}
  const res=await fetch(url,opts);
  if(res.status===401){showLogin();throw new Error("Sessione scaduta");}
  if(!res.ok){let msg="Operazione non riuscita";try{msg=(await res.json()).detail||msg}catch{}throw new Error(msg);}
  const type=res.headers.get("content-type")||"";
  return type.includes("application/json")?res.json():res.blob();
}
function toast(msg){const el=$("#toast");el.textContent=msg;el.classList.add("show");setTimeout(()=>el.classList.remove("show"),2600)}
function showLogin(){$("#app-view").classList.add("hidden");$("#login-view").classList.remove("hidden")}
function showApp(username=""){$("#login-view").classList.add("hidden");$("#app-view").classList.remove("hidden");$("#current-username").textContent=username}
function setMobileMenuOpen(open){
  document.body.classList.toggle("mobile-nav-open",open);
  $("#sidebar-scrim").classList.toggle("hidden",!open);
  $("#menu-toggle").setAttribute("aria-expanded",String(open));
  $("#menu-toggle").setAttribute("aria-label",open?"Chiudi menu":"Apri menu");
}
$("#menu-toggle").onclick=()=>setMobileMenuOpen(!document.body.classList.contains("mobile-nav-open"));
$("#sidebar-scrim").onclick=()=>setMobileMenuOpen(false);
document.addEventListener("keydown",event=>{if(event.key==="Escape")setMobileMenuOpen(false)});
$$('#nav .nav-item').forEach(link=>link.addEventListener("click",()=>setMobileMenuOpen(false)));
async function init(){
  $$("#nav .nav-item").forEach(button=>button.classList.toggle("active",button.dataset.status===currentStatus));
  $("#page-title").textContent=labels[currentStatus];
  $("#page-subtitle").textContent=subtitles[currentStatus];
  try{const me=await api("/api/me");showApp(me.username);await refreshAll()}catch(e){showLogin()}
}
let registerMode=false;
api("/api/config").then(config=>$("#auth-switch-row").classList.toggle("hidden",!config.registration_enabled)).catch(()=>{});
const passwordInput=$("#login-form [name=password]");
function updatePasswordValidity(){passwordInput.setCustomValidity(registerMode&&passwordInput.value.length>0&&passwordInput.value.length<12?"La password deve contenere almeno 12 caratteri.":"")}
passwordInput.addEventListener("input",updatePasswordValidity);
$("#auth-switch").onclick=()=>{registerMode=!registerMode;$("#auth-submit").textContent=registerMode?"Crea account":"Accedi";$("#auth-switch").textContent=registerMode?"Hai già un account? Accedi":"Crea un nuovo account";$("#password-hint").classList.toggle("hidden",!registerMode);passwordInput.autocomplete=registerMode?"new-password":"current-password";updatePasswordValidity();$("#login-error").textContent=""};
$("#login-form").addEventListener("submit",async e=>{
  e.preventDefault();const f=new FormData(e.currentTarget);
  try{const result=await api(registerMode?"/api/register":"/api/login",{method:"POST",body:{username:f.get("username"),password:f.get("password")}});$("#login-error").textContent="";showApp(result.username);await refreshAll()}
  catch(err){$("#login-error").textContent=err.message}
});
$("#logout").onclick=async()=>{setMobileMenuOpen(false);try{await api("/api/logout",{method:"POST"});}catch{}showLogin()};
async function refreshAll(){categories=await api("/api/categories");renderCategories();await loadBooks()}
async function loadBooks(){
  const request=++booksRequest;
  const categoryId=currentCategory;
  const q=$("#global-search").value.trim();
  const params=new URLSearchParams();if(!q)params.set("status",currentStatus);if(q)params.set("q",q);if(categoryId)params.set("category_id",categoryId);if(typeFilter!=="all")params.set("item_type",typeFilter);
  const result=await api("/api/books?"+params.toString());
  if(request!==booksRequest)return;
  books=result;renderBooks();updateCounts(categoryId).catch(err=>toast(err.message));
}
async function updateCounts(categoryId=currentCategory){
  const request=++countsRequest;
  const counts=await Promise.all(Object.keys(labels).map(async s=>{
    const params=new URLSearchParams({status:s});
    if(categoryId)params.set("category_id",categoryId);
    if(typeFilter!=="all")params.set("item_type",typeFilter);
    const arr=await api("/api/books?"+params.toString());
    return [s,arr.length];
  }));
  if(request!==countsRequest)return;
  for(const [status,count] of counts){$("#count-"+status).textContent=count}
}
function renderCategories(){
  $("#category-filter").innerHTML=categories.map(c=>`<button data-cat="${c.id}" class="${currentCategory===c.id?"active":""}">${esc(c.name)}</button>`).join("");
  $$("#category-filter button").forEach(b=>b.onclick=()=>{currentCategory=Number(b.dataset.cat)===currentCategory?0:Number(b.dataset.cat);renderCategories();loadBooks().catch(err=>toast(err.message));setMobileMenuOpen(false)});
}
function renderColumnOptions(){
  $("#column-options").innerHTML=columnDefinitions.map(column=>`<label class="column-option"><input type="checkbox" value="${column.key}" ${visibleColumns.includes(column.key)?"checked":""} ${column.key==="title"?"disabled":""}><span>${esc(column.label)}</span></label>`).join("");
  $("#columns-count").textContent=`(${visibleColumns.length})`;
  $$("#column-options input").forEach(input=>input.onchange=()=>{
    visibleColumns=columnDefinitions.filter(column=>column.key==="title"||$(`#column-options input[value="${column.key}"]`).checked).map(column=>column.key);
    try{localStorage.setItem(columnStorageKey,JSON.stringify(visibleColumns))}catch{}
    renderColumnOptions();renderBooks();
  });
}
function columnValue(book,key){
  const isArticle=book.item_type==="article";
  const definition=columnDefinitions.find(column=>column.key===key);
  if(definition?.only&&((definition.only==="article")!==isArticle))return '<span class="unavailable-cell" title="Non applicabile">×</span>';
  const recommendation=book.recommendations?.[0]||{};
  const values={
    type:`<span class="type-pill ${isArticle?"article-type":"book-type"}">${isArticle?"Articolo":"Libro"}</span>`,
    title:esc(book.title),author:esc(book.author||"—"),status:`<span class="status-pill">${esc(labels[book.status]||book.status)}</span>`,
    source:esc(book.source||"—"),url:/^https?:\/\//i.test(book.url||"")?`<a class="table-link" href="${esc(book.url)}" target="_blank" rel="noopener noreferrer">Apri</a>`:"—",
    isbn:esc(book.isbn||"—"),publisher:esc(book.publisher||"—"),publication_year:esc(book.publication_year||"—"),
    categories:esc((book.categories||[]).map(category=>category.name).join(", ")||"—"),priority:esc(book.priority||"—"),
    suggested_by:esc(recommendation.suggested_by||"—"),context:esc(recommendation.context||"—"),
    why_interested:esc(book.why_interested||"—"),notes:esc(book.notes||"—"),completed_at:esc(book.completed_at||"—"),
    rating:book.rating===null||book.rating===undefined?"—":esc(book.rating)
  };
  return values[key]??"—";
}
function renderBooks(){
  const sort=$("#sort-select").value;
  const list=[...books].sort((a,b)=>sort==="title"?a.title.localeCompare(b.title):sort==="author"?a.author.localeCompare(b.author):b.updated_at.localeCompare(a.updated_at));
  const columns=columnDefinitions.filter(column=>visibleColumns.includes(column.key));
  $("#book-list").innerHTML=`<div class="table-scroll"><table class="items-table"><thead><tr>${columns.map(column=>`<th scope="col">${esc(column.label)}</th>`).join("")}</tr></thead><tbody>${list.map(book=>`<tr class="item-row" data-id="${book.id}">${columns.map(column=>`<td class="column-${column.key}" data-label="${esc(column.label)}">${columnValue(book,column.key)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  $("#result-count").textContent=list.length+" "+(list.length===1?"elemento":"elementi");
  $("#empty-state").classList.toggle("hidden",list.length>0);
  $("#book-list").classList.toggle("hidden",list.length===0);
  $$(".item-row").forEach(row=>row.onclick=()=>openDetail(Number(row.dataset.id)));
  $$(".table-link").forEach(link=>link.onclick=event=>event.stopPropagation());
}
$("#sort-select").onchange=renderBooks;
$("#type-filter").onchange=()=>{typeFilter=$("#type-filter").value;loadBooks().catch(err=>toast(err.message))};
$("#columns-reset").onclick=()=>{visibleColumns=[...defaultColumns];try{localStorage.setItem(columnStorageKey,JSON.stringify(visibleColumns))}catch{}renderColumnOptions();renderBooks()};
$("#search-toggle").onclick=()=>{setMobileMenuOpen(false);$("#search-bar").classList.toggle("hidden");searchOpen=!$("#search-bar").classList.contains("hidden");document.body.classList.toggle("search-open",searchOpen);if(searchOpen)$("#global-search").focus();else{$("#global-search").value="";loadBooks()}};
let searchTimer;$("#global-search").oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(loadBooks,220)};
function openBookDialog(book=null){
  editingBook=book;const form=$("#book-form");form.reset();$("#book-error").textContent="";
  const type=book?.item_type||"book";form.elements.item_type.value=type;updateItemFields();
  $("#book-dialog-title").textContent=book?`Modifica ${type==="article"?"articolo":"libro"}`:"Aggiungi elemento";
  form.elements.id.value=book?.id||"";
  ["title","author","url","source","isbn","publisher","publication_year","cover_url","why_interested","notes","status","priority"].forEach(k=>form.elements[k].value=book?.[k]??(k==="status"?currentStatus:""));
  renderCategoryChecks(book?book.categories.map(c=>c.id):(currentCategory?[currentCategory]:[]));
  const rec=book?.recommendations?.[0];
  ["suggested_by","context","why_recommended","received_at"].forEach(k=>form.elements[k].value=rec?.[k]||"");
  $("#book-dialog").showModal();
}
function updateItemFields(){
  const article=$("#book-form").elements.item_type.value==="article";
  $$(".book-only").forEach(el=>el.classList.toggle("hidden",article));
  $$(".article-only").forEach(el=>el.classList.toggle("hidden",!article));
  $("#item-fields-title").textContent=article?"L’ARTICOLO":"IL LIBRO";
  $("#book-form [data-copy=author]").textContent=article?"Autore (facoltativo)":"Autore";
  $("#book-form [name=title]").placeholder=article?"Titolo dell’articolo":"Titolo del libro";
  $("#book-form [name=author]").placeholder=article?"Nome dell’autore":"Nome autore";
  $("#book-form [name=url]").required=article;
  $("#book-form [name=source]").required=false;
  $("#book-form [name=cover_url]").required=false;
  $("#book-form [type=submit]").textContent=article?"Salva articolo":"Salva libro";
}
$("#book-form").elements.item_type.onchange=updateItemFields;
function renderCategoryChecks(selected=[]){
  $("#book-category-options").innerHTML=categories.map(c=>`<label class="check-option"><input type="checkbox" value="${c.id}" ${selected.includes(c.id)?"checked":""}>${esc(c.name)}</label>`).join("");
}
$("#add-book-top").onclick=$("#add-book-main").onclick=$("#empty-add").onclick=()=>{setMobileMenuOpen(false);openBookDialog()};
$$("[data-close]").forEach(b=>b.onclick=()=>$("#"+b.dataset.close).close());
$("#lookup-book").onclick=async()=>{
  const title=$("#book-form").elements.title.value.trim();
  const isbn=$("#book-form").elements.isbn.value.trim();
  const query=isbn||title;
  if(!query){toast("Inserisci prima un titolo o un ISBN");return}
  const btn=$("#lookup-book");btn.disabled=true;btn.textContent="Ricerca...";
  try{
    const results=await api("/api/lookup?q="+encodeURIComponent(query));
    if(!results.length){toast("Nessun risultato trovato");return}
    let chosen=results[0];
    if(results.length>1){
      const menu=results.map((r,i)=>`${i+1}. ${r.title} — ${r.author||"autore sconosciuto"} (${r.publication_year||"anno n.d."})`).join("\\n");
      const answer=prompt("Scegli un risultato inserendo il numero:\\n"+menu,"1");
      if(answer===null)return;
      const index=Number(answer)-1;if(!Number.isInteger(index)||index<0||index>=results.length){toast("Selezione non valida");return}
      chosen=results[index];
    }
    ["title","author","isbn","publisher","publication_year","cover_url"].forEach(k=>{if(chosen[k])$("#book-form").elements[k].value=chosen[k]});
    toast("Dati bibliografici compilati");
  }catch(err){toast(err.message)}
  finally{btn.disabled=false;btn.textContent="⌕ Cerca nel catalogo"}
};
$("#book-form").addEventListener("submit",async e=>{
  e.preventDefault();const f=e.currentTarget,fd=new FormData(f);
  const rec={suggested_by:fd.get("suggested_by"),context:fd.get("context"),why_recommended:fd.get("why_recommended"),received_at:fd.get("received_at")};
  const data={};["item_type","title","author","url","source","isbn","publisher","publication_year","cover_url","why_interested","notes","status","priority"].forEach(k=>data[k]=fd.get(k)||"");
  data.category_ids=$$("#book-category-options input:checked").map(x=>Number(x.value));
  data.recommendations=Object.values(rec).some(v=>String(v).trim())?[rec]:[];
  try{
    if(editingBook){delete data.recommendations;await api("/api/books/"+editingBook.id,{method:"PUT",body:{...editingBook,...data,category_ids:data.category_ids}});}
    else {
      await api("/api/books",{method:"POST",body:data});
      $("#global-search").value="";
    }
    const itemName=data.item_type==="article"?"Articolo":"Libro";$("#book-dialog").close();toast(editingBook?itemName+" aggiornato":itemName+" aggiunto");await refreshAll();
  }catch(err){$("#book-error").textContent=err.message}
});
async function openDetail(id){
  const b=await api("/api/books/"+id);const isArticle=b.item_type==="article";const itemName=isArticle?"Articolo":"Libro";const cover=isArticle?`<div class="cover-placeholder article-cover">▤</div>`:b.cover_url?`<img class="cover" src="${esc(b.cover_url)}" alt="">`:`<div class="cover-placeholder">M.</div>`;
  const articleUrl=/^https?:\/\//i.test(b.url||"")?`<a href="${esc(b.url)}" target="_blank" rel="noopener noreferrer">${esc(b.url)}</a>`:"—";
  const recs=(b.recommendations||[]).map(r=>`<div class="recommendation-card"><b>${esc(r.suggested_by||"Fonte non indicata")}</b>${r.context?` <span class="muted">· ${esc(r.context)}</span>`:""}${r.received_at?`<div class="muted small">${esc(r.received_at)}</div>`:""}${r.why_recommended?`<p>${esc(r.why_recommended)}</p>`:""}<button class="small-btn danger" data-action="delete-rec" data-rec="${r.id}">Rimuovi suggerimento</button></div>`).join("");
  $("#detail-content").innerHTML=`<div class="modal-head"><div class="eyebrow">SCHEDA ${itemName.toUpperCase()}</div><button class="close-btn" data-action="close">×</button></div><div class="detail-body"><div class="detail-top">${cover}<div><span class="type-pill ${isArticle?"article-type":"book-type"}">${isArticle?"▤ Articolo":"▥ Libro"}</span> <span class="status-pill">${labels[b.status]}</span><h2>${esc(b.title)}</h2><div class="muted">${esc(b.author||(isArticle?"Autore non indicato":"Autore non indicato"))}</div>${isArticle&&b.source?`<div class="muted">${esc(b.source)}</div>`:""}<div class="book-tags">${(b.categories||[]).map(c=>`<span class="tag">${esc(c.name)}</span>`).join("")}</div></div></div>
  ${b.why_interested?`<section class="detail-section"><h4>PERCHÉ MI INTERESSA</h4><p>${esc(b.why_interested)}</p></section>`:""}
  ${b.notes?`<section class="detail-section"><h4>NOTE PERSONALI</h4><p>${esc(b.notes)}</p></section>`:""}
  <section class="detail-section"><h4>SUGGERIMENTI (${b.recommendations.length})</h4>${recs||'<p class="muted">Nessun suggerimento registrato.</p>'}<button class="small-btn" data-action="add-rec">＋ Aggiungi suggerimento</button></section>
  ${isArticle?`<section class="detail-section"><h4>LINK</h4><p>${articleUrl}</p><p>A cura di: ${esc(b.author||"—")} · Fonte: ${esc(b.source||"—")}</p></section>`:`<section class="detail-section"><h4>DATI BIBLIOGRAFICI</h4><p>ISBN: ${esc(b.isbn||"—")} · Editore: ${esc(b.publisher||"—")} · Anno: ${esc(b.publication_year||"—")}</p></section>`}<section class="detail-section"><p>Inserito: ${new Date(b.created_at).toLocaleDateString("it-IT")}</p></section>
  <div class="detail-actions"><button class="small-btn" data-action="move" data-status="inbox">Inbox</button><button class="small-btn" data-action="move" data-status="to_read">To Read</button><button class="small-btn" data-action="move" data-status="library">Libreria</button><button class="small-btn" data-action="move" data-status="discarded">Scartati</button><button class="small-btn" data-action="edit">Modifica</button><button class="small-btn danger" data-action="remove">Elimina</button></div></div>`;
  $("#detail-content").dataset.id=b.id;
  $("#detail-dialog").showModal();
}
$("#detail-content").addEventListener("click",event=>{
  const button=event.target.closest("button[data-action]");if(!button)return;
  const id=Number($("#detail-content").dataset.id);
  switch(button.dataset.action){
    case "close":$("#detail-dialog").close();break;
    case "move":moveBook(id,button.dataset.status);break;
    case "edit":editFromDetail(id);break;
    case "remove":removeBook(id);break;
    case "add-rec":addRecommendation(id);break;
    case "delete-rec":deleteRec(Number(button.dataset.rec),id);break;
  }
});
const moveBook=async(id,status)=>{try{const b=await api("/api/books/"+id);const payload={...b,status,category_ids:b.categories.map(c=>c.id),recommendations:[]};await api("/api/books/"+id,{method:"PUT",body:payload});$("#detail-dialog").close();await refreshAll();toast("Elemento spostato in "+labels[status])}catch(e){toast(e.message)}};
const editFromDetail=async id=>{const b=await api("/api/books/"+id);$("#detail-dialog").close();openBookDialog(b)};
const removeBook=async id=>{if(!confirm("Eliminare definitivamente questo elemento e i suoi suggerimenti?"))return;await api("/api/books/"+id,{method:"DELETE"});$("#detail-dialog").close();await refreshAll();toast("Elemento eliminato")};
const deleteRec=async(rid,bid)=>{await api("/api/recommendations/"+rid,{method:"DELETE"});openDetail(bid)};
const addRecommendation=async bid=>{
  const suggested_by=prompt("Chi te lo ha suggerito? (facoltativo)")||"";
  const context=prompt("Dove o in quale contesto? (facoltativo)")||"";
  const why_recommended=prompt("Perché lo consiglia? (facoltativo)")||"";
  const received_at=prompt("Quando? (facoltativo)")||"";
  await api("/api/books/"+bid+"/recommendations",{method:"POST",body:{suggested_by,context,why_recommended,received_at}});openDetail(bid);toast("Suggerimento aggiunto");
};
$("#manage-categories").onclick=async()=>{setMobileMenuOpen(false);renderCategoryManager();$("#category-dialog").showModal()};
function renderCategoryManager(){$("#category-list").innerHTML=categories.map(c=>`<div class="category-manage-item"><span>${esc(c.name)}</span><button data-action="rename" data-id="${c.id}">Rinomina</button><button data-action="delete" data-id="${c.id}">×</button></div>`).join("")}
$("#category-list").addEventListener("click",event=>{
  const button=event.target.closest("button[data-action]");if(!button)return;
  const category=categories.find(c=>c.id===Number(button.dataset.id));if(!category)return;
  if(button.dataset.action==="rename")renameCategory(category.id,category.name);else deleteCategory(category.id);
});
$("#category-form").onsubmit=async e=>{e.preventDefault();const name=new FormData(e.target).get("name");try{await api("/api/categories",{method:"POST",body:{name}});e.target.reset();categories=await api("/api/categories");renderCategories();renderCategoryManager();toast("Categoria aggiunta")}catch(err){toast(err.message)}};
const renameCategory=async(id,old)=>{const name=prompt("Nuovo nome della categoria:",old);if(!name)return;try{await api("/api/categories/"+id,{method:"PUT",body:{name}});categories=await api("/api/categories");renderCategories();renderCategoryManager()}catch(e){toast(e.message)}};
const deleteCategory=async id=>{if(!confirm("Eliminare la categoria? Le schede non verranno eliminate."))return;await api("/api/categories/"+id,{method:"DELETE"});categories=await api("/api/categories");currentCategory=0;renderCategories();renderCategoryManager();loadBooks()};
$("#export-btn").onclick=async()=>{
  try{
    const data=await api("/api/export");
    const blob=new Blob([JSON.stringify(data,null,2)],{type:"application/json;charset=utf-8"});
    downloadBlob(blob,"seedbox-export.json");toast("Archivio esportato");
  }catch(err){toast("Esportazione non riuscita: "+err.message)}
};
$("#backup-btn").onclick=async()=>{
  try{const blob=await api("/api/backup");downloadBlob(blob,"seedbox-backup.sqlite3");toast("Backup scaricato")}
  catch(err){toast("Backup non riuscito: "+err.message)}
};
function downloadBlob(blob,name){
  const a=document.createElement("a"),url=URL.createObjectURL(blob);
  a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
$("#import-file").onchange=async e=>{const file=e.target.files[0];if(!file)return;if(!confirm("L'importazione aggiungerà le schede al tuo archivio esistente. Continuare?"))return;try{const payload=JSON.parse(await file.text());const result=await api("/api/import",{method:"POST",body:payload});toast(result.imported+" elementi importati");await refreshAll()}catch(err){toast(err.message)}e.target.value=""};
function esc(value){return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
renderColumnOptions();
init();
