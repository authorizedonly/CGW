# CGW — Crypto Gamma Discord Bot

Bot mengirim laporan BTC dan ETH beserta **gambar PNG** ke Discord. Gambar dibuat secara lokal dari data yang berhasil diambil, jadi tidak bergantung pada screenshot dashboard. Laporan menyertakan grafik 2D dan, jika option chain tersedia, grafik surface 3D net GEX menurut strike dan expiry serta file HTML interaktif dalam pesan Discord yang sama. Unduh file HTML lalu buka di browser untuk memutar, zoom, dan melihat nilai; grafik tidak bisa diputar langsung di chat Discord. File berisi library visualisasi sehingga dapat dibuka tanpa koneksi internet.

## Sumber data dan keterbatasan

Untuk grafik per strike, bot mencoba dua option chain publik gratis secara berurutan:

1. [Deribit](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency): options inverse BTC/ETH, OI dan mark IV; gamma dihitung dengan Black–Scholes, suku bunga nol, dan waktu expiry 08:00 UTC.
2. [Bybit](https://bybit-exchange.github.io/docs/v5/market/tickers): gamma dan OI options publik.

[CryptoGamma](https://cryptogamma.io/api-docs/) tidak lagi dipakai sebagai sumber laporan utama: endpoint snapshot hanya memberi nilai agregat, bukan profil GEX per strike. Token CryptoGamma tidak diperlukan. Jika kedua sumber gagal atau tidak memberi profil valid, bot tidak mengirim grafik agregat pengganti dan tidak menghapus pesan lama; periksa log Actions. Ketersediaan API bergantung pada wilayah dan kebijakan bursa.

Estimasi **gamma × OI × harga² × 1%** menggunakan asumsi call positif dan put negatif, dalam USD per 1% pergerakan. OI tidak menunjukkan arah posisi dealer: ini bukan posisi dealer aktual atau pengganti identik untuk metodologi CryptoGamma. Hanya mencakup bursa yang dipakai, bukan seluruh pasar; hasil antar sumber tidak harus sama. Nilai yang tidak tersedia tidak ditebak. Grafik 2D menampilkan hingga 12 strike: strike pantauan put dan call disertakan, sisanya dipilih berdasarkan gross GEX terbesar; angka total mencakup seluruh kontrak yang valid. Grafik, pesan, serta 3D memakai profil dari bursa yang sama; RV bila tersedia berasal dari indeks Deribit secara terpisah.

Surface 3D menunjukkan estimasi saat ini, bukan prediksi masa depan: strike disampling maksimal 120 titik, data diinterpolasi dalam rentang strike masing-masing expiry dan permukaan menghubungkan expiry yang berdekatan. Tidak ada ekstrapolasi di luar rentang strike expiry; sel kosong tetap kosong. Nilai di antara titik adalah visualisasi, bukan pengamatan. Sumbu expiry berjarak sama menurut urutan tanggal, bukan menurut selang waktu. Jika data terlalu jarang untuk surface, titik ditampilkan sebagai gantinya. Jika data 3D tidak tersedia, grafik 2D tetap dikirim dengan keterangan. Tidak ada saran investasi.

### Cara membaca laporan fallback

- **Kesimpulan** adalah skenario berdasarkan tanda estimasi net GEX, bukan prediksi harga naik/turun. Skenario peredaman atau penguatan gerak hanya berlaku jika asumsi arah posisi dealer benar; OI publik tidak mengungkapnya.
- **Strike pantauan**: put gamma terbesar di bawah harga dan call gamma terbesar di atas harga, dijumlahkan lintas expiry pada bursa yang dipakai. Ini konsentrasi, bukan support/resistance atau breakout pasti. Jika tidak ada data di suatu sisi, sisi tersebut ditandai tidak tersedia.
- **IV ATM terdekat** memakai mark IV dari opsi pada expiry terdekat dan strike paling dekat harga; bila call dan put tersedia pada strike tersebut nilainya dirata-ratakan berbobot OI. Deribit mengirim IV dalam persen; Bybit dalam desimal.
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

CryptoGamma yang mengembalikan harga nol/tidak ada, gamma kosong, atau timestamp lebih dari 24 jam dianggap tidak valid dan bot mencoba sumber berikutnya. Net gamma nol tetap diterima jika call atau put gamma tidak nol. Fallback yang hanya berisi gamma nol juga ditolak agar grafik kosong tidak dikirim.

Jika semua sumber gagal, bot mempertahankan pesan lama dan workflow gagal. Periksa log Actions untuk status tiap sumber; pastikan API token valid dan akses ke bursa tidak diblokir secara geografis. Jika gambar gagal dibuat atau Discord menolak kiriman, pesan lama juga dipertahankan. Sandbox pengembangan mungkin tidak bisa mengakses endpoint eksternal; uji live melalui workflow di lingkungan yang memiliki akses.


### Validasi harga dan penghapusan pesan

CryptoGamma wajib memiliki timestamp dan harga yang berbeda maksimal 5% dari harga indeks Deribit yang diambil terpisah. Jika validasi gagal atau indeks tidak dapat diakses, bot mencoba sumber berikutnya, bukan menerbitkan data CryptoGamma yang tidak terverifikasi. Ini pemeriksaan kewajaran, bukan jaminan seluruh data sumber benar. Timestamp `Updated` adalah waktu yang diklaim sumber, bukan bukti harga diambil pada saat itu.

Pesan lama dihapus hanya setelah pesan baru terkirim dan ID baru tersimpan. Gagal menghapus akan disimpan sebagai pending, workflow ditandai gagal, dan percobaan diulang pada run berikutnya. Discord 429 dan kesalahan server dicoba ulang; 404 hanya dianggap sukses jika kode Discord `10008` (Unknown Message), bukan webhook/thread tidak ditemukan. Workflow hanya berjalan pada `main` agar state tidak bercabang. Jika webhook diganti, pesan dari webhook sebelumnya mungkin tidak bisa dihapus webhook baru. Pesan yang tidak tercatat di `last_messages.json` tidak dapat ditemukan atau dihapus otomatis; perlu dihapus manual. Periksa log `Run Gamma Bot` dan `Save message IDs` untuk kesalahan dan izin.
