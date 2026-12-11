// Supabase Edge Function: open_pack
// Вызывается из мини-приложения. Проверяет Telegram initData, открывает пак на сервере
// и присылает в чат список выпавших карточек и текущий рейтинг.
//
// POST { initData: string, action?: "open" | "state" }
//   open  → { packs_left, collection, cards: [...], points, place }
//   state → { packs_left, collection, points, place }

import { BOT_TOKEN, DB, dbGet, dbHeaders, esc, getRank, json, plural, readTelegramRequest, type Rank } from "../_shared/common.ts";

async function getState(telegramId: number) {
  const [users, rank] = await Promise.all([
    dbGet<{ packs_left: number }>(`users?telegram_id=eq.${telegramId}&select=packs_left`),
    getRank(telegramId),
  ]);
  if (!users.length || !rank) return null;
  return { packs_left: users[0].packs_left, collection: rank.cards, points: rank.points, place: rank.place };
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

async function sendPackMessage(
  chatId: number,
  cards: { name: string; rating: number; version: string }[],
  rank: Rank | null,
) {
  const lines = cards.map((c, i) => `${i + 1}. <b>${esc(c.name)}</b> — ${c.rating}, ${esc(c.version)}`);
  let text = `Из пака выпали:\n\n${lines.join("\n")}`;
  if (rank) {
    text += `\n\nТвой рейтинг: <b>${rank.points} ${plural(rank.points, "очко", "очка", "очков")}</b>, место <b>#${rank.place}</b>`;
  }
  const resp = await fetch(`https://api.telegram.org/bot${BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text, parse_mode: "HTML" }),
  });
  if (!resp.ok) console.error("sendMessage:", await resp.text());
}

Deno.serve(async (req) => {
  const parsed = await readTelegramRequest(req);
  if (parsed instanceof Response) return parsed;
  const { user, body } = parsed;

  try {
    if (body.action === "state") {
      const state = await getState(user.id);
      return state ? json(state) : json({ error: "no_user" }, 404);
    }

    const result = await openPack(user.id);
    if (result.error) return json(result, result.error === "no_cards" ? 500 : 409);

    const rank = await getRank(user.id).catch(() => null);
    try {
      await sendPackMessage(user.id, result.cards, rank);
    } catch (e) {
      console.error("Telegram:", e);   // пак уже открыт — ошибка сообщения не должна его отменять
    }
    return json({ ...result, points: rank?.points ?? null, place: rank?.place ?? null });
  } catch (e) {
    console.error(e);
    return json({ error: "server" }, 500);
  }
});
