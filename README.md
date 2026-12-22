# 港股盤前／盤後速報 Discord Bot (`hk-market-brief-bot`)

專為香港及亞太股市設計嘅自動化 Discord Bot：每日於**港股盤前（09:05 HKT，台股開盤後 5 分鐘）**、**港股午盤（12:05 HKT，早市收市後 5 分鐘）**與**港股盤後（16:20 HKT）**自動推送多張獨立 Discord Embed 卡片與指數技術分析圖，並自動跳過週末及香港公眾假期（HKEX 休市日）。

## 每日排程與卡片設計（全年固定 HKT）

| Workflow | 排程時間（HKT） | CLI 指令 | 推送內容 |
| :--- | :--- | :--- | :--- |
| `hk_premarket.yml` | **09:05**（週一至五） | `python main.py hk-premarket` | **卡片 1**：港股及亞太盤前速報（隔晚美股、中概 ETF、離岸人民幣、**日經225／韓股 KOSPI／台股加權＋台積電 ADR**、過去 12 小時中港日韓台焦點附來源超連結）<br>**卡片 2**：隔晚重磅港股 ADR 與中概焦點（18 隻重磅港股 ADR 領升／領跌＋催化劑） |
| `hk_midday.yml` | **12:05**（週一至五） | `python main.py hk-midday` | **卡片 1**：港股午盤速報（半日恒指／國指／`3033.HK`／盈富、**A 股上證／滬深300 ETF／深成指＋日韓台即時對比**、板塊權重、過去 4 小時早市焦點附來源超連結＋午後觀察）<br>**卡片 2**：**港股午盤成交量異動股**（半日門檻：量比 ≥ 1.2x、成交額 ≥ 0.5 億、市值 ≥ 100 億，含富途＋TradingView 雙超連結） |
| `hk_aftermarket.yml` | **16:20**（週一至五） | `python main.py hk-aftermarket` | **卡片 1**：港股盤後速報（恒指／國指／恒科 ETF `3033.HK`、板塊權重表現、全日焦點附來源超連結）<br>**卡片 2**：**港股成交量異動股**（量比 ≥ 2.0x、成交額 ≥ 1 億、市值 ≥ 100 億，含富途＋TradingView 超連結）<br>**卡片 3 & 4**：**`^HSI`（恒指）與 `3033.HK`（科指 ETF）K 線技術分析圖** |

## 本地測試

```bash
pip install -r requirements.txt
pytest -v

python main.py hk-premarket --dry-run --force
python main.py hk-midday --dry-run --force
python main.py hk-aftermarket --dry-run --force
```

## GitHub Actions Secrets 設定

於 Repository **Settings → Secrets and variables → Actions** 設定：

| Secret 名稱 | 必填 | 說明 |
| :--- | :---: | :--- |
| `DISCORD_WEBHOOK_HK_BRIEF` | ✅ | 港股盤前／盤後主頻道 Discord Webhook URL |
| `DISCORD_WEBHOOK_HK_BRIEF_2` | 選填 | 第二組同步頻道 Discord Webhook URL |
| `OPENROUTER_API_KEY` | ✅ | OpenRouter API Key（預設 `openai/gpt-4o-mini`，備援 `google/gemini-2.5-flash-lite` → `:free` 免費層） |
| `LOCAL_LLM_BASE_URL` | 選填 | 優先使用之本機 LLM 網址（**推薦 Tailscale 內網**：如 `http://100.x.y.z:11434`；亦支援 ngrok／Cloudflare Tunnel） |
| `LOCAL_LLM_MODEL` | 選填 | GitHub **Variable**：本機模型名稱（預設 `qwen3.6`，如 `gemma4:12b`、`qwen3.6:35b-a3b`） |
| `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET` | 選填 | **Tailscale OAuth Client**（免費、免域名、免信用卡；設定後 workflow 自動臨時連線至內網，預設 tag `tag:ci`，可用 Variable `TS_TAGS` 覆寫） |
| `LOCAL_LLM_API_KEY` | 選填 | 若使用 ngrok Traffic Policy 或反代 Bearer Token 時填寫 |
| `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET` | 選填 | 若改用 Cloudflare Tunnel + Access Service Token 時填寫 |
| `JIN10_MCP_TOKEN` | 建議 | 金十數據 MCP Token（中港快訊、財經日曆及 USDCNH/HSI 報價） |
