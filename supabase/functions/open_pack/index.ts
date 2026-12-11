// Supabase Edge Function: open_pack
// Вызывается из мини-приложения. Проверяет Telegram initData, открывает пак на сервере
// и присылает в чат список выпавших карточек.
//
// POST { initData: string, action?: "open" | "state" }
//   open  → { packs_left, collection, cards: [...] }
//   state → { packs_left, collection }

import { verifyInitData } from "./telegram.ts";

const BOT_TOKEN = Deno.env.get("BOT_TOKEN")!;
const SERVICE_KEY = Deno.env.get("SERVICE_KEY")!;          // secret key проекта (sb_secret_...)
const DB = `${Deno.env.get("SUPABASE_URL")}/rest/v1`;      // задаётся Supabase автоматически

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...CORS, "Content-Type": "application/json" } });

// ---------- База ----------

const dbHeaders = {
  apikey: SERVICE_KEY,
  Authorization: `Bearer ${SERVICE_KEY}`,
  "Content-Type": "application/json",
};

async function getState(telegramId: number) {
  const u = await fetch(`${DB}/users?telegram_id=eq.${telegramId}&select=packs_left`, { headers: dbHeaders });
  const rows = await u.json();
  if (!u.ok) throw new Error(`users: ${JSON.stringify(rows)}`);
  if (!rows.length) return null;

  const c = await fetch(`${DB}/user_cards?telegram_id=eq.${telegramId}&select=id`, {
    method: "HEAD",
    headers: { ...dbHeaders, Prefer: "count=exact" },
  });
  const collection = Number((c.headers.get("content-range") || "*/0").split("/")[1]) || 0;
  return { packs_left: rows[0].packs_left, collection };
}

async function openPack(telegramId: number) {
  const r = await fetch(`${DB}/rpc/open_pack`, {
    method: "POST",
    headers: dbHeaders,
    body: JSON.stringify({ p_telegram_id: telegramId }),
  });
  const body = await r.json();
  if (!r.ok) {
    const code = ["no_packs", "no_user", "no_cards"].find((c) => String(body?.message).includes(c));
    if (code) return { error: code };
    throw new Error(`open_pack: ${JSON.stringify(body)}`);
  }
  return body;
}

// ---------- Сообщение в чат ----------

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

async function sendPackMessage(chatId: number, cards: { name: string; rating: number; version: string }[]) {
  const lines = cards.map((c, i) => `${i + 1}. <b>${esc(c.name)}</b> — ${c.rating}, ${esc(c.version)}`);
  const resp = await fetch(`https://api.telegram.org/bot${BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text: `Из пака выпали:\n\n${lines.join("\n")}`, parse_mode: "HTML" }),
  });
  if (!resp.ok) console.error("sendMessage:", await resp.text());
}

// ---------- Обработчик ----------

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: CORS });
  if (req.method !== "POST") return json({ error: "method" }, 405);

  let body: { initData?: string; action?: string };
  try {
    body = await req.json();
  } catch {
    return json({ error: "bad_json" }, 400);
  }

  const user = await verifyInitData(body.initData || "", BOT_TOKEN);
  if (!user) return json({ error: "bad_init_data" }, 401);

  try {
    if (body.action === "state") {
      const state = await getState(user.id);
      return state ? json(state) : json({ error: "no_user" }, 404);
    }

    const result = await openPack(user.id);
    if (result.error) return json(result, result.error === "no_cards" ? 500 : 409);

    try {
      await sendPackMessage(user.id, result.cards);
    } catch (e) {
      console.error("Telegram:", e);   // пак уже открыт — ошибка сообщения не должна его отменять
    }
    return json(result);
  } catch (e) {
    console.error(e);
    return json({ error: "server" }, 500);
  }
});
