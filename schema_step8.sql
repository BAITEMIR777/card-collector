-- Шаг 8: рейтинг снова по сумме рейтингов, задания сериями по 10, паки с независимыми шансами.

-- ---------- Рейтинг: очки = сумма rating всех карточек (дубликаты считаются) ----------
-- При равных очках — одно место (rank). uniq и reached_at оставлены на будущее.
drop view if exists public.leaderboard;
create view public.leaderboard with (security_invoker = on) as
with firsts as (
    select telegram_id, card_id, min(obtained_at) as got_at
    from public.user_cards
    group by telegram_id, card_id
), stats as (
    select u.telegram_id, u.username,
           (select count(*) from firsts f where f.telegram_id = u.telegram_id)::int as uniq,
           (select max(got_at) from firsts f where f.telegram_id = u.telegram_id) as reached_at,
           (select coalesce(sum(c.rating), 0) from public.user_cards uc
              join public.cards c on c.id = uc.card_id where uc.telegram_id = u.telegram_id)::int as points,
           (select count(*) from public.user_cards uc where uc.telegram_id = u.telegram_id)::int as cards
    from public.users u
)
select telegram_id, username, uniq, reached_at, points, cards,
       rank() over (order by points desc)::int as place
from stats;

revoke all on public.leaderboard from public, anon, authenticated;
grant select on public.leaderboard to service_role;

-- ---------- Задания: одна серия из 10 вопросов в день (полночь по America/Los_Angeles) ----------
-- quiz_count — сколько вопросов серии уже отвечено сегодня, quiz_marks — полоска ответов «✅❌✅».
alter table public.users add column if not exists quiz_marks text not null default '';

-- Выдать вопрос серии. {ok: true, num, marks, coins} или {ok: false, error: 'done', marks, coins}.
-- Повторный вызов до ответа просто заменяет текущий вопрос (номер тот же).
drop function if exists public.quiz_next(bigint, jsonb);
drop function if exists public.quiz_next(bigint, jsonb, integer);
create function public.quiz_next(p_telegram_id bigint, p_question jsonb, p_total integer)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_today date := (now() at time zone 'America/Los_Angeles')::date;
    v_count integer;
    v_marks text;
    v_coins integer;
begin
    -- Новый день — новая серия
    update users
       set quiz_count = 0, quiz_marks = '', quiz = null, quiz_day = v_today
     where telegram_id = p_telegram_id and quiz_day is distinct from v_today;

    select quiz_count, quiz_marks, coins into v_count, v_marks, v_coins
      from users where telegram_id = p_telegram_id for update;
    if not found then
        raise exception 'no_user';
    end if;
    if v_count >= 10 then
        update users set quiz = null where telegram_id = p_telegram_id;
        return jsonb_build_object('ok', false, 'error', 'done', 'marks', v_marks, 'coins', v_coins);
    end if;

    update users
       set quiz = p_question,
           quiz_seen = case when cardinality(quiz_seen) + 1 >= p_total then '{}'::integer[]
                            else array_append(quiz_seen, (p_question->>'n')::integer) end
     where telegram_id = p_telegram_id;
    return jsonb_build_object('ok', true, 'num', v_count + 1, 'marks', v_marks, 'coins', v_coins);
end;
$$;

-- Ответ на текущий вопрос: засчитывается один раз (вопрос сразу стирается).
-- {correct, answer, count, marks, coins} или {stale: true}.
drop function if exists public.quiz_answer(bigint, text, integer);
create function public.quiz_answer(p_telegram_id bigint, p_qid text, p_choice integer)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_quiz  jsonb;
    v_ok    boolean;
    v_count integer;
    v_marks text;
    v_coins integer;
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
           coins = coins + case when v_ok then 1 else 0 end,
           quiz_count = quiz_count + 1,
           quiz_marks = quiz_marks || case when v_ok then '✅' else '❌' end
     where telegram_id = p_telegram_id
    returning quiz_count, quiz_marks, coins into v_count, v_marks, v_coins;

    return jsonb_build_object('correct', v_ok, 'answer', v_quiz->>'answer',
                              'count', v_count, 'marks', v_marks, 'coins', v_coins);
end;
$$;

-- ---------- Пак: каждая из 5 карточек отдельно — золото 65%, особая 28%, икона 7% ----------
create or replace function public.open_pack(p_telegram_id bigint)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_left  integer;
    v_ids   integer[] := '{}';
    v_cat   text;
    v_id    integer;
    v_roll  double precision;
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

    for i in 1..5 loop
        v_roll := random();
        v_cat := case when v_roll < 0.65 then 'золото'
                      when v_roll < 0.93 then 'особые'
                      else 'иконы' end;
        v_id := null;
        select id into v_id from cards where category = v_cat order by random() limit 1;
        if v_id is null then
            raise exception 'no_cards';
        end if;
        v_ids := v_ids || v_id;
    end loop;

    insert into user_cards (telegram_id, card_id)
    select p_telegram_id, unnest(v_ids);

    -- Показ от слабой к сильной: золото → особые → иконы, внутри — по рейтингу.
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

revoke execute on function public.quiz_next(bigint, jsonb, integer)   from public, anon, authenticated;
revoke execute on function public.quiz_answer(bigint, text, integer)  from public, anon, authenticated;
revoke execute on function public.open_pack(bigint)                   from public, anon, authenticated;
grant  execute on function public.quiz_next(bigint, jsonb, integer)   to service_role;
grant  execute on function public.quiz_answer(bigint, text, integer)  to service_role;
grant  execute on function public.open_pack(bigint)                   to service_role;
