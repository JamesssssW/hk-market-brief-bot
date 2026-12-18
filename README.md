# 港股盤前／盤後速報 Discord Bot (`hk-market-brief-bot`)

專為香港股市設計嘅自動化 Discord Bot：每日於**港股盤前（08:45 HKT）**與**港股盤後（16:20 HKT）**自動推送 **2 張獨立 Discord Embed 卡片**，並自動跳過週末及香港公眾假期（HKEX 休市日）。

## 每日排程與卡片設計（全年固定 HKT）

| Workflow | 排程時間（HKT） | CLI 指令 | 推送內容（2 張獨立卡片） |
| :--- | :--- | :--- | :--- |
| `hk_premarket.yml` | **08:45**（週一至五） | `python main.py hk-premarket` | **卡片 1**：港股盤前速報（隔晚美股、中概 ETF、離岸人民幣、過去 12 小時中港焦點及今日數據）<br>**卡片 2**：隔晚重磅港股 ADR 與中概焦點（18 隻重磅港股 ADR 領升／領跌＋催化劑） |
| `hk_aftermarket.yml` | **16:20**（週一至五） | `python main.py hk-aftermarket` | **卡片 1**：港股盤後速報（恒指／國指／恒科 ETF `3033.HK`、板塊權重表現、全日廣東話焦點總結）<br>**卡片 2**：**港股成交量異動股**（10 日量比 ≥ 2.0x、成交額 ≥ 1 億、市值 ≥ 100 億、均量 ≥ 50 萬股，分為【放量急升 ≥+2%】與【放量急跌 ≤-2%】＋異動原因） |

## 本地測試

```bash
pip install -r requirements.txt
pytest -v

python main.py hk-premarket --dry-run --force
python main.py hk-aftermarket --dry-run --force
```

## GitHub Actions Secrets 設定

於 Repository **Settings → Secrets and variables → Actions** 設定：

| Secret 名稱 | 必填 | 說明 |
| :--- | :---: | :--- |
| `DISCORD_WEBHOOK_HK_BRIEF` | ✅ | 港股盤前／盤後主頻道 Discord Webhook URL |
| `DISCORD_WEBHOOK_HK_BRIEF_2` | 選填 | 第二組同步頻道 Discord Webhook URL |
| `OPENROUTER_API_KEY` | ✅ | OpenRouter API Key（預設 `openai/gpt-4o-mini`，備援 `google/gemini-2.5-flash-lite`） |
| `JIN10_MCP_TOKEN` | 建議 | 金十數據 MCP Token（中港快訊、財經日曆及 USDCNH/HSI 報價） |
