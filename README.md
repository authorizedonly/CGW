# CGW — Crypto Gamma Discord Bot

Bot mengirim laporan BTC dan ETH beserta **gambar PNG** ke Discord. Gambar dibuat secara lokal dari data yang berhasil diambil, jadi tidak bergantung pada screenshot dashboard. Laporan menyertakan grafik 2D dan, jika option chain tersedia, grafik surface 3D net GEX menurut strike dan expiry serta file HTML interaktif dalam pesan Discord yang sama. Unduh file HTML lalu buka di browser untuk memutar, zoom, dan melihat nilai; grafik tidak bisa diputar langsung di chat Discord. File berisi library visualisasi sehingga dapat dibuka tanpa koneksi internet.

## Sumber data dan keterbatasan

Untuk grafik per strike, bot mencoba dua option chain publik gratis secara berurutan:

1. [Deribit](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency): options inverse BTC/ETH, OI dan mark IV; gamma dihitung dengan Black–Scholes, suku bunga nol, dan waktu expiry 08:00 UTC.
2. [Bybit](https://bybit-exchange.github.io/docs/v5/market/tickers): eksperimental, **nonaktif secara default** karena satuan dan keterlambatan belum diverifikasi. Opt-in lokal `ALLOW_UNVERIFIED_BYBIT=1` hanya untuk eksperimen, bukan trading.

[CryptoGamma](https://cryptogamma.io/api-docs/) tidak lagi dipakai sebagai sumber laporan utama: endpoint snapshot hanya memberi nilai agregat, bukan profil GEX per strike. Token CryptoGamma tidak diperlukan. Jika sumber yang diaktifkan gagal atau tidak memberi profil valid, bot tidak mengirim grafik agregat pengganti dan tidak menghapus pesan lama; periksa log Actions. Ketersediaan API bergantung pada wilayah dan kebijakan bursa.

Estimasi **gamma × OI × harga² × 1%** menggunakan asumsi call positif dan put negatif, dalam USD per 1% pergerakan. OI tidak menunjukkan arah posisi dealer: ini bukan posisi dealer aktual atau pengganti identik untuk metodologi CryptoGamma. Hanya mencakup bursa yang dipakai, bukan seluruh pasar; hasil antar sumber tidak harus sama. Nilai yang tidak tersedia tidak ditebak. Grafik 2D menampilkan hingga 12 strike: strike pantauan put dan call disertakan, sisanya dipilih berdasarkan gross GEX terbesar; angka total mencakup seluruh kontrak yang valid. Grafik, pesan, serta 3D memakai profil dari bursa yang sama; RV bila tersedia berasal dari indeks Deribit secara terpisah.

Surface 3D menunjukkan estimasi saat ini, bukan prediksi masa depan: strike disampling maksimal 120 titik, data diinterpolasi dalam rentang strike masing-masing expiry dan permukaan menghubungkan expiry yang berdekatan. Tidak ada ekstrapolasi di luar rentang strike expiry; sel kosong tetap kosong. Nilai di antara titik adalah visualisasi, bukan pengamatan. Sumbu expiry berjarak sama menurut urutan tanggal, bukan menurut selang waktu. Jika data terlalu jarang untuk surface, titik ditampilkan sebagai gantinya. Jika data 3D tidak tersedia, grafik 2D tetap dikirim dengan keterangan. Tidak ada saran investasi.

### Cara membaca laporan fallback

- **Kesimpulan** adalah skenario berdasarkan tanda estimasi net GEX, bukan prediksi harga naik/turun. Skenario peredaman atau penguatan gerak hanya berlaku jika asumsi arah posisi dealer benar; OI publik tidak mengungkapnya.
- **Strike pantauan**: put gamma terbesar di bawah harga dan call gamma terbesar di atas harga, dijumlahkan lintas expiry pada bursa yang dipakai. Ini konsentrasi, bukan support/resistance atau breakout pasti. Jika tidak ada data di suatu sisi, sisi tersebut ditandai tidak tersedia.
- **IV ATM terdekat** memakai mark IV dari opsi pada expiry terdekat dan strike paling dekat harga; bila call dan put tersedia pada strike tersebut nilainya dirata-ratakan berbobot OI. Deribit mengirim IV dalam persen; Bybit dalam desimal. ATM dipilih di antara kontrak dengan OI positif dan IV valid, tidak mencakup opsi OI nol.
- **RV 7 hari** dihitung dari standar deviasi sampel log-return per jam indeks Deribit, dianualisasi dengan √(365 × 24). Riwayat yang tidak lengkap, tidak per jam, atau kedaluwarsa ditolak. Sumber RV adalah Deribit walaupun opsi berasal dari Bybit. Selisih IV − RV dinyatakan dalam poin persentase; tenor IV bisa berbeda dari jendela RV dan tidak otomatis menunjukkan sinyal arah.
- OI tidak mengungkap **hedging flow aktual, squeeze risk, pin risk, atau breakout**. Bot menandainya tidak tersedia, bukan membuat angka atau label palsu. Sumber yang gagal dapat menyebabkan IV/RV tidak tersedia juga.

Referensi: [Deribit book summary](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency), [Deribit index history](https://docs.deribit.com/api-reference/market-data/public-get_index_chart_data), [Bybit option tickers](https://bybit-exchange.github.io/docs/v5/market/tickers), dan [penjelasan keterbatasan OI serta dealer gamma](https://structurelens.com/learn/bitcoin-options-open-interest).

## Halaman interaktif dengan tautan tetap

Workflow menyiapkan [halaman BTC dan ETH](https://authorizedonly.github.io/CGW/) melalui GitHub Pages; link tersebut **baru aktif setelah Pages dikonfigurasi dan deployment sukses**. Di repository pilih **Settings → Pages → Build and deployment → Source: GitHub Actions**. Pages di repository privat bergantung pada paket dan pengaturan GitHub; bila tidak tersedia, gunakan file HTML yang dikirim Discord atau hosting lain. Cek pengaturan visibilitas dan akses terlebih dahulu: **GitHub Pages dapat mempublikasikan data secara publik**. File yang dipublikasikan hanya berisi grafik, bukan secret atau webhook.

Setelah Pages aktif, buat repository variable `PAGES_ENABLED` bernilai `true` di Settings → Secrets and variables → Actions → Variables, lalu jalankan workflow dari `main` untuk deploy pertama. Tanpa variable ini deployment Pages dilewati dan link tidak dikirim. Halaman hanya diperbarui jika kedua grafik 3D berhasil dibuat; jika salah satu gagal, deployment sebelumnya dipertahankan. Timestamp pada setiap grafik menunjukkan waktu pengambilan snapshot, bukan data real-time. Muat ulang halaman untuk melihat update baru; jadwal Actions bisa terlambat. Discord mengirim link serta file HTML offline sebagai cadangan. Bila deployment Pages gagal, periksa job `deploy-pages`, izin Pages, dan pengaturan environment `github-pages`; tidak ada jaminan link sudah aktif hanya karena pesan Discord terkirim.

## Konfigurasi

Python 3.12 direkomendasikan. Atur GitHub Actions Secrets:

- `DISCORD_WEBHOOK_URL` (wajib; webhook harus memiliki izin mengirim dan menghapus pesannya).
- `CRYPTOGAMMA_API_TOKEN` tidak diperlukan untuk laporan per strike.

Jangan commit token atau URL webhook. Jalankan lokal:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export DISCORD_WEBHOOK_URL='...'
# export CRYPTOGAMMA_API_TOKEN='...'
python bot.py
python -m unittest discover -s tests
```

Workflow berjalan pukul 08:17 dan 20:17 WIB dan bisa dijalankan manual. Jadwal GitHub Actions dapat terlambat. Pesan lama hanya dihapus setelah penggantinya terkirim; kegagalan satu aset tidak menghalangi aset lain. ID yang gagal dihapus disimpan untuk dicoba lagi, dan workflow menyimpan perubahan ID bahkan jika salah satu aset gagal. Pengiriman dan penyimpanan ID tidak dapat dijamin atomik jika proses terputus tepat setelah Discord menerima pesan.

Feed utama tidak menggunakan CryptoGamma. Deribit ditolak jika metadata aktif, ringkasan, atau harga indeks tidak tersedia atau tidak konsisten. Baris aktif dengan OI positif tetapi IV/forward hilang menyebabkan kegagalan, bukan kalkulasi parsial yang tampak lengkap.

Jika semua sumber gagal, bot mempertahankan pesan lama dan workflow gagal. Periksa log Actions untuk status tiap sumber; pastikan API token valid dan akses ke bursa tidak diblokir secara geografis. Jika gambar gagal dibuat atau Discord menolak kiriman, pesan lama juga dipertahankan. Sandbox pengembangan mungkin tidak bisa mengakses endpoint eksternal; uji live melalui workflow di lingkungan yang memiliki akses.


### Validasi harga dan penghapusan pesan

Data Deribit dikumpulkan berurutan: `get_instruments`, `get_index_price`, lalu `get_book_summary_by_currency`. Semua instrumen inverse aktif dengan state open harus ada dalam ringkasan; jika tidak, perhitungan dibatalkan. OI nol tidak berkontribusi tetapi dicatat. Metadata endpoint dapat di-cache oleh bursa; ini bukan bukti sempurna cakupan atau kesegaran. Pengambilan yang berlangsung lebih dari 90 detik ditolak. Timestamp setiap field tidak tersedia; 90 detik hanya batas pengumpulan, bukan jaminan kesegaran sumber.

Rumus Deribit: gamma forward Black-76 dihitung menggunakan `underlying_price` dan mark IV kontrak, tingkat bunga 0; asumsi perubahan forward sebanding dengan indeks: `gamma_spot = gamma_forward × (forward/index)²`. GEX = `gamma_spot × OI_base_coin × index² × 0.01`, tanda call + / put −. `contract_size` dari metadata divalidasi dan disimpan, tetapi tidak dikalikan ulang karena OI sudah dalam coin dasar. Gross = call + |put|. Put/call OI memakai kontrak yang sama dengan perhitungan, bukan semua instrumen tercatat. Ini model sensitivitas lokal, bukan inventaris dealer aktual. Lihat bagian profil skenario dan batasan kualitas di bawah.

Run sukses tanpa perubahan ekonomi pada snapshot mempertahankan pesan Discord; ini berbeda dari refresh gagal, yang menandai workflow gagal. Hash mencakup ledger instrumen, OI, gamma, IV, harga, agregat dan status, tetapi bukan waktu pengambilan; model gamma bisa berubah dengan berlalunya waktu meski OI tetap. Tidak ada edit-in-place atau WebSocket.

Pesan lama dihapus hanya setelah pesan baru terkirim dan ID baru tersimpan. Gagal menghapus akan disimpan sebagai pending, workflow ditandai gagal, dan percobaan diulang pada run berikutnya. Discord 429 dan kesalahan server dicoba ulang; 404 hanya dianggap sukses jika kode Discord `10008` (Unknown Message), bukan webhook/thread tidak ditemukan. Workflow hanya berjalan pada `main` agar state tidak bercabang. Jika webhook diganti, pesan dari webhook sebelumnya mungkin tidak bisa dihapus webhook baru. Pesan yang tidak tercatat di `last_messages.json` tidak dapat ditemukan atau dihapus otomatis; perlu dihapus manual. Periksa log `Run Gamma Bot` dan `Save message IDs` untuk kesalahan dan izin.

## Kualitas dan audit

Lihat [audit forensik dan batasan](docs/FORENSIC_AUDIT.md). Laporan ditandai **DEGRADED**, bukan live/HEALTHY: OI Deribit dilaporkan tertunda 8 jam; waktu observasi aktual OI dan timestamp sumber harga/IV tidak tersedia di snapshot summary. Timestamp pada laporan adalah waktu pengumpulan API. Harga pada jalur Deribit adalah indeks, sedangkan perhitungan IV memakai forward tiap kontrak. Satuan Bybit belum diaudit dan jalur Bybit dinonaktifkan secara default. Jangan gunakan bot sebagai dasar trading.

Workflow menyimpan respons pasar publik mentah ke artifact GitHub Actions selama 30 hari (`RAW_SNAPSHOT_DIR` untuk lokal). Tidak ada token atau webhook yang disimpan dalam arsip ini. Artifak bukan penyimpanan permanen, tidak dipulihkan otomatis ke run berikutnya dan tidak menjamin arsip jika job terputus. Hasil normalisasi termasuk ledger per instrumen disimpan bersama respons mentah. WebSocket, timestamp sumber per field, replay otomatis, dan registry persisten belum diimplementasikan.


## Gamma profile dan zero gamma (implementasi terbatas)

`gamma_profile.py` menghitung net GEX pada grid skenario dari ledger Deribit yang sama; OI/IV/time-to-expiry dan rasio forward/index dibekukan. Call + dan put −, per instrumen dalam USD/1%. Crossings yang terkurung diperhalus dengan bisection, diverifikasi residual, dan nearest dipilih kecuali seri ambigu. Regime memakai ambang |net|/gross (`GEX_ZERO_TOLERANCE`, default 0.01). Range default ±20% (`GEX_SCENARIO_RANGE`), jumlah titik ganjil default 201 (`GEX_SCENARIO_STEPS`, 21–2001). Grid hingga tidak dapat menjamin menemukan dua crossing yang sangat dekat; zero touch tanpa perubahan tanda bukan flip. Keluaran di luar range tidak diprediksi. Distance = spot − root dan (spot/root − 1) × 100.

**Kondisi saat ini: fitur level dan grafik profil TIDAK AKTIF untuk feed produksi.** Penerbitan fail-closed memerlukan kualitas HEALTHY, timestamp field pasar dan OI yang sesungguhnya dan cukup baru, serta `greeks_verified=True` dari mekanisme validasi Greek exchange. Adapter sekarang tidak menghasilkan bukti tersebut: timestamp field tidak tersedia dan validasi Greek live belum dibuat. Oleh karena itu Discord menampilkan `Unavailable — insufficient data quality`, grafik strike tetap dikirim dengan catatan yang sama, dan PNG/HTML profil baru tidak dikirim. Jangan mengubah flag manual untuk melewati pemeriksaan. OI Deribit tetap tertunda 8 jam; data bukan live. Jalur Bybit tidak memiliki ledger yang kompatibel.

Ketika syarat tersebut suatu hari terpenuhi, grafik profil statis dan HTML ditambahkan ke pesan bersama gambar/HTML 3D yang ada; HTML profil menggunakan Plotly CDN dan memerlukan internet. Saat ini grafik hanya diuji dengan data sintetis. Penjelasan dan audit: [riset gamma](docs/GAMMA_PROFILE_RESEARCH.md); [laporan pengujian](docs/GAMMA_PROFILE_TESTING.md).

Untuk menyelidiki mengapa Zero Gamma masih unavailable, lihat [rencana validasi dan diagnostik](docs/ZERO_GAMMA_SOLUTION.md). `python gamma_diagnostics.py BTC ETH --count 8` membandingkan sampel Greek ticker publik tanpa mengaktifkan gate atau mengirim ke Discord. Workflow diagnostik manual baru harus tersedia di default branch sebelum dapat dijalankan.

Hasil perbandingan sampel live dan batasannya: [laporan diagnostik](docs/ZERO_GAMMA_SOLUTION.md#verification-in-this-sandbox); data event tersebut adalah snapshot historis, bukan harga saat ini.

Penelusuran lanjutan menambahkan pemeriksaan stream mark-IV penuh (diagnostik terpisah, **tidak mengaktifkan** Zero Gamma). Hasil live menunjukkan sebagian instrumen hilang atau IV berbeda antar snapshot; lihat [hasil dan keterbatasan](docs/ZERO_GAMMA_SOLUTION.md#full-chain-stream-investigation--16-dec-2026-utc). Jalankan `python stream_diagnostics.py` untuk pengujian publik tanpa Discord.
