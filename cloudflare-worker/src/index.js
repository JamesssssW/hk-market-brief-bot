/**
 * Optional Cloudflare Worker precision cron trigger for hk-market-brief-bot.
 * Routes 08:45 HKT -> hk_premarket.yml and 16:20 HKT -> hk_aftermarket.yml using 1 Cron Trigger.
 *
 * Required Worker Secret:
 *   wrangler secret put GITHUB_TOKEN
 */

function getHktParts(date) {
  const fmt = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Hong_Kong",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  const parts = {};
  for (const p of fmt.formatToParts(date)) {
    if (p.type !== "literal") parts[p.type] = p.value;
  }
  return { weekday: parts.weekday, hour: Number(parts.hour), minute: Number(parts.minute) };
}

export default {
  async scheduled(event, env, ctx) {
    const hkt = getHktParts(new Date());
    if (hkt.weekday === "Sat" || hkt.weekday === "Sun") return;

    let workflow = null;
    if (hkt.hour === 8 && hkt.minute >= 40 && hkt.minute <= 50) {
      workflow = env.WORKFLOW_PREMARKET || "hk_premarket.yml";
    } else if (hkt.hour === 16 && hkt.minute >= 15 && hkt.minute <= 25) {
      workflow = env.WORKFLOW_AFTERMARKET || "hk_aftermarket.yml";
    }
    if (!workflow) return;

    const url = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`;
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "hk-market-brief-cf-worker",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({
        ref: env.GITHUB_REF || "main",
        inputs: { dry_run: false, force: false },
      }),
    });
    if (!resp.ok) {
      throw new Error(`GitHub dispatch failed (${resp.status}): ${await resp.text()}`);
    }
    console.log(`Triggered ${workflow} at ${new Date().toISOString()}`);
  },
};
