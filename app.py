#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
محرر وملفات مدير كامل - يعمل من Cloud Shell
File Manager + Text Editor - single file Flask app.
Run: python3 app.py
Then open Cloud Shell "Web Preview" on port 8080.
"""
import os
import io
import shutil
import zipfile
import tempfile
import mimetypes
from flask import Flask, request, jsonify, send_file, Response, abort

app = Flask(__name__)

# الجذر: المجلد الذي تشغل منه السكربت (يمكنك cd قبل التشغيل لتحديد المجلد)
ROOT_DIR = os.path.abspath(os.getcwd())

MAX_TEXT_SIZE = 3 * 1024 * 1024  # 3MB حد أقصى لفتح الملف كنص

# --------- أدوات مساعدة ---------

def safe_path(rel_path):
    """يحول مسار نسبي قادم من الواجهة إلى مسار مطلق آمن داخل ROOT_DIR فقط."""
    rel_path = (rel_path or "").strip()
    rel_path = rel_path.lstrip("/")
    full = os.path.abspath(os.path.join(ROOT_DIR, rel_path))
    if not (full == ROOT_DIR or full.startswith(ROOT_DIR + os.sep)):
        abort(403, "مسار غير مسموح")
    return full


def rel(full_path):
    r = os.path.relpath(full_path, ROOT_DIR)
    return "" if r == "." else r.replace(os.sep, "/")


def human_size(n):
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


# --------- API ---------

@app.route("/api/list")
def api_list():
    rp = request.args.get("path", "")
    base = safe_path(rp)
    if not os.path.isdir(base):
        return jsonify({"error": "ليس مجلدًا"}), 400
    items = []
    try:
        entries = sorted(os.scandir(base), key=lambda e: (not e.is_dir(), e.name.lower()))
    except PermissionError:
        return jsonify({"error": "لا توجد صلاحية"}), 403
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
            items.append({
                "name": e.name,
                "is_dir": e.is_dir(),
                "size": None if e.is_dir() else st.st_size,
                "size_h": None if e.is_dir() else human_size(st.st_size),
                "mtime": int(st.st_mtime),
            })
        except OSError:
            continue
    return jsonify({
        "root": ROOT_DIR,
        "path": rel(base),
        "items": items,
    })


@app.route("/api/read")
def api_read():
    rp = request.args.get("path", "")
    full = safe_path(rp)
    if not os.path.isfile(full):
        return jsonify({"error": "الملف غير موجود"}), 404
    size = os.path.getsize(full)
    if size > MAX_TEXT_SIZE:
        return jsonify({"error": "الملف كبير جدًا للتحرير كنص", "too_big": True}), 400
    try:
        with open(full, "r", encoding="utf-8") as f:
            content = f.read()
    except UnicodeDecodeError:
        return jsonify({"error": "هذا ملف غير نصي (binary)", "binary": True}), 400
    return jsonify({"path": rel(full), "content": content})


@app.route("/api/write", methods=["POST"])
def api_write():
    data = request.get_json(force=True)
    full = safe_path(data.get("path", ""))
    content = data.get("content", "")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content)
    return jsonify({"ok": True})


@app.route("/api/mkdir", methods=["POST"])
def api_mkdir():
    data = request.get_json(force=True)
    full = safe_path(os.path.join(data.get("path", ""), data.get("name", "")))
    if os.path.exists(full):
        return jsonify({"error": "موجود مسبقًا"}), 400
    os.makedirs(full)
    return jsonify({"ok": True})


@app.route("/api/newfile", methods=["POST"])
def api_newfile():
    data = request.get_json(force=True)
    full = safe_path(os.path.join(data.get("path", ""), data.get("name", "")))
    if os.path.exists(full):
        return jsonify({"error": "موجود مسبقًا"}), 400
    os.makedirs(os.path.dirname(full), exist_ok=True)
    open(full, "w", encoding="utf-8").close()
    return jsonify({"ok": True})


@app.route("/api/delete", methods=["POST"])
def api_delete():
    data = request.get_json(force=True)
    targets = data.get("paths", [])
    errors = []
    for t in targets:
        full = safe_path(t)
        try:
            if os.path.isdir(full) and not os.path.islink(full):
                shutil.rmtree(full)
            else:
                os.remove(full)
        except OSError as e:
            errors.append(f"{t}: {e}")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 207
    return jsonify({"ok": True})


@app.route("/api/rename", methods=["POST"])
def api_rename():
    data = request.get_json(force=True)
    src = safe_path(data.get("path", ""))
    new_name = data.get("new_name", "").strip()
    if not new_name or "/" in new_name:
        return jsonify({"error": "اسم غير صالح"}), 400
    dst = os.path.join(os.path.dirname(src), new_name)
    if os.path.exists(dst):
        return jsonify({"error": "الاسم موجود مسبقًا"}), 400
    os.rename(src, dst)
    return jsonify({"ok": True})


@app.route("/api/move", methods=["POST"])
def api_move():
    data = request.get_json(force=True)
    src = safe_path(data.get("path", ""))
    dest_dir = safe_path(data.get("dest_dir", ""))
    if not os.path.isdir(dest_dir):
        return jsonify({"error": "المجلد الهدف غير صحيح"}), 400
    dst = os.path.join(dest_dir, os.path.basename(src))
    if os.path.exists(dst):
        return jsonify({"error": "يوجد ملف/مجلد بنفس الاسم في الهدف"}), 400
    shutil.move(src, dst)
    return jsonify({"ok": True})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    target_dir = safe_path(request.form.get("path", ""))
    os.makedirs(target_dir, exist_ok=True)
    files = request.files.getlist("files")
    rel_paths = request.form.getlist("rel_paths")  # قد تكون فارغة
    saved = 0
    for i, f in enumerate(files):
        relp = rel_paths[i] if i < len(rel_paths) and rel_paths[i] else f.filename
        relp = relp.replace("\\", "/").lstrip("/")
        # منع الخروج من المجلد
        dest = os.path.abspath(os.path.join(target_dir, relp))
        if not (dest == target_dir or dest.startswith(target_dir + os.sep)):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        f.save(dest)
        saved += 1
    return jsonify({"ok": True, "saved": saved})


@app.route("/api/unzip", methods=["POST"])
def api_unzip():
    data = request.get_json(force=True)
    zip_path = safe_path(data.get("path", ""))
    if not zipfile.is_zipfile(zip_path):
        return jsonify({"error": "ليس ملف zip صالح"}), 400
    dest_dir = os.path.splitext(zip_path)[0]
    base_dest = dest_dir
    counter = 1
    while os.path.exists(dest_dir):
        dest_dir = f"{base_dest}_{counter}"
        counter += 1
    os.makedirs(dest_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(dest_dir)
    return jsonify({"ok": True, "extracted_to": rel(dest_dir)})


@app.route("/api/zip", methods=["POST"])
def api_zip():
    data = request.get_json(force=True)
    paths = data.get("paths", [])
    zip_name = data.get("zip_name", "archive.zip")
    if not zip_name.endswith(".zip"):
        zip_name += ".zip"
    cur_dir = safe_path(data.get("path", ""))
    out_path = os.path.join(cur_dir, zip_name)
    if os.path.exists(out_path):
        base, ext = os.path.splitext(out_path)
        counter = 1
        while os.path.exists(out_path):
            out_path = f"{base}_{counter}{ext}"
            counter += 1
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            full = safe_path(p)
            if os.path.isfile(full):
                zf.write(full, os.path.basename(full))
            elif os.path.isdir(full):
                base_name = os.path.basename(full.rstrip(os.sep))
                for root, dirs, files in os.walk(full):
                    for fn in files:
                        fp = os.path.join(root, fn)
                        arc = os.path.join(base_name, os.path.relpath(fp, full))
                        zf.write(fp, arc)
    return jsonify({"ok": True, "zip": rel(out_path)})


@app.route("/api/download")
def api_download():
    rp = request.args.get("path", "")
    full = safe_path(rp)
    if os.path.isdir(full):
        # نضغط المجلد مؤقتًا ونحمّله
        tmp = tempfile.mktemp(suffix=".zip")
        base_name = tmp[:-4]
        shutil.make_archive(base_name, "zip", full)
        return send_file(tmp, as_attachment=True,
                          download_name=os.path.basename(full) + ".zip")
    if not os.path.isfile(full):
        abort(404)
    return send_file(full, as_attachment=True, download_name=os.path.basename(full))


@app.route("/")
def index():
    return Response(HTML_PAGE, mimetype="text/html")


# --------- الواجهة (HTML/CSS/JS) ---------

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0">
<title>مدير الملفات</title>
<style>
  :root{
    --bg:#0f1117; --panel:#171a23; --panel2:#1e2230; --border:#2a2f3d;
    --text:#e7e9ee; --muted:#8b93a7; --accent:#5b8cff; --accent2:#3fd68a;
    --danger:#ff5b6b; --warn:#ffb84d;
  }
  *{box-sizing:border-box;}
  body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Tahoma,Arial,sans-serif;}
  header{position:sticky;top:0;z-index:10;background:var(--panel);border-bottom:1px solid var(--border);
    padding:10px 12px;display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
  header h1{font-size:16px;margin:0;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .path-bar{width:100%;overflow-x:auto;white-space:nowrap;padding:6px 2px;font-size:13px;color:var(--muted);}
  .path-bar span{cursor:pointer;color:var(--accent);}
  .path-bar span:hover{text-decoration:underline;}
  .toolbar{display:flex;gap:6px;overflow-x:auto;padding:8px 10px;background:var(--panel);border-bottom:1px solid var(--border);}
  .btn{background:var(--panel2);border:1px solid var(--border);color:var(--text);border-radius:8px;
    padding:8px 10px;font-size:13px;white-space:nowrap;display:flex;align-items:center;gap:5px;}
  .btn:active{background:var(--accent);}
  .btn.danger{color:var(--danger);}
  .btn.primary{background:var(--accent);border-color:var(--accent);}
  ul#listing{list-style:none;margin:0;padding:8px;}
  .item{display:flex;align-items:center;gap:10px;padding:12px 8px;border-bottom:1px solid var(--border);}
  .item .icon{font-size:22px;width:28px;text-align:center;}
  .item .info{flex:1;min-width:0;}
  .item .name{font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .item .meta{font-size:11px;color:var(--muted);}
  .item input[type=checkbox]{width:20px;height:20px;}
  .item .actions{font-size:20px;color:var(--muted);padding:4px 6px;}
  #dropzone{border:2px dashed var(--border);border-radius:10px;margin:10px;padding:16px;text-align:center;
    color:var(--muted);font-size:13px;}
  .fab{position:fixed;bottom:18px;left:18px;background:var(--accent);color:#fff;border-radius:50%;
    width:56px;height:56px;font-size:28px;display:flex;align-items:center;justify-content:center;
    box-shadow:0 4px 14px rgba(0,0,0,.4);border:none;z-index:20;}
  .modal-bg{position:fixed;inset:0;background:rgba(0,0,0,.6);display:none;align-items:flex-end;justify-content:center;z-index:50;}
  .modal-bg.show{display:flex;}
  .modal{background:var(--panel);border-radius:14px 14px 0 0;width:100%;max-width:600px;max-height:92vh;
    display:flex;flex-direction:column;overflow:hidden;}
  .modal.center{border-radius:14px;margin:auto;max-height:70vh;}
  .modal-head{padding:12px 14px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px;}
  .modal-head b{flex:1;font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .modal-body{padding:12px 14px;overflow:auto;flex:1;}
  .modal input[type=text]{width:100%;padding:10px;border-radius:8px;border:1px solid var(--border);
    background:var(--panel2);color:var(--text);font-size:15px;margin-top:8px;}
  textarea#editorArea{width:100%;height:60vh;background:#0b0d13;color:#d7ffd9;border:1px solid var(--border);
    border-radius:8px;padding:10px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;direction:ltr;text-align:left;}
  .close-x{background:none;border:none;color:var(--muted);font-size:22px;}
  .menu-list{list-style:none;margin:0;padding:6px;}
  .menu-list li{padding:14px 10px;border-bottom:1px solid var(--border);font-size:15px;}
  .menu-list li:active{background:var(--panel2);}
  .menu-list li.danger{color:var(--danger);}
  .toast{position:fixed;bottom:90px;left:50%;transform:translateX(-50%);background:#222;color:#fff;
    padding:10px 16px;border-radius:20px;font-size:13px;z-index:100;opacity:0;transition:opacity .3s;}
  .toast.show{opacity:1;}
  .empty{text-align:center;color:var(--muted);padding:40px 10px;font-size:14px;}
  .selbar{display:none;position:fixed;bottom:0;left:0;right:0;background:var(--panel);border-top:1px solid var(--border);
    padding:10px;display:none;justify-content:space-around;z-index:15;}
  .selbar.show{display:flex;}
  progress{width:100%;height:8px;}
</style>
</head>
<body>

<header>
  <h1>📁 مدير الملفات</h1>
  <div class="btn" id="refreshBtn">🔄</div>
</header>
<div class="toolbar" style="border-top:none;">
  <div class="path-bar" id="pathBar"></div>
</div>
<div class="toolbar">
  <div class="btn" id="upFilesBtn">⬆️ رفع ملفات</div>
  <div class="btn" id="upFolderBtn">📂 رفع مجلد</div>
  <div class="btn" id="newFolderBtn">➕ مجلد</div>
  <div class="btn" id="newFileBtn">📄 ملف جديد</div>
  <div class="btn" id="selectModeBtn">✅ تحديد</div>
</div>

<ul id="listing"></ul>
<div class="empty" id="emptyMsg" style="display:none;">المجلد فارغ</div>

<input type="file" id="fileInputMulti" multiple style="display:none;">
<input type="file" id="fileInputFolder" multiple webkitdirectory directory style="display:none;">

<button class="fab" id="fabAdd">＋</button>

<div class="selbar" id="selBar">
  <div class="btn" id="selZip">🗜️ ضغط</div>
  <div class="btn" id="selDownload">⬇️ تحميل</div>
  <div class="btn danger" id="selDelete">🗑️ حذف</div>
  <div class="btn" id="selCancel">إلغاء</div>
</div>

<!-- محرر النصوص -->
<div class="modal-bg" id="editorModal">
  <div class="modal" style="height:90vh;">
    <div class="modal-head">
      <button class="close-x" id="editorClose">✕</button>
      <b id="editorTitle">تحرير</b>
      <button class="btn primary" id="editorSave">حفظ</button>
    </div>
    <div class="modal-body"><textarea id="editorArea" spellcheck="false"></textarea></div>
  </div>
</div>

<!-- نافذة إدخال نص (اسم مجلد/ملف/إعادة تسمية) -->
<div class="modal-bg" id="promptModal">
  <div class="modal center">
    <div class="modal-head"><b id="promptTitle">إدخال</b></div>
    <div class="modal-body">
      <input type="text" id="promptInput">
      <div style="display:flex;gap:8px;margin-top:14px;">
        <button class="btn" id="promptCancel" style="flex:1;">إلغاء</button>
        <button class="btn primary" id="promptOk" style="flex:1;">تأكيد</button>
      </div>
    </div>
  </div>
</div>

<!-- قائمة إجراءات عنصر -->
<div class="modal-bg" id="itemMenu">
  <div class="modal">
    <div class="modal-head"><b id="itemMenuTitle">إجراءات</b></div>
    <ul class="menu-list" id="itemMenuList"></ul>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
let currentPath = "";
let selectMode = false;
let selected = new Set();
let currentItemForMenu = null;

const listingEl = document.getElementById('listing');
const pathBarEl = document.getElementById('pathBar');
const emptyMsg = document.getElementById('emptyMsg');

function toast(msg){
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  setTimeout(()=>t.classList.remove('show'), 2200);
}

async function api(url, opts={}){
  const res = await fetch(url, opts);
  let data;
  try{ data = await res.json(); }catch(e){ data = {}; }
  if(!res.ok){
    toast(data.error || ('خطأ: ' + res.status));
    throw new Error(data.error||'error');
  }
  return data;
}

function icon(item){
  if(item.is_dir) return "📁";
  const n = item.name.toLowerCase();
  if(n.endsWith('.zip')) return "🗜️";
  if(/\.(png|jpg|jpeg|gif|webp|svg)$/.test(n)) return "🖼️";
  if(/\.(mp4|mov|avi|mkv)$/.test(n)) return "🎞️";
  if(/\.(mp3|wav|m4a)$/.test(n)) return "🎵";
  if(/\.(py)$/.test(n)) return "🐍";
  if(/\.(js|ts|jsx|tsx)$/.test(n)) return "📜";
  if(/\.(html|htm)$/.test(n)) return "🌐";
  if(/\.(json|yml|yaml|toml)$/.test(n)) return "🧾";
  if(/\.(md)$/.test(n)) return "📝";
  return "📄";
}

function renderPathBar(){
  pathBarEl.innerHTML = "";
  const root = document.createElement('span');
  root.textContent = "🏠 الجذر";
  root.onclick = ()=>loadDir("");
  pathBarEl.appendChild(root);
  if(currentPath){
    const parts = currentPath.split('/');
    let acc = "";
    parts.forEach(p=>{
      acc = acc ? acc+'/'+p : p;
      const sep = document.createElement('span'); sep.textContent=" / "; sep.style.color="var(--muted)"; sep.style.cursor="default";
      pathBarEl.appendChild(sep);
      const s = document.createElement('span');
      s.textContent = p;
      const target = acc;
      s.onclick = ()=>loadDir(target);
      pathBarEl.appendChild(s);
    });
  }
}

async function loadDir(path){
  currentPath = path;
  const data = await api('/api/list?path='+encodeURIComponent(path));
  renderPathBar();
  listingEl.innerHTML = "";
  selected.clear();
  updateSelBar();
  if(data.items.length === 0){
    emptyMsg.style.display = 'block';
  } else {
    emptyMsg.style.display = 'none';
  }
  data.items.forEach(item=>{
    const li = document.createElement('li');
    li.className = 'item';
    const relPath = (currentPath ? currentPath+'/' : '') + item.name;

    const cb = document.createElement('input');
    cb.type='checkbox';
    cb.style.display = selectMode ? 'inline-block' : 'none';
    cb.onchange = ()=>{
      if(cb.checked) selected.add(relPath); else selected.delete(relPath);
      updateSelBar();
    };

    const ic = document.createElement('div'); ic.className='icon'; ic.textContent = icon(item);
    const info = document.createElement('div'); info.className='info';
    const name = document.createElement('div'); name.className='name'; name.textContent = item.name;
    const meta = document.createElement('div'); meta.className='meta';
    meta.textContent = item.is_dir ? 'مجلد' : (item.size_h + ' • ' + new Date(item.mtime*1000).toLocaleString('ar'));
    info.appendChild(name); info.appendChild(meta);

    const actions = document.createElement('div'); actions.className='actions'; actions.textContent='⋮';
    actions.onclick = (e)=>{ e.stopPropagation(); openItemMenu(item, relPath); };

    li.appendChild(cb); li.appendChild(ic); li.appendChild(info); li.appendChild(actions);

    li.onclick = ()=>{
      if(selectMode){ cb.checked = !cb.checked; cb.onchange(); return; }
      if(item.is_dir){ loadDir(relPath); }
      else { openFile(relPath); }
    };
    listingEl.appendChild(li);
  });
}

function updateSelBar(){
  const bar = document.getElementById('selBar');
  if(selectMode && selected.size>0) bar.classList.add('show');
  else bar.classList.remove('show');
}

document.getElementById('selectModeBtn').onclick = ()=>{
  selectMode = !selectMode;
  document.getElementById('selectModeBtn').style.background = selectMode ? 'var(--accent)':'';
  loadDir(currentPath);
};
document.getElementById('selCancel').onclick = ()=>{ selectMode=false; document.getElementById('selectModeBtn').style.background=''; loadDir(currentPath); };

document.getElementById('refreshBtn').onclick = ()=>loadDir(currentPath);

// فتح ملف للتحرير أو التحميل
async function openFile(relPath){
  const ext = relPath.toLowerCase();
  if(/\.(png|jpg|jpeg|gif|webp|svg|zip|mp4|mp3|mov|pdf)$/.test(ext)){
    window.location = '/api/download?path='+encodeURIComponent(relPath);
    return;
  }
  try{
    const data = await api('/api/read?path='+encodeURIComponent(relPath));
    document.getElementById('editorTitle').textContent = relPath.split('/').pop();
    document.getElementById('editorArea').value = data.content;
    document.getElementById('editorArea').dataset.path = relPath;
    document.getElementById('editorModal').classList.add('show');
  }catch(e){}
}
document.getElementById('editorClose').onclick = ()=>document.getElementById('editorModal').classList.remove('show');
document.getElementById('editorSave').onclick = async ()=>{
  const path = document.getElementById('editorArea').dataset.path;
  const content = document.getElementById('editorArea').value;
  await api('/api/write', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path, content})});
  toast('تم الحفظ ✅');
  document.getElementById('editorModal').classList.remove('show');
  loadDir(currentPath);
};

// نافذة prompt عامة
function promptBox(title, defVal=""){
  return new Promise(resolve=>{
    document.getElementById('promptTitle').textContent = title;
    const input = document.getElementById('promptInput');
    input.value = defVal;
    document.getElementById('promptModal').classList.add('show');
    input.focus();
    const ok = document.getElementById('promptOk');
    const cancel = document.getElementById('promptCancel');
    function cleanup(val){
      document.getElementById('promptModal').classList.remove('show');
      ok.onclick=null; cancel.onclick=null;
      resolve(val);
    }
    ok.onclick = ()=>cleanup(input.value.trim());
    cancel.onclick = ()=>cleanup(null);
  });
}

document.getElementById('newFolderBtn').onclick = async ()=>{
  const name = await promptBox('اسم المجلد الجديد');
  if(!name) return;
  try{
    await api('/api/mkdir', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:currentPath, name})});
    toast('تم إنشاء المجلد'); loadDir(currentPath);
  }catch(e){}
};
document.getElementById('newFileBtn').onclick = async ()=>{
  const name = await promptBox('اسم الملف الجديد (مثال: notes.txt)');
  if(!name) return;
  try{
    await api('/api/newfile', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:currentPath, name})});
    toast('تم إنشاء الملف'); loadDir(currentPath);
  }catch(e){}
};

// رفع الملفات
document.getElementById('upFilesBtn').onclick = ()=>document.getElementById('fileInputMulti').click();
document.getElementById('upFolderBtn').onclick = ()=>document.getElementById('fileInputFolder').click();
document.getElementById('fabAdd').onclick = ()=>document.getElementById('fileInputMulti').click();

async function uploadFiles(fileList){
  if(fileList.length===0) return;
  const fd = new FormData();
  fd.append('path', currentPath);
  for(const f of fileList){
    fd.append('files', f);
    fd.append('rel_paths', f.webkitRelativePath || f.name);
  }
  toast('جارِ الرفع... 📤');
  await api('/api/upload', {method:'POST', body:fd});
  toast('تم الرفع ✅');
  loadDir(currentPath);
}
document.getElementById('fileInputMulti').onchange = (e)=>uploadFiles(e.target.files).then(()=>e.target.value='');
document.getElementById('fileInputFolder').onchange = (e)=>uploadFiles(e.target.files).then(()=>e.target.value='');

// قائمة إجراءات عنصر
function openItemMenu(item, relPath){
  currentItemForMenu = {item, relPath};
  document.getElementById('itemMenuTitle').textContent = item.name;
  const ul = document.getElementById('itemMenuList');
  ul.innerHTML = "";
  const actions = [];
  if(!item.is_dir) actions.push(['✏️ تحرير/فتح', ()=>openFile(relPath)]);
  actions.push(['⬇️ تحميل', ()=>window.location='/api/download?path='+encodeURIComponent(relPath)]);
  if(!item.is_dir && item.name.toLowerCase().endsWith('.zip')){
    actions.push(['📦 فك الضغط هنا', async ()=>{
      await api('/api/unzip', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:relPath})});
      toast('تم فك الضغط'); loadDir(currentPath);
    }]);
  }
  actions.push(['🗜️ ضغط (zip)', async ()=>{
    const zname = await promptBox('اسم ملف الضغط', item.name+'.zip');
    if(!zname) return;
    await api('/api/zip', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({paths:[relPath], zip_name:zname, path:currentPath})});
    toast('تم إنشاء الأرشيف'); loadDir(currentPath);
  }]);
  actions.push(['✏️ إعادة تسمية', async ()=>{
    const nn = await promptBox('الاسم الجديد', item.name);
    if(!nn) return;
    try{
      await api('/api/rename', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:relPath, new_name:nn})});
      toast('تم التعديل'); loadDir(currentPath);
    }catch(e){}
  }]);
  actions.push(['🗑️ حذف', async ()=>{
    if(!confirm('حذف "'+item.name+'"؟')) return;
    await api('/api/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({paths:[relPath]})});
    toast('تم الحذف'); loadDir(currentPath);
  }]);

  actions.forEach(([label, fn])=>{
    const li = document.createElement('li');
    li.textContent = label;
    if(label.includes('حذف')) li.classList.add('danger');
    li.onclick = ()=>{ document.getElementById('itemMenu').classList.remove('show'); fn(); };
    ul.appendChild(li);
  });
  document.getElementById('itemMenu').classList.add('show');
}
document.getElementById('itemMenu').onclick = (e)=>{ if(e.target.id==='itemMenu') e.target.classList.remove('show'); };
document.getElementById('editorModal').onclick = (e)=>{ if(e.target.id==='editorModal') e.target.classList.remove('show'); };
document.getElementById('promptModal').onclick = (e)=>{ if(e.target.id==='promptModal') e.target.classList.remove('show'); };

// أزرار شريط التحديد
document.getElementById('selDelete').onclick = async ()=>{
  if(selected.size===0) return;
  if(!confirm('حذف '+selected.size+' عنصر؟')) return;
  await api('/api/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({paths:[...selected]})});
  toast('تم الحذف'); selectMode=false; loadDir(currentPath);
};
document.getElementById('selZip').onclick = async ()=>{
  if(selected.size===0) return;
  const zname = await promptBox('اسم ملف الضغط', 'archive.zip');
  if(!zname) return;
  await api('/api/zip', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({paths:[...selected], zip_name:zname, path:currentPath})});
  toast('تم إنشاء الأرشيف'); selectMode=false; loadDir(currentPath);
};
document.getElementById('selDownload').onclick = ()=>{
  selected.forEach(p=>{
    window.open('/api/download?path='+encodeURIComponent(p), '_blank');
  });
};

loadDir("");
</script>
</body>
</html>
"""

if __name__ == "__main__":
    print("=" * 50)
    print("مدير الملفات يعمل الآن")
    print("المجلد الجذر:", ROOT_DIR)
    print("افتح Web Preview على المنفذ 8080")
    print("=" * 50)
    app.run(host="0.0.0.0", port=8080, debug=False)
