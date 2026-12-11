-- Шаг 5: очки и общий рейтинг.
-- Очки игрока = сумма rating всех его карточек (дубликаты считаются полностью).
-- Это view: считается при каждом запросе, поэтому всегда актуально.

create or replace view public.leaderboard
with (security_invoker = on) as
select
    s.telegram_id,
    s.username,
    s.points,
    s.cards,
    rank() over (order by s.points desc)::int as place   -- одинаковые очки → одинаковое место
from (
    select
        u.telegram_id,
        u.username,
        coalesce(sum(c.rating), 0)::int as points,
        count(uc.id)::int               as cards
    from public.users u
    left join public.user_cards uc on uc.telegram_id = u.telegram_id
    left join public.cards c       on c.id = uc.card_id
    group by u.telegram_id
) s;

revoke all on public.leaderboard from public, anon, authenticated;
grant select on public.leaderboard to service_role;
