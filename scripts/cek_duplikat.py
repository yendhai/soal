#!/usr/bin/env python3
import difflib
import hashlib
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict

AMBANG = float(os.environ.get("AMBANG_MIRIP", "80"))
AMBANG_INTI = 60.0
FOLDER_SOAL = ("huruf", "percakapan", "membaca", "mendengar")
POLA_FILE = re.compile(r"^[a-z]{2}\d+\.json$")
HAPUS_TANDA = re.compile(r"[\s\u3000、。,.!?！？「」『』（）()\[\]【】・:：;；\"'’‘\-ー_＿/\\]+")


def normalisasi(teks):
    if not teks:
        return ""
    s = unicodedata.normalize("NFKC", str(teks)).lower()
    return HAPUS_TANDA.sub("", s)


def ekstrak_bacaan(bc):
    if not isinstance(bc, dict):
        return ""
    bagian = []
    for k in ("tanggal", "kepada", "judul", "isi", "gambar", "dari"):
        if bc.get(k):
            bagian.append(str(bc[k]))
    tabel = bc.get("tabel")
    if isinstance(tabel, dict):
        kepala = tabel.get("kepala")
        if isinstance(kepala, list):
            bagian.extend(str(x) for x in kepala if x)
        baris = tabel.get("baris")
        if isinstance(baris, list):
            for r in baris:
                if isinstance(r, list):
                    bagian.extend(str(x) for x in r if x)
                elif r:
                    bagian.append(str(r))
    catatan = bc.get("catatan")
    if isinstance(catatan, list):
        bagian.extend(str(x) for x in catatan if x)
    elif catatan:
        bagian.append(str(catatan))
    return " ".join(bagian)


def ekstrak_soal(data):
    sit = data.get("situasi") if isinstance(data.get("situasi"), dict) else {}
    per = data.get("pertanyaan") if isinstance(data.get("pertanyaan"), dict) else {}
    pil_raw = data.get("pilihan") if isinstance(data.get("pilihan"), list) else []

    teks_sit = " ".join(str(sit.get(k, "")) for k in ("teks", "gambar") if sit.get(k))
    teks_baca = ekstrak_bacaan(data.get("bacaan"))
    teks_per = " ".join(str(per.get(k, "")) for k in ("teks", "gambar") if per.get(k))

    # Urutkan pilihan agar soal yang sama meski urutan A/B/C/D beda tetap terdeteksi
    opsi = []
    for p in pil_raw:
        if isinstance(p, dict):
            bag = " ".join(str(p.get(k, "")) for k in ("teks", "gambar") if p.get(k))
            if bag.strip():
                opsi.append(normalisasi(bag))
    opsi.sort()

    konteks = normalisasi(teks_sit + " " + teks_baca)
    inti = normalisasi(teks_per) + "|" + "|".join(opsi)
    penuh = (konteks + "|" + inti) if konteks else inti

    cuplikan = (per.get("teks") or sit.get("teks") or "").strip().replace("\n", " ")
    if len(cuplikan) > 45:
        cuplikan = cuplikan[:45] + "…"
    return {
        "penuh": penuh,
        "inti": inti,
        "ada_konteks": bool(konteks),
        "cuplikan": cuplikan or "(tanpa teks)",
    }


def ngram_set(teks, k=3):
    if not teks:
        return set()
    if len(teks) <= k:
        return {teks}
    return {teks[i : i + k] for i in range(len(teks) - k + 1)}


def hitung_persen(a, b):
    if a == b:
        return 100.0
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.real_quick_ratio() * 100.0 < AMBANG:
        return 0.0
    if sm.quick_ratio() * 100.0 < AMBANG:
        return 0.0
    return sm.ratio() * 100.0


def muat_semua_soal(root="."):
    daftar = []
    rusak = []
    for folder in FOLDER_SOAL:
        jalur_folder = os.path.join(root, folder)
        if not os.path.isdir(jalur_folder):
            continue
        for nama in sorted(os.listdir(jalur_folder)):
            if not POLA_FILE.match(nama):
                continue
            rel = f"{folder}/{nama}"
            full = os.path.join(jalur_folder, nama)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("JSON bukan objek")
                info = ekstrak_soal(data)
                info["path"] = rel
                info["sek"] = folder
                info["hash"] = hashlib.sha256(info["penuh"].encode("utf-8")).hexdigest()
                daftar.append(info)
            except Exception as e:
                rusak.append((rel, str(e)))
    return daftar, rusak


def cari_duplikat(daftar):
    hasil = []
    sudah = set()

    # 1. Cek 100% identik dengan hash (instan)
    grup_hash = defaultdict(list)
    for idx, item in enumerate(daftar):
        if item["penuh"]:
            grup_hash[item["hash"]].append(idx)

    for idxs in grup_hash.values():
        if len(idxs) > 1:
            for i in range(len(idxs)):
                for j in range(i + 1, len(idxs)):
                    a, b = idxs[i], idxs[j]
                    sudah.add((a, b))
                    hasil.append((100.0, daftar[a], daftar[b]))

    # 2. Cek mirip sebagian (>= AMBANG%) per bagian soal
    per_seksi = defaultdict(list)
    for idx, item in enumerate(daftar):
        per_seksi[item["sek"]].append(idx)

    for idxs in per_seksi.values():
        if len(idxs) < 2:
            continue
        grams = {}
        inv = defaultdict(list)
        for idx in idxs:
            g = ngram_set(daftar[idx]["penuh"], 3)
            grams[idx] = g
            for token in g:
                inv[token].append(idx)

        # Abaikan potongan 3 huruf yang terlalu umum (template soal) agar tetap ngebut
        batas_umum = 150
        kandidat_map = defaultdict(Counter)
        for lst in inv.values():
            if 1 < len(lst) <= batas_umum:
                for i in range(len(lst)):
                    a = lst[i]
                    ca = kandidat_map[a]
                    for j in range(i + 1, len(lst)):
                        ca[lst[j]] += 1

        min_rasio_panjang = (AMBANG / 100.0) * 0.85

        for a, counter in kandidat_map.items():
            sa = daftar[a]["penuh"]
            la = len(sa)
            ga = len(grams[a]) or 1
            for b, irisan in counter.items():
                if (a, b) in sudah or (b, a) in sudah:
                    continue
                sb = daftar[b]["penuh"]
                lb = len(sb)
                if min(la, lb) / max(la, lb, 1) < min_rasio_panjang:
                    continue
                gb = len(grams[b]) or 1
                if irisan / min(ga, gb) < 0.35:
                    continue

                persen = hitung_persen(sa, sb)
                if persen < AMBANG:
                    continue

                # Hindari salah deteksi jika 2 soal berbeda hanya berbagi bacaan/situasi yang sama
                if daftar[a]["ada_konteks"] and daftar[b]["ada_konteks"] and persen < 99.5:
                    sm_inti = difflib.SequenceMatcher(
                        None, daftar[a]["inti"], daftar[b]["inti"], autojunk=False
                    )
                    if sm_inti.ratio() * 100.0 < AMBANG_INTI:
                        continue

                sudah.add((a, b))
                hasil.append((round(persen, 1), daftar[a], daftar[b]))

    hasil.sort(key=lambda x: (-x[0], x[1]["path"], x[2]["path"]))
    return hasil


def tautan_file(path):
    srv = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    ref = os.environ.get("GITHUB_REF_NAME", "main")
    if srv and repo:
        return f"[`{path}`]({srv}/{repo}/blob/{ref}/{path})"
    return f"`{path}`"


def buat_laporan(total, rusak, duplikat):
    baris = [
        f"# Laporan Cek Duplikat Soal (Ambang ≥ {AMBANG:.0f}%)",
        "",
        f"- **Total soal dipindai:** {total}",
        f"- **File JSON bermasalah:** {len(rusak)}",
        f"- **Pasangan duplikat / mirip ditemukan:** {len(duplikat)}",
        "",
    ]

    if rusak:
        baris.append("## File Gagal Dibaca")
        baris.append("")
        baris.append("| File | Keterangan |")
        baris.append("| :--- | :--- |")
        for path, err in rusak[:100]:
            baris.append(f"| {tautan_file(path)} | {err} |")
        baris.append("")

    if not duplikat:
        baris.append("Tidak ditemukan soal duplikat atau terlalu mirip.")
    else:
        baris.append("## Daftar Soal Duplikat / Mirip")
        baris.append("")
        baris.append("| Kemiripan | File 1 | File 2 | Cuplikan Soal |")
        baris.append("| :---: | :--- | :--- | :--- |")
        for persen, a, b in duplikat[:300]:
            cuplikan = a["cuplikan"].replace("|", "\\|")
            baris.append(
                f"| **{persen:.1f}%** | {tautan_file(a['path'])} | {tautan_file(b['path'])} | {cuplikan} |"
            )
        if len(duplikat) > 300:
            baris.append("")
            baris.append(
                f"*Menampilkan 300 pasangan teratas dari total {len(duplikat)} pasangan.*"
            )

    return "\n".join(baris) + "\n"


def main():
    daftar, rusak = muat_semua_soal(".")
    duplikat = cari_duplikat(daftar)
    laporan = buat_laporan(len(daftar), rusak, duplikat)
    print(laporan)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(laporan)


if __name__ == "__main__":
    main()
