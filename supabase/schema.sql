-- ==============================================================================
-- Studio Creativo IA - Esquema inicial de PostgreSQL y Storage en Supabase
-- Script idempotente (puede ejecutarse varias veces sin errores de duplicado).
-- Ejecuta este script en el SQL Editor de tu proyecto Supabase (en inglés original).
-- ==============================================================================

create extension if not exists "pgcrypto";

-- ------------------------------------------------------------------------------
-- 1. Perfiles de usuario y roles
-- Roles permitidos: 'Diseñador', 'Redactor', 'Verificador'
-- ------------------------------------------------------------------------------
create table if not exists public.profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    email text not null unique,
    full_name text not null default '',
    role text not null default 'Diseñador'
        check (role in ('Diseñador', 'Redactor', 'Verificador')),
    created_at timestamptz not null default now()
);

alter table public.profiles enable row level security;

drop policy if exists "Perfiles visibles para usuarios autenticados" on public.profiles;
create policy "Perfiles visibles para usuarios autenticados"
    on public.profiles for select
    to authenticated
    using (true);

drop policy if exists "Usuario actualiza su propio perfil" on public.profiles;
create policy "Usuario actualiza su propio perfil"
    on public.profiles for update
    to authenticated
    using (auth.uid() = id)
    with check (auth.uid() = id);

drop policy if exists "Usuario inserta su propio perfil" on public.profiles;
create policy "Usuario inserta su propio perfil"
    on public.profiles for insert
    to authenticated
    with check (auth.uid() = id);

-- Trigger automático al registrarse en auth.users
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
    requested_role text;
begin
    requested_role := coalesce(new.raw_user_meta_data->>'role', 'Diseñador');
    if requested_role not in ('Diseñador', 'Redactor', 'Verificador') then
        requested_role := 'Diseñador';
    end if;

    insert into public.profiles (id, email, full_name, role)
    values (
        new.id,
        coalesce(new.email, ''),
        coalesce(new.raw_user_meta_data->>'full_name', ''),
        requested_role
    )
    on conflict (id) do nothing;

    return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
    after insert on auth.users
    for each row execute procedure public.handle_new_user();

-- Helper para consultar el rol del usuario autenticado dentro de políticas RLS
create or replace function public.current_user_role()
returns text
language sql
stable
security definer
set search_path = public
as $$
    select role from public.profiles where id = auth.uid();
$$;

-- ------------------------------------------------------------------------------
-- 2. Imágenes generadas (Fase 2 + Fase 4 + Fase 5)
-- Los campos *_enc almacenan contenido cifrado en reposo desde la aplicación.
-- ------------------------------------------------------------------------------
create table if not exists public.images (
    id uuid primary key default gen_random_uuid(),
    author_id uuid not null references public.profiles(id) on delete cascade,
    title text not null,
    style text not null,
    prompt_enc text not null,
    full_prompt_enc text not null,
    storage_path text not null,
    status text not null default 'borrador'
        check (status in ('borrador', 'en_revision', 'aprobado', 'rechazado')),
    moderation_status text not null default 'aprobado'
        check (moderation_status in ('aprobado', 'bloqueado', 'revisar')),
    created_at timestamptz not null default now()
);

create index if not exists idx_images_author on public.images(author_id);
create index if not exists idx_images_status on public.images(status);

alter table public.images enable row level security;

drop policy if exists "Usuarios autenticados leen imágenes" on public.images;
create policy "Usuarios autenticados leen imágenes"
    on public.images for select
    to authenticated
    using (true);

drop policy if exists "Diseñadores crean imágenes" on public.images;
create policy "Diseñadores crean imágenes"
    on public.images for insert
    to authenticated
    with check (
        auth.uid() = author_id
        and public.current_user_role() = 'Diseñador'
    );

drop policy if exists "Diseñador o Verificador actualizan estado de imágenes" on public.images;
create policy "Diseñador o Verificador actualizan estado de imágenes"
    on public.images for update
    to authenticated
    using (
        (auth.uid() = author_id and public.current_user_role() = 'Diseñador')
        or public.current_user_role() = 'Verificador'
    );

-- ------------------------------------------------------------------------------
-- 3. Textos e historial de versiones (Fase 3 + Fase 4 + Fase 5)
-- ------------------------------------------------------------------------------
create table if not exists public.texts (
    id uuid primary key default gen_random_uuid(),
    author_id uuid not null references public.profiles(id) on delete cascade,
    title text not null,
    current_version_id uuid null,
    status text not null default 'borrador'
        check (status in ('borrador', 'en_revision', 'aprobado', 'rechazado')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.text_versions (
    id uuid primary key default gen_random_uuid(),
    text_id uuid not null references public.texts(id) on delete cascade,
    version_number integer not null,
    operation text not null,
    instruction_enc text not null default '',
    content_enc text not null,
    author_id uuid not null references public.profiles(id) on delete cascade,
    created_at timestamptz not null default now(),
    unique (text_id, version_number)
);

create index if not exists idx_texts_author on public.texts(author_id);
create index if not exists idx_text_versions_text_id on public.text_versions(text_id);

alter table public.texts enable row level security;
alter table public.text_versions enable row level security;

drop policy if exists "Usuarios autenticados leen textos" on public.texts;
create policy "Usuarios autenticados leen textos"
    on public.texts for select
    to authenticated
    using (true);

drop policy if exists "Redactores crean textos" on public.texts;
create policy "Redactores crean textos"
    on public.texts for insert
    to authenticated
    with check (
        auth.uid() = author_id
        and public.current_user_role() = 'Redactor'
    );

drop policy if exists "Redactor o Verificador actualizan textos" on public.texts;
create policy "Redactor o Verificador actualizan textos"
    on public.texts for update
    to authenticated
    using (
        (auth.uid() = author_id and public.current_user_role() = 'Redactor')
        or public.current_user_role() = 'Verificador'
    );

drop policy if exists "Usuarios autenticados leen versiones de texto" on public.text_versions;
create policy "Usuarios autenticados leen versiones de texto"
    on public.text_versions for select
    to authenticated
    using (true);

drop policy if exists "Redactores crean versiones de texto" on public.text_versions;
create policy "Redactores crean versiones de texto"
    on public.text_versions for insert
    to authenticated
    with check (
        auth.uid() = author_id
        and public.current_user_role() = 'Redactor'
    );

-- ------------------------------------------------------------------------------
-- 4. Comentarios y bitácora de verificación/aprobación (Fase 4)
-- ------------------------------------------------------------------------------
create table if not exists public.comments (
    id uuid primary key default gen_random_uuid(),
    target_type text not null check (target_type in ('image', 'text')),
    target_id uuid not null,
    author_id uuid not null references public.profiles(id) on delete cascade,
    body_enc text not null,
    created_at timestamptz not null default now()
);

create index if not exists idx_comments_target on public.comments(target_type, target_id);

alter table public.comments enable row level security;

drop policy if exists "Usuarios autenticados leen comentarios" on public.comments;
create policy "Usuarios autenticados leen comentarios"
    on public.comments for select
    to authenticated
    using (true);

drop policy if exists "Usuarios autenticados crean comentarios" on public.comments;
create policy "Usuarios autenticados crean comentarios"
    on public.comments for insert
    to authenticated
    with check (auth.uid() = author_id);

create table if not exists public.approval_logs (
    id uuid primary key default gen_random_uuid(),
    target_type text not null check (target_type in ('image', 'text')),
    target_id uuid not null,
    reviewer_id uuid not null references public.profiles(id) on delete cascade,
    from_status text not null,
    to_status text not null,
    note_enc text not null default '',
    created_at timestamptz not null default now()
);

create index if not exists idx_approval_logs_target on public.approval_logs(target_type, target_id);

alter table public.approval_logs enable row level security;

drop policy if exists "Usuarios autenticados leen bitácora de verificación" on public.approval_logs;
create policy "Usuarios autenticados leen bitácora de verificación"
    on public.approval_logs for select
    to authenticated
    using (true);

drop policy if exists "Usuarios autenticados registran cambios de estado" on public.approval_logs;
create policy "Usuarios autenticados registran cambios de estado"
    on public.approval_logs for insert
    to authenticated
    with check (auth.uid() = reviewer_id);

-- ------------------------------------------------------------------------------
-- 5. Bucket privado de Supabase Storage para imágenes generadas
-- ------------------------------------------------------------------------------
insert into storage.buckets (id, name, public)
values ('studio-images', 'studio-images', false)
on conflict (id) do nothing;

drop policy if exists "Usuarios autenticados leen imágenes en Storage" on storage.objects;
create policy "Usuarios autenticados leen imágenes en Storage"
    on storage.objects for select
    to authenticated
    using (bucket_id = 'studio-images');

drop policy if exists "Diseñadores suben imágenes a Storage" on storage.objects;
create policy "Diseñadores suben imágenes a Storage"
    on storage.objects for insert
    to authenticated
    with check (
        bucket_id = 'studio-images'
        and public.current_user_role() = 'Diseñador'
    );
