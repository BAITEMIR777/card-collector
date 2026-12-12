-- Шаг 9: задания — серия из 5 вопросов, всегда с первого, без лимита в день.

-- Выдать вопрос серии. p_new = true начинает новую серию с вопроса 1.
-- {ok: true, num, marks, coins} или {ok: false, error: 'done', marks, coins}, если серия уже из 5 ответов.
drop function if exists public.quiz_next(bigint, jsonb, integer);
drop function if exists public.quiz_next(bigint, jsonb, integer, boolean);
create function public.quiz_next(p_telegram_id bigint, p_question jsonb, p_total integer, p_new boolean)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
    v_count integer;
    v_marks text;
    v_coins integer;
begin
    if p_new then
        update users set quiz_count = 0, quiz_marks = '', quiz = null where telegram_id = p_telegram_id;
    end if;

    select quiz_count, quiz_marks, coins into v_count, v_marks, v_coins
      from users where telegram_id = p_telegram_id for update;
    if not found then
        raise exception 'no_user';
    end if;
    if v_count >= 5 then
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

revoke execute on function public.quiz_next(bigint, jsonb, integer, boolean) from public, anon, authenticated;
grant  execute on function public.quiz_next(bigint, jsonb, integer, boolean) to service_role;
