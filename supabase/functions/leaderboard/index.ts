// Supabase Edge Function: leaderboard
// Топ-50 игроков по очкам (сумма rating всех карточек) + строка текущего игрока.
//
// POST { initData: string }
//   → { top: [{ place, username, points, cards, me }], me: { place, username, points, cards } | null }

import { dbGet, getRank, json, readTelegramRequest, type Rank } from "../_shared/common.ts";

const TOP = 50;

Deno.serve(async (req) => {
  const parsed = await readTelegramRequest(req);
  if (parsed instanceof Response) return parsed;
  const { user } = parsed;

  try {
    const [rows, me] = await Promise.all([
      dbGet<Rank & { telegram_id: number }>(
        `leaderboard?select=telegram_id,place,username,points,cards&order=place.asc,cards.desc,username.asc&limit=${TOP}`,
      ),
      getRank(user.id),
    ]);
    // telegram_id других игроков в браузер не отдаём
    const top = rows.map(({ telegram_id, ...r }) => ({ ...r, me: telegram_id === user.id }));
    return json({ top, me });
  } catch (e) {
    console.error(e);
    return json({ error: "server" }, 500);
  }
});
