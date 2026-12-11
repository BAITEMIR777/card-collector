-- Card Collector: таблицы пользователей и их карточек.
-- Запускать в Supabase: SQL Editor → New query → вставить → Run.

create table if not exists public.users (
    telegram_id   bigint primary key,
    username      text,
    packs_left    integer not null default 3 check (packs_left >= 0),
    coins         integer not null default 0,   -- монеты за задания (шаг 6)
    registered_at timestamptz not null default now()
);

create table if not exists public.user_cards (
    id          bigint generated always as identity primary key,
    telegram_id bigint not null references public.users (telegram_id) on delete cascade,
    card_id     integer not null,          -- id карточки из cards.json
    obtained_at timestamptz not null default now()
);

create index if not exists user_cards_telegram_id_idx on public.user_cards (telegram_id);

-- Закрываем таблицы от публичного (anon) ключа.
-- Бот работает через secret key, который RLS обходит.
alter table public.users      enable row level security;
alter table public.user_cards enable row level security;

-- Права для роли secret key (в новых проектах Supabase не выдаются автоматически).
grant select, insert, update, delete on public.users      to service_role;
grant select, insert, update, delete on public.user_cards to service_role;
