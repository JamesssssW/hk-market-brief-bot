"""Unit tests for HK holiday calendar, volume anomaly movers Embed, ADR Embed, and dry-run Discord client."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.discord_client import DiscordClient
from src.hk_calendar import is_hk_market_holiday, should_run_hk_today
from src.hk_volume_movers import build_hk_volume_movers_embed
from src.jobs.hk_premarket import _build_adr_embed
from src.llm_client import LLMClient
from src.config import Config


def _dummy_config(tmp_path: Path) -> Config:
    return Config(
        webhooks=(),
        openrouter_api_key="",
        openrouter_model="openai/gpt-4o-mini",
        openrouter_fallback_model="google/gemini-2.5-flash-lite",
        jin10_mcp_token="",
        hk_min_market_cap_hkd=10_000_000_000.0,
        hk_min_turnover_hkd=100_000_000.0,
        hk_min_avg_vol_10d=500_000,
        hk_min_rvol=2.0,
        hk_min_abs_change_pct=2.0,
        hk_max_movers_per_side=8,
        hk_midday_min_turnover_hkd=50_000_000.0,
        hk_midday_min_rvol=1.2,
        include_source_links=True,
        output_dir=tmp_path,
    )


def test_hk_calendar_holidays_and_weekdays() -> None:
    # 2026-12-25 Christmas Day (Friday) -> holiday
    assert is_hk_market_holiday(date(2026, 12, 25)) is True
    # 2026-12-19 Saturday -> weekend
    assert is_hk_market_holiday(date(2026, 12, 19)) is True
    # 2026-12-18 Friday -> normal HKEX trading day
    assert is_hk_market_holiday(date(2026, 12, 18)) is False

    hkt = ZoneInfo("Asia/Hong_Kong")
    ok_day, _ = should_run_hk_today(datetime(2026, 12, 18, 8, 45, tzinfo=hkt))
    assert ok_day is True
    ok_hol, _ = should_run_hk_today(datetime(2026, 12, 25, 8, 45, tzinfo=hkt))
    assert ok_hol is False
    ok_forced, _ = should_run_hk_today(datetime(2026, 12, 25, 8, 45, tzinfo=hkt), force=True)
    assert ok_forced is True


def test_hk_volume_movers_embed_deterministic() -> None:
    sample = {
        "filters": {
            "min_market_cap_hkd_yi": 100.0,
            "min_turnover_hkd_yi": 1.0,
            "min_rvol": 2.0,
            "min_abs_change_pct": 2.0,
        },
        "gainers": [
            {
                "hk_code": "0981.HK",
                "name_en": "SMIC",
                "change_pct": 6.2,
                "rvol": 3.4,
                "turnover_hkd_yi": 42.5,
                "sector_zh": "半導體",
                "news": ["中芯國際受國產芯片替代消息刺激急升"],
            }
        ],
        "losers": [
            {
                "hk_code": "3696.HK",
                "name_en": "InSilico Medicine",
                "change_pct": -4.7,
                "rvol": 3.2,
                "turnover_hkd_yi": 6.5,
                "sector_zh": "生技醫藥",
                "news": [],
            }
        ],
    }
    embed = build_hk_volume_movers_embed(sample, llm=None)
    assert "港股成交量異動股" in embed["title"]
    assert "[**0981.HK**](https://www.futunn.com/hk/stock/00981-HK)" in embed["description"]
    assert "[SMIC](https://www.tradingview.com/chart/?symbol=HKEX:981)" in embed["description"]
    assert "量比 3.4x" in embed["description"]
    assert "+6.2%" in embed["description"]
    assert "成交 42.5億" in embed["description"]
    assert "[**3696.HK**](https://www.futunn.com/hk/stock/03696-HK)" in embed["description"]
    assert "-4.7%" in embed["description"]

    zh_sample = {
        "filters": sample["filters"],
        "gainers": [
            {
                "hk_code": "2723.HK",
                "name_zh": "深演智能\u3000\u3000\u3000",
                "name_en": "Beijing DeepZero",
                "change_pct": 27.8,
                "rvol": 2.2,
                "turnover_hkd_yi": 10.1,
                "sector_zh": "科網軟件",
                "news": [],
            }
        ],
        "losers": [],
    }
    zh_embed = build_hk_volume_movers_embed(zh_sample, llm=None)
    assert "[深演智能](https://www.tradingview.com/chart/?symbol=HKEX:2723)" in zh_embed["description"]


def test_hk_adr_embed_and_discord_dry_run(tmp_path: Path) -> None:
    llm = LLMClient(_dummy_config(tmp_path))
    adrs = [
        {"us_symbol": "BABA", "hk_code": "9988.HK", "name_zh": "阿里巴巴", "change_pct": 3.5, "news": []},
        {"us_symbol": "JD", "hk_code": "9618.HK", "name_zh": "京東集團", "change_pct": -2.4, "news": []},
    ]
    embed = _build_adr_embed(adrs, llm)
    assert "隔晚重磅港股 ADR" in embed["title"]
    assert "阿里巴巴" in embed["description"]
    assert "9988.HK" in embed["description"]
    assert "京東集團" in embed["description"]

    client = DiscordClient((), dry_run=True, output_dir=tmp_path, job_name="hk_premarket")
    res = client.send(content="Test HK", embeds=[embed])
    assert res["dry_run"] is True
    assert (tmp_path / "hk_premarket" / "payload_01.json").exists()


def test_hk_midday_deterministic_and_volume_label() -> None:
    from src.jobs.hk_midday import _build_deterministic_midday

    snapshot = {
        "indices": {
            "^HSI": {"price": 22256.74, "change_pct": 0.59},
            "^HSCE": {"price": 7595.19, "change_pct": 0.79},
            "3033.HK": {"price": 3.506, "change_pct": -0.40},
            "2800.HK": {"price": 22.44, "change_pct": 0.54},
        },
        "apac_and_ashares": {
            "000001.SS": {"price": 3598.18, "change_pct": -0.72},
            "510300.SS": {"price": 4.03, "change_pct": -0.97},
            "399001.SZ": {"price": 10646.64, "change_pct": -1.72},
            "^N225": {"price": 61197.3, "change_pct": 1.15},
            "^KS11": {"price": 5184.27, "change_pct": 0.85},
            "^TWII": {"price": 38810.63, "change_pct": 1.25},
        },
        "bellwethers": [
            {"name_zh": "騰訊", "change_pct": 1.5},
            {"name_zh": "阿里", "change_pct": -0.8},
        ],
    }
    news_bundle = {
        "jin10_flashes": [{"content": "港股早市半日成交額破千億", "url": "https://flash.jin10.com/detail/123"}],
        "hk_rss_headlines": [{"source": "CNBC Asia", "title": "China stocks dip", "url": "https://example.com/news"}],
    }
    text = _build_deterministic_midday(snapshot, news_bundle)
    assert "**半日大市**" in text
    assert "**A股與亞太對比**" in text
    assert "上證 3,598.18（-0.72%）" in text
    assert "滬深300 ETF -0.97%" in text
    assert "深成指 -1.72%" in text
    assert "[金十快訊](https://flash.jin10.com/detail/123)" in text
    assert "[CNBC Asia](https://example.com/news)" in text
    assert "**午後觀察**" in text

    midday_embed = build_hk_volume_movers_embed(
        {
            "filters": {
                "min_market_cap_hkd_yi": 100.0,
                "min_turnover_hkd_yi": 0.5,
                "min_rvol": 1.2,
                "min_abs_change_pct": 2.0,
            },
            "gainers": [],
            "losers": [],
        },
        llm=None,
        session_label="午盤",
    )
    assert midday_embed["title"] == "港股午盤成交量異動股（量比 ≥ 1.2x ｜ 成交 ≥ 0.5億 ｜ 市值 ≥ 100億）"


def test_llm_free_fallback_on_402(tmp_path: Path, monkeypatch) -> None:
    import requests as req_mod
    from dataclasses import replace

    cfg = replace(_dummy_config(tmp_path), openrouter_api_key="test-key")
    called_models: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise req_mod.HTTPError(f"{self.status_code} Payment Required")

        def json(self) -> dict:
            return self._payload

    def _fake_post(url: str, headers: dict, json: dict, timeout, stream=False):
        model = json["model"]
        called_models.append(model)
        if not model.endswith(":free"):
            return _FakeResp(402, {"error": "insufficient credits"})
        return _FakeResp(200, {"model": model, "choices": [{"message": {"content": "FREE_OK"}}]})

    monkeypatch.setattr(req_mod, "post", _fake_post)
    out = LLMClient(cfg).generate(system_prompt="sys", user_prompt="usr")
    assert out == "FREE_OK"
    assert called_models == [
        "openai/gpt-4o-mini",
        "google/gemini-2.5-flash-lite",
        "nvidia/nemotron-3.5-super-vl:free",
    ]


def test_local_llm_priority_and_cf_access_headers(tmp_path: Path, monkeypatch) -> None:
    import requests as req_mod
    from dataclasses import replace

    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "https://llm.example.com/")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "gemma4:12b")
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "local-secret")
    monkeypatch.setenv("CF_ACCESS_CLIENT_ID", "cf-id")
    monkeypatch.setenv("CF_ACCESS_CLIENT_SECRET", "cf-secret")

    cfg = replace(_dummy_config(tmp_path), openrouter_api_key="or-key")
    calls: list[dict] = []

    class _FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"model": "gemma4:12b", "choices": [{"message": {"content": "LOCAL_OK"}}]}

    def _fake_post(url: str, headers: dict, json: dict, timeout):
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResp()

    monkeypatch.setattr(req_mod, "post", _fake_post)
    out = LLMClient(cfg).generate(system_prompt="sys", user_prompt="usr")
    assert out == "LOCAL_OK"
    assert len(calls) == 1
    assert calls[0]["url"] == "https://llm.example.com/v1/chat/completions"
    assert calls[0]["json"]["model"] == "gemma4:12b"
    assert calls[0]["headers"]["Authorization"] == "Bearer local-secret"
    assert calls[0]["headers"]["CF-Access-Client-Id"] == "cf-id"
    assert calls[0]["headers"]["CF-Access-Client-Secret"] == "cf-secret"
    assert calls[0]["timeout"] == (4.0, 300.0)


def test_local_llm_connect_timeout_falls_back_to_openrouter(tmp_path: Path, monkeypatch) -> None:
    import requests as req_mod
    from dataclasses import replace

    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "qwen3.6")
    monkeypatch.delenv("LOCAL_LLM_API_KEY", raising=False)
    monkeypatch.delenv("CF_ACCESS_CLIENT_ID", raising=False)
    monkeypatch.delenv("CF_ACCESS_CLIENT_SECRET", raising=False)

    cfg = replace(_dummy_config(tmp_path), openrouter_api_key="or-key")
    urls: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise req_mod.HTTPError(f"{self.status_code}")

        def json(self) -> dict:
            return self._payload

    def _fake_post(url: str, headers: dict, json: dict, timeout, stream=False):
        urls.append(url)
        if "llm.example.com" in url:
            raise req_mod.ConnectTimeout("PC powered off")
        if not json["model"].endswith(":free"):
            return _FakeResp(402, {})
        return _FakeResp(200, {"model": json["model"], "choices": [{"message": {"content": "FALLBACK_FREE_OK"}}]})

    monkeypatch.setattr(req_mod, "post", _fake_post)
    client = LLMClient(cfg)
    out = client.generate(system_prompt="sys", user_prompt="usr")
    assert out == "FALLBACK_FREE_OK"
    assert client.last_model_label == "OpenRouter (nvidia/nemotron-3.5-super-vl:free)"
    assert urls[0] == "https://llm.example.com/v1/chat/completions"
    assert "openrouter.ai" in urls[-1]

    # Second call skips tripped Local LLM and 402 paid OpenRouter models
    urls.clear()
    out2 = client.generate(system_prompt="sys", user_prompt="usr2")
    assert out2 == "FALLBACK_FREE_OK"
    assert len(urls) == 1
    assert "openrouter.ai" in urls[0]


def test_local_llm_retries_once_on_cuda_cold_load_crash(tmp_path: Path, monkeypatch) -> None:
    import time as time_mod
    import requests as req_mod
    from dataclasses import replace

    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "https://llm.example.com")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "qwen4:35b-a3b")
    monkeypatch.setattr(time_mod, "sleep", lambda _s: None)

    cfg = replace(_dummy_config(tmp_path), openrouter_api_key="or-key")
    attempts = {"local": 0}

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict, text: str = ""):
            self.status_code = status_code
            self._payload = payload
            self.text = text

        def json(self) -> dict:
            return self._payload

    def _fake_post(url: str, headers: dict, json: dict, timeout):
        assert "llm.example.com" in url
        attempts["local"] += 1
        if attempts["local"] == 1:
            return _FakeResp(
                500,
                {},
                text='{"error":{"message":"llama-server process has terminated: exit status 0xc0000409: CUDA error: shared object initialization failed"}}',
            )
        return _FakeResp(200, {"model": "qwen4:35b-a3b", "choices": [{"message": {"content": "RETRY_OK"}}]})

    monkeypatch.setattr(req_mod, "post", _fake_post)
    client = LLMClient(cfg)
    out = client.generate(system_prompt="sys", user_prompt="usr")
    assert out == "RETRY_OK"
    assert client.last_model_label == "Local LLM (qwen4:35b-a3b)"
    assert attempts["local"] == 2


def test_hk_sse_deadline_and_model_footer() -> None:
    import time
    from src.hk_volume_movers import build_hk_volume_movers_embed
    from src.llm_client import _build_openrouter_body, _read_chat_response, format_generation_footer

    nem = _build_openrouter_body("nvidia/nemotron-3.5-super-vl:free", "sys", "usr", 0.2, 1600)
    assert nem["reasoning"] == {"effort": "none"}
    assert nem["stream"] is True

    class _FakeSSEResp:
        headers = {"Content-Type": "text/event-stream; charset=utf-8"}

        def __init__(self, lines: list[bytes]):
            self._lines = lines

        def iter_lines(self, decode_unicode: bool = False):
            for ln in self._lines:
                yield ln

    expired = _FakeSSEResp([b": OPENROUTER PROCESSING"])
    txt, _fin, _reas, _m, timed_out = _read_chat_response(
        expired,
        attempt_deadline=time.monotonic() - 1.0,
        fallback_model="fallback",
    )
    assert timed_out is True
    assert txt == ""

    class _FakeLLM:
        is_available = True
        last_model_label = "OpenRouter (nvidia/nemotron-3.5-super-vl:free)"

        def generate(self, **_kwargs):
            return '{"0700.HK": {"name_zh": "騰訊控股", "sector": "科技互聯網", "reason": "業績勝預期帶動放量急升"}}'

    sample = {
        "filters": {"min_rvol": 2.0, "min_abs_change_pct": 2.0, "min_turnover_hkd_yi": 1.0, "min_market_cap_hkd_yi": 100.0},
        "gainers": [
            {"hk_code": "0700.HK", "name_zh": "騰訊控股", "name_en": "Tencent", "rvol": 2.5, "change_pct": 4.2, "turnover_hkd_yi": 120.0, "news": []}
        ],
        "losers": [],
    }
    embed_ai = build_hk_volume_movers_embed(sample, llm=_FakeLLM())
    assert embed_ai["footer"]["text"] == "🤖 生成模型：OpenRouter (nvidia/nemotron-3.5-super-vl:free)"

    embed_fb = build_hk_volume_movers_embed(sample, llm=None)
    assert embed_fb["footer"]["text"] == "⚙️ 生成來源：基礎模板（LLM 暫不可用）"
    assert format_generation_footer(_FakeLLM(), used_llm=False) == "⚙️ 生成來源：基礎模板（LLM 暫不可用）"

