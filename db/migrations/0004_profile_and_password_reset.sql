-- A student confirms name, roll number and email on first sign-in.
alter table students
    add column profile_completed boolean not null default false;

-- One-time password-reset links. Only a hash of the token is stored, so a
-- database leak does not hand out working links.
create table password_resets (
    token_hash  text primary key,
    student_id  uuid not null references students(id) on delete cascade,
    created_at  timestamptz not null default now(),
    expires_at  timestamptz not null,
    used_at     timestamptz
);
create index password_resets_student_idx on password_resets (student_id);
