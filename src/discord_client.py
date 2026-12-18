"""Multi-webhook Discord Embed client with multipart PNG attachments, 429 retry, and dry-run export."""

from __future__ import annotations

import json
import logging
import shutil
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


class DiscordClient:
    def __init__(
        self,
        webhooks: Sequence[str],
        *,
        dry_run: bool = False,
        output_dir: Path | str = "output",
        job_name: str = "default",
        username: str = "港股速報",
        timeout: int = 30,
    ) -> None:
        self.webhooks = [u.strip() for u in webhooks if u and u.strip()]
        self.dry_run = dry_run
        self.output_dir = Path(output_dir) / job_name
        self.username = username
        self.timeout = timeout
        self._counter = 0

        if not self.dry_run and not self.webhooks:
            raise ValueError(
                f"No Discord Webhook configured for '{job_name}'. "
                "Set DISCORD_WEBHOOK_HK_BRIEF or run with --dry-run."
            )

    def send(
        self,
        *,
        content: str | None = None,
        embeds: list[dict[str, Any]] | None = None,
        attachments: list[Path | str] | None = None,
        username: str | None = None,
    ) -> dict[str, Any]:
        self._counter += 1
        payload: dict[str, Any] = {"username": username or self.username}
        if content:
            payload["content"] = content[:2000]
        if embeds:
            payload["embeds"] = embeds

        attachment_paths = [Path(p) for p in (attachments or []) if Path(p).exists()]

        if self.dry_run:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.output_dir / f"payload_{self._counter:02d}.json"
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            copied: list[str] = []
            for p in attachment_paths:
                dst = self.output_dir / p.name
                if p.resolve() != dst.resolve():
                    shutil.copy2(p, dst)
                copied.append(str(dst))
            logger.info("[DRY-RUN] Saved Discord payload to %s", out_path)
            return {
                "dry_run": True,
                "saved_path": str(out_path),
                "attachments": copied,
                "webhook_targets": len(self.webhooks),
                "payload": payload,
            }

        sent = 0
        for idx, url in enumerate(self.webhooks, start=1):
            for attempt in range(3):
                if attachment_paths:
                    file_handles = []
                    try:
                        files: dict[str, Any] = {}
                        for i, p in enumerate(attachment_paths):
                            fh = p.open("rb")
                            file_handles.append(fh)
                            files[f"files[{i}]"] = (p.name, fh, "image/png")
                        resp = requests.post(
                            url,
                            data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                            files=files,
                            timeout=self.timeout,
                        )
                    finally:
                        for fh in file_handles:
                            fh.close()
                else:
                    resp = requests.post(url, json=payload, timeout=self.timeout)

                if resp.status_code == 429:
                    retry_after = float(resp.json().get("retry_after", 2.0))
                    logger.warning("Discord rate limited on webhook #%d; retrying in %.1fs", idx, retry_after)
                    time.sleep(retry_after + 0.5)
                    continue
                resp.raise_for_status()
                sent += 1
                logger.info("Sent embeds to Discord webhook #%d.", idx)
                break
        return {
            "dry_run": False,
            "sent_channels": sent,
            "embeds_count": len(embeds or []),
            "attachments_count": len(attachment_paths),
        }
