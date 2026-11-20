# 浠ｇ悊涓庣敤鎴锋彁浜ゅ畼缃?Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 澧炲姞瀹㈡埛绔唬鐞嗚缃€佺嫭绔嬭缃?鍏充簬椤甸潰锛屼互鍙娾€滅敤鎴锋彁浜ゅ畼缃?鈫?鏈嶅姟绔殧绂昏В鏋?鈫?绠＄悊鍛樻壒鍑?鈫?甯歌娴佹按绾库€濈殑闂幆銆?
**Architecture:** 瀹㈡埛绔柊澧炵粺涓€ HTTP 瀹㈡埛绔瀯寤哄櫒锛堜唬鐞嗭級鍜屾彁浜ゅ懡浠わ紱鏈嶅姟绔柊澧?`site_requests` 琛ㄣ€佸叕寮€鎻愪氦 API銆侀殧绂婚潤鎬佹姄鍙栧櫒鍜岀嫭绔嬩换鍔＄被鍨嬨€傝В鏋愮粨鏋滃彧杩涘叆寰呭鏍歌〃锛屾壒鍑嗗悗鍒涘缓/鏇存柊搴旂敤骞跺叆闃熷父瑙?refresh銆?
**Tech Stack:** Tauri 2銆丼velte 5銆乺eqwest銆丗astAPI銆丼QLAlchemy銆丄lembic銆乭ttpx銆乼rafilatura銆?
**Spec:** [`docs/superpowers/specs/2026-11-20-proxy-and-site-submissions-design.md`](../specs/2026-11-20-proxy-and-site-submissions-design.md)

## Global Constraints

- 鐢ㄦ埛鎻愪氦鐨?URL 鍜岄〉闈㈠唴瀹逛竴寰嬭涓轰笉鍙俊鏁版嵁銆?- 鏈嶅姟绔殧绂昏В鏋愶細涓嶆墽琛?JS銆佷笉甯?Cookie/璁よ瘉銆佷笉璇绘湰鍦版枃浠躲€佷笉鐩存帴涓嬭浇瀹夎鍖呫€?- 绉佺綉/鐜洖/link-local/浜戝厓鏁版嵁鍦板潃銆両P 瀛楅潰閲忋€侀潪甯歌绔彛銆佽秺鐣岄噸瀹氬悜鍏ㄩ儴鎷掔粷銆?- 鎵瑰噯鍓嶄笉鍐?AppRow銆佷笉鍐?override銆佷笉鍙戝竷锛涙壒鍑嗗悗浠嶈蛋鐜版湁闂搁棬鍜屼簩娆＄‘璁ゃ€?- 鍏紑鎻愪氦鎺ュ彛蹇呴』闄愭祦銆佸幓閲嶃€侀檺鍒堕暱搴﹀拰寰呭鐞嗘€婚噺銆?- 鏃х増 `settings.json` 蹇呴』鑳界洿鎺ュ姞杞斤紙鏂板瓧娈垫湁榛樿鍊硷級銆?
## Tasks

### Task 1: 瀹㈡埛绔缃瓧娈典笌浠ｇ悊 HTTP 瀹㈡埛绔?
**Files:** `client/src-tauri/src/state.rs`銆乣net.rs`銆乣catalog/mod.rs`銆乣download/mod.rs`銆乣commands.rs`銆乣lib.rs`銆乼ests

- [x] Settings 澧炲姞 `proxy_url` / `api_url`锛屾棫 JSON 浣跨敤榛樿鍊?- [x] `net::build_client(proxy_url, timeout)` 鏍￠獙骞跺畨瑁?`reqwest::Proxy::all`
- [x] `fetch_catalog` / `download` / 鎻愪氦鍛戒护缁熶竴浣跨敤璇ュ鎴风
- [x] 浠ｇ悊 URL 鏍￠獙锛坔ttp/https銆佹棤璺緞/鏌ヨ/鐗囨锛?- [x] 鏇存柊鎵€鏈夎皟鐢ㄧ偣鍜屾祴璇?- [x] `cargo test`銆乣cargo clippy`銆乣npm run build`

### Task 2: 鏈嶅姟绔?site_requests 妯″瀷銆佽縼绉讳笌 API

**Files:** `server/app/models.py`銆乣api.py`銆乣config.py`銆乣migrations/versions/20261120_0002_site_requests.py`銆乼ests

- [x] `SiteRequestRow`锛氶殢鏈?ID銆佽韩浠藉瓧娈点€乁RL銆佺姸鎬併€乻ubmitter_hash銆乺esult銆乶ote銆乪rror銆佹椂闂?- [x] `POST /api/site-requests` 鍏紑鎺ュ彛锛歎RL 瀹堝崼銆侀檺娴併€佸幓閲嶃€佸緟澶勭悊涓婇檺銆佸叆闃?- [x] `GET /api/site-requests/{id}` 鍏叡鐘舵€?- [x] 绠＄悊 API锛氬垪琛ㄣ€佹壒鍑嗐€佹嫆缁?- [x] 鎵瑰噯鏃跺垱寤?鏇存柊 AppRow銆佽缃?official_hosts銆佸叆闃?refresh銆乤udit
- [x] 杩佺Щ涓?API 娴嬭瘯

### Task 3: 闅旂闈欐€佹姄鍙栧櫒

**Files:** `server/app/quarantine.py`銆乼ests

- [x] `StaticCrawler(allowed_hosts, max_bytes, timeout)` 瀹炵幇 `Crawler` 鍗忚
- [x] 閫愯烦 `pin_url`/`validate_url`锛屼粎 HTTPS銆佸悓娉ㄥ唽鍩?- [x] 涓嶆墽琛?JS銆佷笉甯?Cookie锛岄檺鍒堕噸瀹氬悜/澶у皬/瓒呮椂/椤垫暟
- [x] trafilatura + HTMLParser 鎻愬彇姝ｆ枃鍜岄摼鎺?- [x] 绉佺綉/瓒婄晫閲嶅畾鍚?瓒呭ぇ鍝嶅簲娴嬭瘯

### Task 4: 瑙ｆ瀽浠诲姟涓庢壒鍑嗘祦绋?
**Files:** `server/app/pipeline.py`銆乣worker.py`銆乣evidence.py`銆乼ests

- [x] `Deps` 澧炲姞闅旂鎶撳彇鍣ㄥ伐鍘傚拰闄愰
- [x] `parse_site_request` 浠诲姟锛氬鏍?URL銆侀潤鎬佹姄鍙栥€丩LM 鎶藉彇銆佽瘉鎹惤搴撱€佺姸鎬?parsed
- [x] 瑙ｆ瀽澶辫触鍐?failed/error锛屼笉鍒涘缓 AppRow銆佷笉鍙戝竷
- [x] 鎵瑰噯鍚庡叆闃熷父瑙?refresh锛涙嫆缁濆啓 rejected
- [x] 绔埌绔祴璇曪細鎻愪氦 鈫?瑙ｆ瀽 鈫?鎵瑰噯 鈫?app/闃熷垪锛涜В鏋愰樁娈垫棤鐩綍鍐欏叆

### Task 5: 瀹㈡埛绔彁浜ゅ畼缃?
**Files:** `client/src-tauri/src/commands.rs`銆乣lib.rs`銆乣types.ts`銆乣+page.svelte`

- [x] `submit_site_request` 鍛戒护锛氭牎楠?API 鍦板潃銆佽蛋浠ｇ悊銆丳OST銆佹槧灏?400/429/503
- [x] 鏈瘑鍒鈥滄彁浜ゅ畼缃戔€濆脊绐楋細URL + 搴旂敤韬唤
- [x] 鎴愬姛鎻愮ず鍜岄敊璇彁绀猴紱涓嶇洿鎺ユ敼鏈湴鐩綍
- [x] 娉ㄥ唽鍛戒护銆佸墠绔被鍨嬨€佹瀯寤洪獙璇?
### Task 6: 璁剧疆/鍏充簬椤甸潰

**Files:** `client/src/routes/+page.svelte`銆乣client/src-tauri/src/commands.rs`

- [x] 涓荤晫闈?璁剧疆/鍏充簬涓夎鍥惧垏鎹紝Esc/杩斿洖
- [x] 璁剧疆椤碉細浠ｇ悊銆丄PI 鍦板潃銆佺洰褰曘€佽涓恒€佸苟鍙戙€佽烦杩囩増鏈?- [x] 鍏充簬椤碉細鐗堟湰銆佺洰褰曘€佸叕閽ャ€佸簲鐢ㄦ暟銆佹棩蹇?鏁版嵁鐩綍銆佷唬鐞嗙姸鎬?- [x] 淇濆瓨鏃舵牎楠屼唬鐞?API URL 骞跺洖鍒颁富鐣岄潰
- [x] `npm run build` + 娴忚鍣?mock 棰勮

### Task 7: 鏂囨。涓庨獙鏀?
- [x] 杩愮淮鎵嬪唽琛ュ厖浠ｇ悊銆佹彁浜ゅ鏍搞€侀檺娴侀厤缃?- [x] `.env.example` / compose 澧炲姞鏂伴厤缃?- [x] 鏈嶅姟绔?`pytest -m "not integration"`銆乺uff銆佸鎴风 cargo 娴嬭瘯
- [x] 鎻愪氦 commit
