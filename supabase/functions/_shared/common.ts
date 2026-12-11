// Общее для Edge Functions: CORS, ответы, доступ к базе, проверка запроса из Telegram.

import { verifyInitData } from "./telegram.ts";

export const BOT_TOKEN = Deno.env.get("BOT_TOKEN")!;
const SERVICE_KEY = Deno.env.get("SERVICE_KEY")!;          // secret key проекта
export const DB = `${Deno.env.get("SUPABASE_URL")}/rest/v1`; // задаётся Supabase автоматически

export const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...CORS, "Content-Type": "application/json" } });

export const dbHeaders = {
  apikey: SERVICE_KEY,
  Authorization: `Bearer ${SERVICE_KEY}`,
  "Content-Type": "application/json",
};

export async function dbGet<T = Record<string, unknown>>(path: string): Promise<T[]> {
  const r = await fetch(`${DB}/${path}`, { headers: dbHeaders });
  const body = await r.json();
  if (!r.ok) throw new Error(`${path}: ${JSON.stringify(body)}`);
  return body;
}

export type Rank = { place: number; username: string; points: number; cards: number };

/** Очки и место игрока из view leaderboard (null — игрока нет). */
export async function getRank(telegramId: number): Promise<Rank | null> {
  const rows = await dbGet<Rank>(
    `leaderboard?telegram_id=eq.${telegramId}&select=place,username,points,cards`,
  );
  return rows[0] || null;
}

/**
 * Разбирает запрос из мини-приложения и проверяет подпись Telegram.
 * Возвращает либо { user, body }, либо готовый Response с ошибкой.
 */
export async function readTelegramRequest(req: Request):
  Promise<{ user: { id: number }; body: Record<string, unknown> } | Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: CORS });
  if (req.method !== "POST") return json({ error: "method" }, 405);

  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch {
    return json({ error: "bad_json" }, 400);
  }
  const user = await verifyInitData(String(body.initData || ""), BOT_TOKEN);
  if (!user) return json({ error: "bad_init_data" }, 401);
  return { user, body };
}

export const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function plural(n: number, one: string, few: string, many: string) {
  const a = n % 10, b = n % 100;
  if (a === 1 && b !== 11) return one;
  if (a >= 2 && a <= 4 && (b < 12 || b > 14)) return few;
  return many;
}
