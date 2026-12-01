// 批量生成 API 端到端：真登录 → CSRF → POST generate-batch(2篇) → 回读落库。
// 跑在隔离实例（默认 8164，GEO_BASE 可改），不碰主库。
// 用法：GEO_BASE=http://127.0.0.1:8164 node backend/scripts/batch_api_eval.mjs
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8164";
const PASSWORD = process.env.GEO_PASSWORD || "admin123";
const EMAIL = process.env.GEO_EMAIL || "admin";
const TRACKER = process.env.GEO_TRACKER || "11111111-1111-1111-1111-111111111111";

const results = [];
const check = (ok, label, extra = "") => {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`);
};

let cookie = "";
let csrf = "";
async function req(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (cookie) headers.Cookie = cookie;
  const r = await fetch(BASE + path, { ...opts, headers, redirect: "manual" });
  const setCookies = r.headers.getSetCookie ? r.headers.getSetCookie() : [];
  for (const sc of setCookies) {
    const pair = sc.split(";")[0];
    if (pair.startsWith("geo_session=")) {
      cookie = [cookie.split("; ").filter((c) => c && !c.startsWith("geo_session=")), pair].flat().filter(Boolean).join("; ");
    }
    if (pair.startsWith("geo_csrf=")) csrf = decodeURIComponent(pair.slice("geo_csrf=".length));
  }
  return r;
}

try {
  const health = await req("/health");
  check(health.status === 200, "隔离实例健康", `HTTP ${health.status}`);

  const login = await req("/login", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ email: EMAIL, password: PASSWORD, next: "/" }).toString(),
  });
  check(login.status === 303, "登录成功", `HTTP ${login.status}`);
  check(!!csrf, "CSRF token 已拿到");

  const qs = await req(`/v1/trackers/${TRACKER}/questions`);
  const qsBody = await qs.json();
  const qsList = (qsBody.items || []).slice(0, 2);
  check(qsList.length === 2, "取到两个问题", qsList.map((q) => q.id.slice(0, 8)).join(","));

  const before = await req(`/v1/trackers/${TRACKER}/articles`);
  const beforeBody = await before.json();
  const beforeCount = (beforeBody.items || []).length;

  const gen = await req(`/v1/trackers/${TRACKER}/articles/generate-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify({
      question_ids: qsList.map((q) => q.id),
      reference: "客户参考：广州GEO要看可核验案例",
    }),
  });
  check(gen.status === 201, "批量接口 201", `HTTP ${gen.status}`);
  const result = await gen.json();
  check(result.requested === 2, "requested=2", `requested=${result.requested}`);
  check(result.succeeded === 2, "两篇都成功", `succeeded=${result.succeeded}`);
  check((result.created || []).length === 2, "返回两篇草稿", `n=${(result.created || []).length}`);
  check((result.created || []).every((a) => a.id && a.title && a.question_id), "每篇带 id/标题/问题",
    result.created.map((a) => a.title.slice(0, 12)).join(" | "));

  const after = await req(`/v1/trackers/${TRACKER}/articles`);
  const afterBody = await after.json();
  const afterCount = (afterBody.items || []).length;
  check(afterCount === beforeCount + 2, "文章数 +2", `${beforeCount}→${afterCount}`);

  // 超限拒绝：一次 11 篇应 400，且不生成任何文章
  const over = await req(`/v1/trackers/${TRACKER}/articles/generate-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify({ question_ids: Array.from({ length: 11 }, (_, i) => `q-${i}`) }),
  });
  check(over.status === 400, "超限 11 篇被拒", `HTTP ${over.status}`);

  console.log(`\n批量API: ${results.filter(Boolean).length}/${results.length} 通过`);
} catch (e) {
  console.error("[x] 异常：", e.message);
  results.push(false);
}
process.exit(results.every(Boolean) ? 0 : 1);
