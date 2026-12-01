import sys

import pandas as pd
import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.core import security
from backend.app.core.config import REPO_ROOT, get_settings
from backend.app.main import app
from backend.app.services import upload
from backend.app.services.upload import UploadError, parse_upload

KEY = "kunci-admin-yang-cukup-panjang-123"
HEADERS = {"X-API-Key": KEY}


def csv(*rows):
    return ("bulan,penumpang_ribu\n" + "\n".join(rows)).encode()


def test_parse_valid_menimpa_dan_menyambung():
    df = parse_upload(csv("2026-08,31000", "2026-09,30500", "2026-10,30100"), "2026-08")
    assert df["year_month"].tolist() == ["2026-08", "2026-09", "2026-10"]
    assert df["penumpang_ribu"].iloc[1] == 30500.0


@pytest.mark.parametrize(
    "content, pesan",
    [
        (b"", "kosong"),
        (csv("2026-13,30000"), "YYYY-MM"),
        (csv("2026-09,abc"), "angka"),
        (csv("2026-09,5"), "rentang wajar"),
        (csv("2026-09,30000", "2026-09,31000"), "duplikat"),
        (csv("2026-10,30000"), "menyambung"),  # melompati 2026-09
        (csv("2027-12,30000"), "maksimal"),
        (b"a,b\n1,2\n", "Kolom"),
    ],
)
def test_parse_menolak_input_buruk(content, pesan):
    with pytest.raises(UploadError, match=pesan):
        parse_upload(content, "2026-08")


def test_terapkan_unggahan(tmp_path):
    sys.path.insert(0, str(REPO_ROOT / "src"))
    import data_prep as dp

    pd.DataFrame({"year_month": ["2026-08", "2026-09"], "penumpang_ribu": [1.0e4, 2.0e4]}).to_csv(
        tmp_path / dp.NAMA_FILE_UNGGAHAN, index=False
    )
    target = pd.DataFrame({"year_month": ["2026-07", "2026-08"], "penumpang_ribu": [1.0, float("nan")]})
    hasil = dp.terapkan_unggahan(target, str(tmp_path)).sort_values("year_month")
    assert hasil["year_month"].tolist() == ["2026-07", "2026-08", "2026-09"]
    assert hasil["penumpang_ribu"].tolist() == [1.0, 1.0e4, 2.0e4]
    assert dp.terapkan_unggahan(target, str(tmp_path / "kosong")).equals(target)


@pytest.fixture
async def client(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "krl_api_key", KEY)
    monkeypatch.setattr(settings, "rate_limit_per_minute", 1000)
    security._limiter._hits.clear()
    security._auth_failures._hits.clear()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    security._limiter._hits.clear()
    security._auth_failures._hits.clear()


async def test_upload_wajib_kunci_admin(client):
    r = await client.post("/api/v1/admin/upload-penumpang", files={"file": ("a.csv", csv("2026-09,30000"))})
    assert r.status_code == 401


async def test_upload_csv_tidak_valid_422(client):
    r = await client.post(
        "/api/v1/admin/upload-penumpang", headers=HEADERS, files={"file": ("a.csv", csv("2026-09,abc"))}
    )
    assert r.status_code == 422
    assert "angka" in r.json()["detail"]


async def test_upload_valid_memulai_job(client, monkeypatch):
    dipanggil = {}
    monkeypatch.setattr(upload.runner, "start", lambda rows, cb: dipanggil.update(n=len(rows)))
    r = await client.post(
        "/api/v1/admin/upload-penumpang", headers=HEADERS, files={"file": ("a.csv", csv("2026-09,30000"))}
    )
    assert r.status_code == 202, r.text
    assert dipanggil["n"] == 1
    assert (await client.get("/api/v1/admin/pipeline-status", headers=HEADERS)).status_code == 200
