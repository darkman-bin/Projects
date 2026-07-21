#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
محرر وملفات مدير كامل - يعمل من Cloud Shell
File Manager + Text Editor with Code Execution
Run: python3 app.py
Then open browser on port 8080.
"""
import os
import io
import shutil
import zipfile
import tempfile
import mimetypes
import subprocess
import threading
import queue
from flask import Flask, request, jsonify, send_file, Response, abort

app = Flask(__name__)

# الجذر: المجلد الذي تشغل منه السكربت
ROOT_DIR = os.path.abspath(os.getcwd())
MAX_TEXT_SIZE = 3 * 1024 * 1024  # 3MB حد أقصى لفتح الملف كنص

# --------- إدارة العمليات (Terminal) ---------
current_process = None
output_queue = queue.Queue()

def enqueue_output(out, q):
    try:
        for line in iter(out.readline, b''):
            q.put(line.decode('utf-8', errors='replace'))
    except:
        pass
    finally:
        out.close()

# --------- أدوات مساعدة ---------
def safe_path(rel_path):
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

# --------- API لمدير الملفات ---------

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
    return jsonify({"root": ROOT_DIR, "path": rel(base), "items": items})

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

@app.route("/api/upload", methods=["POST"])
def api_upload():
    target_dir = safe_path(request.form.get("path", ""))
    os.makedirs(target_dir, exist_ok=True)
    files = request.files.getlist("files")
    rel_paths = request.form.getlist("rel_paths")
    saved = 0
    for i, f in enumerate(files):
        relp = rel_paths[i] if i < len(rel_paths) and rel_paths[i] else f.filename
        relp = relp.replace("\\", "/").lstrip("/")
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
        tmp = tempfile.mktemp(suffix=".zip")
        base_name = tmp[:-4]
        shutil.make_archive(base_name, "zip", full)
        return send_file(tmp, as_attachment=True, download_name=os.path.basename(full) + ".zip")
    if not os.path.isfile(full):
        abort(404)
    return send_file(full, as_attachment=True, download_name=os.path.basename(full))

# --------- API لتشغيل الأكواد (Execution) ---------

@app.route("/api/run", methods=["POST"])
def api_run():
    global current_process, output_queue
    if current_process and current_process.poll() is None:
        return jsonify({"error": "هناك عملية قيد التشغيل بالفعل"}), 400

    data = request.get_json(force=True)
    path = safe_path(data.get("path", ""))
    
    while not output_queue.empty():
        try: output_queue.get_nowait()
        except queue.Empty: break

    if path.endswith(".py"):
        cmd = ["python3", path]
    elif path.endswith(".js"):
        cmd = ["node", path]
    elif path.endswith(".sh"):
        cmd = ["bash", path]
    else:
        return jsonify({"error": "نوع الملف غير مدعوم للتشغيل"}), 400

    try:
        current_process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1, universal_newlines=False)
        threading.Thread(target=enqueue_output, args=(current_process.stdout, output_queue), daemon=True).start()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/console")
def api_console():
    global current_process, output_queue
    lines = []
    while not output_queue.empty():
        try:
            lines.append(output_queue.get_nowait())
        except queue.Empty:
            break
            
    running = current_process is not None and current_process.poll() is None
    return jsonify({"output": "".join(lines), "running": running})

@app.route("/api/stop", methods=["POST"])
def api_stop():
    global current_process
    if current_process and current_process.poll() is None:
        current_process.terminate()
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "لا توجد عملية للقيام بإيقافها"})

@app.route("/")
def index():
    return Response(HTML_PAGE, mimetype="text/html")


# --------- الواجهة (HTML/CSS/JS) ---------

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<!-- السماح بالتكبير والتصغير وتعديل العرض ليتناسب مع كافة الهواتف -->
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=yes">
<title>VS Code File Manager</title>
<!-- CodeMirror CSS -->
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.css">
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/theme/monokai.min.css">

<style>
  :root{
    --bg:#0f1117; --panel:#171a23; --panel2:#1e2230; --border:#2a2f3d;
    --text:#e7e9ee; --muted:#8b93a7; --accent:#5b8cff; --accent2:#3fd68a;
    --danger:#ff5b6b; --warn:#ffb84d;
  }
  *{box-sizing:border-box;}
  html, body{margin:0;padding:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Tahoma,Arial,sans-serif;width:100%;height:100%;}
  
  header{position:sticky;top:0;z-index:10;background:var(--panel);border-bottom:1px solid var(--border);
    padding:10px 12px;display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
  header h1{font-size:16px;margin:0;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  
  .path-bar{width:100%;overflow-x:auto;white-space:nowrap;padding:6px 2px;font-size:13px;color:var(--muted);direction:ltr;text-align:right;}
  .path-bar span{cursor:pointer;color:var(--accent);}
  .path-bar span:hover{text-decoration:underline;}
  
  .toolbar{display:flex;gap:6px;overflow-x:auto;padding:8px 10px;background:var(--panel);border-bottom:1px solid var(--border);}
  .btn{background:var(--panel2);border:1px solid var(--border);color:var(--text);border-radius:8px;
    padding:8px 10px;font-size:13px;white-space:nowrap;display:flex;align-items:center;gap:5px;cursor:pointer;}
  .btn:active{background:var(--accent);}
  .btn.danger{color:var(--danger);}
  .btn.primary{background:var(--accent);border-color:var(--accent);}
  .btn.success{background:var(--accent2);border-color:var(--accent2);color:#000;}
  
  ul#listing{list-style:none;margin:0;padding:8px;}
  .item{display:flex;align-items:center;gap:10px;padding:12px 8px;border-bottom:1px solid var(--border);cursor:pointer;}
  .item:hover{background:var(--panel2);}
  .item .icon{font-size:22px;width:28px;text-align:center;}
  .item .info{flex:1;min-width:0;direction:ltr;text-align:left;}
  .item .name{font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
  .item .meta{font-size:11px;color:var(--muted);text-align:right;}
  .item input[type=checkbox]{width:20px;height:20px;}
  .item .actions{font-size:20px;color:var(--muted);padding:4px 6px;}
  
  .fab{position:fixed;bottom:18px;left:18px;background:var(--accent);color:#fff;border-radius:50%;
    width:56px;height:56px;font-size:28px;display:flex;align-items:center;justify-content:center;
    box-shadow:0 4px 14px rgba(0,0,0,.4);border:none;z-index:20;cursor:pointer;}
    
  /* نافذة المحرر وتصحيح التجاوب مع الهواتف */
  .modal-bg{position:fixed;inset:0;background:rgba(0,0,0,.7);display:none;align-items:center;justify-content:center;z-index:50;padding:10px;}
  .modal-bg.show{display:flex;}
  
  .modal{background:var(--panel);border-radius:12px;width:100%;max-width:900px;height:92dvh;
    display:flex;flex-direction:column;overflow:hidden;border:1px solid var(--border);}
  .modal.center{height:auto;max-height:80dvh;}
  
  /* رأس النافذة الأزرار أصبحت ثابته وواضحة دائماً */
  .modal-head{padding:10px 12px;background:var(--panel);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:6px;flex-shrink:0;}
  .modal-head b{flex:1;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:ltr;text-align:left;}
  
  .modal-body{display:flex;flex-direction:column;overflow:hidden;flex:1;min-height:0;position:relative;}
  .modal input[type=text]{width:100%;padding:10px;border-radius:8px;border:1px solid var(--border);
    background:var(--panel2);color:var(--text);font-size:15px;margin-top:8px;}
    
  /* ضبط التمرير في CodeMirror خصيصاً للجوالات */
  #codeEditorContainer { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
  .CodeMirror { flex: 1; height: 100% !important; font-size: 13px; direction:ltr; text-align:left; font-family: ui-monospace, Menlo, Consolas, monospace;}
  .CodeMirror-scroll { -webkit-overflow-scrolling: touch; }
  
  /* الطرفية (الكونسول) */
  #terminalPanel { height: 160px; background: #000; border-top: 2px solid var(--border); display: none; flex-direction: column; flex-shrink: 0; }
  #terminalHeader { padding: 6px 10px; background: #222; font-size: 12px; color: #aaa; display: flex; justify-content: space-between; }
  #terminalOutput { flex: 1; overflow-y: auto; padding: 10px; color: #0f0; font-family: ui-monospace, Consolas, monospace; font-size: 12px; direction: ltr; white-space: pre-wrap; word-break: break-all; -webkit-overflow-scrolling: touch; }
  
  .close-x{background:none;border:none;color:var(--muted);font-size:22px;cursor:pointer;padding:0 5px;}
  .menu-list{list-style:none;margin:0;padding:6px;}
  .menu-list li{padding:14px 10px;border-bottom:1px solid var(--border);font-size:15px;cursor:pointer;}
  .menu-list li:active{background:var(--panel2);}
  .menu-list li.danger{color:var(--danger);}
  
  .toast{position:fixed;bottom:90px;left:50%;transform:translateX(-50%);background:#222;color:#fff;
    padding:10px 16px;border-radius:20px;font-size:13px;z-index:100;opacity:0;transition:opacity .3s;}
  .toast.show{opacity:1;}
  .empty{text-align:center;color:var(--muted);padding:40px 10px;font-size:14px;}
  
  .selbar{display:none;position:fixed;bottom:0;left:0;right:0;background:var(--panel);border-top:1px solid var(--border);
    padding:10px;justify-content:space-around;z-index:15;}
  .selbar.show{display:flex;}
</style>
</head>
<body>

<header>
  <h1>📁 VS Code File Manager</h1>
  <div class="btn" id="refreshBtn">🔄</div>
</header>
<div class="toolbar" style="border-top:none;">
  <div class="path-bar" id="pathBar"></div>
</div>
<div class="toolbar">
  <div class="btn" id="upFilesBtn">⬆️ ملفات</div>
  <div class="btn" id="upFolderBtn">📂 مجلد</div>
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

<!-- محرر النصوص CodeMirror -->
<div class="modal-bg" id="editorModal">
  <div class="modal">
    <div class="modal-head">
      <button class="close-x" id="editorClose">✕</button>
      <b id="editorTitle">تحرير</b>
      <button class="btn success" id="editorRun" style="display:none;">▶ تشغيل</button>
      <button class="btn danger" id="editorStop" style="display:none;">⏹ إيقاف</button>
      <button class="btn primary" id="editorSave">💾 حفظ</button>
    </div>
    <div class="modal-body">
      <div id="codeEditorContainer"></div>
      
      <!-- الكونسول -->
      <div id="terminalPanel">
        <div id="terminalHeader">
          <span>Terminal Output</span>
          <span style="cursor:pointer;color:#fff;" id="clearTerminal">🗑 مسح</span>
        </div>
        <div id="terminalOutput"></div>
      </div>
    </div>
  </div>
</div>

<!-- نافذة إدخال نص -->
<div class="modal-bg" id="promptModal">
  <div class="modal center" style="padding:15px;">
    <div class="modal-head"><b id="promptTitle">إدخال</b></div>
    <div class="modal-body" style="padding:0;">
      <input type="text" id="promptInput">
      <div style="display:flex;gap:8px;margin-top:14px;">
        <button class="btn" id="promptCancel" style="flex:1;">إلغاء</button>
        <button class="btn primary" id="promptOk" style="flex:1;">تأكيد</button>
      </div>
    </div>
  </div>
</div>

<!-- قائمة الإجراءات -->
<div class="modal-bg" id="itemMenu">
  <div class="modal center">
    <div class="modal-head"><b id="itemMenuTitle" style="direction:ltr; text-align:left;">إجراءات</b></div>
    <ul class="menu-list" id="itemMenuList"></ul>
  </div>
</div>

<div class="toast" id="toast"></div>

<!-- CodeMirror JS Libraries -->
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/codemirror.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/python/python.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/javascript/javascript.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/xml/xml.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/css/css.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/htmlmixed/htmlmixed.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.13/mode/shell/shell.min.js"></script>

<script>
let currentPath = "";
let selectMode = false;
let selected = new Set();
let currentItemForMenu = null;
let codeEditor = null;
let consoleInterval = null;

const listingEl = document.getElementById('listing');
const pathBarEl = document.getElementById('pathBar');
const emptyMsg = document.getElementById('emptyMsg');

// تهيئة محرر CodeMirror مع تفعيل lineWrapping لتناسب الجوالات
function initEditor() {
  if (codeEditor) return;
  codeEditor = CodeMirror(document.getElementById('codeEditorContainer'), {
    value: "",
    mode: "javascript",
    theme: "monokai",
    lineNumbers: true,
    lineWrapping: true, // التفاف الأسطر تلقائياً لعدم الخروج عن الشاشة
    matchBrackets: true,
    indentUnit: 4,
    smartIndent: true,
    viewportMargin: Infinity
  });
}

function getModeByExt(filename) {
  const ext = filename.split('.').pop().toLowerCase();
  switch(ext) {
    case 'py': return 'python';
    case 'js': case 'json': return 'javascript';
    case 'html': case 'htm': return 'htmlmixed';
    case 'css': return 'css';
    case 'sh': return 'shell';
    case 'xml': return 'xml';
    default: return 'javascript';
  }
}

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
  if(/\.(sh|bash)$/.test(n)) return "💻";
  if(/\.(json|yml|yaml|toml)$/.test(n)) return "🧾";
  if(/\.(md)$/.test(n)) return "📝";
  return "📄";
}

function renderPathBar(){
  pathBarEl.innerHTML = "";
  const root = document.createElement('span');
  root.textContent = "الجذر 🏠";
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

// دوال الطرفية (Console)
function startConsolePolling() {
  const terminalOut = document.getElementById('terminalOutput');
  if(consoleInterval) clearInterval(consoleInterval);
  document.getElementById('editorStop').style.display = 'flex';
  
  consoleInterval = setInterval(async ()=>{
    try {
      const res = await fetch('/api/console');
      const data = await res.json();
      if(data.output) {
        terminalOut.textContent += data.output;
        terminalOut.scrollTop = terminalOut.scrollHeight;
      }
      if(!data.running) {
        clearInterval(consoleInterval);
        document.getElementById('editorStop').style.display = 'none';
        terminalOut.textContent += "\n[انتهى التنفيذ]";
        terminalOut.scrollTop = terminalOut.scrollHeight;
      }
    }catch(e){}
  }, 1000);
}

document.getElementById('editorRun').onclick = async () => {
  const path = document.getElementById('codeEditorContainer').dataset.path;
  document.getElementById('terminalPanel').style.display = 'flex';
  document.getElementById('terminalOutput').textContent = "جارِ التشغيل...\n";
  try {
    await api('/api/run', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path})});
    startConsolePolling();
  } catch(e) {}
};

document.getElementById('editorStop').onclick = async () => {
  await api('/api/stop', {method:'POST'});
  toast('تم الإيقاف');
};

document.getElementById('clearTerminal').onclick = () => {
  document.getElementById('terminalOutput').textContent = "";
};

// فتح ملف
async function openFile(relPath){
  const ext = relPath.toLowerCase();
  if(/\.(png|jpg|jpeg|gif|webp|svg|zip|mp4|mp3|mov|pdf)$/.test(ext)){
    window.location = '/api/download?path='+encodeURIComponent(relPath);
    return;
  }
  try{
    const data = await api('/api/read?path='+encodeURIComponent(relPath));
    document.getElementById('editorTitle').textContent = relPath.split('/').pop();
    
    initEditor();
    codeEditor.setOption("mode", getModeByExt(relPath));
    codeEditor.setValue(data.content);
    document.getElementById('codeEditorContainer').dataset.path = relPath;
    
    if(/\.(py|js|sh)$/.test(ext)) {
        document.getElementById('editorRun').style.display = 'flex';
    } else {
        document.getElementById('editorRun').style.display = 'none';
        document.getElementById('editorStop').style.display = 'none';
    }
    
    document.getElementById('terminalPanel').style.display = 'none';
    document.getElementById('terminalOutput').textContent = "";
    
    document.getElementById('editorModal').classList.add('show');
    
    // إعادة ضبط الحجم للحاسوب والجوال تلقائياً
    setTimeout(()=>{
      codeEditor.refresh();
    }, 150);
  }catch(e){}
}

document.getElementById('editorClose').onclick = ()=>{
    document.getElementById('editorModal').classList.remove('show');
    if(consoleInterval) clearInterval(consoleInterval);
};

document.getElementById('editorSave').onclick = async ()=>{
  const path = document.getElementById('codeEditorContainer').dataset.path;
  const content = codeEditor.getValue();
  await api('/api/write', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path, content})});
  toast('تم الحفظ ✅');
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
  const name = await promptBox('اسم الملف الجديد (مثال: script.py)');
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
  if(!item.is_dir) actions.push(['✏️ تحرير / عرض', ()=>openFile(relPath)]);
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

// إغلاق النوافذ عند النقر خارجها
window.onclick = (e)=>{
  if(e.target.id==='itemMenu') e.target.classList.remove('show');
  if(e.target.id==='promptModal') e.target.classList.remove('show');
  if(e.target.id==='editorModal') {
      e.target.classList.remove('show');
      if(consoleInterval) clearInterval(consoleInterval);
  }
};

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
    print("VS Code File Manager")
    print("المجلد الجذر:", ROOT_DIR)
    print("افتح Web Preview على المنفذ 8080")
    print("=" * 50)
    app.run(host="0.0.0.0", port=8080, debug=False)
