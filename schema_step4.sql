-- Шаг 4: таблица карточек и открытие пака.
-- Запускать в Supabase: SQL Editor → New query → вставить → Run.

-- ---------- Карточки (данные из cards.json) ----------
create table if not exists public.cards (
    id       integer primary key,
    name     text    not null,
    rating   integer not null,
    version  text    not null,
    category text    not null check (category in ('золото', 'особые', 'иконы')),
    position text    not null,
    club     text,
    nation   text,
    stats    jsonb   not null,
    image    text    not null          -- путь в webapp, например fifa_cards/Abily.png
);
create index if not exists cards_category_idx on public.cards (category);

alter table public.cards enable row level security;
grant select, insert, update, delete on public.cards to service_role;

-- user_cards.card_id теперь ссылается на настоящую карточку
alter table public.user_cards drop constraint if exists user_cards_card_id_fkey;
alter table public.user_cards
    add constraint user_cards_card_id_fkey foreign key (card_id) references public.cards (id);

-- ---------- Открытие пака: всё в одной транзакции ----------
-- Списывает 1 пак, выбирает 5 карточек (золото 60%, особые 30%, иконы 10%, дубликаты можно),
-- записывает их в user_cards и возвращает {packs_left, collection, cards: [...]}.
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
        v_cat := case when v_roll < 0.6 then 'золото'
                      when v_roll < 0.9 then 'особые'
                      else 'иконы' end;
        select id into v_id from cards where category = v_cat order by random() limit 1;
        if v_id is null then
            raise exception 'no_cards';
        end if;
        v_ids := v_ids || v_id;
    end loop;

    insert into user_cards (telegram_id, card_id)
    select p_telegram_id, unnest(v_ids);

    return jsonb_build_object(
        'packs_left', v_left,
        'collection', (select count(*) from user_cards where telegram_id = p_telegram_id),
        'cards', (select jsonb_agg(to_jsonb(c) order by t.ord)
                    from unnest(v_ids) with ordinality as t(id, ord)
                    join cards c on c.id = t.id)
    );
end;
$$;

-- Вызывать может только сервер (secret key), не браузер.
revoke execute on function public.open_pack(bigint) from public, anon, authenticated;
grant execute on function public.open_pack(bigint) to service_role;
