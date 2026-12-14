"use strict";
const $ = id => document.getElementById(id);
const nonce = document.querySelector('meta[name="session"]').content;
let local=false, selected="", pollTimer, serial=0, config={}, busy=false;
const labels={waiting:"Đang chờ",fetching:"Phân tích",downloading:"Đang xử lý",completed:"Hoàn thành",failed:"Lỗi",cancelled:"Đã hủy",cancelling:"Đang hủy"};
const finished=j=>["completed","cancelled","failed"].includes(j.status);
const hints={
  auto:"Ưu tiên PDF gốc. Nếu nguồn là ảnh, giữ nguyên độ phân giải và không nén mất dữ liệu.",
  original:"Chỉ nhận PDF nguyên bản. Giữ cả lớp chữ sẵn có, không thêm OCR.",
  lossless:"Nhúng ảnh nguồn nguyên cỡ, không nén JPEG lại. PDF có sẵn được giữ nguyên nếu không cần OCR.",
  high:"Giữ độ phân giải và màu nguồn. Không tăng số pixel, không ưu tiên giảm dung lượng.",
  balanced:"Tối ưu luồng dữ liệu của bản tái tạo bằng nén không mất dữ liệu.",
  compact:"Có thể giảm chất lượng. Ảnh phù hợp sẽ được nén JPEG nếu tệp nhỏ hơn. Không ép nén PDF có sẵn."
};
function showError(e) {
  $("error").hidden=!e;
  $("error").textContent=e?.message||e||"";
  if(e)$("error").scrollIntoView({block:"nearest"});
}
async function api(path,body) {
  const headers={"X-DMD-Session":nonce};
  const options={headers,cache:"no-store"};
  if(body!==undefined){
    headers["Content-Type"]="application/json";
    options.method="POST";
    options.body=JSON.stringify(body);
  }
  const response=await fetch("/api/"+path,options);
  const data=await response.json();
  if(!response.ok)throw Error(data.error||"Phiên đã thay đổi. Hãy tải lại trang.");
  return data;
}
function node(tag,text,cls){
  const el=document.createElement(tag);
  if(text!==undefined)el.textContent=text;
  if(cls)el.className=cls;
  return el;
}
function size(n){
  if(!n)return "—";
  const pow=Math.min(4,Math.floor(Math.log(n)/Math.log(1024)));
  return (n/1024**pow).toLocaleString("vi-VN",{maximumFractionDigits:2})+" "+["B","KiB","MiB","GiB","TiB"][pow];
}
function duration(t){
  if(t==null)return "—";
  if(t<1)return "< 1 giây";
  const seconds=Math.round(t);
  return (seconds>=60?Math.floor(seconds/60)+" phút ":"")+(seconds%60)+" giây";
}
function sync(){
  $("localTab").setAttribute("aria-pressed",String(local));
  $("remoteTab").setAttribute("aria-pressed",String(!local));
  $("remote").hidden=$("videoSettings").hidden=local;
  $("local").hidden=!local;
  $("num").textContent=$("threads").value;
  $("videoHint").hidden=$("video").value==="best";
  const mode=$("pdf").value;
  $("modeHint").textContent=hints[mode];
  $("modeHint").className=mode==="compact"?"warn":"";
  $("search").hidden=$("paper").disabled=mode==="original";
  $("useOcr").disabled=!$("text").checked;
  if(!$("text").checked||mode==="original")$("useOcr").checked=false;
  $("ocr").hidden=$("ocrHint").hidden=!$("useOcr").checked;
  $("ocrHint").textContent=config.ocr?"Chỉ OCR trang chưa có chữ. PDF bổ sung chữ sẽ được ghi là bản tái tạo.":"Chưa tìm thấy Tesseract trên máy. Cần cài riêng nếu dùng OCR.";
  $("ocrHint").className=config.ocr?"":"warn";
}
function showAuth(auth){
  const active=auth.public||auth.connected;
  $("auth").textContent=auth.connected?"Đã đăng nhập":auth.public?"Tệp công khai":"Chưa kết nối";
  $("disconnect").hidden=!active;
  $("signIn").hidden=!auth.desktop||auth.connected;
  $("publicKey").hidden=active;
  $("accessHint").textContent=auth.connected?"Đã cấp quyền chỉ đọc. Chỉ tải khi Drive cho phép.":auth.public?"Đã nhập API key cho tệp công khai.":auth.desktop?"Đăng nhập Google để tải tệp đã được chia sẻ.":"Dùng API key cho tệp công khai. Với tệp riêng tư, cấu hình DRIVE_CLIENT_JSON theo README rồi mở lại ứng dụng.";
}
function bound(id,fn){
  $(id).onclick=async()=>{
    showError("");
    try{await fn()}catch(e){showError(e)}
  };
}
function store(){
  try{localStorage.setItem("dmd-settings",JSON.stringify({threads:$("threads").value,video:$("video").value,folder:$("folder").value,paper:$("paper").value}))}catch{}
}
function restore(){
  try{
    const prefs=JSON.parse(localStorage.getItem("dmd-settings")||"{}");
    for(const key of ["threads","video","paper","folder"]){
      if(typeof prefs[key]==="string"){
        const before=$(key).value;
        $(key).value=prefs[key];
        if(!$(key).value)$(key).value=before;
      }
    }
  }catch{}
}
async function action(name,id){
  showError("");
  try{
    const result=await api("queue/"+name,id?{id}:{});
    if(result.ids)selected=result.ids[0];
    await poll();
  }catch(e){showError(e)}
}
function row(j,chosen){
  const item=node("div",undefined,"item"+(j.id===chosen?" active":""));
  const pick=node("button",undefined,"pick");
  pick.title=j.title;
  pick.onclick=()=>{selected=j.id;poll()};
  const track=node("progress");
  track.max=100;track.value=j.progress;
  track.setAttribute("aria-label","Tiến trình");
  const summary=node("small");
  summary.append(node("span",labels[j.status],j.status),node("span",(j.total_pages?j.processed+"/"+j.total_pages+" trang · ":"")+Math.floor(j.progress)+"%"));
  pick.append(node("span",j.title),track,summary);
  item.append(pick);
  if(j.status!=="completed"){
    const retry=finished(j);
    const btn=node("button",retry?"Thử lại":"Hủy",retry?"":"danger");
    btn.disabled=j.status==="cancelling";
    btn.onclick=()=>action(retry?"retry":"cancel",j.id);
    item.append(btn);
  }
  return item;
}
function render(data){
  const jobs=data.queue, j=jobs.find(x=>x.id===data.selected);
  showAuth(data.auth);
  $("count").textContent=jobs.length;
  $("empty").hidden=!!jobs.length;
  $("detail").hidden=!j;
  $("clear").disabled=!jobs.some(finished);
  $("stop").disabled=!jobs.some(x=>!finished(x)&&x.status!=="cancelling");
  const list=$("list");
  const key=JSON.stringify(jobs.map(x=>[x.id,x.title,x.status,x.progress,x.processed,x.total_pages,x.id===data.selected]));
  if(list.dataset.key!==key){
    list.dataset.key=key;
    list.replaceChildren(...jobs.map(x=>row(x,data.selected)));
  }
  const logs=$("logs");
  const logText=j?(j.logs.join("\n")||"Đang chờ xử lý…"):"Chọn một tác vụ để xem nhật ký.";
  if(logs.textContent!==logText){
    const follow=logs.dataset.id!==j?.id||logs.scrollTop+logs.clientHeight>=logs.scrollHeight-12;
    logs.textContent=logText;logs.dataset.id=j?.id||"";
    if(follow)logs.scrollTop=logs.scrollHeight;
  }
  if(!j){selected="";return}
  $("stage").className=j.status;
  $("name").textContent=j.title;
  $("stage").textContent=j.stage;
  $("bar").value=j.progress;
  const stats=[
    ["Loại tệp",j.type||"—"],["Đầu ra",j.kind||"—"],["Chất lượng",j.quality],
    ["Đã tải / tổng",size(j.downloaded_bytes)+" / "+size(j.total_size)],
    ["Tốc độ tải TB",j.speed?size(j.speed)+"/s":"—"],["ETA tải",duration(j.eta)],
    ["Thời gian xử lý",duration(j.elapsed)],["Tệp đầu ra",size(j.output_size)],
    ["Luồng thực tế",j.actual_threads||"—"]
  ];
  if(j.kind!=="Video"){
    stats.push(["Đã xử lý / tổng",j.processed+" / "+(j.total_pages||"—")],["Trang thành công",j.good],["Trang lỗi",j.failed],
      ["Ảnh gần nhất",j.pixels||"—"],["DPI hiệu dụng",j.dpi||"—"],["Khổ trang gần nhất",j.paper||"—"],
      ["Text Layer",j.text_status],["Trang tìm được chữ",j.searchable],["OCR",j.ocr+" · "+j.ocr_pages+" trang"]);
  }
  $("metrics").replaceChildren(...stats.map(([term,value])=>{
    const div=node("div");
    div.append(node("dt",term),node("dd",value));
    return div;
  }));
  $("out").hidden=!j.filename;
  $("filename").textContent=j.filename;
  $("openActions").hidden=!config.windows;
  $("open").onclick=()=>action("open",j.id);
  $("openFolder").onclick=()=>action("folder",j.id);
}
async function poll(){
  clearTimeout(pollTimer);
  const current=++serial;
  let delay=5500;
  try{
    const data=await api("queue/status?selected="+encodeURIComponent(selected));
    if(current!==serial)return;
    render(data);
    if(data.queue.some(j=>!finished(j)))delay=850;
    $("online").textContent="Máy chủ cục bộ";
    $("online").className="ok";
  }catch{
    $("online").textContent="Mất kết nối";
    $("online").className="bad";
  }finally{
    if(current===serial)pollTimer=setTimeout(poll,document.hidden?8000:delay);
  }
}
bound("add",async()=>{
  if(busy)return;
  if(local&&!$("source").value.trim())throw Error("Chọn tệp nguồn trước khi thêm.");
  if(!local&&!$("urls").value.trim())throw Error("Hãy nhập liên kết Drive hoặc ID tệp.");
  if(!$("expected").checkValidity())throw Error("Số trang phải từ 1 đến 20.000.");
  busy=$("add").disabled=true;
  try{
    const data=await api("queue/add",{
      urls:local?"":$("urls").value,local:local?$("source").value.trim():"",
      folder:$("folder").value.trim(),pdf:$("pdf").value,threads:Number($("threads").value),
      preferred_quality:$("video").value,paper:$("paper").value,expected:Number($("expected").value),
      text:$("text").checked,ocr:$("useOcr").checked?$("ocr").value:""
    });
    selected=data.ids[0];store();
    $(local?"source":"urls").value="";
    $("expected").value="";
    $("counter").textContent="0 / 50";
    await poll();
    if(innerWidth<901)$("list").scrollIntoView({block:"nearest"});
  }catch(e){if(!local)$("access").open=true;throw e}
  finally{busy=$("add").disabled=false}
});
bound("remoteTab",()=>{local=false;sync()});
bound("localTab",()=>{local=true;sync()});
bound("useKey",async()=>{
  const key=$("key").value.trim();
  $("key").value="";
  await api("auth/key",{key});
  $("access").open=false;
  await poll();
});
bound("signIn",async()=>{
  const tab=window.open("about:blank","_blank");
  if(!tab)throw Error("Hãy cho phép mở cửa sổ đăng nhập Google.");
  tab.opener=null;
  try{tab.location.replace((await api("auth/start",{})).url)}catch(e){tab.close();throw e}
});
bound("disconnect",async()=>{await api("auth/clear",{});await poll()});
bound("stop",async()=>{if(confirm("Hủy tất cả tác vụ đang tải và đang chờ?"))await action("cancel")});
bound("clear",()=>action("clear"));
for(const [id,what,target] of [["pickFile","file","source"],["pickFolder","folder","folder"]]){
  bound(id,async()=>{
    const result=await api("choose",{what});
    if(result.path)$(target).value=result.path;
  });
}
$("urls").oninput=()=>{$("counter").textContent=$("urls").value.split(/[\s,]+/).filter(Boolean).length+" / 50"};
for(const id of ["pdf","threads","text","useOcr","video"])$(id).oninput=sync;
document.addEventListener("visibilitychange",()=>{if(!document.hidden)poll()});
async function init(){
  config=await api("init");
  $("folder").value=config.folder;
  $("pickFile").hidden=$("pickFolder").hidden=!config.picker;
  restore();sync();showAuth(config.auth);await poll();
}
init().catch(showError);
