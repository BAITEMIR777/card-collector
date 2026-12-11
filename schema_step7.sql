-- Шаг 7: рейтинг по уникальным карточкам, вопросы без повторов, лимит по America/Los_Angeles.

-- ---------- Рейтинг ----------
-- uniq       — сколько разных карточек собрал игрок (из 200);
-- reached_at — когда он получил последнюю новую карточку: при равенстве выше тот, кто собрал раньше.
-- points и cards оставлены для совместимости (сумма рейтингов и все карточки с дубликатами).
drop view if exists public.leaderboard;
create view public.leaderboard with (security_invoker = on) as
with firsts as (
    select telegram_id, card_id, min(obtained_at) as got_at
    from public.user_cards
    group by telegram_id, card_id
), stats as (
    select u.telegram_id, u.username, u.registered_at,
           (select count(*) from firsts f where f.telegram_id = u.telegram_id)::int as uniq,
           (select max(got_at) from firsts f where f.telegram_id = u.telegram_id) as reached_at,
           (select coalesce(sum(c.rating), 0) from public.user_cards uc
              join public.cards c on c.id = uc.card_id where uc.telegram_id = u.telegram_id)::int as points,
           (select count(*) from public.user_cards uc where uc.telegram_id = u.telegram_id)::int as cards
    from public.users u
)
select telegram_id, username, uniq, reached_at, points, cards,
       row_number() over (order by uniq desc, reached_at asc nulls last, registered_at, telegram_id)::int as place
from stats;

revoke all on public.leaderboard from public, anon, authenticated;
grant select on public.leaderboard to service_role;

-- ---------- Задания ----------
alter table public.users add column if not exists quiz_seen integer[] not null default '{}';  -- номера пройденных вопросов

-- Новый вопрос: лимит 50 в день (полночь по America/Los_Angeles), номер вопроса (p_question.n)
-- запоминается; когда пройдены все p_total вопросов, список очищается и круг начинается заново.
drop function if exists public.quiz_next(bigint, jsonb);
create or replace function public.quiz_next(p_telegram_id bigint, p_question jsonb, p_total integer)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_today date := (now() at time zone 'America/Los_Angeles')::date;
    v_count integer;
    v_coins integer;
begin
    update users
       set quiz_count = (case when quiz_day = v_today then quiz_count else 0 end) + 1,
           quiz_day   = v_today,
           quiz       = p_question,
           quiz_seen  = case when cardinality(quiz_seen) + 1 >= p_total then '{}'::integer[]
                             else array_append(quiz_seen, (p_question->>'n')::integer) end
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

revoke execute on function public.quiz_next(bigint, jsonb, integer) from public, anon, authenticated;
grant  execute on function public.quiz_next(bigint, jsonb, integer) to service_role;
