-- Forced password change after an admin reset or first issue.
alter table students
    add column must_change_password boolean not null default false;

-- Who did what, when. Append-only by convention: the application only inserts.
create table audit_log (
    id          bigserial primary key,
    actor_id    uuid references students(id),
    action      text not null,
    target      text,
    detail      text,
    created_at  timestamptz not null default now()
);
create index audit_log_created_at_idx on audit_log (created_at desc);

create index if not exists sessions_expires_at_idx on sessions (expires_at);
