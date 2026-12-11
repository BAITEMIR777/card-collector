// Supabase Edge Function: telegram_bot
// Сам бот: Telegram присылает сюда все сообщения и нажатия кнопок (webhook).
// Работает без ноутбука. Чужие запросы отклоняются по секретному заголовку
// X-Telegram-Bot-Api-Secret-Token (секрет WEBHOOK_SECRET задан в setWebhook и в секретах Supabase).

import questions from "./questions.json" with { type: "json" };
import { BOT_TOKEN, DB, dbGet, dbHeaders, esc, plural } from "../_shared/common.ts";

const WEBHOOK_SECRET = Deno.env.get("WEBHOOK_SECRET") || "";
const WEBAPP_URL = "https://baitemir777.github.io/card-collector/";
const PACK_PRICE = 10;     // то же число в buy_pack в базе
const SERIES = 10;         // вопросов в серии (то же число в quiz_next)
const USERNAME_RE = /^[\p{L}\p{N}_ .\-]{2,20}$/u;

type User = {
  telegram_id: number;
  username: string;
  packs_left: number;
  coins: number;
  quiz_seen: number[];
};
type Question = { id: number; type: string; q: string; options: string[]; correct: number };
type Markup = { inline_keyboard: Record<string, unknown>[][] };

// ---------- Telegram ----------

async function tg(method: string, params: Record<string, unknown>) {
  const r = await fetch(`https://api.telegram.org/bot${BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  const data = await r.json();
  if (!data.ok && !String(data.description).includes("message is not modified")) {
    console.error(`Telegram ${method}: ${data.description}`);
  }
  return data.result;
}

const send = async (chatId: number, text: string, markup?: Markup): Promise<number | undefined> =>
  (await tg("sendMessage", { chat_id: chatId, text, parse_mode: "HTML", ...(markup ? { reply_markup: markup } : {}) }))
    ?.message_id;

const edit = (chatId: number, messageId: number, text: string, markup?: Markup) =>
  tg("editMessageText", {
    chat_id: chatId, message_id: messageId, text, parse_mode: "HTML",
    reply_markup: markup || { inline_keyboard: [] },
  });

const del = (chatId: number, messageId: number) => tg("deleteMessage", { chat_id: chatId, message_id: messageId });

const answerCb = (id: string, text = "", alert = false) =>
  tg("answerCallbackQuery", { callback_query_id: id, text, show_alert: alert });

// ---------- База ----------

async function rpc<T = Record<string, unknown>>(name: string, params: Record<string, unknown>): Promise<T> {
  const r = await fetch(`${DB}/rpc/${name}`, { method: "POST", headers: dbHeaders, body: JSON.stringify(params) });
  const body = await r.json();
  if (!r.ok) throw new Error(`${name}: ${JSON.stringify(body)}`);
  return body;
}

async function getUser(telegramId: number): Promise<User | null> {
  const rows = await dbGet<User>(`users?telegram_id=eq.${telegramId}&select=telegram_id,username,packs_left,coins,quiz_seen`);
  return rows[0] || null;
}

async function createUser(telegramId: number, username: string): Promise<User> {
  const r = await fetch(`${DB}/users`, {
    method: "POST",
    headers: { ...dbHeaders, Prefer: "return=representation" },
    body: JSON.stringify({ telegram_id: telegramId, username, packs_left: 3 }),
  });
  if (!r.ok) throw new Error(`create user: ${await r.text()}`);
  return (await r.json())[0];
}

async function cardCount(telegramId: number): Promise<number> {
  const rows = await dbGet<{ cards: number }>(`leaderboard?telegram_id=eq.${telegramId}&select=cards`);
  return rows[0]?.cards || 0;
}

// ---------- Приветствие ----------

async function menu(user: User): Promise<[string, Markup]> {
  const n = user.packs_left, stars = user.coins;
  const text = n > 0
    ? `С возвращением в <b>Card Collector</b> ⚽\n\n` +
      `Привет, <b>${esc(user.username)}</b>!\n` +
      `🎁 У тебя <b>${n}</b> ${plural(n, "пак", "пака", "паков")}\n` +
      `⭐ Звёзд: <b>${stars}</b>\n\n` +
      `Открывай и собирай легенд футбола:`
    : `🎁 Паки закончились\n\n` +
      `Решай задания и получай ⭐\n` +
      `1️⃣0️⃣⭐ = 1️⃣🎁\n` +
      `У тебя: <b>${stars}/${PACK_PRICE}⭐</b>`;

  const query = new URLSearchParams({
    username: user.username, packs: String(n), cards: String(await cardCount(user.telegram_id)),
  });
  return [text, {
    inline_keyboard: [
      [{ text: "⚽ Открыть Card Collector", web_app: { url: `${WEBAPP_URL}?${query}` } }],
      [{ text: "🏆 Рейтинг игроков", callback_data: "rating" }],
      [{ text: "🎯 Задания", callback_data: "quiz" }],
      [{ text: "Купить🎁", callback_data: "buy" }],
    ],
  }];
}

async function refreshMenu(chatId: number, menuId: number, telegramId: number) {
  const user = await getUser(telegramId);
  if (user && menuId) await edit(chatId, menuId, ...(await menu(user)));
}

const registeredText = (u: User) =>
  `Отлично, <b>${esc(u.username)}</b>!\n\n` +
  `Тебе подарено <b>${u.packs_left} ${plural(u.packs_left, "бесплатный пак", "бесплатных пака", "бесплатных паков")}</b> 🎁\n` +
  `Открывай и собирай легенд футбола:`;

// ---------- Рейтинг: сумма рейтингов карточек ----------

const CLOSE = (data = "close"): Markup => ({ inline_keyboard: [[{ text: "✖️ Закрыть", callback_data: data }]] });

async function ratingText(telegramId: number): Promise<string> {
  type Row = { telegram_id: number; username: string; points: number; place: number };
  const cols = "telegram_id,username,points,place";
  const top = await dbGet<Row>(`leaderboard?select=${cols}&order=place.asc,cards.desc,username.asc&limit=10`);
  if (!top.length) return "🏆 <b>Рейтинг игроков</b>\n\nПока никого нет.";

  const line = (r: Row) =>
    `${r.telegram_id === telegramId ? "👉 " : ""}${r.place}  <b>${esc(r.username)}</b>  <b>${r.points}</b>`;
  const lines = top.map(line);
  if (!top.some((r) => r.telegram_id === telegramId)) {
    const me = await dbGet<Row>(`leaderboard?select=${cols}&telegram_id=eq.${telegramId}`);
    if (me[0]) lines.push("…", line(me[0]));
  }
  return `🏆 <b>Рейтинг игроков</b>\n<i>Очки — сумма рейтингов всех карточек</i>\n\n${lines.join("\n")}`;
}

// ---------- Задания: серия из 10 вопросов в одном сообщении ----------
// В кнопках зашит id сообщения-приветствия, чтобы после «Закрыть» обновить в нём звёзды.

const BANK = questions as Question[];

function pickQuestion(seen: number[] = []) {
  const done = new Set(seen);
  const pool = BANK.filter((q) => !done.has(q.id));
  const q = (pool.length ? pool : BANK)[Math.floor(Math.random() * (pool.length || BANK.length))];
  const options = [...q.options];
  const answer = options[q.correct];
  if (q.type !== "tf") {
    for (let i = options.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [options[i], options[j]] = [options[j], options[i]];
    }
  }
  return { n: q.id, text: q.q, options, correct: options.indexOf(answer), answer, row: q.type === "tf" };
}

const stripe = (marks: string) => marks + "▫️".repeat(Math.max(0, SERIES - Array.from(marks).length));

function summary(marks: string) {
  const ok = Array.from(marks).filter((m) => m === "✅").length;
  const bad = Array.from(marks).length - ok;
  return `Готово! ✅${ok} ❌${bad} · +${ok}⭐\n\n${marks}`;
}

/** Показывает очередной вопрос серии: новым сообщением или в том же (quizId). */
async function askQuestion(chatId: number, telegramId: number, menuId: number, quizId?: number) {
  const user = await getUser(telegramId);
  if (!user) return;
  const q = pickQuestion(user.quiz_seen);
  const qid = crypto.randomUUID().slice(0, 8);
  const res = await rpc<{ ok: boolean; num: number; marks: string; coins: number }>("quiz_next", {
    p_telegram_id: telegramId, p_total: BANK.length,
    p_question: { id: qid, n: q.n, correct: q.correct, answer: q.answer },
  });
  const close = { text: "✖️ Закрыть", callback_data: `close:${menuId}` };

  let text: string, markup: Markup;
  if (!res.ok) {
    text = `🎯 Сегодняшняя серия уже пройдена\n\n${summary(res.marks)}\n\nНовая серия — завтра!`;
    markup = { inline_keyboard: [[close]] };
  } else {
    const buttons = q.options.map((o, i) => ({ text: o, callback_data: `qa:${qid}:${i}:${menuId}` }));
    text = `🎯 Вопрос ${res.num}/${SERIES} · ${res.coins}⭐\n\n${q.text}\n\n${stripe(res.marks)}`;
    markup = { inline_keyboard: [...(q.row ? [buttons] : buttons.map((b) => [b])), [close]] };
  }
  if (quizId) await edit(chatId, quizId, text, markup);
  else await send(chatId, text, markup);
}

async function handleAnswer(cbId: string, chatId: number, quizId: number, telegramId: number, data: string) {
  const [, qid, choice, menu = "0"] = data.split(":");
  const res = await rpc<{ stale?: boolean; correct: boolean; answer: string; count: number; marks: string }>(
    "quiz_answer", { p_telegram_id: telegramId, p_qid: qid, p_choice: Number(choice) },
  );
  if (res.stale) return answerCb(cbId, "Этот вопрос уже неактуален");
  // Короткая всплывашка сверху (не сообщение): верно или какой ответ был правильным
  await answerCb(cbId, res.correct ? "✅ Верно! +1⭐" : `❌ Правильно: ${res.answer}`);

  if (res.count >= SERIES) {
    await edit(chatId, quizId, summary(res.marks), CLOSE(`close:${menu}`));
  } else {
    await askQuestion(chatId, telegramId, Number(menu), quizId);
  }
}

// ---------- Обработка апдейтов ----------

async function handleMessage(msg: any) {
  const chatId: number = msg.chat.id;
  const telegramId: number = msg.from.id;
  const text = String(msg.text || "").trim();

  const user = await getUser(telegramId);
  if (user) {
    await send(chatId, ...(await menu(user)));
    return;
  }
  // Новый игрок: /start или что-то не похожее на ник — просим ввести ник.
  if (!text || text.startsWith("/")) {
    await send(chatId, "Добро пожаловать в <b>Card Collector</b> ⚽\n\nКак тебя называть в игре? Напиши свой ник.");
    return;
  }
  if (!USERNAME_RE.test(text)) {
    await send(chatId, "Ник — от 2 до 20 символов: буквы, цифры, пробел, точка, _ или -. Попробуй ещё раз.");
    return;
  }
  const created = await createUser(telegramId, text);
  console.log(`Новый пользователь: ${telegramId}`);
  await send(chatId, registeredText(created), (await menu(created))[1]);
}

async function handleCallback(cb: any) {
  const msg = cb.message;
  if (!msg || msg.chat.type !== "private") return answerCb(cb.id);
  const chatId: number = msg.chat.id, messageId: number = msg.message_id;
  const telegramId: number = cb.from.id;
  const data = String(cb.data || "");

  if (data.startsWith("qa:")) return handleAnswer(cb.id, chatId, messageId, telegramId, data);
  if (data === "close" || data.startsWith("close:")) {
    await answerCb(cb.id);
    await del(chatId, messageId);
    const menuId = Number(data.split(":")[1] || 0);
    if (menuId) await refreshMenu(chatId, menuId, telegramId);   // задания меняют звёзды
    return;
  }

  const user = await getUser(telegramId);
  if (!user) return answerCb(cb.id, "Сначала зарегистрируйся: /start", true);

  if (data === "rating") {
    await answerCb(cb.id);
    await send(chatId, await ratingText(telegramId), CLOSE());
  } else if (data === "quiz") {
    await answerCb(cb.id);
    await askQuestion(chatId, telegramId, messageId);
  } else if (data === "buy") {
    await answerCb(cb.id);
    const res = await rpc<{ ok: boolean }>("buy_pack", { p_telegram_id: telegramId });
    if (res.ok) {
      await send(chatId, "🎁 Пак куплен!");
      await refreshMenu(chatId, messageId, telegramId);
    } else {
      await send(chatId, `Не хватает ⭐: у тебя ${user.coins}/${PACK_PRICE}⭐`);
    }
  } else {                                                // кнопки из старых версий бота
    await answerCb(cb.id);
    await edit(chatId, messageId, ...(await menu(user)));
  }
}

function sameSecret(a: string, b: string) {
  if (!a || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return new Response("ok");
  if (!sameSecret(req.headers.get("x-telegram-bot-api-secret-token") || "", WEBHOOK_SECRET)) {
    return new Response("forbidden", { status: 401 });
  }
  const update = await req.json().catch(() => null);
  if (!update) return new Response("bad request", { status: 400 });

  try {
    if (update.callback_query) await handleCallback(update.callback_query);
    else if (update.message?.chat?.type === "private") await handleMessage(update.message);
  } catch (e) {
    console.error(e);
    const cb = update.callback_query;
    if (cb) await answerCb(cb.id, "Не получилось связаться с базой, попробуй ещё раз", true).catch(() => {});
    else if (update.message) {
      await send(update.message.chat.id, "Не получилось связаться с базой, попробуй ещё раз через минуту.").catch(() => {});
    }
  }
  // Всегда 200: иначе Telegram будет повторять тот же апдейт.
  return new Response("ok");
});
