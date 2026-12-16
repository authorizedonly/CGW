# Discord report: before and after

**All reports below use synthetic inputs, not actual market data.** The same in-memory data was rendered by the old and new templates; no calculations were changed. BTC and ETH Deribit live requests on this run failed with `SSLError: SSLZeroReturnError` at `get_instruments`. No live payload was available, so live report verification could not be completed.

The old implementation repeated the retrieval timestamp, dealer disclaimer, strike cautions and lengthy chart captions. The new format groups figures, shows each quality warning once, and keeps the retrieval time distinct from market observation times. The example coverage count is illustrative.

## BTC — before

```
BTC OPTIONS GAMMA EXPOSURE (GEX)
Deribit index: $50,000 | Net GEX: +$2.5K (positif (estimasi))
GEX: estimasi per 1% gerak harga; strike dijumlahkan lintas expiry pada satu bursa.
Call: +$7.5K | Put: -$5.0K
Gross: +$12.5K | Put/Call OI: 0.67

KESIMPULAN
Jika dealer benar-benar long gamma, hedging dapat meredam gerak; ini skenario, bukan prediksi naik/turun.

STRIKE UNTUK DIPANTAU (konsentrasi gamma)
• Put terbesar di bawah harga: $45,000
• Call terbesar di atas harga: $55,000.00
• Pantau respons harga di $45,000 dan $55,000.00; menembus level bukan konfirmasi arah.
• Ini bukan support/resistance pasti; breakout tidak dapat disimpulkan dari OI saja.

VOLATILITAS (annualized)
• IV ATM terdekat (2030-12-30, strike $45,000): 70.0% | RV 7 hari (indeks Deribit): 47.7%
• IV − RV: +22.3 poin persentase; expiry IV dan periode RV dapat berbeda.
• Flow hedging, squeeze & pin: tidak tersedia dari OI publik; tidak ditebak.

DATA QUALITY: DEGRADED
• Retrieved 01 Dec 2026, 10:20 WIB • Deribit (waktu pengambilan, bukan waktu pasar).
• Deribit OI dilaporkan tertunda 8 jam; waktu harga/IV tidak tersedia.
• 2 instrumen dipakai; 3 aktif; 1 expiry.
• Cakupan instrumen aktif belum diverifikasi.

Retrieved 01 Dec 2026, 10:20 WIB • Deribit
Estimasi GEX/OI per 1%: call + / put −. Posisi dealer aktual tidak diketahui.
```

## BTC — after

```
**BTC OPTIONS GEX | DERIBIT**
`Retrieved 01 Dec 2026, 10:20 WIB`

**MARKET**
Index: **$50,000**
Net GEX: **+$2.5K / 1%**

**GEX BREAKDOWN**
Call: +$7.5K | Put: -$5.0K
Gross: $12.5K | Put/Call OI: 0.67

**KEY GAMMA LEVELS**
Put concentration below price: **$45,000**
Call concentration above price: **$55,000.00**

**VOLATILITY**
ATM IV: **70.0%** (2030-12-30 | $45,000)
7D RV (Deribit index): **47.7%**
IV − RV: **+22.3 percentage points**
IV expiry and RV window may differ.

**INTERPRETATION**
Modelled net GEX is positive under the call-positive / put-negative convention. If dealers are long gamma, hedging may dampen moves in either direction. Actual dealer positioning is unknown.

**DATA QUALITY: DEGRADED**
2 / 3 active instruments used • 1 expiry
Deribit OI has an 8-hour reporting delay. OI observation time unavailable. Market-field timestamps unavailable. Active instrument coverage unverified.

`Source: Deribit | Methodology: Estimated GEX, USD per 1%`
`3D GEX chart: btc_gamma_3d_interaktif.html (HTML attachment)`
```

## ETH — before

```
ETH OPTIONS GAMMA EXPOSURE (GEX)
Deribit index: $2,500 | Net GEX: +$6 (positif (estimasi))
GEX: estimasi per 1% gerak harga; strike dijumlahkan lintas expiry pada satu bursa.
Call: +$19 | Put: -$12
Gross: +$31 | Put/Call OI: 0.67

KESIMPULAN
Jika dealer benar-benar long gamma, hedging dapat meredam gerak; ini skenario, bukan prediksi naik/turun.

STRIKE UNTUK DIPANTAU (konsentrasi gamma)
• Put terbesar di bawah harga: $2,250
• Call terbesar di atas harga: $2,750
• Pantau respons harga di $2,250 dan $2,750; menembus level bukan konfirmasi arah.
• Ini bukan support/resistance pasti; breakout tidak dapat disimpulkan dari OI saja.

VOLATILITAS (annualized)
• IV ATM terdekat (2030-12-30, strike $2,250): 70.0% | RV 7 hari (indeks Deribit): 47.7%
• IV − RV: +22.3 poin persentase; expiry IV dan periode RV dapat berbeda.
• Flow hedging, squeeze & pin: tidak tersedia dari OI publik; tidak ditebak.

DATA QUALITY: DEGRADED
• Retrieved 01 Dec 2026, 10:20 WIB • Deribit (waktu pengambilan, bukan waktu pasar).
• Deribit OI dilaporkan tertunda 8 jam; waktu harga/IV tidak tersedia.
• 2 instrumen dipakai; 3 aktif; 1 expiry.
• Cakupan instrumen aktif belum diverifikasi.

Retrieved 01 Dec 2026, 10:20 WIB • Deribit
Estimasi GEX/OI per 1%: call + / put −. Posisi dealer aktual tidak diketahui.
```

## ETH — after

```
**ETH OPTIONS GEX | DERIBIT**
`Retrieved 01 Dec 2026, 10:20 WIB`

**MARKET**
Index: **$2,500**
Net GEX: **+$6 / 1%**

**GEX BREAKDOWN**
Call: +$19 | Put: -$12
Gross: $31 | Put/Call OI: 0.67

**KEY GAMMA LEVELS**
Put concentration below price: **$2,250**
Call concentration above price: **$2,750**

**VOLATILITY**
ATM IV: **70.0%** (2030-12-30 | $2,250)
7D RV (Deribit index): **47.7%**
IV − RV: **+22.3 percentage points**
IV expiry and RV window may differ.

**INTERPRETATION**
Modelled net GEX is positive under the call-positive / put-negative convention. If dealers are long gamma, hedging may dampen moves in either direction. Actual dealer positioning is unknown.

**DATA QUALITY: DEGRADED**
2 / 3 active instruments used • 1 expiry
Deribit OI has an 8-hour reporting delay. OI observation time unavailable. Market-field timestamps unavailable. Active instrument coverage unverified.

`Source: Deribit | Methodology: Estimated GEX, USD per 1%`
`3D GEX chart: eth_gamma_3d_interaktif.html (HTML attachment)`
```

## Verification

- 43 automated tests pass, including both assets, values and input immutability, all four quality states, missing fields, timestamp duplication, Discord 2,000-character rejection, and mocked HTML upload.
- A generated Plotly HTML file was attached to a mocked Discord POST; actual Discord delivery was not tested.
- Existing rounding and data acquisition are unchanged. Missing values remain N/A; oversized messages are rejected rather than truncated.
- The existing snapshot deduplication can retain an older report until the underlying snapshot changes; this task does not alter the refresh or deduplication logic.
