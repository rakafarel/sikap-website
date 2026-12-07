import os
import socket
from datetime import datetime
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from core.config import BASE_DIR, SECRET_KEY
from core.database import get_db_connection, ensure_notifikasi_table
from core.templates import register_url_for
from routers import (
    auth,
    profil,
    mahasiswa,
    mahasiswa_ta,
    dosen,
    dosen_ta,
    admin,
    admin_ta,
)

app = FastAPI(title="SIKAP - Sistem Informasi Kerja Praktik & Tugas Akhir")

# Middleware session & helper url_for Jinja2
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)
register_url_for(app)

# Mount folder file statis
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

# Daftarkan seluruh router modular
app.include_router(auth.router)
app.include_router(profil.router)
app.include_router(mahasiswa.router)
app.include_router(mahasiswa_ta.router)
app.include_router(dosen.router)
app.include_router(dosen_ta.router)
app.include_router(admin.router)
app.include_router(admin_ta.router)


def _get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def format_waktu_relatif(dt):
    if not dt:
        return "Baru saja"
    selisih = int((datetime.now() - dt).total_seconds())
    if selisih < 60:
        return "Baru saja"
    if selisih < 3600:
        return f"{selisih // 60} menit lalu"
    if selisih < 86400:
        return f"{selisih // 3600} jam lalu"
    if selisih < 604800:
        return f"{selisih // 86400} hari lalu"
    return dt.strftime("%d %b %Y")


@app.get("/api/notifikasi")
async def api_get_notifikasi(request: Request):
    user_id = request.session.get("user_id")
    if not user_id:
        return {"unread": 0, "items": []}

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            ensure_notifikasi_table(cur)
            cur.execute(
                "SELECT COUNT(*) AS total FROM notifikasi WHERE user_id = %s AND is_read = 0",
                (user_id,)
            )
            unread = int(cur.fetchone()["total"])

            cur.execute(
                """
                SELECT id, judul, pesan, kategori, link, is_read, created_at
                FROM notifikasi
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 8
                """,
                (user_id,)
            )
            rows = cur.fetchall()
        conn.commit()

        items = [
            {
                "id": r["id"],
                "judul": r["judul"],
                "pesan": r["pesan"],
                "kategori": r["kategori"],
                "link": r["link"],
                "is_read": bool(r["is_read"]),
                "waktu": format_waktu_relatif(r["created_at"]),
            }
            for r in rows
        ]
        return {"unread": unread, "items": items}
    finally:
        conn.close()


@app.post("/api/notifikasi/baca")
async def api_baca_notifikasi(request: Request):
    user_id = request.session.get("user_id")
    if not user_id:
        return JSONResponse({"ok": False}, status_code=401)

    try:
        data = await request.json()
    except Exception:
        data = {}
    notif_id = data.get("id")

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            if notif_id:
                cur.execute(
                    "UPDATE notifikasi SET is_read = 1 WHERE id = %s AND user_id = %s",
                    (notif_id, user_id)
                )
            else:
                cur.execute(
                    "UPDATE notifikasi SET is_read = 1 WHERE user_id = %s AND is_read = 0",
                    (user_id,)
                )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


if __name__ == "__main__":
    local_ip = _get_local_ip()
    print("\n" + "=" * 54)
    print("  SIKAP FastAPI Server Berjalan (Modular Architecture)")
    print("  Link Laptop : http://127.0.0.1:8000")
    print(f"  Link HP     : http://{local_ip}:8000")
    print("=" * 54 + "\n")
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=True)