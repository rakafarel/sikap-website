import os
import pymysql
from fastapi import Request


def get_db_connection():
    return pymysql.connect(
        host=os.getenv('DB_HOST', 'localhost'),
        user=os.getenv('DB_USER', 'root'),
        password=os.getenv('DB_PASSWORD', ''),
        database=os.getenv('DB_NAME', 'db_sidang_kp'),
        cursorclass=pymysql.cursors.DictCursor
    )


def get_pengaturan_sistem(cursor) -> dict:
    try:
        cursor.execute("SELECT * FROM pengaturan_sistem WHERE id = 1 LIMIT 1")
        row = cursor.fetchone()
        if row:
            return row
    except Exception:
        pass
    return {
        'periode_akademik': '2026/2027 Ganjil',
        'nama_kaprodi': '',
        'nip_kaprodi': '',
        'gate_kp': 1,
        'gate_sidang_kp': 1,
        'gate_ta': 1,
        'maintenance_mode': 0,
    }


def catat_audit_log(cursor, request: Request, aksi: str):
    try:
        actor_id = request.session.get('user_id')
        actor_name = request.session.get('nama') or request.session.get('username') or 'Admin'
        cursor.execute(
            "INSERT INTO audit_log (id_actor, aktor, aksi) VALUES (%s, %s, %s)",
            (actor_id, actor_name, aksi[:250])
        )
    except Exception:
        pass


def ensure_ta_schedule_columns(cursor):
    """Memastikan kolom jadwal sempro, sidang TA, dan nilai tersedia di tabel pengajuan_ta."""
    alter_queries = [
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS jadwal_sempro DATETIME NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS ruang_sempro VARCHAR(100) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS penguji_1 VARCHAR(150) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS penguji_2 VARCHAR(150) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS jadwal_sidang_ta DATETIME NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS ruang_sidang_ta VARCHAR(100) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS nilai_akhir_angka DECIMAL(5,2) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS nilai_akhir_huruf VARCHAR(5) NULL"
    ]
    for q in alter_queries:
        try:
            cursor.execute(q)
        except Exception:
            pass


def ensure_notifikasi_table(cursor):
    """Memastikan tabel notifikasi tersedia di database."""
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS notifikasi (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                judul VARCHAR(120) NOT NULL,
                pesan TEXT NOT NULL,
                kategori ENUM('acc', 'revisi', 'info', 'jadwal') DEFAULT 'info',
                link VARCHAR(255) DEFAULT '/dashboard/mahasiswa',
                is_read TINYINT(1) DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_user_read (user_id, is_read, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
    except Exception:
        pass


def kirim_notifikasi(
    cursor,
    user_id: int,
    judul: str,
    pesan: str,
    kategori: str = 'info',
    link: str = '/dashboard/mahasiswa'
):
    """Menyisipkan notifikasi baru untuk user tertentu menggunakan cursor transaksi aktif."""
    if not user_id:
        return
    try:
        cursor.execute(
            """
            INSERT INTO notifikasi (user_id, judul, pesan, kategori, link)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, judul[:120], pesan, kategori, link[:255])
        )
    except Exception:
        pass