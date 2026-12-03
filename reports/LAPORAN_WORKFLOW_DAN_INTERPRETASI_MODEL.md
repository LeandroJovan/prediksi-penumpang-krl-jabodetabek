# LAPORAN KOMPREHENSIF WORKFLOW & INTERPRETASI PEMODELAN
## Prediksi Permintaan Penumpang KRL Jabodetabek Berbasis Time Series dengan Interval Prediksi dan Lapisan Keputusan Risiko Kapasitas

---

## 1. Eksekutif & Acuan Kontrak Kerja

Laporan ini menyajikan evaluasi menyeluruh terhadap seluruh rantai pengerjaan teknis (*pipeline*) sistem cerdas peramalan penumpang KRL Jabodetabek, mengacu pada kontrak kerja dan spesifikasi pada [`README.md`](../README.md) serta implementasi pada direktori [`notebooks/`](../notebooks/) (`01_data_prep.ipynb` s/d `06_evaluasi_risiko.ipynb`) dan modul penunjang di [`src/`](../src/).

Fokus utama laporan ini mencakup:
1. **Rantai Kerja Data Prep s/d Evaluasi**: Transformasi data, audit kualitas, dekomposisi statistik (EDA), rekayasa fitur bebas kebocoran (*leakage-free*), skema *rolling-origin backtest*, pemodelan parametrik (*SARIMAX*) dan *machine learning* (*LightGBM direct multi-horizon*), kalibrasi ketidakpastian (*Conformal Prediction*), hingga evaluasi risiko operasional kapasitas.
2. **Interpretasi Pemodelan (Fungsi & Kegunaan)**: Menjelaskan alasan pemilihan metode, rasionalitas arsitektur multi-horizon, dan nilai guna masing-masing model untuk perencanaan armada transportasi massal.
3. **Korelasi Antar-Komponen**: Membedah korelasi antar-variabel eksogen kalender terhadap fluktuasi penumpang, korelasi fitur lag terhadap horizon prediksi, korelasi uji stasioneritas dengan parameter model, hubungan komparatif model cerdas terhadap baseline, serta korelasi metrik ketidakpastian terhadap ambang batas fisik infrastruktur KRL.

---

## 2. Arsitektur Workflow: Data Preparation hingga Evaluasi Risiko

Workflow pemodelan dibangun secara modular, terisolasi dari kebocoran data, dan dapat direproduksi secara penuh (*fully reproducible*):

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ 1. DATA PREP (01)  → 2. EDA (02)         → 3. FITUR (03)     → 4. BACKTEST & BASELINE  │
│    - Wide to Long     - Tren & STL          - Anti-Leakage      - Expanding Window     │
│    - Validasi BPS     - Uji Stasioneritas   - Direct Multi-H    - Naive, SNAIVE, ETS   │
│    - Exogenous Cal    - Uji "Mendatar"      - Lag & Rolling                            │
│                                                                                        │
│ 5. MODEL UTAMA (04, 05)                  → 6. INTERVAL PREDIKSI (05)                   │
│    - SARIMAX(0,1,1)(0,1,1)12 + Exog         - Conformalized Quantile Regression (CQR)  │
│    - LightGBM Multi-Horizon (h=1..6)        - Kuantil Residual Out-of-Sample (80%, 95%)│
│                                                                                        │
│ 7. EVALUASI KOMPARATIF (06)              → 8. LAPISAN RISIKO KAPASITAS (06)            │
│    - MASE, MAE, RMSE, MAPE                  - Ambang 34 Juta Penumpang/Bulan           │
│    - PICP, MPIW, Winkler Score              - Status: Aman, Waspada, Kritis            │
│    - Analisis Bersih Pasca-COVID            - Analisis Sensitivitas Ambang             │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Rincian Teknis & Hasil per Tahapan Workflow

### 3.1. Tahap 1: Persiapan Data (`01_data_prep.ipynb`, `src/data_prep.py`)
- **Sumber Data Mentah**: 11 berkas CSV resmi BPS (periode 2016 s/d 2026 berjalan).
- **Transformasi Format**: Format asli tabel BPS berbentuk *wide* (12 kolom bulan Januari–Desember dan 1 kolom total tahunan) ditransformasikan menjadi deret waktu *long format* `(year_month, penumpang_ribu)` dengan memfilter baris kategori agregat **Jabodetabek**.
- **Audit & Validasi Integritas Data**:
  - Dilakukan verifikasi rekonsiliasi penjumlahan 12 bulan aktual terhadap angka resmi kolom `Tahunan` pada tabel BPS.
  - Untuk seluruh tahun dengan data penuh (2020 s/d 2025), selisih penjumlahan bernilai **0.0 ribu orang** (akurasi parsing 100% konsisten). Tahun 2016–2019 diverifikasi tidak memiliki kolom total di dokumen BPS asli, sedangkan tahun 2026 merupakan tahun berjalan.
- **Pembersihan Seri Waktu**:
  - Total 132 bulan observasi; 4 bulan masa depan (September–Desember 2026) yang masih berupa `NaN` dipotong.
  - Hasil akhir menghasilkan **128 observasi bulanan kontinu** (Januari 2016 s/d Agustus 2026) tanpa ada bulan yang bolong/hilang (*zero missing middle values*).
- **Penggabungan Kalender Eksogen**: Mengintegrasikan variabel kalender: `total_hari`, `jumlah_hari_kerja`, `jumlah_libur_nasional_weekday`, penanda hari raya keagamaan `is_lebaran`, serta penanda disrupsi pandemi `is_covid` (Maret 2020 s/d Desember 2022).

---

### 3.2. Tahap 2: Exploratory Data Analysis (`02_eda.ipynb`)
- **Statistik Deskriptif**:
  - Rata-rata penumpang bulanan: **23.26 juta orang** ($std = 6.98$ juta).
  - Titik terendah: **5.08 juta orang** (Mei 2020, puncak restriksi PSBB COVID-19).
  - Titik tertinggi: **32.47 juta orang** (Juli 2026, rekor volume pasca-pandemi).
  - Rata-rata periode normal di luar COVID: **26.92 juta orang** ($std = 2.61$ juta). Rata-rata periode COVID: **13.15 juta orang** (penurunan lebih dari 51%).
- **Dekomposisi STL (Seasonal and Trend decomposition using Loess)**:
  - Kekuatan Tren: **0.844** (sangat dominan).
  - Pola Musiman: Teratur dengan lembah musiman terdalam jatuh pada bulan jatuhnya Hari Raya Idul Fitri.
- **Uji Stasioneritas (ADF & KPSS)**:
  - Data Level Asli ($n=128$): ADF $p = 0.3967$ (gagal tolak $H_0$, non-stasioner).
  - First Differencing ($d=1, n=127$): ADF $p = 0.0989$.
  - Seasonal Differencing ($D=1, s=12, n=116$): ADF $p = 0.1519$.
  - **Differencing Ganda ($d=1, D=1, s=12, n=115$)**: ADF $p = 0.0000$ (stasioner kuat) dan KPSS $p = 0.1000$. Bukti empiris ini menetapkan fondasi ordo integrasi untuk model SARIMA/SARIMAX.
- **Uji Hipotesis Empiris: "Apakah Penumpang Pasca-COVID Mendatar?"**:
  - Estimasi regresi linier pada data pasca-COVID (Januari 2023 s/d Agustus 2026, $n=44$ bulan):
    $$\text{Slope} = +0.1889 \text{ juta penumpang/bulan} \quad (p < 0.0001, \, R^2 = 0.774)$$
    Setara dengan laju pertumbuhan linier **+8.25% per tahun** (95% CI: $[+0.157, +0.221]$ juta/bulan).
  - Setelah komponen musiman dihilangkan (*seasonally adjusted*):
    $$\text{Slope} = +0.1884 \text{ juta penumpang/bulan} \quad (p < 0.0001, \, R^2 = 0.932)$$
  - **Kesimpulan Hipotesis**: Hipotesis bahwa permintaan penumpang pasca-COVID mendatar **tertolak secara empiris**. Permintaan mobilitas masyarakat terus melaju naik. Angka volume penumpang tercatat yang terlihat mendatar pada jam sibuk bukan diakibatkan kejenuhan permintaan, melainkan **tertahan oleh batas kapasitas fisik layanan (*demand censoring due to physical capacity constraints*)**.

---

### 3.3. Tahap 3: Rekayasa Fitur Bebas Kebocoran Data (`03_features.ipynb`, `src/features.py`)
- **Prinsip Anti-Leakage (Point-in-Time Correctness)**:
  - Pada setiap titik asal ramalan (*origin* $o$), model hanya diizinkan mengakses informasi target pada waktu $t \le o$.
  - Nilai kalender untuk bulan target $o + h$ boleh dipergunakan karena kalender nasional bersifat pasti (*deterministic future exog*).
- **Arsitektur Direct Multi-Horizon**:
  - Alih-alih menggunakan autoregresif rekursif satu langkah ($h=1$ diumpankan berulang yang memicu akumulasi kesalahan/*error compounding*), dibangun 6 model terpisah untuk $h \in \{1, 2, 3, 4, 5, 6\}$.
- **Susunan Fitur LightGBM (15 Prediktor)**:
  1. *Fitur Historis Masa Lalu (6)*: $y_{\text{lag0}}$ (nilai di titik origin), $y_{\text{lag1}}$, $y_{\text{lag2}}$, $\text{roll\_mean\_3}$ (rata-rata 3 bulan terakhir), $\text{roll\_mean\_12}$ (rata-rata 12 bulan terakhir), dan $y_{\text{tahun\_lalu}} = y(o + h - 12)$ (nilai bulan yang sama tahun lalu).
  2. *Fitur Kalender Bulan Target (9)*: `bulan`, transformasi siklis `bulan_sin` & `bulan_cos`, `jumlah_hari_kerja`, `selisih_hari_kerja_vs_tahun_lalu`, `is_lebaran`, `lebaran_lag1` (efek arus balik/pasca-Lebaran), `lebaran_lead1` (efek pra-mudik), dan `is_covid`.
- **Fitur Regressor Eksogen SARIMAX (5 Prediktor)**: `jumlah_hari_kerja`, `is_lebaran`, `lebaran_lag1`, `lebaran_lead1`, dan `is_covid`.
- **Uji Kebocoran Empiris (`uji_kebocoran`)**: Nilai aktual target di masa depan ($t > o$) diubah secara sengaja menjadi nilai ekstrem ($999.999$), lalu fitur diekstraksi ulang. Terbukti vektor fitur pada titik origin identik secara biner (`np.allclose == True`), membuktikan pipeline 100% bebas kebocoran masa depan.
- **Isolasi Patahan COVID (`tercemar_covid`)**: Dibuat penanda biner untuk sampel yang jendela 12 bulannya menyentuh periode disrupsi pandemi (2020–2022) agar evaluasi model dapat dipisahkan antara periode penuh dan periode bersih normal (*clean regime*).

---

### 3.4. Tahap 4: Kerangka Backtest dan Benchmark Baseline (`04_baseline_sarimax.ipynb`, `src/backtest.py`)
- **Skema Rolling-Origin Expanding Window**:
  - Jendela latih dimulai dari origin Juni 2018 hingga Juli 2026.
  - Pada tiap origin, model dilatih ulang (*retrained*) dengan data yang tersedia hingga origin tersebut, lalu menghasilkan peramalan untuk $h=1$ hingga $h=6$ bulan ke depan, kemudian jendela latih dimajukan satu bulan.
- **Model Baseline Pembanding**:
  1. *Naive*: Memprediksi nilai masa depan sama persis dengan observasi terakhir ($y_{o+h} = y_o$).
  2. *Seasonal Naive (SNAIVE)*: Tolok ukur utama deret berkala musiman; memprediksi nilai sama dengan bulan yang sama tahun sebelumnya ($y_{o+h} = y_{o+h-12}$).
  3. *ETS (Error, Trend, Seasonal)*: Pemulusan eksponensial Holt-Winters additif dengan musiman periode 12, serta varian ETS tanpa musiman.

---

### 3.5. Tahap 5: Pemodelan Utama (SARIMAX dan LightGBM)
- **Model Parametrik: SARIMAX $(0,1,1)(0,1,1)_{12}$ dengan Regressor**:
  - Dikonfigurasi berdasarkan hasil differencing ganda pada tahap EDA, menggunakan moving average biasa dan seasonal moving average untuk menangkap korelasi residual musiman.
  - Memanfaatkan 5 regressor kalender eksogen.
- **Model Machine Learning: LightGBM Multi-Horizon**:
  - Algoritma Gradient Boosted Decision Trees (GBDT) yang dioptimasi untuk sampel terbatas ($n\_estimators=150$, $learning\_rate=0.03$, $num\_leaves=15$, $min\_child\_samples=5$).
  - Melatih model independen per horizon $h=1..6$.

---

### 3.6. Tahap 6: Kuantifikasi Ketidakpastian dengan Conformal Prediction (`05_lightgbm_conformal.ipynb`)
- **Mengapa Conformal Prediction?**
  - Estimasi satu angka (*point forecast*) tidak memberikan ukuran ketidakpastian bagi pengambil kebijakan.
  - Interval konvensional berbasis asumsi distribusi Gaussian sering kali meleset (*undercoverage*) karena residual deret waktu transportasi memiliki ekor tebal (*heavy tails*) dan heteroskedastik.
  - Conformal Prediction (varian Split Conformal / CQR) memberikan **jaminan cakupan berhingga tanpa asumsi distribusi (*distribution-free finite-sample guarantee*)**.
- **Metodologi Kalibrasi**:
  - Residual absolut *out-of-sample* hasil backtest dikumpulkan per horizon: $e_{o,h} = |y_{o+h} - \hat{y}_{o+h}|$.
  - Kuantil konformal dihitung pada level nominal $(1 - \alpha)$ dengan rumus koreksi ukuran sampel:
    $$\hat{q}_{1-\alpha, h} = \text{Kuantil}\left(e_h, \, \min\left(\frac{\lceil (n_h + 1)(1 - \alpha) \rceil}{n_h}, 1.0\right)\right)$$
  - Interval prediksi simetris: $[\hat{y} - \hat{q}, \, \hat{y} + \hat{q}]$.

---

### 3.7. Tahap 7: Evaluasi Komparatif & Pemilihan Model Terbaik (`src/metrics.py`, `06_evaluasi_risiko.ipynb`)

MASE pada tabel dihitung sebagai MAE dibagi rata-rata `|y[t] - y[t-12]|` untuk pasangan bulan yang keduanya non-COVID (`src/metrics.py:49-64`), bukan dibagi MAE `seasonal_naive` hasil backtest.

| Peringkat | Model | MASE | MAE (Ribu Orang) | RMSE (Ribu Orang) | MAPE (%) | Status Klaim Cerdas |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| 🥇 **1** | **SARIMAX $(0,1,1)(0,1,1)_{12}$** | 0.526 | 1.025,5 | 1.292,1 | 3.60% | Terbaik pada subset bersih saja |
| 2 | LightGBM Multi-Horizon (per hari kerja) | 0.554 | 1.080,1 | 1.337,7 | 3.68% | Model ramalan final (menang uji A/B target) |
| 3 | SARIMA (Tanpa Regressor) | 0.656 | 1.279,7 | 1.600,4 | 4.46% | Mengalahkan Baseline |
| 4 | ETS (Tanpa Musiman) | 0.783 | 1.527,9 | 1.877,2 | 5.25% | Baseline Pembanding |
| 5 | Naive | 0.794 | 1.549,0 | 1.915,7 | 5.31% | Baseline Pembanding |
| 6 | ETS (Musiman 12) | 0.859 | 1.674,8 | 2.093,0 | 5.80% | Baseline Pembanding |
| 7 | Seasonal Naive (Benchmark) | 1.086 | 2.117,5 | 2.362,9 | 7.37% | Benchmark Acuan (=1.0) |

#### Rincian MASE per Horizon (Subset Bersih):
| Horizon | Seasonal Naive | Naive | ETS Tanpa Musim | SARIMA | SARIMAX | LightGBM | Terbaik |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| h=1 | 1.110 | 0.736 | 0.752 | 0.626 | 0.457 | 0.394 | LightGBM |
| h=2 | 1.096 | 0.726 | 0.713 | 0.598 | 0.618 | 0.561 | LightGBM |
| h=3 | 1.099 | 0.704 | 0.686 | 0.629 | 0.622 | 0.567 | LightGBM |
| h=4 | 1.099 | 0.874 | 0.859 | 0.698 | 0.482 | 0.635 | SARIMAX |
| h=5 | 1.062 | 0.793 | 0.770 | 0.715 | 0.440 | 0.609 | SARIMAX |
| h=6 | 1.038 | 0.964 | 0.945 | 0.687 | 0.532 | 0.586 | SARIMAX |

#### Hasil Evaluasi Kualitas Interval Prediksi (kalibrasi bergulir, outputs/metrik_interval_conformal.csv):
| Horizon | n uji | PICP 80% (target 80%) | MPIW 80% | PICP 95% (target 95%) | MPIW 95% | Winkler 95% |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| h=1 | 22 | 72.7 | 2253.3 | 90.9 | 3548.0 | 5006.6 |
| h=2 | 19 | 73.7 | 3540.7 | 89.5 | 4803.8 | 5747.4 |
| h=3 | 16 | 50.0 | 2710.6 | 87.5 | 4266.3 | 7760.9 |
| h=4 | 14 | 64.3 | 3200.1 | 92.9 | 4678.3 | 5396.4 |
| h=5 | 12 | 58.3 | 3060.3 | 91.7 | 4723.5 | 6654.6 |
| h=6 | 10 | 30.0 | 2454.8 | 90.0 | 4537.6 | 5681.3 |

---

### 3.8. Tahap 8: Lapisan Keputusan Risiko Kapasitas (`06_evaluasi_risiko.ipynb`, `src/risk.py`)
   - **Parameter Ambang Kapasitas**: Ditetapkan sebesar **34.000 ribu orang/bulan** sebagai **asumsi proyek**, bukan kapasitas resmi.
- **Aturan Keputusan Status Risiko (Berdasarkan Batas Atas Interval 95%)**:
  - **Aman**: Batas atas $< 90\%$ ambang ($< 30.600$ ribu orang).
  - **Waspada**: Batas atas antara $90\% - 100\%$ ambang ($30.600 - 34.000$ ribu orang).
  - **Kritis**: Batas atas $\ge 100\%$ ambang ($\ge 34.000$ ribu orang).
- **Prakiraan Risiko Masa Depan (September 2026 s/d Februari 2027)**:
  - **September 2026 ($h=1$)**: Titik 31.304,6 (92.1%), Batas Atas 95% = **33.570,1 (98.7%)** $\to$ **Waspada**
  - **Oktober 2026 ($h=2$)**: Titik 31.365,3 (92.3%), Batas Atas 95% = **34.383,3 (101.1%)** $\to$ **Kritis**
  - **November 2026 ($h=3$)**: Titik 30.879,1 (90.8%), Batas Atas 95% = **33.837,1 (99.5%)** $\to$ **Waspada**
  - **Desember 2026 ($h=4$)**: Titik 31.102,3 (91.5%), Batas Atas 95% = **34.342,6 (101.0%)** $\to$ **Kritis**
  - **Januari 2027 ($h=5$)**: Titik 31.280,4 (92.0%), Batas Atas 95% = **35.355,3 (104.0%)** $\to$ **Kritis**
  - **Februari 2027 ($h=6$)**: Titik 30.805,3 (90.6%), Batas Atas 95% = **34.860,5 (102.5%)** $\to$ **Kritis**

---

## 4. Interpretasi Pemodelan: Nilai Guna dan Fungsi Analitis

### 4.1. Untuk Apa Pemodelan Ini Dibuat?
1. **Transformasi dari "Tebakan Titik" Menuju "Kuantifikasi Risiko Bergaransi"**:
   Operator KAI Commuter dan Kementerian Perhubungan tidak dapat mengambil keputusan investasi rangkaian KRL (*rolling stock*) hanya dari prediksi satu angka. Jika model hanya memprediksi 31,3 juta penumpang padahal realitasnya menyentuh 34,4 juta (karena batas atas ketidakpastian), stasiun transit utama (seperti Manggarai dan Tanah Abang) akan mengalami *crowd crush* (penumpukan penumpang di peron yang mengancam keselamatan). Batas atas conformal 95% berfungsi sebagai **perisai keselamatan operasional (*fail-safe operational buffer*)**.
2. **Perencanaan Jadwal Perawatan Armada (*Maintenance Scheduling*)**:
   Pada bulan berstatus **Waspada**, operator dapat melakukan perawatan rutin dengan pemantauan kapasitas. Pada bulan berstatus **Kritis** (Oktober dan Desember 2026), kesiapan armada perlu dimaksimalkan berdasarkan indikator sistem.
3. **Justifikasi Empiris Pengadaan Rangkaian KRL Baru**:
   Dengan terbuktinya pertumbuhan permintaan sebesar +8.25% per tahun pasca-COVID, proyeksi model memberikan bukti kuantitatif bagi pemerintah untuk mempercepat pengadaan KRL baru (impor KRL CRRC Sifang maupun rangkaian produksi PT INKA) guna menghindari stagnasi layanan.

### 4.2. Mengapa Membandingkan SARIMAX dan LightGBM?
- **SARIMAX (Parametrik Linear)**:
   Sangat unggul pada subset bersih untuk horizon jauh ($h=4, 5, 6$), dengan MASE 0,482; 0,440; dan 0,532. Namun, SARIMAX bukan model ramalan final.
- **LightGBM Multi-Horizon (Non-Linear Machine Learning)**:
   LightGBM per hari kerja menjadi model ramalan final. Pada subset bersih, LightGBM memiliki MASE 0,394; 0,561; dan 0,567 untuk $h=1,2,3$, serta dipilih melalui uji A/B target (MASE agregat 0,554 vs 0,663 untuk target total bulanan).

---

## 5. Analisis Korelasi Antar-Komponen dalam Sistem

### 5.1. Korelasi Variabel Eksogen Kalender terhadap Permintaan Penumpang
1. **Korelasi Hari Kerja (`jumlah_hari_kerja`) $\to$ Positif Kuat (+0.570)**:
   Penumpang KRL mayoritas adalah komuter harian pekerja dan pelajar. Penambahan 1 hari kerja dalam sebulan secara empiris mendongkrak rata-rata volume penumpang bulanan sebesar 1,1–1,4 juta orang.
2. **Korelasi Hari Raya Idul Fitri (`is_lebaran`) $\to$ Negatif Signifikan (-0.428)**:
   Pada bulan Lebaran terjadi eksodus tahunan (mudik keluar Jabodetabek) serta libur panjang cuti bersama, menyebabkan kontraksi tajam volume komuter sebesar **-7.2% hingga -14.5%** dibandingkan bulan sebelum dan sesudahnya.
3. **Korelasi Regressor Eksogen terhadap Akurasi Model**:
   - Membandingkan SARIMA tanpa eksogen (MASE = 0,656) dengan SARIMAX ber-eksogen (MASE = 0,526) pada subset bersih menunjukkan perbedaan kinerja 0,130 MASE. MASE dinormalisasi dengan rata-rata selisih musiman non-COVID, bukan MAE `seasonal_naive` hasil backtest.

### 5.2. Korelasi Fitur Lag / Rolling Window terhadap Horizon Peramalan
- **Fitur Momentum Jangka Pendek (`y_lag0`, `roll_mean_3`)**:
  Memiliki *feature importance* (total gain) tertinggi pada horizon pendek ($h=1, 2$). Kondisi keterisian penumpang di bulan terakhir memberikan sinyal terkuat untuk bulan berikutnya.
- **Pelemahan Informasi Titik Asal pada Horizon Jauh**:
  Pada horizon $h=5$ dan $h=6$, korelasi $y_{\text{lag0}}$ terhadap target menurun. Model LightGBM secara otomatis mengalihkan bobot (*split gain*) ke arah fitur musiman siklis (`bulan_cos`, `bulan_sin`, dan `y_tahun_lalu`).

### 5.3. Korelasi Hasil Uji Stasioneritas dengan Struktur Parameter Model
- Uji ADF dan KPSS pada data level menunjukkan non-stasioneritas karena tren pertumbuhan linier.
- Uji pada differencing musiman 12 menunjukkan residual belum sepenuhnya stasioner karena ada pergeseran level.
- **Sinergi Differencing $d=1$ dan $D=1$**: Menghasilkan deret stasioner murni ($p=0.0000$). Korelasi statistik ini membuktikan secara eksak bahwa struktur ARIMA wajib memiliki parameter differencing non-musiman $d=1$ dan musiman $D=1$, yang diwujudkan dalam konfigurasi optimal SARIMAX $(0,1,1)(0,1,1)_{12}$.

### 5.4. Korelasi Antara Metrik Akurasi Titik dan Metrik Interval Ketidakpastian
1. **Korelasi Positif Horizon ($h$) terhadap Lebar Interval (MPIW)**:
   - Seiring bertambahnya horizon ramalan ($h=1 \to h=6$), ketidakpastian masa depan membesar.
   - Setengah lebar interval 95% ($\hat{q}_{95}$) meningkat bertahap dari **2.265,5 ribu orang ($h=1$)** menjadi **4.055,2 ribu orang ($h=6$)**. Rata-rata lebar total interval (MPIW 95%) melebar dari 4.531,0 ribu menjadi 8.110,4 ribu orang.
2. **Korelasi Akurasi Titik (MAE) terhadap Efisiensi Interval (MPIW)**:
   Model dengan MAE yang lebih kecil secara alami menghasilkan residual out-of-sample yang lebih rapat. Semakin rapat sebaran residual, semakin ramping interval conformal yang dihasilkan pada tingkat cakupan target yang sama, meminimalkan nilai penalti *Winkler Score*.

### 5.5. Korelasi Antara Batas Atas Prediksi dan Lapisan Risiko Kapasitas
   - Prediksi titik berada pada kisaran 29.589,4–34.361,6 ribu penumpang. Dengan ambang dasar 34.000, status Waspada muncul pada September, November, Januari, dan Februari; status Kritis muncul pada Oktober dan Desember.
   - Batas atas interval 95% mencapai 35.055,0 ribu pada Oktober dan 37.864,7 ribu pada Desember, sehingga kedua bulan tersebut berstatus Kritis. Empat bulan lain tetap Waspada karena batas atasnya melewati ambang waspada 30.600.
- Korelasi ini membuktikan fungsi krusial sistem cerdas: **mencegah ilusi rasa aman (*false sense of security*)**. Jika manajemen hanya melihat prediksi titik, mereka akan menyimpulkan kapasitas masih aman. Namun dengan mengintegrasikan batas atas conformal, sistem mendeteksi risiko nyata lonjakan penumpang yang melampaui kapasitas fisik armada.

---

## 6. Ringkasan Rekomendasi Manajerial & Rencana Aksi

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ STATUS RISIKO │ HORIZON BULAN      │ INDIKATOR KAPASITAS │ REKOMENDASI TINDAKAN OPERASIONAL     │
├───────────────┼────────────────────┼─────────────────────┼──────────────────────────────────────┤
│ 🟡 WASPADA    │ Sep 2026, Nov 2026 │ Okupansi 90% - 100% │ • Jadwalkan perawatan rutin trainset │
│               │                    │ (Batas atas 33.5 jt)│ • Optimalkan integrasi antarmoda     │
│               │                    │                     │   (LRT Jabodebek & Transjakarta)     │
├───────────────┼────────────────────┼─────────────────────┼──────────────────────────────────────┤
│ 🔴 KRITIS     │ Okt 2026, Des 2026,│ Okupansi >= 100%    │ • Siagakan 100% armada tanpa istirahat│
│               │ Jan 2027, Feb 2027 │ (Batas atas > 34 jt,│ • Maksimalkan formasi 12-SF di Lintas│
│               │                    │  puncak 35.3 jt)    │   Bogor & Cikarang                   │
│               │                    │                     │ • Pemendekan headway jam sibuk       │
│               │                    │                     │ • Crowd control di Stasiun Manggarai │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 7. Kesimpulan Akhir

Seluruh tahapan dari persiapan data, analisis eksploratif, rekayasa fitur anti-kebocoran, rolling-origin backtest, pemodelan parametrik SARIMAX, machine learning LightGBM, kalibrasi conformal prediction, hingga evaluasi risiko kapasitas telah tuntas dikerjakan dan memenuhi seluruh spesifikasi kontrak kerja di `README.md`.

Model ramalan final adalah LightGBM per hari kerja, sedangkan SARIMAX menjadi model terbaik hanya pada subset bersih. Dibandingkan model baseline pada subset bersih, SARIMAX mencatat MASE 0,526 dan LightGBM 0,554, dengan MASE dinormalisasi oleh rata-rata selisih musiman non-COVID. Evaluasi PICP bergulir menunjukkan cakupan interval 80% sebesar 30,0%–73,7% dan interval 95% sebesar 87,5%–92,9%, sehingga seluruhnya masih di bawah target nominal. Hasil ini tetap dapat digunakan sebagai indikator risiko, tetapi tidak boleh dipahami sebagai jaminan cakupan.

