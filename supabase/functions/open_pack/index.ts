// Supabase Edge Function: open_pack
// Вызывается из мини-приложения. Проверяет Telegram initData, открывает пак на сервере,
// присылает в чат лучшую карточку и отдаёт коллекцию игрока.
//
// POST { initData: string, action?: "open" | "state" | "collection" }
//   open       → { packs_left, collection, cards: [...] }   (карточки — от слабой к сильной)
//   state      → { packs_left, collection }
//   collection → { cards: [{ id, n }] }                       (n — сколько штук этой карточки)

import { BOT_TOKEN, DB, dbGet, dbHeaders, esc, json, readTelegramRequest } from "../_shared/common.ts";

type Card = { name: string; rating: number; category: string };

async function getState(telegramId: number) {
  const r = await fetch(`${DB}/user_cards?telegram_id=eq.${telegramId}&select=id`, {
    method: "HEAD",
    headers: { ...dbHeaders, Prefer: "count=exact" },
  });
  const collection = Number(r.headers.get("content-range")?.split("/")[1] || 0);
  const users = await dbGet<{ packs_left: number }>(`users?telegram_id=eq.${telegramId}&select=packs_left`);
  if (!users.length) return null;
  return { packs_left: users[0].packs_left, collection };
}

async function getCollection(telegramId: number) {
  const rows = await dbGet<{ card_id: number; n: number }>(
    `user_collection?telegram_id=eq.${telegramId}&select=card_id,n`,
  );
  return { cards: rows.map((r) => ({ id: r.card_id, n: r.n })) };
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

const CAT_WEIGHT: Record<string, number> = { "золото": 1, "особые": 2, "иконы": 3 };

async function sendPackMessage(chatId: number, cards: Card[]) {
  // Лучшая — с самым высоким рейтингом; при равенстве — более редкая.
  const best = cards.reduce((a, b) =>
    b.rating > a.rating || (b.rating === a.rating && (CAT_WEIGHT[b.category] || 0) >= (CAT_WEIGHT[a.category] || 0)) ? b : a
  );
  const text = `🎁 Пак открыт! Лучшая: <b>${esc(best.name)}</b> ${best.rating} 🔥`;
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
    if (body.action === "collection") {
      return json(await getCollection(user.id));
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
