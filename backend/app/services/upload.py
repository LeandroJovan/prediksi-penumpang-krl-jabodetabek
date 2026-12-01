"""Unggah CSV data penumpang: validasi, simpan sebagai lapisan unggahan, dan jalankan ulang pipeline.

Alur:
1. ``parse_upload`` memvalidasi CSV (kolom bulan + penumpang_ribu) tanpa menyentuh disk.
2. ``PipelineRunner.start`` menyimpan hasil gabungan ke ``data/raw/unggahan_penumpang.csv``
   (dibaca ``src/data_prep.terapkan_unggahan``), mencadangkan artefak lama, lalu menjalankan notebook
   pipeline di subprocess. Bila gagal, unggahan dan artefak dikembalikan seperti semula.
3. Bila sukses: data.json disinkronkan, DB di-seed ulang, cache dibersihkan.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from backend.app.core.config import REPO_ROOT

logger = logging.getLogger("krl_backend.upload")

MAX_UPLOAD_BYTES = 1_000_000
MIN_RIBU, MAX_RIBU = 1000.0, 60000.0  # sama dengan batas wajar src/data_prep.py
KOLOM_BULAN = ("year_month", "bulan", "periode", "tanggal")
KOLOM_NILAI = ("penumpang_ribu", "penumpang", "jumlah_penumpang", "nilai")
# Kalender eksogen tersedia sampai 2027-12; prakiraan 6 bulan butuh kalender sampai bulan terakhir + 6.
BULAN_TERAKHIR_BOLEH = "2027-06"
PIPELINE_NOTEBOOKS = ["01", "03", "04", "05", "06"]
PIPELINE_TIMEOUT_S = 3 * 3600


class UploadError(ValueError):
    """Kesalahan isi/format CSV; pesan aman ditampilkan ke pengguna."""


def _kolom(df: pd.DataFrame, kandidat: tuple[str, ...], nama: str) -> str:
    peta = {str(c).strip().lower(): c for c in df.columns}
    for k in kandidat:
        if k in peta:
            return peta[k]
    raise UploadError(f"Kolom {nama} tidak ditemukan. Gunakan kolom: bulan (YYYY-MM) dan penumpang_ribu.")


def parse_upload(content: bytes, last_existing: str | None) -> pd.DataFrame:
    """Validasi CSV unggahan. Return DataFrame (year_month, penumpang_ribu) terurut.

    ``last_existing`` = bulan aktual terakhir saat ini (YYYY-MM); bulan baru harus menyambung tanpa celah.
    """
    if not content or not content.strip():
        raise UploadError("File kosong.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadError("File terlalu besar (maksimal 1 MB).")
    try:
        df = pd.read_csv(io.BytesIO(content), encoding="utf-8-sig", sep=None, engine="python", dtype=str)
    except Exception as exc:  # noqa: BLE001 - pesan generik, detail parser tidak perlu bocor
        raise UploadError("File bukan CSV yang dapat dibaca.") from exc
    if df.empty:
        raise UploadError("File tidak berisi baris data.")
    if len(df) > 600:
        raise UploadError("Terlalu banyak baris (maksimal 600 bulan).")

    kb, kn = _kolom(df, KOLOM_BULAN, "bulan"), _kolom(df, KOLOM_NILAI, "penumpang_ribu")
    bulan = df[kb].astype(str).str.strip().str[:7]
    if not bulan.str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])").all():
        contoh = bulan[~bulan.str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])")].iloc[0]
        raise UploadError(f"Format bulan harus YYYY-MM, ditemukan '{contoh}'.")
    nilai = pd.to_numeric(df[kn].astype(str).str.strip().str.replace(",", "", regex=False), errors="coerce")
    if nilai.isna().any():
        raise UploadError("Kolom penumpang_ribu harus berisi angka (satuan ribu penumpang) tanpa sel kosong.")
    if ((nilai < MIN_RIBU) | (nilai > MAX_RIBU)).any():
        raise UploadError(
            f"Nilai di luar rentang wajar ({MIN_RIBU:,.0f} s.d. {MAX_RIBU:,.0f} ribu penumpang). "
            "Pastikan satuannya ribu penumpang."
        )
    out = pd.DataFrame({"year_month": bulan.values, "penumpang_ribu": nilai.astype(float).values})
    if out["year_month"].duplicated().any():
        raise UploadError(f"Bulan duplikat: {out.loc[out['year_month'].duplicated(), 'year_month'].iloc[0]}.")
    out = out.sort_values("year_month").reset_index(drop=True)

    if out["year_month"].iloc[-1] > BULAN_TERAKHIR_BOLEH:
        raise UploadError(
            f"Bulan terakhir maksimal {BULAN_TERAKHIR_BOLEH} (kalender libur/Lebaran baru tersedia sampai 2027)."
        )
    if last_existing:
        baru = out[out["year_month"] > last_existing]["year_month"].tolist()
        if baru:
            harapan = pd.period_range(start=pd.Period(last_existing, "M") + 1, periods=len(baru), freq="M")
            if baru != [str(p) for p in harapan]:
                raise UploadError(
                    f"Bulan baru harus menyambung tanpa celah dari {last_existing} "
                    f"(mulai {harapan[0]}), tanpa melompati bulan."
                )
    return out


@dataclass
class PipelineState:
    status: str = "idle"  # idle | running | success | failed
    step: str | None = None
    message: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    rows: int = 0
    log_tail: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "step": self.step,
            "message": self.message,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "rows": self.rows,
            "log_tail": self.log_tail[-15:],
        }


class PipelineRunner:
    """Satu job pada satu waktu. State disimpan di memori proses (cukup untuk satu worker)."""

    def __init__(self, root: Path = REPO_ROOT) -> None:
        self.root = root
        self.state = PipelineState()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    @property
    def overlay_path(self) -> Path:
        return self.root / "data" / "raw" / "unggahan_penumpang.csv"

    def is_running(self) -> bool:
        return self.state.status == "running"

    def read_overlay(self) -> pd.DataFrame:
        if self.overlay_path.exists():
            return pd.read_csv(self.overlay_path, dtype={"year_month": str})
        return pd.DataFrame(columns=["year_month", "penumpang_ribu"])

    def start(self, new_rows: pd.DataFrame, on_success) -> None:
        """Simpan unggahan lalu jadwalkan pipeline. Harus dipanggil dari event loop; tolak bila sedang berjalan."""
        if self.is_running():
            raise UploadError("Pipeline sedang berjalan. Tunggu sampai selesai.")
        lama = self.read_overlay()
        lama = lama[~lama["year_month"].isin(new_rows["year_month"])]
        merged = (pd.concat([lama, new_rows], ignore_index=True) if len(lama) else new_rows.copy()).sort_values(
            "year_month"
        )
        self.state = PipelineState(status="running", step="menyimpan data", started_at=time.time(), rows=len(new_rows))
        self._task = asyncio.create_task(self._run(merged, on_success))

    async def _run(self, merged: pd.DataFrame, on_success) -> None:
        backup = self.root / ".upload_backup"
        had_overlay = self.overlay_path.exists()
        try:
            shutil.rmtree(backup, ignore_errors=True)
            for d in ("outputs", "data/processed"):
                shutil.copytree(self.root / d, backup / d)
            if had_overlay:
                shutil.copy2(self.overlay_path, backup / "unggahan_penumpang.csv")
            self.overlay_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.overlay_path.with_suffix(".tmp")
            merged.to_csv(tmp, index=False)
            tmp.replace(self.overlay_path)

            self.state.step = f"pipeline notebook {', '.join(PIPELINE_NOTEBOOKS)}"
            await self._exec([sys.executable, "src/jalankan_pipeline.py", *PIPELINE_NOTEBOOKS], PIPELINE_TIMEOUT_S)
            self.state.step = "sinkronisasi data dashboard"
            await self._exec([sys.executable, "src/export_app_data.py"], 600)
            self._copy_frontend_json()
            self.state.step = "memuat ulang database dan cache"
            await on_success()
            self.state.status, self.state.step = "success", None
            self.state.message = "Pipeline selesai. Dashboard memakai data dan prakiraan terbaru."
        except Exception as exc:  # noqa: BLE001
            logger.exception("Pipeline unggahan gagal")
            self._restore(backup, had_overlay)
            self.state.status, self.state.step = "failed", None
            self.state.message = f"Pipeline gagal ({type(exc).__name__}: {exc}). Data dan hasil sebelumnya dikembalikan."
        finally:
            self.state.finished_at = time.time()
            shutil.rmtree(backup, ignore_errors=True)

    def _restore(self, backup: Path, had_overlay: bool) -> None:
        try:
            for d in ("outputs", "data/processed"):
                if (backup / d).exists():
                    shutil.rmtree(self.root / d, ignore_errors=True)
                    shutil.copytree(backup / d, self.root / d)
            if had_overlay and (backup / "unggahan_penumpang.csv").exists():
                shutil.copy2(backup / "unggahan_penumpang.csv", self.overlay_path)
            elif not had_overlay:
                self.overlay_path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            logger.exception("Pemulihan artefak gagal; periksa outputs/ dan data/processed/ secara manual")

    def _copy_frontend_json(self) -> None:
        src = self.root / "frontend" / "data" / "data.json"
        dst = self.root / "data" / "data.json"
        if src.exists():
            shutil.copy2(src, dst)

    async def _exec(self, cmd: list[str], timeout: int) -> None:
        """Jalankan subprocess di thread (``asyncio.create_subprocess_exec`` tidak jalan di loop Windows uvicorn)."""
        await asyncio.to_thread(self._exec_blocking, cmd, timeout)

    def _exec_blocking(self, cmd: list[str], timeout: int) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        proc = subprocess.Popen(
            cmd, cwd=str(self.root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.rstrip()
                if line:
                    self.state.log_tail.append(line[:300])
                    del self.state.log_tail[:-50]
            proc.wait()
        finally:
            timer.cancel()
        if proc.returncode != 0:
            ekor = next((x for x in reversed(self.state.log_tail) if x.strip()), "")
            raise RuntimeError(f"{Path(cmd[1]).name} keluar dengan kode {proc.returncode}: {ekor}")


runner = PipelineRunner()
