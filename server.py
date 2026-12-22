#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OpsNotes - Backend API Server
FastAPI server providing REST APIs for snippets, markdown notes, FTS5 search, variables, and automated backups.
"""

import os
import re
import sys
import html
import json
import time
import uuid
import base64
import socket
import logging
import logging.handlers
import threading
import urllib.request
import webbrowser
from datetime import datetime
from contextlib import asynccontextmanager
from typing import Dict, Any, Optional, List

from fastapi import FastAPI, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse, FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn

import database
import similarity

from dotenv import load_dotenv

# PyInstaller実行時は .exe の隣を APP_DIR（data/.env/styles用）、同梱先を BUNDLE_DIR（static用）とする
IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if IS_FROZEN else os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR) if IS_FROZEN else APP_DIR

BASE_DIR = APP_DIR
STATIC_DIR = os.path.join(APP_DIR, "static") if os.path.isdir(os.path.join(APP_DIR, "static")) else os.path.join(BUNDLE_DIR, "static")
STYLES_DIR = os.path.join(APP_DIR, "styles")

# 直下の .env を読み込む。シェルで既に設定された環境変数は上書きしない
# (load_dotenv の既定動作)ため、`OPSNOTES_PORT=1234 python server.py` のような
# 一時的な指定を優先できる。
load_dotenv(os.path.join(APP_DIR, ".env"))

logger = logging.getLogger("opsnotes")

def env_flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")

# LAN内の一時共有リンクを他PCから閲覧できるよう既定で 0.0.0.0 で待ち受け、
# ミドルウェアで「管理画面・APIは127.0.0.1(自PC)のみ許可 / 外部IPは有効な共有リンクのみ閲覧許可」に厳格制限する。
HOST = os.environ.get("OPSNOTES_HOST", "0.0.0.0")
PORT = int(os.environ.get("OPSNOTES_PORT", "8420"))
# 自動リロードはファイル監視の子プロセスを常駐させるため、既定では無効にする
RELOAD = False if IS_FROZEN else env_flag("OPSNOTES_RELOAD", False)
LOG_FILE = os.environ.get("OPSNOTES_LOG_FILE", "").strip()
# --noconsole (GUI) 実行時は sys.stdout が None になるため、自動でファイルログへ切り替える
IS_WINDOWED = IS_FROZEN and (sys.stdout is None or sys.stderr is None)
if IS_WINDOWED and not LOG_FILE:
    LOG_FILE = os.path.join(APP_DIR, "data", "opsnotes.log")
# exe実行時は起動後に自動でブラウザを開く（環境変数 OPSNOTES_OPEN_BROWSER=0 で無効化可）
OPEN_BROWSER = env_flag("OPSNOTES_OPEN_BROWSER", IS_FROZEN)

# 外部IP（LAN内の他PC）に許可するGETパス（ホワイトリスト方式）
_LOCAL_CLIENT_HOSTS = {"127.0.0.1", "::1"}
_PUBLIC_SHARE_PATH_RE = re.compile(
    r"^(/share/[A-Za-z0-9_-]{16,128}(/images/[A-Za-z0-9_.\-]+)?|/favicon\.ico|/static/favicon\.(ico|png))$"
)

def get_lan_ip() -> str:
    """共有リンク生成用に自PCのLANプライベートIPアドレスを取得する"""
    override = os.environ.get("OPSNOTES_SHARE_HOST", "").strip()
    if override:
        return override
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # 実際にパケットは送信せず、OSのルーティングテーブルから送信元LAN IPを得る
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"

def configure_file_logging(log_file: str):
    """ログをファイルへ出力する。

    コンソールを持たない起動方法（Windowsのpythonw.exe、サービス実行など）では
    uvicorn既定のログ設定が sys.stderr を掴めず起動時に例外で落ちる。
    ルートロガーを差し替えたうえで uvicorn には log_config=None を渡すことで回避する。
    """
    log_dir = os.path.dirname(os.path.abspath(log_file))
    os.makedirs(log_dir, exist_ok=True)

    handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s [%(name)s] %(message)s"))

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for existing in root.handlers[:]:
        root.removeHandler(existing)
    root.addHandler(handler)

    # uvicorn は自前のハンドラを持つため、ルートへ流し直す
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

def sanitize_tags(tags_input) -> List[str]:
    """タグの先頭の # や空白を除去し、重複を排除してクリーンなリストにする"""
    if not tags_input:
        return []
    if isinstance(tags_input, str):
        tags_input = [t.strip() for t in tags_input.replace("、", ",").split(",") if t.strip()]
    cleaned = []
    for t in tags_input:
        if not t:
            continue
        c = str(t).strip().lstrip("#").strip()
        if c and c not in cleaned:
            cleaned.append(c)
    return cleaned

TAGS_NORMALIZED_FLAG = "tags_normalized_v1"

def cleanup_existing_tags():
    """DB内の既存タグの # や余分な空白を除去して正規化（移行済みならスキップ）"""
    if database.get_setting(TAGS_NORMALIZED_FLAG) == "1":
        return

    with database.get_connection() as conn:
        cursor = conn.cursor()
        for table in ("snippets", "notes"):
            cursor.execute(f"SELECT id, tags FROM {table}")
            for row_id, tags_raw in cursor.fetchall():
                try:
                    t_list = json.loads(tags_raw) if tags_raw else []
                except Exception:
                    t_list = [tags_raw] if tags_raw else []
                cleaned_json = json.dumps(sanitize_tags(t_list))
                # 変化がない行までUPDATEするとFTS5同期トリガーが無駄に発火する
                if cleaned_json != tags_raw:
                    cursor.execute(f"UPDATE {table} SET tags = ? WHERE id = ?", (cleaned_json, row_id))
        conn.commit()

    database.set_setting(TAGS_NORMALIZED_FLAG, "1")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 起動処理
    print_banner(HOST, PORT, app.version)
    database.init_db()
    cleanup_existing_tags()
    # 旧 data/uploads/ のファイルをDBへ取り込み(初回のみ)、その上でバックアップを作る
    migrated = database.migrate_uploads_from_disk()
    if migrated:
        logger.info("Migrated %d image(s) from data/uploads into the database.", migrated)
    backup_file = database.create_startup_backup()
    if backup_file:
        logger.info("Database initialized. Startup backup created: %s", backup_file)
    else:
        logger.info("Database initialized. Startup backup skipped (recent backup exists).")
    yield
    logger.info("Server shutting down.")

app = FastAPI(
    title="OpsNotes",
    description="Command Knowledge & Snippet Management System with draw.io diagram creation & embedding",
    version="0.5.0",
    lifespan=lifespan
)

# CORSミドルウェアは意図的に設定していない。
# フロントエンドとAPIは同一オリジン(127.0.0.1:8420)から配信されるため不要で、
# allow_origins=["*"] にすると閲覧中の任意の外部サイトのJSが
# 同一オリジンポリシーを回避して全データを読み書きできてしまう。

@app.middleware("http")
async def local_admin_and_security_headers(request: Request, call_next):
    """自PC(127.0.0.1/::1)以外からの管理画面・APIアクセスを完全に遮断する。

    X-Forwarded-For 等のクライアント偽装可能なヘッダーは一切信頼せず、
    TCPソケットの接続元IP (request.client.host) のみで判定する。
    外部IPからは有効な一時共有リンクのGETリクエストのみを許可する。
    """
    client_host = request.client.host if request.client else ""
    is_local = client_host in _LOCAL_CLIENT_HOSTS

    if not is_local:
        if request.method != "GET" or not _PUBLIC_SHARE_PATH_RE.match(request.url.path):
            return JSONResponse(
                status_code=403,
                content={"detail": "Forbidden: management interface is restricted to localhost"},
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "Referrer-Policy": "no-referrer",
                    "Cache-Control": "no-store",
                },
            )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response

# ==========================================
# Snippets API
# ==========================================

@app.get("/api/snippets")
async def get_snippets(
    category: Optional[str] = None,
    tag: Optional[str] = None,
    favorite: Optional[int] = None,
    sort: str = "pinned_updated"
):
    """スニペット一覧取得"""
    with database.get_connection() as conn:
        cursor = conn.cursor()
        query = "SELECT * FROM snippets WHERE 1=1"
        params = []

        if category and category != "all":
            query += " AND category = ?"
            params.append(category)

        if favorite is not None and favorite == 1:
            query += " AND favorite = 1"

        if sort == "pinned_updated":
            query += " ORDER BY pinned DESC, updated_at DESC"
        elif sort == "copies":
            query += " ORDER BY copy_count DESC"
        else:
            query += " ORDER BY id DESC"

        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]

        # JSONタグのパース
        results = []
        for r in rows:
            try:
                r["tags"] = json.loads(r["tags"])
            except Exception:
                r["tags"] = []
            results.append(r)

        if tag:
            norm_tag = tag.strip().lstrip("#").strip().lower()
            results = [r for r in results if any(t.lower() == norm_tag for t in r["tags"])]

        return results

@app.get("/api/snippets/{snippet_id}")
async def get_snippet(snippet_id: int):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM snippets WHERE id = ?", (snippet_id,))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Snippet not found")
        item = dict(row)
        try:
            item["tags"] = json.loads(item["tags"])
        except Exception:
            item["tags"] = []
        return item

@app.post("/api/snippets")
async def create_snippet(payload: Dict[str, Any]):
    title = payload.get("title", "").strip()
    command = payload.get("command", "").strip()
    if not title or not command:
        raise HTTPException(status_code=400, detail="Title and command are required")

    description = payload.get("description", "").strip()
    language = payload.get("language", "bash").strip()
    category = payload.get("category", "General").strip() or "General"
    tags = sanitize_tags(payload.get("tags", []))
    tags_json = json.dumps(tags)
    favorite = 1 if payload.get("favorite") else 0
    pinned = 1 if payload.get("pinned") else 0

    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO snippets (title, description, command, language, category, tags, favorite, pinned)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (title, description, command, language, category, tags_json, favorite, pinned))
        conn.commit()
        new_id = cursor.lastrowid

    return {"status": "ok", "id": new_id, "message": "Snippet created successfully"}

@app.put("/api/snippets/{snippet_id}")
async def update_snippet(snippet_id: int, payload: Dict[str, Any]):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM snippets WHERE id = ?", (snippet_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Snippet not found")

        title = payload.get("title", "").strip()
        command = payload.get("command", "").strip()
        if not title or not command:
            raise HTTPException(status_code=400, detail="Title and command are required")

        description = payload.get("description", "").strip()
        language = payload.get("language", "bash").strip()
        category = payload.get("category", "General").strip() or "General"
        tags = sanitize_tags(payload.get("tags", []))
        tags_json = json.dumps(tags)
        favorite = 1 if payload.get("favorite") else 0
        pinned = 1 if payload.get("pinned") else 0

        cursor.execute("""
        UPDATE snippets
        SET title = ?, description = ?, command = ?, language = ?, category = ?, tags = ?,
            favorite = ?, pinned = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """, (title, description, command, language, category, tags_json, favorite, pinned, snippet_id))
        conn.commit()

    return {"status": "ok", "message": "Snippet updated"}

@app.delete("/api/snippets/{snippet_id}")
async def delete_snippet(snippet_id: int):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM snippets WHERE id = ?", (snippet_id,))
        conn.commit()
    return {"status": "ok", "message": "Snippet deleted"}

@app.post("/api/snippets/{snippet_id}/copy")
async def record_snippet_copy(snippet_id: int):
    """クリップボードコピー時のカウントアップ"""
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE snippets SET copy_count = copy_count + 1 WHERE id = ?", (snippet_id,))
        conn.commit()
    return {"status": "ok"}

# ==========================================
# Notes API
# ==========================================

@app.get("/api/notes")
async def get_notes(
    category: Optional[str] = None,
    tag: Optional[str] = None,
    favorite: Optional[int] = None
):
    """メモ一覧取得"""
    with database.get_connection() as conn:
        cursor = conn.cursor()
        query = "SELECT id, title, category, tags, favorite, pinned, created_at, updated_at, SUBSTR(content, 1, 150) as summary FROM notes WHERE 1=1"
        params = []

        if category and category != "all":
            query += " AND category = ?"
            params.append(category)

        if favorite is not None and favorite == 1:
            query += " AND favorite = 1"

        query += " ORDER BY pinned DESC, created_at DESC, id DESC"
        cursor.execute(query, params)
        rows = [dict(r) for r in cursor.fetchall()]

        results = []
        for r in rows:
            try:
                r["tags"] = json.loads(r["tags"])
            except Exception:
                r["tags"] = []
            results.append(r)

        if tag:
            norm_tag = tag.strip().lstrip("#").strip().lower()
            results = [r for r in results if any(t.lower() == norm_tag for t in r["tags"])]

        return results

@app.get("/api/notes/{note_id}")
async def get_note(note_id: int):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM notes WHERE id = ?", (note_id,))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Note not found")
        item = dict(row)
        try:
            item["tags"] = json.loads(item["tags"])
        except Exception:
            item["tags"] = []
        return item

@app.post("/api/notes")
async def create_note(payload: Dict[str, Any]):
    title = payload.get("title", "").strip() or "無題のメモ"
    content = payload.get("content", "")
    category = payload.get("category", "General").strip() or "General"
    tags = sanitize_tags(payload.get("tags", []))
    tags_json = json.dumps(tags)
    favorite = 1 if payload.get("favorite") else 0
    pinned = 1 if payload.get("pinned") else 0

    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO notes (title, content, category, tags, favorite, pinned)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (title, content, category, tags_json, favorite, pinned))
        conn.commit()
        new_id = cursor.lastrowid

    return {"status": "ok", "id": new_id, "message": "Note created"}

@app.put("/api/notes/{note_id}")
async def update_note(note_id: int, payload: Dict[str, Any]):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM notes WHERE id = ?", (note_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Note not found")

        title = payload.get("title", "").strip() or "無題のメモ"
        content = payload.get("content", "")
        category = payload.get("category", "General").strip() or "General"
        tags = sanitize_tags(payload.get("tags", []))
        tags_json = json.dumps(tags)
        favorite = 1 if payload.get("favorite") else 0
        pinned = 1 if payload.get("pinned") else 0

        cursor.execute("""
        UPDATE notes
        SET title = ?, content = ?, category = ?, tags = ?,
            favorite = ?, pinned = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """, (title, content, category, tags_json, favorite, pinned, note_id))
        conn.commit()

    return {"status": "ok", "message": "Note updated"}

@app.delete("/api/notes/{note_id}")
async def delete_note(note_id: int):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()
    # 削除したメモだけが参照していた画像を回収する（H-6対策）
    removed = database.cleanup_orphan_images()
    return {"status": "ok", "message": "Note deleted", "orphan_images_removed": removed}

@app.get("/api/notes/{note_id}/related")
async def get_related_notes(note_id: int, limit: int = 3):
    """TF-IDFに基づき対象ノートと類似度が高いメモ上位N件を取得"""
    with database.get_connection() as conn:
        cursor = conn.cursor()
        # メモ集合の変化を安価に検出し、変化がなければTF-IDF再計算も全文取得も省く
        cursor.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(updated_at), '') FROM notes"
        )
        corpus_key = tuple(cursor.fetchone())

        if not similarity.is_corpus_cached(corpus_key):
            cursor.execute("SELECT id, title, category, tags, content FROM notes")
            rows = [dict(r) for r in cursor.fetchall()]
            for r in rows:
                try:
                    r["tags"] = json.loads(r["tags"])
                except Exception:
                    r["tags"] = []
            similarity.build_corpus(corpus_key, rows)

    return similarity.find_related_notes(note_id, top_k=limit)

# ==========================================
# Temporary Share Links API (Read-only LAN Sharing)
# ==========================================

@app.get("/api/notes/{note_id}/shares")
async def list_note_shares(note_id: int):
    """指定ノートの有効な一時共有リンク一覧を取得（ローカル専用）"""
    lan_ip = get_lan_ip()
    base_url = f"http://{lan_ip}:{PORT}"
    shares = database.list_shared_links(note_id)
    for s in shares:
        s["url"] = f"{base_url}/share/{s['token']}"
    return {"base_url": base_url, "lan_ip": lan_ip, "shares": shares}

@app.post("/api/notes/{note_id}/shares")
async def create_note_share(note_id: int, payload: Dict[str, Any]):
    """指定ノートの一時共有リンクを発行（ローカル専用）"""
    expires_hours = payload.get("expires_hours", 24)
    if expires_hours is not None:
        try:
            expires_hours = float(expires_hours)
            if expires_hours <= 0:
                expires_hours = None
            elif expires_hours > 24 * 365:
                expires_hours = 24 * 365
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid expires_hours")
    try:
        item = database.create_shared_link(note_id, expires_hours=expires_hours)
    except ValueError:
        raise HTTPException(status_code=404, detail="Note not found")
    lan_ip = get_lan_ip()
    item["url"] = f"http://{lan_ip}:{PORT}/share/{item['token']}"
    return item

@app.delete("/api/shares/{token}")
async def delete_note_share(token: str):
    """一時共有リンクを即時失効（ローカル専用）"""
    ok = database.revoke_shared_link(token)
    if not ok:
        raise HTTPException(status_code=404, detail="Share link not found")
    return {"status": "ok"}

def _render_shared_note_html(note: Dict[str, Any], token: str) -> str:
    """閲覧専用の自己完結HTMLページを生成（XSS対策・他ノート非露出）"""
    title_esc = html.escape(note.get("title") or "無題のノート")
    category_esc = html.escape(note.get("category") or "General")
    tags = note.get("tags") or []
    tags_html = "".join(
        f'<span class="tag">#{html.escape(str(t))}</span>' for t in tags
    )
    expires_at = note.get("expires_at")
    expire_label = f"有効期限 (UTC): {html.escape(expires_at)}" if expires_at else "手動停止まで有効"

    # ノート内の /api/uploads/<fname> 参照をトークン付き共有画像URLへ変換
    content_raw = note.get("content") or ""
    content_rewritten = re.sub(
        r"/api/uploads/([A-Za-z0-9_.\-]+)",
        lambda m: f"/share/{token}/images/{m.group(1)}",
        content_raw,
    )
    # </script> 抜け出しを完全に防ぐ安全なJSON埋め込み
    safe_content_json = json.dumps(content_rewritten).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="robots" content="noindex, nofollow">
  <title>{title_esc} - OpsNotes (閲覧専用)</title>
  <link rel="icon" type="image/png" href="/static/favicon.png">
  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/styles/atom-one-dark.min.css">
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <script src="https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/highlight.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/dompurify@3.2.4/dist/purify.min.js"></script>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Hiragino Kaku Gothic ProN", "Yu Gothic", sans-serif;
      background: #181818;
      color: #d4d4d4;
      line-height: 1.75;
    }}
    .share-topbar {{
      position: sticky;
      top: 0;
      z-index: 10;
      background: #1e1e1e;
      border-bottom: 1px solid #3c3c3c;
      padding: 10px 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .share-brand {{
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      color: #ffffff;
    }}
    .share-icon {{
      width: 28px;
      height: 28px;
      border-radius: 7px;
      background: linear-gradient(135deg, #007acc, #4ec9b0);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 0.82rem;
      font-weight: 800;
      color: #fff;
    }}
    .share-badge {{
      font-size: 0.72rem;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(0, 122, 204, 0.2);
      color: #4ec9b0;
      border: 1px solid rgba(78, 201, 176, 0.35);
      font-weight: 600;
    }}
    .share-actions {{
      display: flex;
      align-items: center;
      gap: 10px;
      font-size: 0.78rem;
      color: #9da5b0;
    }}
    .btn-print {{
      background: #252526;
      color: #d4d4d4;
      border: 1px solid #3c3c3c;
      border-radius: 6px;
      padding: 6px 12px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}
    .btn-print:hover {{ background: #2e2e2f; border-color: #007acc; }}
    .share-container {{
      max-width: 960px;
      margin: 28px auto 60px;
      padding: 32px 40px;
      background: #202021;
      border: 1px solid #3c3c3c;
      border-radius: 10px;
    }}
    .doc-header {{
      border-bottom: 1px solid #3c3c3c;
      padding-bottom: 16px;
      margin-bottom: 24px;
    }}
    .doc-title {{
      margin: 6px 0 10px;
      font-size: 1.6rem;
      color: #ffffff;
    }}
    .doc-meta {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      font-size: 0.78rem;
      color: #9da5b0;
    }}
    .badge-cat {{
      background: #252526;
      border: 1px solid #3c3c3c;
      padding: 2px 8px;
      border-radius: 4px;
      color: #4ec9b0;
      font-weight: 600;
    }}
    .tag {{
      background: #1a1a1a;
      border: 1px solid #3c3c3c;
      padding: 1px 7px;
      border-radius: 12px;
      color: #9cdcfe;
    }}
    .md-body h1, .md-body h2, .md-body h3 {{
      color: #ffffff;
      border-bottom: 1px solid #3c3c3c;
      padding-bottom: 0.25em;
      margin-top: 1.4em;
    }}
    .md-body pre {{
      background: #161616;
      border: 1px solid #3c3c3c;
      border-radius: 6px;
      padding: 12px 16px;
      overflow-x: auto;
    }}
    .md-body code {{
      font-family: Consolas, Monaco, monospace;
      background: #252526;
      padding: 2px 5px;
      border-radius: 4px;
      font-size: 0.88em;
      color: #9cdcfe;
    }}
    .md-body pre code {{ background: transparent; padding: 0; color: inherit; }}
    .md-body table {{ width: 100%; border-collapse: collapse; margin: 14px 0; }}
    .md-body th, .md-body td {{ border: 1px solid #3c3c3c; padding: 8px 12px; text-align: left; }}
    .md-body th {{ background: #252526; }}
    .md-body img {{ max-width: 100%; height: auto; border-radius: 6px; border: 1px solid #3c3c3c; margin: 12px 0; }}
    .md-body blockquote {{
      margin: 14px 0;
      padding: 10px 16px;
      border-left: 4px solid #007acc;
      background: rgba(0, 122, 204, 0.08);
      border-radius: 0 6px 6px 0;
    }}
    .drawio-embed {{
      margin: 16px 0;
      border: 1px solid #3c3c3c;
      border-radius: 8px;
      overflow: hidden;
      background: #1e1e1e;
    }}
    .drawio-embed-header {{
      padding: 6px 14px;
      background: #252526;
      border-bottom: 1px solid #3c3c3c;
      font-size: 0.82rem;
      font-weight: 600;
      color: #4ec9b0;
    }}
    .drawio-embed-body {{
      padding: 16px;
      display: flex;
      justify-content: center;
      overflow-x: auto;
    }}
    .drawio-embed-body svg {{ max-width: 100%; height: auto; }}
    @media print {{
      body {{ background: #fff; color: #0f172a; }}
      .share-topbar {{ display: none !important; }}
      .share-container {{ border: none; margin: 0; padding: 0; background: #fff; max-width: none; }}
      .doc-title, .md-body h1, .md-body h2, .md-body h3 {{ color: #0f172a; border-color: #cbd5e1; }}
      .md-body pre {{ background: #f8fafc; border-color: #e2e8f0; }}
      .md-body th {{ background: #f1f5f9; }}
      .md-body th, .md-body td {{ border-color: #cbd5e1; }}
      .drawio-embed, .drawio-embed-body, .drawio-embed svg {{ background: #fff !important; border-color: #e2e8f0; }}
    }}
  </style>
</head>
<body>
  <header class="share-topbar">
    <div class="share-brand">
      <span class="share-icon">ON</span>
      <span>OpsNotes</span>
      <span class="share-badge"><i class="fa-solid fa-eye"></i> 閲覧専用 (一時共有)</span>
    </div>
    <div class="share-actions">
      <span>{expire_label}</span>
      <button type="button" class="btn-print" onclick="window.print()">
        <i class="fa-solid fa-file-pdf"></i> PDF出力 / 印刷
      </button>
    </div>
  </header>
  <main class="share-container">
    <div class="doc-header">
      <div class="doc-meta">
        <span class="badge-cat"><i class="fa-solid fa-folder"></i> {category_esc}</span>
        {tags_html}
      </div>
      <h1 class="doc-title">{title_esc}</h1>
    </div>
    <article class="md-body" id="sharedContent"></article>
  </main>
  <script>
    const rawMd = {safe_content_json};
    const container = document.getElementById('sharedContent');
    function sanitize(dirty) {{
      if (window.DOMPurify) {{
        return window.DOMPurify.sanitize(dirty, {{ ADD_TAGS: ['use'], ADD_ATTR: ['target'], FORBID_TAGS: ['style'] }});
      }}
      return '';
    }}
    if (window.marked) {{
      window.marked.setOptions({{ breaks: true, gfm: true }});
      container.innerHTML = sanitize(window.marked.parse(rawMd));
      // draw.io 構成図ブロックを閲覧専用SVGとして展開
      container.querySelectorAll('pre code.language-drawio, pre code.lang-drawio').forEach(codeEl => {{
        try {{
          const raw = codeEl.textContent.trim();
          if (!raw.startsWith('{{')) return;
          const data = JSON.parse(raw);
          if (!data || !data.svg) return;
          const wrap = document.createElement('div');
          wrap.className = 'drawio-embed';
          const hdr = document.createElement('div');
          hdr.className = 'drawio-embed-header';
          hdr.textContent = data.title || 'draw.io 構成図';
          const body = document.createElement('div');
          body.className = 'drawio-embed-body';
          body.innerHTML = sanitize(data.svg);
          wrap.appendChild(hdr);
          wrap.appendChild(body);
          const pre = codeEl.closest('pre');
          if (pre && pre.parentNode) pre.parentNode.replaceChild(wrap, pre);
        }} catch (_) {{}}
      }});
      if (window.hljs) {{
        container.querySelectorAll('pre code').forEach(block => window.hljs.highlightElement(block));
      }}
    }} else {{
      container.textContent = rawMd;
    }}
  </script>
</body>
</html>"""

@app.get("/share/{token}")
async def view_shared_note(token: str):
    """一時共有リンクによる閲覧専用ページ（LAN内からアクセス可）"""
    note = database.get_shared_note_by_token(token)
    if not note:
        return HTMLResponse(
            content="""<!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8"><title>リンク無効 - OpsNotes</title>
            <style>body{font-family:sans-serif;background:#181818;color:#d4d4d4;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;}
            .box{text-align:center;padding:32px 40px;background:#202021;border:1px solid #3c3c3c;border-radius:10px;max-width:460px;}
            h1{font-size:1.25rem;color:#fff;margin:0 0 10px;}p{font-size:0.9rem;color:#9da5b0;margin:0;}</style></head>
            <body><div class="box"><h1>この共有リンクは無効または期限切れです</h1>
            <p>リンクの有効期限が切れたか、作成者によって共有が停止されています。</p></div></body></html>""",
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    return HTMLResponse(
        content=_render_shared_note_html(note, token),
        headers={"Cache-Control": "no-store"},
    )

@app.get("/share/{token}/images/{filename}")
async def get_shared_note_image(token: str, filename: str):
    """共有対象ノート本文が参照している画像のみを配信（他ノートの画像は拒否）"""
    note = database.get_shared_note_by_token(token)
    if not note:
        raise HTTPException(status_code=404, detail="Share link not found")
    safe_filename = os.path.basename(filename)
    referenced = database.extract_referenced_images(note.get("content") or "")
    if safe_filename not in referenced:
        raise HTTPException(status_code=403, detail="Image not referenced by this shared note")
    row = database.get_image(safe_filename)
    if row is None:
        raise HTTPException(status_code=404, detail="Image not found")
    return Response(
        content=row["data"],
        media_type=row["mime"],
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "no-store",
        },
    )

# ==========================================
# Custom Note Templates API
# ==========================================

@app.get("/api/templates")
async def get_templates():
    """カスタムひな形一覧を取得"""
    with database.get_connection() as conn:
        rows = conn.execute("SELECT * FROM templates ORDER BY id DESC").fetchall()
        results = []
        for r in rows:
            item = dict(r)
            try:
                item["tags"] = json.loads(item["tags"]) if item.get("tags") else []
            except Exception:
                item["tags"] = []
            results.append(item)
        return results

@app.post("/api/templates")
async def create_template(payload: Dict[str, Any]):
    """カスタムひな形を新規作成"""
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Template name is required")
    description = (payload.get("description") or "").strip()
    title_template = (payload.get("title_template") or "").strip() or name
    content = payload.get("content") or ""
    category = (payload.get("category") or "General").strip() or "General"
    tags = sanitize_tags(payload.get("tags", []))
    icon = (payload.get("icon") or "fa-file-lines").strip() or "fa-file-lines"
    color = (payload.get("color") or "#38bdf8").strip() or "#38bdf8"

    with database.get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO templates (name, description, title_template, content, category, tags, icon, color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (name, description, title_template, content, category, json.dumps(tags), icon, color),
        )
        new_id = cur.lastrowid
    return {"status": "ok", "id": new_id}

@app.put("/api/templates/{template_id}")
async def update_template(template_id: int, payload: Dict[str, Any]):
    """カスタムひな形を更新"""
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Template name is required")
    description = (payload.get("description") or "").strip()
    title_template = (payload.get("title_template") or "").strip() or name
    content = payload.get("content") or ""
    category = (payload.get("category") or "General").strip() or "General"
    tags = sanitize_tags(payload.get("tags", []))
    icon = (payload.get("icon") or "fa-file-lines").strip() or "fa-file-lines"
    color = (payload.get("color") or "#38bdf8").strip() or "#38bdf8"

    with database.get_connection() as conn:
        cur = conn.execute("SELECT id FROM templates WHERE id = ?", (template_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Template not found")
        conn.execute(
            """
            UPDATE templates
            SET name = ?, description = ?, title_template = ?, content = ?,
                category = ?, tags = ?, icon = ?, color = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (name, description, title_template, content, category, json.dumps(tags), icon, color, template_id),
        )
    return {"status": "ok"}

@app.delete("/api/templates/{template_id}")
async def delete_template(template_id: int):
    """カスタムひな形を削除"""
    with database.get_connection() as conn:
        cur = conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Template not found")
    return {"status": "ok"}

# ==========================================
# Variables API
# ==========================================

@app.get("/api/variables")
async def get_variables():
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM variables ORDER BY name ASC")
        return [dict(r) for r in cursor.fetchall()]

@app.post("/api/variables")
async def set_variable(payload: Dict[str, Any]):
    name = payload.get("name", "").strip().upper()
    default_value = payload.get("default_value", "").strip()
    description = payload.get("description", "").strip()

    if not name:
        raise HTTPException(status_code=400, detail="Variable name is required")

    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        INSERT INTO variables (name, default_value, description)
        VALUES (?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            default_value = excluded.default_value,
            description = excluded.description
        """, (name, default_value, description))
        conn.commit()

    return {"status": "ok", "message": f"Variable '{name}' updated"}

@app.delete("/api/variables/{name}")
async def delete_variable(name: str):
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM variables WHERE name = ?", (name.upper(),))
        conn.commit()
    return {"status": "ok"}

# ==========================================
# Search & Meta API
# ==========================================

@app.get("/api/search")
async def search(q: str):
    return database.search_all(q)

@app.get("/api/health")
async def health_check():
    """常駐監視用の軽量ヘルスチェック。

    プロセスが生きていてもDBに到達できない状態を検知するため、
    応答を返すだけでなく実際にクエリを1本通す。
    ウォッチドッグから頻繁に叩かれるので集計は行わない。
    """
    try:
        with database.get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"database unavailable: {e}")
    return {"status": "ok"}

@app.get("/api/meta")
async def get_meta():
    """サイドバー用のカテゴリ一覧・全タグ・集計メトリクスを取得"""
    with database.get_connection() as conn:
        cursor = conn.cursor()

        # スニペットとノートからカテゴリ集計
        cursor.execute("SELECT category, COUNT(*) as cnt FROM snippets GROUP BY category")
        s_cats = {r["category"]: r["cnt"] for r in cursor.fetchall()}

        cursor.execute("SELECT category, COUNT(*) as cnt FROM notes GROUP BY category")
        n_cats = {r["category"]: r["cnt"] for r in cursor.fetchall()}

        all_cats = set(list(s_cats.keys()) + list(n_cats.keys()))
        categories = []
        for c in sorted(all_cats):
            categories.append({
                "name": c,
                "snippet_count": s_cats.get(c, 0),
                "note_count": n_cats.get(c, 0)
            })

        # タグの抽出
        cursor.execute("SELECT tags FROM snippets UNION ALL SELECT tags FROM notes")
        tag_counts: Dict[str, int] = {}
        for r in cursor.fetchall():
            try:
                t_list = json.loads(r["tags"])
                for t in t_list:
                    c = str(t).strip().lstrip("#").strip()
                    if c:
                        tag_counts[c] = tag_counts.get(c, 0) + 1
            except Exception:
                pass

        tags = sorted([{"name": k, "count": v} for k, v in tag_counts.items()], key=lambda x: x["count"], reverse=True)

        # 全体メトリクス
        cursor.execute("SELECT COUNT(*), COALESCE(SUM(copy_count), 0) FROM snippets")
        s_total, copy_total = cursor.fetchone()

        cursor.execute("SELECT COUNT(*) FROM notes")
        n_total = cursor.fetchone()[0]

        return {
            "categories": categories,
            "tags": tags,
            "metrics": {
                "snippets_count": s_total,
                "notes_count": n_total,
                "copies_count": copy_total
            }
        }

# ==========================================
# Backup & Export/Import API
# ==========================================

@app.get("/api/backups")
async def get_backups():
    return database.list_backups()

@app.post("/api/backups")
async def create_backup():
    filename = database.create_backup()
    return {"status": "ok", "filename": filename, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

@app.get("/api/backups/settings")
async def get_backup_settings():
    """バックアップ保持世代数の設定を取得"""
    return {"max_generations": database.get_backup_max_generations()}

@app.post("/api/backups/settings")
async def update_backup_settings(payload: Dict[str, Any]):
    """バックアップ保持世代数の設定を更新"""
    val = payload.get("max_generations", 20)
    saved = database.set_backup_max_generations(val)
    return {"status": "ok", "max_generations": saved}

@app.post("/api/backups/{filename}/rollback")
async def rollback_backup(filename: str):
    """指定されたバックアップからDBをロールバック（復元）"""
    try:
        res = database.rollback_backup(filename)
        # DBが総入れ替えされるため、集計キーが偶然一致してもキャッシュを残さない
        similarity.invalidate_corpus()
        return res
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Backup file not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Rollback failed: {str(e)}")

@app.get("/api/export")
async def export_data():
    return database.export_all_data()

@app.post("/api/import")
async def import_data(payload: Dict[str, Any]):
    """JSONバックアップからデータを復元・追加"""
    snippets = payload.get("snippets", [])
    notes = payload.get("notes", [])
    variables = payload.get("variables", [])
    images = payload.get("images", [])
    templates = payload.get("templates", [])

    imported_snippets = 0
    imported_notes = 0
    imported_images = 0
    imported_templates = 0

    with database.get_connection() as conn:
        cursor = conn.cursor()

        for s in snippets:
            tags = json.dumps(s.get("tags", [])) if isinstance(s.get("tags"), list) else s.get("tags", "[]")
            cursor.execute("""
            INSERT INTO snippets (title, description, command, language, category, tags, favorite, pinned, copy_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                s.get("title", "Imported"),
                s.get("description", ""),
                s.get("command", ""),
                s.get("language", "bash"),
                s.get("category", "General"),
                tags,
                s.get("favorite", 0),
                s.get("pinned", 0),
                s.get("copy_count", 0)
            ))
            imported_snippets += 1

        for n in notes:
            tags = json.dumps(n.get("tags", [])) if isinstance(n.get("tags"), list) else n.get("tags", "[]")
            cursor.execute("""
            INSERT INTO notes (title, content, category, tags, favorite, pinned)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (
                n.get("title", "Imported Note"),
                n.get("content", ""),
                n.get("category", "General"),
                tags,
                n.get("favorite", 0),
                n.get("pinned", 0)
            ))
            imported_notes += 1

        for v in variables:
            name = v.get("name")
            val = v.get("default_value")
            desc = v.get("description", "")
            if name and val:
                cursor.execute("""
                INSERT OR REPLACE INTO variables (name, default_value, description)
                VALUES (?, ?, ?)
                """, (name, val, desc))

        for t in templates:
            t_name = (t.get("name") or "").strip()
            if not t_name:
                continue
            t_tags = json.dumps(sanitize_tags(t.get("tags", [])))
            cursor.execute("""
            INSERT INTO templates (name, description, title_template, content, category, tags, icon, color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                t_name,
                t.get("description", ""),
                t.get("title_template", t_name),
                t.get("content", ""),
                t.get("category", "General"),
                t_tags,
                t.get("icon", "fa-file-lines"),
                t.get("color", "#38bdf8"),
            ))
            imported_templates += 1

        conn.commit()

    # 画像(base64)を実体ごと復元する。エクスポート先で参照が壊れないようにする(H-5)
    for img in images:
        fname = img.get("filename")
        b64 = img.get("data_base64")
        mime = img.get("mime") or database.IMAGE_MIME_BY_EXT.get(
            os.path.splitext(fname or "")[1].lower(), "image/png"
        )
        if not fname or not b64:
            continue
        try:
            data = base64.b64decode(b64)
        except Exception:
            continue
        if len(data) > MAX_UPLOAD_BYTES:
            continue
        database.save_image(os.path.basename(fname), mime, data)
        imported_images += 1

    similarity.invalidate_corpus()

    return {
        "status": "ok",
        "imported_snippets": imported_snippets,
        "imported_notes": imported_notes,
        "imported_images": imported_images,
        "imported_templates": imported_templates,
    }

# ==========================================
# Static Files & SPA Fallback
# ==========================================

os.makedirs(STATIC_DIR, exist_ok=True)
os.makedirs(STYLES_DIR, exist_ok=True)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/styles", StaticFiles(directory=STYLES_DIR), name="styles")

@app.get("/api/preview-styles")
async def get_preview_styles():
    """stylesフォルダ内のカスタムCSSテーマ一覧を取得"""
    os.makedirs(STYLES_DIR, exist_ok=True)
    themes = [
        {"id": "default", "name": "デフォルト (テーマ連動)", "url": ""}
    ]
    
    # 既知のテーマ名の親切な表示名マッピング
    PRESET_NAMES = {
        "dark-terminal": "Dark Terminal (CRT緑)",
        "minimal": "Minimalist (洗練白黒)",
        "kawaii": "Kawaii Pop (パステルピンク)"
    }
    
    for f in sorted(os.listdir(STYLES_DIR)):
        if f.endswith(".css"):
            theme_id = f[:-4]
            name = PRESET_NAMES.get(theme_id, theme_id.replace("-", " ").replace("_", " ").title())
            themes.append({
                "id": theme_id,
                "name": name,
                "url": f"/styles/{f}"
            })
    return themes


# アップロード上限。base64は約1.33倍に膨らむため、body側とデコード後の両方で確認する。
# 旧 data/uploads/ のファイルは起動時に database.migrate_uploads_from_disk() でDBへ移行する。
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10MB

# ==========================================
# Image Upload & Static Asset API
#   画像の実体はDB(images テーブル)に格納する。これによりバックアップ・
#   エクスポート・ロールバックが画像を自動的に対象に含める(H-5対策)。
# ==========================================

@app.post("/api/upload-image")
async def upload_image(request: Request):
    """画像アップロードAPI (JSON base64形式)。実体はDBへ保存する。
    外部pip依存 (python-multipart) 不要で動作
    """
    try:
        body = await request.json()
        filename = body.get("filename", "image.png")
        data_uri = body.get("data", "")

        if not data_uri:
            raise HTTPException(status_code=400, detail="Image data is required")

        if "," in data_uri:
            header, b64_data = data_uri.split(",", 1)
        else:
            b64_data = data_uri

        # デコード前にbase64長からサイズを見積もり、巨大ペイロードを早期に弾く
        if len(b64_data) > MAX_UPLOAD_BYTES * 4 // 3 + 4:
            raise HTTPException(status_code=413, detail="Image exceeds size limit (10MB)")

        try:
            image_bytes = base64.b64decode(b64_data)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid base64 image data")

        if len(image_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds size limit (10MB)")

        # 拡張子ホワイトリスト。未許可(SVG含む)はPNGとして保存し、スクリプト実行を防ぐ
        ext = os.path.splitext(filename)[1].lower()
        mime = database.IMAGE_MIME_BY_EXT.get(ext)
        if mime is None:
            ext, mime = ".png", "image/png"

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = f"img_{timestamp}_{uuid.uuid4().hex[:6]}{ext}"
        database.save_image(safe_name, mime, image_bytes)

        return {
            "status": "ok",
            "filename": safe_name,
            "url": f"/api/uploads/{safe_name}",
            "original_name": filename,
            "size": len(image_bytes)
        }
    except HTTPException:
        # 自分で投げた 4xx はそのまま返す（generic except で500に化けさせない）
        raise
    except Exception as e:
        logger.error(f"Image upload failed: {e}")
        raise HTTPException(status_code=500, detail="Image upload failed")

@app.get("/api/uploads/{filename}")
async def get_uploaded_image(filename: str):
    """DBに保存された画像を提供"""
    safe_filename = os.path.basename(filename)
    row = database.get_image(safe_filename)
    if row is None:
        raise HTTPException(status_code=404, detail="Image not found")
    from fastapi.responses import Response
    # Content-Dispositionをinlineにし、万一SVG等が紛れてもダウンロード扱いにする
    return Response(
        content=row["data"],
        media_type=row["mime"],
        headers={"Content-Disposition": "inline"},
    )

@app.get("/favicon.ico")
async def favicon():
    ico_path = os.path.join(STATIC_DIR, "favicon.ico")
    if os.path.exists(ico_path):
        return FileResponse(ico_path, media_type="image/x-icon")
    raise HTTPException(status_code=404, detail="Favicon not found")

@app.get("/")
async def root():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return JSONResponse({"message": "OpsNotes server is running. Web UI not found in static/"})

_BANNER_PRINTED = False

def print_banner(host: str = HOST, port: int = PORT, version: str = "0.5.0"):
    """起動時にコンソールへOpsNotesのAsciiタイトルバナーを表示する。
    pyfiglet または art ライブラリを使用し、鮮やかなグラデーションカラーで描画する。
    """
    global _BANNER_PRINTED
    if _BANNER_PRINTED:
        return
    _BANNER_PRINTED = True

    # 環境変数 OPSNOTES_BANNER=0 で無効化可能
    if not env_flag("OPSNOTES_BANNER", True):
        return

    font_name = os.environ.get("OPSNOTES_BANNER_FONT", "ansi_shadow").strip()
    theme_name = os.environ.get("OPSNOTES_BANNER_THEME", "emerald").strip().lower()

    # テーマカラー定義 (start_rgb, end_rgb)
    color_themes = {
        "emerald": ((16, 255, 140), (0, 210, 255)),    # エメラルドグリーン → シアン
        "matrix": ((0, 255, 90), (0, 190, 140)),
        "cyberpunk": ((0, 245, 255), (255, 60, 210)),  # ネオンシアン → ネオンピンク/マゼンタ
        "sunset": ((255, 60, 120), (255, 190, 40)),    # マゼンタ → オレンジ
        "ocean": ((0, 150, 255), (0, 230, 210)),       # ディープブルー → アクア
    }
    start_rgb, end_rgb = color_themes.get(theme_name, color_themes["emerald"])

    ascii_art = ""
    # 1. pyfiglet を試行
    try:
        import pyfiglet
        ascii_art = pyfiglet.figlet_format("OpsNotes", font=font_name)
    except Exception:
        pass

    # 2. art を試行
    if not ascii_art:
        try:
            import art
            ascii_art = art.text2art("OpsNotes", font=font_name)
        except Exception:
            pass

    # 3. フォールバック表示（ansi_shadowフォントの静的ASCII）
    if not ascii_art:
        ascii_art = (
            " ██████╗ ██████╗ ███████╗███╗   ██╗ ██████╗ ████████╗███████╗███████╗\n"
            "██╔═══██╗██╔══██╗██╔════╝████╗  ██║██╔═══██╗╚══██╔══╝██╔════╝██╔════╝\n"
            "██║   ██║██████╔╝███████╗██╔██╗ ██║██║   ██║   ██║   █████╗  ███████╗\n"
            "██║   ██║██╔═══╝ ╚════██║██║╚██╗██║██║   ██║   ██║   ██╔══╝  ╚════██║\n"
            "╚██████╔╝██║     ███████║██║ ╚████║╚██████╔╝   ██║   ███████╗███████║\n"
            " ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝ ╚═════╝    ╚═╝   ╚══════╝╚══════╝\n"
        )

    # ANSIカラー装飾（TTYかつLOG_FILE未指定時のみ）
    is_tty = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
    use_color = is_tty and not LOG_FILE

    lines = [l for l in ascii_art.splitlines() if l.strip()]
    if not lines:
        lines = [ascii_art]

    if use_color:
        # 文字ごとの横方向グラデーション
        max_len = max((len(l) for l in lines), default=1)
        colored_art_lines = []
        for line in lines:
            chars = []
            for col, ch in enumerate(line):
                ratio = col / max(max_len - 1, 1)
                r = int(start_rgb[0] + (end_rgb[0] - start_rgb[0]) * ratio)
                g = int(start_rgb[1] + (end_rgb[1] - start_rgb[1]) * ratio)
                b = int(start_rgb[2] + (end_rgb[2] - start_rgb[2]) * ratio)
                chars.append(f"\033[38;2;{r};{g};{b}m{ch}")
            chars.append("\033[0m")
            colored_art_lines.append("".join(chars))

        # セパレーターバーのグラデーション
        sep_len = max(max_len, 58)
        sep_chars = []
        for col in range(sep_len):
            ratio = col / max(sep_len - 1, 1)
            r = int(start_rgb[0] + (end_rgb[0] - start_rgb[0]) * ratio)
            g = int(start_rgb[1] + (end_rgb[1] - start_rgb[1]) * ratio)
            b = int(start_rgb[2] + (end_rgb[2] - start_rgb[2]) * ratio)
            sep_chars.append(f"\033[38;2;{r};{g};{b}m─")
        sep_chars.append("\033[0m")
        sep_line = "".join(sep_chars)

        c_start = f"\033[38;2;{start_rgb[0]};{start_rgb[1]};{start_rgb[2]}m"
        c_end = f"\033[38;2;{end_rgb[0]};{end_rgb[1]};{end_rgb[2]}m"
        c_bold = "\033[1m"
        c_reset = "\033[0m"
        c_underline = "\033[4m"

        output_lines = [
            "\n" + "\n".join(colored_art_lines),
            sep_line,
            f"  {c_bold}{c_start}Version{c_reset}  : v{version}",
            f"  {c_bold}{c_end}URL{c_reset}      : {c_underline}http://{host}:{port}{c_reset}",
            f"  {c_bold}{c_end}Docs{c_reset}     : {c_underline}http://{host}:{port}/docs{c_reset}",
            sep_line,
            ""
        ]
    else:
        sep_line = "-" * 58
        output_lines = [
            "\n" + "\n".join(lines),
            sep_line,
            f"  Version  : v{version}",
            f"  URL      : http://{host}:{port}",
            f"  Docs     : http://{host}:{port}/docs",
            sep_line,
            ""
        ]

    try:
        print("\n".join(output_lines), flush=True)
    except Exception:
        pass

def warn_if_publicly_bound():
    """LAN待機時のアクセス制御ポリシーをログに記録する。"""
    loopback = ("127.0.0.1", "localhost", "::1", "")
    if HOST not in loopback:
        lan_ip = get_lan_ip()
        logger.info(
            "Listening on %s:%s (Management UI: localhost only / Share links: http://%s:%s/share/<token>)",
            HOST, PORT, lan_ip, PORT,
        )

def _is_server_running(host: str, port: int, timeout: float = 0.4) -> bool:
    """指定ホスト・ポートで OpsNotes がすでに稼働中か確認する"""
    check_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"http://{check_host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _open_browser_when_ready(host: str, port: int) -> None:
    """サーバー起動完了を待って既定ブラウザで OpsNotes を開く"""
    open_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"http://{open_host}:{port}/"
    for _ in range(40):
        if _is_server_running(open_host, port, timeout=0.3):
            webbrowser.open(url)
            return
        time.sleep(0.15)


def _run_with_tray(run_kwargs: Dict[str, Any]) -> None:
    """ウィンドウレス(--noconsole)起動時にタスクトレイ常駐アイコンで運用する"""
    import pystray
    from PIL import Image

    config = uvicorn.Config(app, **run_kwargs)
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    if OPEN_BROWSER:
        threading.Thread(
            target=_open_browser_when_ready,
            args=("127.0.0.1", PORT),
            daemon=True,
        ).start()

    icon_img = None
    for candidate in (os.path.join(STATIC_DIR, "favicon.png"), os.path.join(STATIC_DIR, "favicon.ico")):
        if os.path.exists(candidate):
            try:
                icon_img = Image.open(candidate)
                break
            except Exception:
                pass
    if icon_img is None:
        icon_img = Image.new("RGB", (64, 64), (0, 122, 204))

    lan_ip = get_lan_ip()

    def on_open(icon, item):
        webbrowser.open(f"http://127.0.0.1:{PORT}/")

    def on_quit(icon, item):
        server.should_exit = True
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("OpsNotes を開く", on_open, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(f"共有IP: {lan_ip}:{PORT}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("終了", on_quit),
    )
    tray_icon = pystray.Icon("OpsNotes", icon_img, f"OpsNotes (127.0.0.1:{PORT})", menu)
    tray_icon.run()
    server.should_exit = True
    server_thread.join(timeout=3)


if __name__ == "__main__":
    # すでに起動中なら二重起動せず、ブラウザだけ開いて終了する
    if OPEN_BROWSER and _is_server_running("127.0.0.1", PORT):
        webbrowser.open(f"http://127.0.0.1:{PORT}/")
        sys.exit(0)

    run_kwargs: Dict[str, Any] = {"host": HOST, "port": PORT, "reload": RELOAD}
    if LOG_FILE:
        configure_file_logging(LOG_FILE)
        # 既定のログ設定は sys.stderr を前提とするため、ファイル出力時は組み立てさせない
        run_kwargs["log_config"] = None
    else:
        print_banner(HOST, PORT, app.version)
    warn_if_publicly_bound()

    # ターミナル非表示(--noconsole)時はタスクトレイ常駐モードで起動
    if IS_WINDOWED:
        try:
            _run_with_tray(run_kwargs)
            sys.exit(0)
        except Exception as e:
            logger.error("Tray icon failed, falling back to headless server: %s", e)

    if OPEN_BROWSER:
        threading.Thread(
            target=_open_browser_when_ready,
            args=("127.0.0.1", PORT),
            daemon=True,
        ).start()

    # reload はアプリをインポート文字列で渡す必要がある
    uvicorn.run("server:app" if RELOAD else app, **run_kwargs)
