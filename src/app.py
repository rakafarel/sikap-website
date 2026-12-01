import os
import socket
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from core.config import BASE_DIR, SECRET_KEY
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


if __name__ == "__main__":
    local_ip = _get_local_ip()
    print("\n" + "=" * 54)
    print("  SIKAP FastAPI Server Berjalan (Modular Architecture)")
    print(f"  Link Laptop : http://127.0.0.1:8000")
    print(f"  Link HP     : http://{local_ip}:8000")
    print("=" * 54 + "\n")
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=True)