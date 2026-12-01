from core.config import MIN_BIMBINGAN_SEMPRO, MIN_BIMBINGAN_SIDANG


def konversi_nilai_huruf(angka: float) -> str:
    if angka >= 85:
        return 'A'
    if angka >= 80:
        return 'A-'
    if angka >= 75:
        return 'B+'
    if angka >= 70:
        return 'B'
    if angka >= 65:
        return 'B-'
    if angka >= 60:
        return 'C+'
    if angka >= 55:
        return 'C'
    if angka >= 40:
        return 'D'
    return 'E'


def cek_sudah_lulus_kp(cursor, user_id: int) -> bool:
    cursor.execute("""
        SELECT id_sidang FROM pendaftaran_sidang
        WHERE id_mahasiswa = %s
          AND status_verifikasi = 'verified'
          AND nilai_akhir IS NOT NULL
          AND TRIM(nilai_akhir) != ''
        LIMIT 1
    """, (user_id,))
    return cursor.fetchone() is not None


def get_ta_logbook_stats(cursor, id_pengajuan_ta: int, id_p1: int, id_p2: int | None) -> dict:
    cursor.execute("""
        SELECT id_dosen_tujuan, tahap, COUNT(*) AS total
        FROM logbook_ta
        WHERE id_pengajuan_ta = %s AND status_acc = 'approved'
        GROUP BY id_dosen_tujuan, tahap
    """, (id_pengajuan_ta,))
    rows = cursor.fetchall()

    stats = {
        'p1_proposal': 0,
        'p2_proposal': 0,
        'p1_akhir': 0,
        'p2_akhir': 0,
        'total_acc': 0,
    }
    for r in rows:
        cnt = int(r['total'])
        stats['total_acc'] += cnt
        dosen_id = int(r['id_dosen_tujuan'])
        tahap = r['tahap']
        if dosen_id == int(id_p1):
            if tahap == 'proposal':
                stats['p1_proposal'] += cnt
            else:
                stats['p1_akhir'] += cnt
        elif id_p2 and dosen_id == int(id_p2):
            if tahap == 'proposal':
                stats['p2_proposal'] += cnt
            else:
                stats['p2_akhir'] += cnt

    stats['p1_total'] = stats['p1_proposal'] + stats['p1_akhir']
    stats['p2_total'] = stats['p2_proposal'] + stats['p2_akhir']
    stats['syarat_sempro_logbook'] = (
        stats['p1_proposal'] >= MIN_BIMBINGAN_SEMPRO and
        (not id_p2 or stats['p2_proposal'] >= MIN_BIMBINGAN_SEMPRO)
    )
    stats['syarat_sidang_logbook'] = (
        stats['p1_total'] >= MIN_BIMBINGAN_SIDANG and
        (not id_p2 or stats['p2_total'] >= MIN_BIMBINGAN_SIDANG)
    )
    return stats


def sinkronisasi_status_ta(cursor, id_pengajuan_ta: int):
    """Perbarui status_ta secara otomatis berdasarkan progres logbook & persetujuan P1/P2."""
    cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s", (id_pengajuan_ta,))
    ta = cursor.fetchone()
    if not ta:
        return

    status_sekarang = ta['status_ta']
    if status_sekarang in ('pending_plotting', 'ditolak', 'terjadwal_sempro', 'terjadwal_sidang', 'revisi_akhir', 'lulus'):
        return

    stats = get_ta_logbook_stats(cursor, id_pengajuan_ta, ta['id_dosen_p1'], ta['id_dosen_p2'])
    has_p2 = bool(ta['id_dosen_p2'])

    if status_sekarang in ('bimbingan_proposal', 'siap_sempro'):
        acc_sempro_ok = bool(ta['acc_sempro_p1']) and (not has_p2 or bool(ta['acc_sempro_p2']))
        if stats['syarat_sempro_logbook'] and acc_sempro_ok:
            if status_sekarang != 'siap_sempro':
                cursor.execute("UPDATE pengajuan_ta SET status_ta = 'siap_sempro' WHERE id_pengajuan = %s", (id_pengajuan_ta,))
        elif status_sekarang != 'bimbingan_proposal':
            cursor.execute("UPDATE pengajuan_ta SET status_ta = 'bimbingan_proposal' WHERE id_pengajuan = %s", (id_pengajuan_ta,))

    elif status_sekarang in ('bimbingan_akhir', 'siap_sidang'):
        acc_sidang_ok = bool(ta['acc_sidang_p1']) and (not has_p2 or bool(ta['acc_sidang_p2']))
        if stats['syarat_sidang_logbook'] and acc_sidang_ok:
            if status_sekarang != 'siap_sidang':
                cursor.execute("UPDATE pengajuan_ta SET status_ta = 'siap_sidang' WHERE id_pengajuan = %s", (id_pengajuan_ta,))
        elif status_sekarang != 'bimbingan_akhir':
            cursor.execute("UPDATE pengajuan_ta SET status_ta = 'bimbingan_akhir' WHERE id_pengajuan = %s", (id_pengajuan_ta,))


def get_sidebar_mahasiswa_context(cursor, user_id: int) -> dict:
    cursor.execute(
        "SELECT COUNT(*) AS total_acc FROM logbook WHERE id_mahasiswa = %s AND status_acc = 'approved'",
        (user_id,),
    )
    logbook_stat = cursor.fetchone()

    cursor.execute(
        """
        SELECT status_verifikasi, nilai_akhir, tanggal_sidang, waktu_sidang
        FROM pendaftaran_sidang WHERE id_mahasiswa = %s
        ORDER BY id_sidang DESC LIMIT 1
        """,
        (user_id,),
    )
    sidang = cursor.fetchone()

    cursor.execute(
        """
        SELECT status_final, status_ta
        FROM pengajuan_ta WHERE id_mahasiswa = %s
        ORDER BY id_pengajuan DESC LIMIT 1
        """,
        (user_id,),
    )
    pengajuan_ta = cursor.fetchone()

    return {
        "logbook_stat": logbook_stat,
        "sidang": sidang,
        "pengajuan_ta": pengajuan_ta,
    }


def cek_bentrok_jadwal_sidang(
    cursor,
    tanggal_sidang: str | None,
    waktu_sidang: str | None,
    ruangan: str | None,
    dosen_ids: list[int],
    exclude_kp_id: int | None = None,
    exclude_ta_id: int | None = None
) -> str | None:
    """Cek bentrok ruangan & jadwal menguji dosen lintas sidang KP dan TA."""
    if not tanggal_sidang or not waktu_sidang:
        return None

    clean_room = (ruangan or '').strip().lower()
    valid_dosen = [int(d) for d in dosen_ids if d]

    # 1. Cek bentrok di tabel pendaftaran_sidang (KP)
    sql_kp = """
        SELECT ps.id_sidang, ps.ruangan, ps.id_penguji, u.nama AS nama_mhs, d.nama AS nama_penguji
        FROM pendaftaran_sidang ps
        JOIN users u ON ps.id_mahasiswa = u.id
        LEFT JOIN users d ON ps.id_penguji = d.id
        WHERE ps.status_verifikasi = 'verified'
          AND ps.tanggal_sidang = %s
          AND ps.waktu_sidang = %s
    """
    params_kp: list = [tanggal_sidang, waktu_sidang]
    if exclude_kp_id:
        sql_kp += " AND ps.id_sidang != %s"
        params_kp.append(exclude_kp_id)

    cursor.execute(sql_kp, tuple(params_kp))
    for r in cursor.fetchall():
        if clean_room and (r.get('ruangan') or '').strip().lower() == clean_room:
            return f"Bentrok ruangan '{ruangan}' dengan Sidang KP {r['nama_mhs']} pada tanggal & jam tersebut!"
        if r.get('id_penguji') and int(r['id_penguji']) in valid_dosen:
            return f"Dosen {r['nama_penguji']} sudah terjadwal menguji Sidang KP {r['nama_mhs']} di jam yang sama!"

    # 2. Cek bentrok di tabel sidang_ta (Sempro / Sidang Akhir)
    sql_ta = """
        SELECT st.id_sidang_ta, st.jenis_sidang, st.ruangan, u.nama AS nama_mhs
        FROM sidang_ta st
        JOIN users u ON st.id_mahasiswa = u.id
        WHERE st.status_verifikasi = 'verified'
          AND st.tanggal_sidang = %s
          AND st.waktu_sidang = %s
    """
    params_ta: list = [tanggal_sidang, waktu_sidang]
    if exclude_ta_id:
        sql_ta += " AND st.id_sidang_ta != %s"
        params_ta.append(exclude_ta_id)

    cursor.execute(sql_ta, tuple(params_ta))
    for st in cursor.fetchall():
        if clean_room and (st.get('ruangan') or '').strip().lower() == clean_room:
            return f"Bentrok ruangan '{ruangan}' dengan Sidang {st['jenis_sidang'].upper()} TA {st['nama_mhs']}!"
        if valid_dosen:
            placeholders = ", ".join(["%s"] * len(valid_dosen))
            cursor.execute(f"""
                SELECT u.nama FROM penilaian_sidang_ta pn
                JOIN users u ON pn.id_dosen = u.id
                WHERE pn.id_sidang_ta = %s AND pn.id_dosen IN ({placeholders})
                LIMIT 1
            """, (st['id_sidang_ta'], *valid_dosen))
            bentrok_dosen = cursor.fetchone()
            if bentrok_dosen:
                return f"Dosen {bentrok_dosen['nama']} bentrok jadwal dengan {st['jenis_sidang'].upper()} TA {st['nama_mhs']}!"

    return None