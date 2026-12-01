# CGW — Crypto Gamma Discord Bot

Bot mengirim laporan BTC dan ETH beserta **gambar PNG** ke Discord. Gambar dibuat secara lokal dari data yang berhasil diambil, jadi tidak bergantung pada screenshot dashboard. Laporan menyertakan grafik 2D dan, jika option chain tersedia, grafik batang 3D net GEX menurut strike dan expiry serta file HTML interaktif dalam pesan Discord yang sama. Unduh file HTML lalu buka di browser untuk memutar, zoom, dan melihat nilai; grafik tidak bisa diputar langsung di chat Discord. File berisi library visualisasi sehingga dapat dibuka tanpa koneksi internet.

## Sumber data dan keterbatasan

Untuk setiap aset bot mencoba sumber secara berurutan:

1. [CryptoGamma](https://cryptogamma.io/api-docs/) (hanya bila token dikonfigurasi).
2. [Deribit](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency): options inverse BTC/ETH, OI dan mark IV; gamma dihitung dengan Black–Scholes, suku bunga nol, dan waktu expiry 08:00 UTC.
3. [Bybit](https://bybit-exchange.github.io/docs/v5/market/tickers): gamma dan OI options publik.

Fallback menggunakan estimasi **gamma × OI × harga² × 1%** dalam USD per pergerakan 1%, dengan asumsi call positif dan put negatif. OI tidak menunjukkan arah posisi dealer: ini bukan posisi dealer aktual atau pengganti identik untuk metodologi CryptoGamma. Hanya mencakup bursa yang dipakai, bukan seluruh pasar; data dan hasil antar sumber tidak harus sama. Nilai yang tidak tersedia ditampilkan sebagai N/A, bukan ditebak. Gambar fallback menampilkan 20 strike terbesar berdasarkan gross GEX; angka total mencakup seluruh kontrak yang valid. Grafik CryptoGamma menampilkan metrik API, bukan screenshot situs. Untuk 3D, bot menggunakan option chain Deribit atau Bybit karena snapshot CryptoGamma hanya menyediakan metrik agregat; sumber grafik 3D disebutkan terpisah. 3D menunjukkan estimasi saat ini, bukan prediksi masa depan. Sumbu expiry interaktif berjarak sama menurut urutan tanggal, bukan menurut selang waktu. Grafik PNG dibatasi: hingga 8 expiry terdekat dan 15 strike terbesar berdasarkan gross GEX pada expiry tersebut, tanpa interpolasi. HTML interaktif mencakup seluruh strike dan expiry valid, tanpa interpolasi. Jika data 3D tidak tersedia, grafik 2D tetap dikirim dengan keterangan. Tidak ada saran investasi.

## Konfigurasi

Python 3.12 direkomendasikan. Atur GitHub Actions Secrets:

- `DISCORD_WEBHOOK_URL` (wajib; webhook harus memiliki izin mengirim dan menghapus pesannya).
- `CRYPTOGAMMA_API_TOKEN` (opsional; token gratis diperoleh melalui CryptoGamma). Jika token kedaluwarsa atau API gagal, fallback otomatis dicoba.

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
