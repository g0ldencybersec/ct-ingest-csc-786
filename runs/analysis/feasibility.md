# Feasibility of independent CT monitoring (O5)

Growth source: Cloudflare Radar, 7-day average entries/hour per log, pulled 2026-12-08T04:00:49+00:00.
Active logs with a growth rate: 39.
Active logs in Chrome's list not tracked by Radar: none.
**Entries appended per day across these logs: 362.2 million**

| Log | API | Entries/hour |
|---|---|---:|
| nimbus2027 | RFC6962 | 926,273 |
| plumbersarms2027h1 | STATIC | 873,312 |
| parcelyard2027h1 | STATIC | 867,085 |
| halloumi2027h1 | STATIC | 860,098 |
| tiger2027h1 | RFC6962 | 850,287 |
| wyvern2027h1 | RFC6962 | 840,673 |
| sycamore2027h1 | STATIC | 796,597 |
| elephant2027h1 | RFC6962 | 789,868 |
| willow2027h1 | STATIC | 772,865 |
| sphinx2027h1 | RFC6962 | 749,593 |
| tuscolo2027h1 | STATIC | 748,028 |
| monument2027h1 | STATIC | 634,888 |
| statue2027h1 | STATIC | 634,869 |
| hetu2027 | RFC6962 | 626,803 |
| luoshu2027 | STATIC | 619,867 |
| selene2027h1 | STATIC | 618,092 |
| eszigno2027h1 | STATIC | 497,461 |
| gouda2027h1 | STATIC | 489,904 |
| trastevere2027h1 | STATIC | 319,981 |
| aquamarine2027h1 | STATIC | 277,783 |
| nimbus2026 | RFC6962 | 145,861 |
| willow2027h2 | STATIC | 101,484 |
| sycamore2027h2 | STATIC | 89,787 |
| trustasia2026b | RFC6962 | 87,063 |
| trustasia2026a | RFC6962 | 87,002 |
| tuscolo2026h2 | STATIC | 63,342 |
| tiger2026h2 | RFC6962 | 62,972 |
| elephant2026h2 | RFC6962 | 62,714 |
| wyvern2026h2 | RFC6962 | 61,606 |
| sphinx2026h2 | RFC6962 | 60,134 |
| sycamore2026h2 | STATIC | 59,416 |
| halloumi2026h2a | STATIC | 59,023 |
| willow2026h2 | STATIC | 58,911 |
| eszigno2026h2 | STATIC | 57,805 |
| parcelyard2026h2 | STATIC | 52,342 |
| plumbersarms2026h2 | STATIC | 52,297 |
| gouda2026h2 | STATIC | 50,139 |
| trastevere2026h2 | STATIC | 47,065 |
| aquamarine2026h2 | STATIC | 36,957 |

Budget: cloud = 2 vCPU, inbound transfer unbilled; home = 1200 GB/month cap − 491 GB/month median use = 23.6 GB/day spare.

| Read path | Bytes/entry (block range) | GB/day (range) | TB/month | Avg Mbit/s | Client CPU h/day | Avg cores (share of 2 vCPU) | Share of home spare cap |
|---|---:|---:|---:|---:|---:|---:|---:|
| tiles | 863 (712–967) | 313 (258–350) | 9.38 | 28.9 | 2.05 | 0.085 (4.3%) | 13.2× |
| legacy-gzip | 1,549 (1,326–1,953) | 561 (480–707) | 16.83 | 51.9 | 6.37 | 0.265 (13.3%) | 23.7× |
| legacy-identity | 5,402 (5,266–5,655) | 1,956 (1,907–2,048) | 58.69 | 181.1 | 4.99 | 0.208 (10.4%) | 82.8× |
