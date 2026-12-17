# PHASE 9I — Cost Analysis

Engine: `backend/app/services/cost.py` + configurable catalog `backend/app/services/pricing.json` (list-price defaults — **verify at provider before spending**; the engine labels them as estimates, never guarantees). Endpoints: `GET /cloud/catalog`, `POST /cloud/quote`, `GET /monitoring/cost-estimate`. Provisioning refuses to create resources when the quote exceeds `STREAMVAULT_MONTHLY_BUDGET_USD` (when set) or when the confirmed price mismatches the quote.

Formula: `Monthly GB = bitrate(bits/s) × 2,592,000 / 8 / 1e9` (24/7 × 30 d). 1080p (6,000 kbps video + 192 audio) ≈ **2,007 GB/mo per stream**. Hetzner CPX31 includes 20 TB egress, so egress cost is $0 until ~9 concurrent 1080p streams; beyond that, overage is $1/TB — cheap vs hyperscaler egress (~$0.09/GB ⇒ ~$180/stream/mo on AWS, which is why this architecture avoids them).

Worked examples (defaults in pricing.json, cpx31 @ $17.99/mo):
| Scenario | Compute | Egress overage | Storage (50 GB) | Backup | Total/mo |
|---|---|---|---|---|---|
| 1 × 1080p24/7 | 17.99 | 0 (≈2.0 TB < 20 TB incl.) | ~0.25 | ~0.13 | **≈ $18.37** |
| 3 × 1080p24/7 | 17.99 | 0 (≈6.0 TB < 20 TB) | ~0.25 | ~0.13 | **≈ $18.37** ($6.12/stream) |
| 1 × 720p24/7 (3,660 kbps) | 17.99 | 0 (≈1.19 TB) | ~0.25 | ~0.13 | **≈ $18.37** |

Caveats: compute must scale with concurrent encodes (rough rule: 1×1080p x264 veryfast ≈ 1.5–2.5 vCPU; CPX31's 4 vCPU serves ~2×1080p comfortably — the quote API accepts multiple streams so you can see egress, but instance sizing remains your decision). Prices exclude VAT, snapshots, and any optional managed services. Re-run the quote endpoint after updating `pricing.json` with current provider prices.
