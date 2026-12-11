-- Шаг 6: монеты, задания в чате, покупка пака, новый порядок карточек в паке, коллекция.

-- ---------- Монеты и задания ----------
-- Старое поле points не использовалось (очки считает view leaderboard) — теперь это монеты.
do $$ begin
    if exists (select 1 from information_schema.columns
               where table_schema = 'public' and table_name = 'users' and column_name = 'points') then
        alter table public.users rename column points to coins;
    end if;
end $$;
alter table public.users
    add column if not exists coins      integer not null default 0,
    add column if not exists quiz      jsonb,                      -- текущий вопрос: {id, correct, answer}
    add column if not exists quiz_day   date,                       -- день, к которому относится quiz_count
    add column if not exists quiz_count integer not null default 0; -- вопросов задано за quiz_day

-- Выдать следующий вопрос (не больше 50 в день, день — по Москве).
-- Возвращает {ok: true, count, coins} или {ok: false, error: 'limit', count, coins}.
create or replace function public.quiz_next(p_telegram_id bigint, p_question jsonb)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_today date := (now() at time zone 'Europe/Moscow')::date;
    v_count integer;
    v_coins integer;
begin
    update users
       set quiz_count = (case when quiz_day = v_today then quiz_count else 0 end) + 1,
           quiz_day   = v_today,
           quiz       = p_question
     where telegram_id = p_telegram_id
       and (quiz_day is distinct from v_today or quiz_count < 50)
    returning quiz_count, coins into v_count, v_coins;

    if found then
        return jsonb_build_object('ok', true, 'count', v_count, 'coins', v_coins);
    end if;

    update users set quiz = null where telegram_id = p_telegram_id
    returning quiz_count, coins into v_count, v_coins;
    if not found then
        raise exception 'no_user';
    end if;
    return jsonb_build_object('ok', false, 'error', 'limit', 'count', v_count, 'coins', v_coins);
end;
$$;

-- Ответ на текущий вопрос. Засчитывается один раз: вопрос сразу стирается.
-- Возвращает {correct, answer, coins, count} или {stale: true}, если вопрос уже не тот.
create or replace function public.quiz_answer(p_telegram_id bigint, p_qid text, p_choice integer)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_quiz  jsonb;
    v_ok    boolean;
    v_coins integer;
    v_count integer;
begin
    select quiz into v_quiz from users where telegram_id = p_telegram_id for update;
    if not found then
        raise exception 'no_user';
    end if;
    if v_quiz is null or v_quiz->>'id' is distinct from p_qid then
        return jsonb_build_object('stale', true);
    end if;

    v_ok := (v_quiz->>'correct')::int = p_choice;
    update users
       set quiz = null,
           coins = coins + case when v_ok then 1 else 0 end
     where telegram_id = p_telegram_id
    returning coins, quiz_count into v_coins, v_count;

    return jsonb_build_object('correct', v_ok, 'answer', v_quiz->>'answer', 'coins', v_coins, 'count', v_count);
end;
$$;

-- Купить пак за 10 монет — одна операция: монеты и пак меняются вместе или никак.
create or replace function public.buy_pack(p_telegram_id bigint)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_packs integer;
    v_coins integer;
begin
    update users
       set coins = coins - 10, packs_left = packs_left + 1
     where telegram_id = p_telegram_id and coins >= 10
    returning packs_left, coins into v_packs, v_coins;

    if not found then
        if exists (select 1 from users where telegram_id = p_telegram_id) then
            return jsonb_build_object('ok', false, 'error', 'no_coins');
        end if;
        raise exception 'no_user';
    end if;
    return jsonb_build_object('ok', true, 'packs_left', v_packs, 'coins', v_coins);
end;
$$;

-- ---------- Пак: 1–3 золото, 4–5 особые; 10% — пятая икона, 2% — четвёртая и пятая иконы ----------
create or replace function public.open_pack(p_telegram_id bigint)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_left  integer;
    v_roll  double precision := random();
    v_cats  text[];
    v_ids   integer[] := '{}';
    v_id    integer;
begin
    update users
       set packs_left = packs_left - 1
     where telegram_id = p_telegram_id and packs_left > 0
    returning packs_left into v_left;

    if not found then
        if exists (select 1 from users where telegram_id = p_telegram_id) then
            raise exception 'no_packs';
        end if;
        raise exception 'no_user';
    end if;

    v_cats := array['золото', 'золото', 'золото',
                    case when v_roll < 0.02 then 'иконы' else 'особые' end,
                    case when v_roll < 0.10 then 'иконы' else 'особые' end];

    for i in 1..5 loop
        v_id := null;
        select id into v_id from cards where category = v_cats[i] order by random() limit 1;
        if v_id is null then
            raise exception 'no_cards';
        end if;
        v_ids := v_ids || v_id;
    end loop;

    insert into user_cards (telegram_id, card_id)
    select p_telegram_id, unnest(v_ids);

    -- Порядок показа — от слабой к сильной: сначала золото, потом особые, потом иконы,
    -- внутри группы — по возрастанию рейтинга.
    return jsonb_build_object(
        'packs_left', v_left,
        'collection', (select count(*) from user_cards where telegram_id = p_telegram_id),
        'cards', (select jsonb_agg(to_jsonb(c) order by
                         case c.category when 'золото' then 1 when 'особые' then 2 else 3 end,
                         c.rating, t.ord)
                    from unnest(v_ids) with ordinality as t(id, ord)
                    join cards c on c.id = t.id)
    );
end;
$$;

-- ---------- Коллекция: сколько раз у игрока каждая карточка ----------
create or replace view public.user_collection with (security_invoker = on) as
select telegram_id, card_id, count(*)::int as n
from public.user_cards
group by telegram_id, card_id;

-- Вызывать и читать может только сервер (secret key), не браузер.
revoke execute on function public.quiz_next(bigint, jsonb)            from public, anon, authenticated;
revoke execute on function public.quiz_answer(bigint, text, integer)  from public, anon, authenticated;
revoke execute on function public.buy_pack(bigint)                    from public, anon, authenticated;
revoke execute on function public.open_pack(bigint)                   from public, anon, authenticated;
grant  execute on function public.quiz_next(bigint, jsonb)            to service_role;
grant  execute on function public.quiz_answer(bigint, text, integer)  to service_role;
grant  execute on function public.buy_pack(bigint)                    to service_role;
grant  execute on function public.open_pack(bigint)                   to service_role;
revoke all    on public.user_collection from public, anon, authenticated;
grant  select on public.user_collection to service_role;
